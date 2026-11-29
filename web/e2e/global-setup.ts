import { spawn, type ChildProcess } from "node:child_process";
import { copyFileSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import net from "node:net";
import { tmpdir } from "node:os";
import path from "node:path";

import { request } from "@playwright/test";

import { listDecisions, signIn } from "./fixtures/api";
import {
  BASE_URL,
  EFFORTLENS_BIN,
  FIXTURES_DIR,
  PYTHON_BIN,
  REPO_DIR,
  pythonEnv,
  requireBuilt,
  run,
  type E2EState,
} from "./fixtures/env";

// How many demo tickets to score. Enough to include uncertain and mid-score ones.
const SEED_TICKETS = 40;

function freePort(host: string, port: number): Promise<void> {
  return new Promise((resolve, reject) => {
    const probe = net.createConnection({ host, port });
    probe.once("connect", () => {
      probe.destroy();
      reject(new Error(`${host}:${port} is already in use. Stop that server or set EFFORTLENS_URL to a free port.`));
    });
    probe.once("error", () => resolve());
  });
}

async function waitForServer(child: ChildProcess, log: () => string): Promise<void> {
  for (let i = 0; i < 100; i++) {
    if (child.exitCode !== null) throw new Error(`effortlens serve exited early:\n${log()}`);
    try {
      const res = await fetch(`${BASE_URL}/api/v1/auth/options`);
      if (res.ok) return;
    } catch {
      // not up yet
    }
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error(`effortlens serve did not become ready:\n${log()}`);
}

export default async function globalSetup(): Promise<() => Promise<void>> {
  requireBuilt();
  const url = new URL(BASE_URL);
  await freePort(url.hostname, Number(url.port || 80));

  // Temp copy of the demo data: write-backs and the source never touch data/.
  const dir = mkdtempSync(path.join(tmpdir(), "effortlens-e2e-"));
  const tickets = path.join(dir, "tickets.jsonl");
  copyFileSync(path.join(REPO_DIR, "data/demo/tickets.jsonl"), tickets);
  const writes = path.join(dir, "writes.jsonl");
  const config = path.join(dir, "config.yaml");
  writeFileSync(
    config,
    [
      "mode: shadow",
      "mask_pii: true",
      "source:",
      "  type: file",
      `  path: ${JSON.stringify(tickets)}`,
      `  out_path: ${JSON.stringify(writes)}`,
      "notifier:",
      "  type: console",
      "llm:",
      "  provider: fake",
      "escalation:",
      "  threshold: 5.0",
      "ui:",
      `  base_url: ${BASE_URL}`,
      "",
    ].join("\n"),
  );

  // Fresh database, schema, and a seeded demo run (fake LLM, console notifier: fully offline).
  run(PYTHON_BIN, [path.join(FIXTURES_DIR, "prepare_db.py")]);
  run(EFFORTLENS_BIN, ["migrate"]);
  const ids = readFileSync(tickets, "utf-8")
    .split("\n")
    .filter(Boolean)
    .slice(0, SEED_TICKETS)
    .map((line) => (JSON.parse(line) as { ticket_id: string }).ticket_id);
  run(EFFORTLENS_BIN, ["demo", "-c", config, ...ids.flatMap((id) => ["--ticket", id])]);

  const serverLog: string[] = [];
  const server = spawn(
    EFFORTLENS_BIN,
    ["serve", "-c", config, "--host", url.hostname, "--port", url.port || "80"],
    { cwd: REPO_DIR, env: pythonEnv(), stdio: ["ignore", "pipe", "pipe"] },
  );
  server.stdout?.on("data", (d: Buffer) => serverLog.push(String(d)));
  server.stderr?.on("data", (d: Buffer) => serverLog.push(String(d)));
  const stop = async () => {
    server.kill("SIGTERM");
    rmSync(dir, { recursive: true, force: true });
  };

  try {
    await waitForServer(server, () => serverLog.join("").slice(-3000));

    // Pick the decisions the specs work on, once, from what the demo really produced.
    const api = await request.newContext({ baseURL: BASE_URL });
    await signIn(api, "admin");
    const all = await listDecisions(api);
    await api.dispose();
    const scored = all.filter((d) => d.ces !== null && d.status !== "unscored");
    const uncertain = scored.filter((d) => d.uncertain);
    // Mid-score, not uncertain, not "blocked" (that alerts whatever the threshold): the threshold
    // test moves the alert line to exactly this score.
    const plain = scored.filter((d) => !d.uncertain && d.business_impact !== "blocked");
    const mid = plain.filter((d) => (d.ces ?? 0) >= 2 && (d.ces ?? 0) < 5);
    if (uncertain.length < 2 || mid.length < 2) {
      throw new Error(`Seed data too thin: ${uncertain.length} uncertain, ${mid.length} mid-score decisions.`);
    }
    const full: E2EState = {
      dir,
      config,
      tickets,
      writes,
      correctionDecisionId: mid[0].id,
      thresholdTicketId: mid[1].ticket_id,
      uncertainDecisionIds: uncertain.map((d) => d.id),
    };
    const stateFile = path.join(dir, "state.json");
    writeFileSync(stateFile, JSON.stringify(full, null, 2));
    process.env.EFFORTLENS_E2E_STATE = stateFile;
  } catch (error) {
    await stop();
    throw error;
  }
  return stop;
}
