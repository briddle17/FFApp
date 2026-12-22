// Accessibility / design-checklist checks for the football pages, run against a live app.
//   BASE_URL=http://127.0.0.1:8175 node scripts/football-checks.mjs [page,page,...]
// Needs: the API serving web/dist (npm run build first) with the saved football leagues, and Playwright's chromium.
// axe-core is NOT a dependency: it is read from AXE_PATH (a local axe.min.js) or, failing that, from a CDN.
// Modeled on nba-checks.mjs. Checks, per page:
//   1 axe (serious/critical) at 320, 390 and 1280 in light and dark   3 tap targets >= 44px on phones (>= 24px on desktop)
//   4 no sideways scroll at 320 and 360px   9 jargon scan (plain words outside the Model page)   0 console / page errors
//   5 phone card rows: at 390px no table is wider than its container (matrix grids marked data-matrix may scroll)
//   11 one compact header row on phones (<= 64px) and one league picker      12 injury news: stamp, status chip, "Plays: N%", amber when stale
import { chromium } from "@playwright/test";
import { existsSync, writeFileSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const BASE = process.env.BASE_URL ?? "http://127.0.0.1:8000";
const HERE = dirname(fileURLToPath(import.meta.url));
const OUT = process.env.OUT_DIR ?? join(HERE, "..", "screenshots");
// web/node_modules/axe-core if it happens to be installed; otherwise the CDN below.
const AXE_DEFAULT = join(HERE, "..", "node_modules", "axe-core", "axe.min.js");
const AXE_PATH = process.env.AXE_PATH ?? AXE_DEFAULT;
const AXE_CDN = "https://cdnjs.cloudflare.com/ajax/libs/axe-core/4.10.2/axe.min.js";
const filter = (process.argv[2] ?? "").split(",").filter(Boolean); // comma-separated page ids (substring match); none = all pages
mkdirSync(OUT, { recursive: true });

const proj = await (await fetch(`${BASE}/api/nfl/projections`)).json();
const star = proj.players.slice().sort((a, b) => b.proj - a.proj)[0];

// `ready` is a regex the page's h1 must match; the page must also have no busy region or skeleton left.
const PAGES = [
  { id: "today", path: "/nfl/today", ready: "Today" },
  { id: "receipts", path: "/nfl/receipts", ready: "Receipts" },
  { id: "projections", path: "/nfl/projections", ready: "Projections" },
  { id: "changes", path: "/nfl/changes", ready: "What Changed" },
  { id: "player", path: `/nfl/players/${star.player_id}`, ready: star.name },
  { id: "matchups", path: "/nfl/matchups", ready: "Matchups" },
  { id: "optimizer", path: "/nfl/optimizer", ready: "Lineup Optimizer" },
  { id: "start-sit", path: "/nfl/start-sit", ready: "Start/Sit" },
  { id: "waivers", path: "/nfl/waivers", ready: "Waiver Wire" },
  { id: "analyzer", path: "/nfl/analyzer", ready: "League Analyzer" },
  { id: "playoffs", path: "/nfl/playoffs", ready: "Playoff Lens" },
  { id: "values", path: "/nfl/values", ready: "Player Values" },
  { id: "trade", path: "/nfl/trade", ready: "Trade Calculator" },
  { id: "model", path: "/nfl/model", ready: "Model" },
  { id: "leagues", path: "/leagues", ready: "Leagues" },
].filter((p) => filter.length === 0 || filter.some((f) => p.id.includes(f)));

// Words a fantasy player would not use. The Model page is the one place technical terms may appear (with a one-line explanation).
const JARGON = /\bP(?:10|50|90)\b|percentile|\bEV\b|\bev_|p_win|p_play|\bSOS\b|all-play|win probability|\bBacktest\b|\bMAE\b|Brier|log loss/i;
const results = [];
const add = (page, item, vp, theme, pass, detail = "") => results.push({ page, item, vp, theme, pass, detail });

async function ctxFor(browser, width, height, theme) {
  const ctx = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: 1 });
  await ctx.addInitScript((t) => { try { localStorage.setItem("ff.theme", t); } catch {} }, theme);
  return ctx;
}

async function load(page, p) {
  await page.goto(BASE + p.path, { waitUntil: "domcontentloaded" });
  try {
    await page.waitForFunction((re) => {
      const h = document.querySelector("main h1");
      return h && new RegExp(re, "i").test(h.innerText) && !document.querySelector("[aria-busy='true'], .skeleton");
    }, p.ready, { timeout: 90000 });
  } catch (e) {
    const s = await page.evaluate(() => ({ h1: document.querySelector("main h1")?.innerText, busy: !!document.querySelector("[aria-busy='true'], .skeleton"), text: (document.querySelector("main")?.innerText ?? "").slice(0, 160) }));
    throw new Error(`${p.id} never finished loading at ${page.viewportSize().width}px: ${JSON.stringify(s)}`);
  }
  await page.waitForTimeout(900);
}

