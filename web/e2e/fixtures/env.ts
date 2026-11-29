import { spawnSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));

export const WEB_DIR = path.resolve(here, "../..");
export const REPO_DIR = path.resolve(WEB_DIR, "..");
export const FIXTURES_DIR = here;
export const BASE_URL = process.env.EFFORTLENS_URL ?? "http://127.0.0.1:8765";
export const EFFORTLENS_BIN = process.env.EFFORTLENS_BIN ?? path.join(REPO_DIR, ".venv/bin/effortlens");
export const PYTHON_BIN = process.env.EFFORTLENS_PYTHON ?? path.join(REPO_DIR, ".venv/bin/python");
export const DATABASE_URL =
  process.env.E2E_DATABASE_URL ?? "postgresql+psycopg://effortlens:effortlens@localhost:54329/effortlens_e2e";

/** Written by global setup; shared with the test workers through the environment. */
export interface E2EState {
  dir: string;
  config: string;
  tickets: string;
  /** The file source's write-back file (`source.out_path`). */
  writes: string;
  /** Decisions of the seeded demo run, as the API reports them. */
  correctionDecisionId: number;
  uncertainDecisionIds: number[];
  thresholdTicketId: string;
}

export function state(): E2EState {
  const file = process.env.EFFORTLENS_E2E_STATE;
  if (!file) throw new Error("EFFORTLENS_E2E_STATE is not set: global setup did not run.");
  return JSON.parse(readFileSync(file, "utf-8")) as E2EState;
}

/** Environment for every Python subprocess: the e2e database, dev sign-in on. */
export function pythonEnv(): NodeJS.ProcessEnv {
  return { ...process.env, DATABASE_URL, EFFORTLENS_DEV_LOGIN: "1", EFFORTLENS_WEB_DIST: path.join(WEB_DIR, "dist") };
}

export function run(cmd: string, args: string[]): string {
  const result = spawnSync(cmd, args, { cwd: REPO_DIR, env: pythonEnv(), encoding: "utf-8" });
  if (result.status !== 0) {
    throw new Error(`${cmd} ${args.join(" ")} failed (${result.status}):\n${result.stdout}\n${result.stderr}`);
  }
  return result.stdout;
}

/** Score every queued job with the e2e config (fake LLM, runtime settings from the DB). */
export function runWorkerPass(): string {
  return run(PYTHON_BIN, [path.join(FIXTURES_DIR, "worker_pass.py"), state().config]);
}

export function requireBuilt(): void {
  if (!existsSync(path.join(WEB_DIR, "dist/index.html"))) {
    throw new Error("web/dist is missing. Build the SPA first: cd web && npm run build");
  }
  for (const bin of [EFFORTLENS_BIN, PYTHON_BIN]) {
    if (!existsSync(bin)) throw new Error(`${bin} not found. Create the venv first (uv sync) or set EFFORTLENS_BIN / EFFORTLENS_PYTHON.`);
  }
}
