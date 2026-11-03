// Captures every route at desktop + mobile in dark + light into web/screenshots/.
// Usage: API on :8000 serving web/dist (npm run build first), then `node scripts/screenshots.mjs [filter]`.
// Reports console errors, failed requests and horizontal page overflow per capture.
import { chromium } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const BASE = process.env.BASE_URL ?? "http://127.0.0.1:8000";
const OUT = join(dirname(fileURLToPath(import.meta.url)), "..", "screenshots");
const filter = process.argv[2];
mkdirSync(OUT, { recursive: true });

const sports = await (await fetch(`${BASE}/api/sports`)).json();
const sport = sports[0].id;
const settings = await (await fetch(`${BASE}/api/settings`)).json();
const leagues = settings.leagues;
const proj = await (await fetch(`${BASE}/api/${sport}/projections`)).json();
const star = proj.players.slice().sort((a, b) => b.proj - a.proj)[0];
const qb = proj.players.filter((p) => p.position === "QB").sort((a, b) => b.proj - a.proj)[0];
const dst = proj.players.find((p) => p.position === "DST");
const locked = proj.players.find((p) => p.locked && p.position === "WR");
// Two of my receivers for the start/sit duel, from the league the page opens on (the default).
const duelLeague = leagues.find((l) => l.key === settings.default) ?? leagues[0];
const opt = duelLeague ? await (await fetch(`${BASE}/api/${sport}/leagues/${encodeURIComponent(duelLeague.key)}/optimizer`)).json() : null;
const pair = opt?.roster?.filter((r) => r.position === "WR" && !r.immovable).slice(0, 2).map((r) => r.player_id) ?? [];

const VIEWPORTS = [
  { name: "desktop", width: 1440, height: 900 },
  { name: "mobile", width: 390, height: 844 },
];
const THEMES = ["dark", "light"];

/** @type {{name:string, path:string, after?: (page: import('@playwright/test').Page) => Promise<void>}[]} */
const ROUTES = [
  { name: "dashboard", path: `/${sport}/dashboard` },
  { name: "projections", path: `/${sport}/projections` },
  { name: "projections-rb", path: `/${sport}/projections`, after: async (p) => { await p.getByRole("button", { name: "WR", exact: true }).click(); await p.getByRole("button", { name: "TE", exact: true }).click(); await p.getByRole("button", { name: "QB", exact: true }).click(); } },
  { name: "projections-search-locked", path: `/${sport}/projections`, after: async (p) => { await p.getByLabel("Search players").fill(locked ? locked.name.split(" ")[1] : "a"); } },
  { name: "player-wr", path: `/${sport}/players/${star.player_id}` },
  { name: "player-qb", path: `/${sport}/players/${qb.player_id}` },
  { name: "player-dst", path: `/${sport}/players/${dst.player_id}` },
  { name: "player-missing", path: `/${sport}/players/not-a-player` },
  { name: "matchups", path: `/${sport}/matchups` },
  { name: "matchups-custom", path: `/${sport}/matchups?tab=custom`, after: async (p) => { await p.getByRole("button", { name: "Try an example" }).click(); await p.getByText("Simulation result").waitFor(); } },
  { name: "optimizer", path: `/${sport}/optimizer` },
  ...(leagues[0] ? [{ name: "optimizer-league1", path: `/${sport}/optimizer?lg=${encodeURIComponent(leagues[0].key)}` }] : []),
  { name: "start-sit", path: `/${sport}/start-sit` },
  ...(pair.length === 2 ? [{ name: "start-sit-duel", path: `/${sport}/start-sit?ids=${pair.join(",")}`, after: async (p) => { await p.getByText("Head to head").waitFor({ timeout: 60000 }); } }] : []),
  { name: "changes", path: `/${sport}/changes` },
  { name: "changes-all", path: `/${sport}/changes?lg=all&since=week` },
  { name: "playoffs", path: `/${sport}/playoffs`, after: async (p) => { await p.getByText("Your roster, week by week").waitFor({ timeout: 90000 }); } },
  { name: "waivers", path: `/${sport}/waivers`, after: async (p) => { await p.getByRole("heading", { name: "Your roster" }).waitFor({ timeout: 90000 }); } },
  { name: "streamers-dst", path: `/${sport}/waivers?view=streamers`, after: async (p) => { await p.getByText("Week by week").waitFor({ timeout: 90000 }); } },
  { name: "streamers-k", path: `/${sport}/waivers?view=streamers&pos=K&cost=precious`, after: async (p) => { await p.getByText("Week by week").waitFor({ timeout: 90000 }); } },
  { name: "streamers-te", path: `/${sport}/waivers?view=streamers&pos=TE`, after: async (p) => { await p.getByText("Week by week").waitFor({ timeout: 90000 }); } },
  { name: "leagues", path: `/leagues` },
  { name: "model", path: `/${sport}/model`, maxHeight: 2300 },
  { name: "not-found", path: `/${sport}/nope` },
];

const browser = await chromium.launch();
const problems = [];
let count = 0;

for (const vp of VIEWPORTS) {
  for (const theme of THEMES) {
    const ctx = await browser.newContext({ viewport: { width: vp.width, height: vp.height }, deviceScaleFactor: 1 });
    await ctx.addInitScript((t) => { try { localStorage.setItem("ff.theme", t); } catch {} }, theme);
    for (const r of ROUTES) {
      const label = `${r.name}__${vp.name}__${theme}`;
      if (filter && !label.includes(filter)) continue;
      const page = await ctx.newPage();
      const errs = [];
      page.on("console", (m) => { if (m.type() === "error" && !(m.text().includes("404") && (r.name.includes("missing") || r.name.includes("not-found")))) errs.push(`console: ${m.text()}`); });
      page.on("pageerror", (e) => errs.push(`pageerror: ${e.message}`));
      page.on("response", (res) => {
        // 404s from deliberately-missing pages are expected.
        if (res.status() >= 500 || (res.status() >= 400 && !r.name.includes("missing") && !r.name.includes("not-found"))) errs.push(`http ${res.status()} ${res.url()}`);
      });
      await page.goto(BASE + r.path, { waitUntil: "networkidle", timeout: 90000 });
      await page.waitForFunction(() => !document.querySelector(".skeleton, [aria-busy='true']"), null, { timeout: 90000 }).catch(() => errs.push("still loading after 90s"));
      if (r.after) await r.after(page);
      await page.waitForLoadState("networkidle");
      await page.waitForTimeout(600);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      if (overflow > 1) errs.push(`horizontal page overflow: ${overflow}px`);
      const full = await page.evaluate(() => document.documentElement.scrollHeight);
      await page.screenshot({ path: join(OUT, `${label}.png`), fullPage: true, ...(r.maxHeight ? { clip: { x: 0, y: 0, width: vp.width, height: Math.min(full, r.maxHeight) } } : {}) });
      count++;
      if (errs.length) problems.push({ label, errs });
      await page.close();
    }
    await ctx.close();
  }
}
await browser.close();

console.log(`captured ${count} screenshots in ${OUT}`);
if (problems.length) {
  console.log(`\n${problems.length} captures had problems:`);
  for (const p of problems) console.log(`- ${p.label}\n    ${[...new Set(p.errs)].join("\n    ")}`);
  process.exitCode = 1;
} else {
  console.log("no console errors, failed requests or horizontal overflow");
}