async function axeScan(page) {
  const has = await page.evaluate(() => !!window.axe);
  if (!has) {
    if (existsSync(AXE_PATH)) await page.addScriptTag({ path: AXE_PATH });
    else await page.addScriptTag({ url: AXE_CDN });
  }
  return page.evaluate(async () => {
    const r = await window.axe.run(document, { resultTypes: ["violations"] });
    return r.violations.filter((v) => v.impact === "serious" || v.impact === "critical")
      .map((v) => ({ id: v.id, impact: v.impact, n: v.nodes.length, sample: v.nodes.slice(0, 2).map((n) => n.target.join(" ") + " :: " + (n.failureSummary || "").split("\n").slice(1, 3).join(" ").slice(0, 160)) }));
  });
}

/** Interactive elements smaller than min x min CSS px (inline links inside running text are exempt, as in WCAG 2.5.8). */
function smallTargets(page, min) {
  return page.evaluate((min) => {
    const vis = (el) => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el); return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none"; };
    const out = [];
    const sel = "a[href], button, input:not([type=hidden]), select, textarea, summary, [role=tab], [role=switch], [role=button]";
    for (const el of document.querySelectorAll(sel)) {
      if (!vis(el) || el.closest("[hidden], [inert]")) continue;
      let box = el;
      if (el.getAttribute("role") === "switch" && el.closest("label")) box = el.closest("label");
      const r = box.getBoundingClientRect();
      if (el.tagName === "A" && getComputedStyle(el).display === "inline" && /\w/.test(el.parentElement?.textContent.replace(el.textContent, "") ?? "")) continue;
      if (r.width < min - 0.5 || r.height < min - 0.5) out.push(`${el.tagName.toLowerCase()} "${(el.getAttribute("aria-label") || el.textContent || "").trim().slice(0, 28)}" ${Math.round(r.width)}x${Math.round(r.height)}`);
    }
    return out;
  }, min);
}

