// Records the product tour used in the README (docs/media/effortlens-tour.*).
//
// Needs a running EffortLens with dev login and demo data, for example:
//   createdb effortlens_tour   # any scratch database
//   DATABASE_URL=... effortlens migrate
//   DATABASE_URL=... effortlens demo -c <config with source.path=data/demo/tickets.jsonl> --ticket <id> ...
//   DATABASE_URL=... EFFORTLENS_DEV_LOGIN=1 EFFORTLENS_WEB_DIST=web/dist effortlens serve -c <config> --port 8766
//
// Then, from web/:
//   EFFORTLENS_URL=http://127.0.0.1:8766 TOUR_OUT=/tmp/tour node scripts/record-tour.mjs
// (TOUR_CHANNEL=chrome uses the installed Chrome instead of the Playwright build.)
//
// The webm lands in TOUR_OUT. Convert it with ffmpeg:
//   ffmpeg -i <webm> -c:v libx264 -crf 28 -pix_fmt yuv420p -movflags +faststart ../docs/media/effortlens-tour.mp4
//   ffmpeg -i <webm> -vf "fps=10,scale=960:-1:flags=lanczos,split[a][b];[a]palettegen[p];[b][p]paletteuse" ../docs/media/effortlens-tour.gif
import { chromium } from "@playwright/test";

const BASE = process.env.EFFORTLENS_URL ?? "http://127.0.0.1:8766";
const OUT = process.env.TOUR_OUT ?? "tour-video";
const SIZE = { width: 1280, height: 800 };

const browser = await chromium.launch({ channel: process.env.TOUR_CHANNEL || undefined });
const context = await browser.newContext({
  viewport: SIZE,
  colorScheme: "light",
  locale: "en-US",
  reducedMotion: "no-preference",
  recordVideo: { dir: OUT, size: SIZE },
});

const login = await context.request.post(`${BASE}/api/v1/auth/dev-login`, {
  headers: { "X-EffortLens-CSRF": "1" },
  data: { name: "Demo Lead", role: "admin", slack_user_id: "UTOUR" },
});
if (!login.ok()) throw new Error(`dev-login failed: ${login.status()}`);
await context.request.patch(`${BASE}/api/v1/auth/me`, {
  headers: { "X-EffortLens-CSRF": "1" },
  data: { locale: "en" },
});

const page = await context.newPage();
try {
const pause = (ms) => page.waitForTimeout(ms);
const glide = async (locator) => {
  const box = await locator.boundingBox();
  if (box) await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 20 });
};

// 1. Overview
await page.goto(`${BASE}/?days=30`);
await page.getByRole("heading", { level: 1 }).waitFor();
await pause(2500);
await glide(page.locator("main [role=img]").nth(1));
await pause(1500);
await page.mouse.wheel(0, 500);
await pause(2000);
await page.mouse.wheel(0, 500);
await pause(2000);

// 2. Decisions: filter, then open the top one
await page.goto(`${BASE}/decisions`);
await page.locator("table").first().waitFor();
await pause(1500);
const category = page.locator("main select").first();
await glide(category);
await category.selectOption({ index: 1 });
await pause(2000);
const row = page.locator("tbody tr").first();
await glide(row);
await pause(500);
await row.click();
await page.getByRole("heading", { level: 2 }).first().waitFor();
await pause(3000);
await page.mouse.wheel(0, 400);
await pause(2500);
await page.mouse.wheel(0, 500);
await pause(2500);

// 3. Uncertain: settle one ticket
await page.goto(`${BASE}/uncertain`);
await pause(2000);
const normal = page.getByRole("button", { name: "Normal" }).first();
if (await normal.count()) {
  await glide(normal);
  await pause(500);
  await normal.click();
  await pause(2000);
}

// 4. Settings: raise the threshold and simulate (not saved)
await page.goto(`${BASE}/settings`);
const threshold = page.getByLabel("Alert threshold", { exact: true }).first();
await threshold.waitFor();
await threshold.scrollIntoViewIfNeeded();
await pause(1500);
await glide(threshold);
await threshold.fill("4.5");
await pause(1000);
const simulate = page.getByRole("button", { name: "Simulate", exact: true });
await simulate.scrollIntoViewIfNeeded();
await glide(simulate);
await simulate.click();
await page.locator("#simulation-title").waitFor();
await page.locator("#simulation-title").scrollIntoViewIfNeeded();
await pause(3500);

// 5. Labeling with the keyboard
await page.goto(`${BASE}/labeling`);
await pause(2500);
await page.keyboard.press("3");
await pause(800);
await page.keyboard.press("Enter");
await pause(2500);

// 6. Notifications
await page.goto(`${BASE}/notifications`);
await pause(3000);

} finally {
  // Closing the context finalises the video, even after a failed step.
  await context.close();
  await browser.close();
}
console.log(`video written to ${OUT}`);
