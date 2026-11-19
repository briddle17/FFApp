// Full-page screenshots of the basketball pages at 320 / 390 / 1280 (light). BASE_URL=... OUT_DIR=../research node scripts/lockin-shots.mjs
import { chromium } from "@playwright/test";
import { mkdirSync } from "node:fs";
const BASE = process.env.BASE_URL ?? "http://127.0.0.1:8000";
const OUT = process.env.OUT_DIR ?? "../research";
mkdirSync(OUT, { recursive: true });
const settings = await (await fetch(`${BASE}/api/settings`)).json();
const league = settings.leagues.find((l) => l.sport === "nba")?.key;
const proj = await (await fetch(`${BASE}/api/nba/projections?league=${encodeURIComponent(league)}`)).json();
const star = proj.players.slice().sort((a, b) => b.proj - a.proj)[0];
const pages = [["lockin", "/nba/lockin"], ["matchup", "/nba/matchup"], ["waivers", "/nba/waiver-wire"], ["leagues", "/leagues?sport=nba"], ["projections", "/nba/projections"], ["player", `/nba/players/${star.player_id}`]];
const browser = await chromium.launch();
for (const [id, path] of pages) for (const w of [320, 390, 1280]) {
  const ctx = await browser.newContext({ viewport: { width: w, height: 800 } });
  await ctx.addInitScript(() => { try { localStorage.setItem("ff.theme", "light"); } catch {} });
  const page = await ctx.newPage();
  await page.goto(BASE + path, { waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => !document.querySelector("[aria-busy='true'], .skeleton") && document.body.innerText.length > 300, null, { timeout: 120000 });
  await page.waitForTimeout(900);
  await page.screenshot({ path: `${OUT}/lockin-${id}-${w}.png`, fullPage: true });
  console.log(id, w, await page.evaluate(() => document.documentElement.scrollHeight));
  await ctx.close();
}
await browser.close();