const browser = await chromium.launch();
try {
  for (const p of PAGES) {
    // ---- 1 axe, 9 jargon, 0 errors: three widths, both themes
    for (const theme of ["light", "dark"]) {
      for (const [w, h] of [[320, 640], [390, 844], [1280, 900]]) {
        const ctx = await ctxFor(browser, w, h, theme);
        const page = await ctx.newPage();
        const errs = [];
        page.on("pageerror", (e) => errs.push(e.message));
        page.on("console", (m) => { if (m.type() === "error") errs.push(m.text().slice(0, 140)); });
        await load(page, p);
        const v = await axeScan(page);
        add(p.id, "1 axe", String(w), theme, v.length === 0, v.map((x) => `${x.id}(${x.impact}) x${x.n}: ${x.sample[0]}`).join(" | "));
        // The Model page body may use technical terms (each explained); only its navigation and header are scanned.
        const text = await page.evaluate((modelBody) => {
          if (modelBody) return [...document.querySelectorAll("aside nav, header")].map((e) => e.innerText).join(" ");
          const attrs = [...document.querySelectorAll("[title],[aria-label]")].map((e) => (e.getAttribute("title") || "") + " " + (e.getAttribute("aria-label") || ""));
          return document.body.innerText + "\n" + attrs.join("\n");
        }, p.id === "model");
        const hits = [...new Set(text.match(new RegExp(JARGON.source, "gi")) ?? [])];
        add(p.id, "9 jargon", String(w), theme, hits.length === 0, hits.join(", "));
        add(p.id, "0 console errors", String(w), theme, errs.length === 0, errs.slice(0, 3).join("; "));
        await ctx.close();
      }
    }
    // ---- 3 tap targets: 44px on phones, 24px on desktop
    for (const [w, h, min] of [[390, 844, 44], [1280, 900, 24]]) {
      const ctx = await ctxFor(browser, w, h, "dark");
      const page = await ctx.newPage();
      await load(page, p);
      const small = await smallTargets(page, min);
      add(p.id, "3 tap targets", String(w), "dark", small.length === 0, `${small.length} under ${min}px: ` + small.slice(0, 6).join("; "));
      await ctx.close();
    }
    // ---- 5 phone card rows, 11 compact header + one league picker
    for (const w of [320, 390]) {
      const ctx = await ctxFor(browser, w, 800, "light");
      const page = await ctx.newPage();
      await load(page, p);
      const t = await page.evaluate(() => {
        const vis = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
        const bad = [];
        for (const tb of document.querySelectorAll("main table")) {
          if (!vis(tb) || tb.closest("[data-matrix]")) continue;
          const box = tb.parentElement; // the scroll region or card around it
          if (tb.scrollWidth > box.clientWidth + 1 || tb.getBoundingClientRect().width > window.innerWidth) bad.push((tb.querySelector("caption")?.textContent || tb.getAttribute("aria-label") || "table").slice(0, 30) + ` ${Math.round(tb.getBoundingClientRect().width)}px`);
        }
        const hdr = document.querySelector("header.sticky");
        const leagueSelects = [...document.querySelectorAll("select[aria-label='League']")].filter(vis).length;
        return { bad, header: Math.round(hdr?.getBoundingClientRect().height ?? 0), leagueSelects, isLeagues: location.pathname === "/leagues" };
      });
      add(p.id, "5 phone card rows", String(w), "light", t.bad.length === 0, t.bad.join("; "));
      add(p.id, "11 compact header", String(w), "light", t.header <= 64 && t.leagueSelects <= 1, `header ${t.header}px, ${t.leagueSelects} league pickers`);
      await ctx.close();
    }
    // ---- 4 no sideways scroll
    for (const w of [320, 360]) {
      const ctx = await ctxFor(browser, w, 640, "light");
      const page = await ctx.newPage();
      await load(page, p);
      const over = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      add(p.id, "4 no sideways scroll", String(w), "light", over <= 0, `overflow ${over}px`);
      await ctx.close();
    }
  }
  // ---- 12 injury news (football): the stamp, the chip and the plays-% line, and the amber stale stamp
  if (!filter.length || filter.some((f) => "optimizer player today".includes(f) || f.includes("optimizer") || f.includes("player"))) {
    const q = proj.players.filter((x) => x.injury_info && /^questionable$/i.test(x.injury_info.status_label) && x.injury_info.p_play != null)[0];
    for (const [w, h] of [[390, 844], [1280, 900]]) {
      const ctx = await ctxFor(browser, w, h, "light");
      const page = await ctx.newPage();
      // Make the injury feed look 2 hours old: the stamp must turn amber.
      // The player page's panel reads its stamp from the player endpoint (Today and Optimizer read projections): age both.
      for (const glob of ["**/api/nfl/projections*", "**/api/nfl/players/*"]) {
        await page.route(glob, async (route) => {
          const r = await route.fetch(); const j = await r.json();
          if (j && typeof j === "object" && "injury_updated_at" in j) j.injury_updated_at = new Date(Date.now() - 2 * 3600_000).toISOString();
          await route.fulfill({ response: r, json: j });
        });
      }
      if (q) {
        await load(page, { id: "player-injury", path: `/nfl/players/${q.player_id}`, ready: q.name });
        const t = await page.evaluate(() => ({ text: document.querySelector("main")?.innerText ?? "", amber: !!document.querySelector("main [role=status].text-warn") }));
        add("player", "12 injury news", String(w), "light", /Plays:\s*\d+%/.test(t.text) && /Injury news updated 2 h ago/.test(t.text) && t.amber, `plays=${/Plays:\s*\d+%/.test(t.text)} stamp=${/Injury news updated/.test(t.text)} amber=${t.amber}`);
        await page.evaluate(() => scrollTo(0, 0));
      } else add("player", "12 injury news", String(w), "light", true, "no Questionable player in the feed right now: skipped");
      await load(page, { id: "optimizer", path: "/nfl/optimizer", ready: "Lineup Optimizer" });
      const o = await page.evaluate(() => document.querySelector("main")?.innerText ?? "");
      add("optimizer", "12 injury news", String(w), "light", /Injury news updated/.test(o), "stamp on the optimizer");
      await ctx.close();
    }
  }
} finally {
  await browser.close();
}

// ------------------------------------------------------------------ report
const items = [...new Set(results.map((r) => r.item))].sort();
const pages = [...new Set(results.map((r) => r.page))];
const line = (cells) => "| " + cells.join(" | ") + " |";
const out = [line(["check", ...pages]), line(["---", ...pages.map(() => "---")])];
for (const it of items) {
  out.push(line([it, ...pages.map((pg) => { const rs = results.filter((r) => r.page === pg && r.item === it); return rs.length === 0 ? "n/a" : rs.every((r) => r.pass) ? "PASS" : `FAIL (${rs.filter((r) => !r.pass).length}/${rs.length})`; })]));
}
console.log(out.join("\n"));
const fails = results.filter((r) => !r.pass);
console.log(`\n${results.length - fails.length}/${results.length} checks passed`);
const axeNodes = results.filter((r) => r.item === "1 axe" && !r.pass).reduce((s, r) => s + [...r.detail.matchAll(/ x(\d+):/g)].reduce((a, m) => a + Number(m[1]), 0), 0);
console.log(`axe serious/critical nodes (summed over all runs): ${axeNodes}`);
for (const f of fails) console.log(`FAIL ${f.page} | ${f.item} | ${f.vp} ${f.theme} | ${f.detail}`);
writeFileSync(join(OUT, "football-checks.json"), JSON.stringify(results, null, 1));
process.exitCode = fails.length ? 1 : 0;
