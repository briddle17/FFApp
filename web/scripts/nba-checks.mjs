// Accessibility / design-checklist checks for the basketball pages, run against a live app.
//   BASE_URL=http://127.0.0.1:8012 node scripts/nba-checks.mjs [pageFilter]
// Needs: the API serving web/dist (npm run build first) with the saved basketball league, and Playwright's chromium.
// axe-core is NOT a dependency: it is read from AXE_PATH (a local axe.min.js) or, failing that, from a CDN.
// Checks (numbers are the items of the design guide's done-checklist):
//   1 axe (serious/critical, light + dark)   3 tap targets >= 44px on phones   4 no sideways scroll at 320px, no tables on phones
//   Format pages (best ball, H2H categories, H2H points) and the Leagues format controls run the same battery against the real
//   API answers of the owner's lock-in league (what-if numbers) with the format patched on top: see mockFormat() and section 12.
//   6 reduced motion (no running animations)  7 loading / empty / error / stale states and layout shift (CLS < 0.1)
//   8 number format (no N/A, no hyphen minus, no 2-decimal points)   9 jargon scan   10 keyboard (focus ring, Escape returns focus)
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
const filter = process.argv[2];
mkdirSync(OUT, { recursive: true });

const settings = await (await fetch(`${BASE}/api/settings`)).json();
const league = settings.leagues.find((l) => l.sport === "nba")?.key;
if (!league) throw new Error("no saved basketball league");
const proj = await (await fetch(`${BASE}/api/nba/projections?league=${encodeURIComponent(league)}`)).json();
const star = proj.players.slice().sort((a, b) => b.proj - a.proj)[0];

// ---- format mocks. The owner has one real league and it is weekly lock-in. The other formats are exercised by asking the
// real API for its what-if answer (every /cats, /bestball and /points endpoint also runs on a lock-in league) and patching
// the format object on top, so the shapes are the real ones. PUT of the format is always mocked: the checks never write settings.
const FMT_KEYS = ["pts", "reb", "ast", "stl", "blk", "tpm", "fgpct", "ftpct", "tov"];
const FMT_LABEL = { lockin: "Weekly lock-in", categories: "Head-to-head categories", bestball: "Best ball", points: "Head-to-head points", roto: "Roto" };
const mkFmt = (id, extra = {}) => ({
  format: id, label: FMT_LABEL[id], source: "saved override", verified: true, evidence: [`saved league entry says format=${id}`], period: "week",
  categories: id === "categories" ? FMT_KEYS : [], unknown_categories: [], notes: [], ...(id === "points" || id === "roto" ? { platform: "espn", lineups: "daily" } : {}), ...extra,
});
const fmtResp = (f) => ({ key: league, ...f, override: f.source === "saved override" ? { format: f.format } : {}, detected: { ...mkFmt("lockin"), source: "sleeper settings" } });
const isFormatUrl = (u) => decodeURIComponent(u.pathname) === `/api/nba/leagues/${league}/format`;
const isFmtData = (u) => /^\/api\/nba\/(cats|bestball|points)\//.test(u.pathname);

/** Routes the league's format (GET, PUT) and patches every format endpoint's answer. Returns the list of PUT bodies seen. */
async function mockFormat(page, id, opts = {}) {
  const f = mkFmt(id, opts.fmt ?? {});
  const puts = [];
  await page.route(isFormatUrl, async (r) => {
    const req = r.request();
    try {
    if (req.method() === "PUT") {
      const b = req.postDataJSON(); puts.push(b);
      const cats = b.categories === "8cat" ? FMT_KEYS.filter((k) => k !== "tov") : FMT_KEYS;
      await r.fulfill({ json: fmtResp(b.format ? mkFmt(b.format, { categories: b.format === "categories" ? cats : [], period: b.period ?? "week" }) : { ...mkFmt("lockin"), source: "sleeper settings" }) });
    } else await r.fulfill({ json: fmtResp(f) });
    } catch { /* closed */ }
  });
  await page.route(isFmtData, async (r) => {
    try {   // a page closed mid-request (the check moved on) is not a failure of the page under test
      const j = await (await r.fetch()).json();
      j.format = f; j.notes = (j.notes ?? []).filter((n) => !/what-if/i.test(n));
      opts.patch?.(j, new URL(r.request().url()));
      await r.fulfill({ json: j });
    } catch { /* closed */ }
  });
  return puts;
}

const DATA_RE = /\/api\/nba\/(cats|bestball|points)\//;
const fp = (id, path, fmt, ready, extra = {}) => ({ id, path, ready, apiRe: DATA_RE, stale: true, setup: (page) => mockFormat(page, fmt), fmtPatch: (j) => { j.format = mkFmt(fmt); j.notes = []; }, ...extra });
const FORMAT_PAGES = [
  fp("cats-matchup", "/nba/category-matchup", "categories", "Category by category", { empty: { mutate: (j) => { j.categories = []; }, re: /no categories to show/i } }),
  fp("cats-lineup", "/nba/daily-lineup", "categories", "Start these players|No game left to set", { empty: { mutate: (j) => { j.lineup = []; j.bench = []; j.no_game = []; j.date = null; j.note = "No game left."; }, re: /no game left to set a lineup/i } }),
  fp("cats-waivers", "/nba/category-waivers", "categories", "Free agents looked at", { empty: { mutate: (j) => { j.candidates = []; }, re: /everyone available is on waivers this week/i } }),
  fp("bb-team", "/nba/team-outlook", "bestball", "Who adds the points", { empty: { mutate: (j) => { j.players = []; j.by_day = []; }, re: /no players on your roster/i } }),
  fp("bb-waivers", "/nba/best-ball-waivers", "bestball", "Free agents looked at", { empty: { mutate: (j) => { j.candidates = []; }, re: /no free agents worth adding/i } }),
  fp("bb-board", "/nba/draft-board", "bestball", "Values only", { empty: { mutate: (j) => { j.players = []; }, re: /no players match/i } }),
  fp("points-matchup", "/nba/points-matchup", "points", "Day by day", { empty: { mutate: (j) => { j.by_day = []; j.players = []; }, re: /day by day/i } }),
];

const PAGES = [
  { id: "lockin", path: "/nba/lockin", ready: "Lock decisions|Nothing to lock" },
  { id: "matchup", path: "/nba/matchup", ready: "How the week could go" },
  { id: "projections", path: "/nba/projections", ready: "players" },
  { id: "player", path: `/nba/players/${star.player_id}`, ready: "Games left this week" },
  { id: "waivers", path: "/nba/waiver-wire", ready: "Free agents|Waiver" },
  { id: "leagues", path: "/leagues?sport=nba", ready: "Leagues" },
  ...FORMAT_PAGES,
].filter((p) => !filter || p.id.includes(filter));

const JARGON = /\bP(?:10|50|90)\b|percentile|\bEV\b|\bev_|p_win|p_play|threshold|\b0\.\d{2}\b(?!\d)|5\s?[–-]\s?95\s?%|\bMAE\b|Brier|\bSOS\b|all-play|win probability|\bleverage\b|\bVOR\b|\bADP\b/i;
const results = []; // {page, item, vp, theme, pass, detail}
const add = (page, item, vp, theme, pass, detail = "") => results.push({ page, item, vp, theme, pass, detail });

async function ctxFor(browser, width, height, theme, extra = {}) {
  const ctx = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: 1, ...extra });
  await ctx.addInitScript((t) => { try { localStorage.setItem("ff.theme", t); } catch {} }, theme);
  return ctx;
}

async function load(page, p) {
  await page.addInitScript(() => {
    window.__cls = 0;
    new PerformanceObserver((l) => { for (const e of l.getEntries()) if (!e.hadRecentInput) window.__cls += e.value; }).observe({ type: "layout-shift", buffered: true });
  });
  if (p.setup) await p.setup(page);
  await page.goto(BASE + p.path, { waitUntil: "domcontentloaded" });
  await page.waitForFunction((re) => !document.querySelector("[aria-busy='true'], .skeleton") && new RegExp(re, "i").test(document.body.innerText), p.ready, { timeout: 120000 });
  await page.waitForTimeout(700);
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

for (const p of PAGES) {
  // ---- 1 axe, 8 numbers, 9 jargon, 10 focus rings: desktop and phone, both themes
  for (const theme of ["light", "dark"]) {
    for (const [vpName, w, h] of [["390", 390, 844], ["1280", 1280, 900]]) {
      const ctx = await ctxFor(browser, w, h, theme);
      const page = await ctx.newPage();
      const errs = [];
      page.on("pageerror", (e) => errs.push(e.message));
      await load(page, p);
      const v = await axeScan(page);
      add(p.id, "1 axe", vpName, theme, v.length === 0, v.map((x) => `${x.id}(${x.impact}) x${x.n}: ${x.sample[0]}`).join(" | "));

      const text = await page.evaluate(() => {
        const attrs = [...document.querySelectorAll("[title],[aria-label]")].map((e) => (e.getAttribute("title") || "") + " " + (e.getAttribute("aria-label") || ""));
        return document.body.innerText + "\n" + attrs.join("\n");
      });
      const j = [...new Set(text.match(new RegExp(JARGON.source, "gi")) ?? [])];
      add(p.id, "9 jargon", vpName, theme, j.length === 0, j.join(", "));

      const bad = [];
      const body = await page.evaluate(() => document.querySelector("main")?.innerText ?? "");
      if (/\bN\/A\b|\bNaN\b|undefined|\bnull\b/.test(body)) bad.push("N/A|NaN|undefined|null in text");
      if (/(^|\s)-\d/.test(body)) bad.push("hyphen-minus before a number (use U+2212)");
      if (/\b\d+\.\d{2,}\b/.test(body.replace(/\b\d{4}-\d{2}-\d{2}\b/g, ""))) bad.push("more than one decimal: " + (body.match(/\b\d+\.\d{2,}\b/) ?? [])[0]);
      const tab = await page.evaluate(() => { const n = [...document.querySelectorAll(".num")].filter((e) => e.offsetParent); return n.length === 0 || n.every((e) => getComputedStyle(e).fontVariantNumeric.includes("tabular-nums")); });
      if (!tab) bad.push("figures not tabular");
      add(p.id, "8 numbers", vpName, theme, bad.length === 0, bad.join("; "));

      if (errs.length) add(p.id, "0 page errors", vpName, theme, false, errs.join("; "));
      await ctx.close();
    }
  }

  // ---- 3 tap targets (phone) and dense-table exception (desktop >= 24)
  {
    const ctx = await ctxFor(browser, 390, 844, "dark");
    const page = await ctx.newPage();
    await load(page, p);
    const small = await smallTargets(page, 44);
    add(p.id, "3 tap targets", "390", "dark", small.length === 0, `${small.length} under 44px: ` + small.slice(0, 6).join("; "));
    await ctx.close();
    const ctx2 = await ctxFor(browser, 1280, 900, "dark");
    const page2 = await ctx2.newPage();
    await load(page2, p);
    const small2 = await smallTargets(page2, 24);
    add(p.id, "3 tap targets", "1280", "dark", small2.length === 0, `${small2.length} under 24px: ` + small2.slice(0, 6).join("; "));
    await ctx2.close();
  }

  // ---- 4 no sideways scroll at 320, no visible data table on phones, nothing sticking out of the viewport
  for (const w of [320, 360]) {
    const ctx = await ctxFor(browser, w, 640, "light");
    const page = await ctx.newPage();
    await load(page, p);
    const r = await page.evaluate(() => {
      const over = document.documentElement.scrollWidth - window.innerWidth;
      const tables = [...document.querySelectorAll("table")].filter((t) => t.offsetParent !== null).length;
      const out = [...document.querySelectorAll("main *")].filter((e) => { const b = e.getBoundingClientRect(); return b.width > 0 && b.right > window.innerWidth + 1 && !e.closest("[class*=overflow-]") && !e.closest("svg"); }).slice(0, 3).map((e) => e.tagName + "." + String(e.className).slice(0, 40));
      return { over, tables, out };
    });
    add(p.id, "4 no sideways scroll", String(w), "light", r.over <= 0 && r.tables === 0 && r.out.length === 0, `overflow ${r.over}px, visible tables ${r.tables}, sticking out: ${r.out.join(", ")}`);
    await ctx.close();
  }

  // ---- 6 reduced motion
  {
    const ctx = await ctxFor(browser, 390, 844, "dark", { reducedMotion: "reduce" });
    const page = await ctx.newPage();
    await page.addInitScript(() => {});
    if (p.setup) await p.setup(page);
    await page.goto(BASE + p.path, { waitUntil: "domcontentloaded" });
    await page.waitForTimeout(250);
    const early = await page.evaluate(() => document.getAnimations().filter((a) => a.playState === "running" && a.effect?.getTiming().iterations !== 1 ? true : a.playState === "running").map((a) => a.animationName || a.transitionProperty || a.constructor.name));
    await load(page, p);
    const late = await page.evaluate(() => document.getAnimations().filter((a) => a.playState === "running").map((a) => a.animationName || a.transitionProperty || a.constructor.name));
    const all = [...early, ...late].filter((n) => !/^(?:Animation|CSSTransition)$/.test(n) || true);
    add(p.id, "6 reduced motion", "390", "dark", all.length === 0, all.slice(0, 5).join(", "));
    await ctx.close();
  }

  // ---- 10 keyboard: tab through, each stop must show a focus ring
  {
    const ctx = await ctxFor(browser, 1280, 900, "light");
    const page = await ctx.newPage();
    await load(page, p);
    const noRing = [];
    let stops = 0;
    for (let i = 0; i < 60; i++) {
      await page.keyboard.press("Tab");
      const f = await page.evaluate(() => {
        const e = document.activeElement; if (!e || e === document.body) return null;
        const s = getComputedStyle(e);
        const r = e.getBoundingClientRect();
        return { name: (e.getAttribute("aria-label") || e.textContent || e.tagName).trim().slice(0, 24), ring: s.outlineStyle !== "none" && parseFloat(s.outlineWidth) >= 1, shadow: s.boxShadow !== "none", visible: r.width > 0 && r.height > 0, tabindex: e.getAttribute("tabindex") };
      });
      if (!f) break;
      stops++;
      if (!(f.ring || f.shadow) ) noRing.push(f.name);
      if (f.tabindex && Number(f.tabindex) > 0) noRing.push("positive tabindex " + f.name);
    }
    add(p.id, "10 keyboard focus ring", "1280", "light", stops > 0 && noRing.length === 0, `${stops} tab stops checked; no ring: ${noRing.slice(0, 4).join(", ")}`);
    await ctx.close();
  }

  // ---- 7 states
  {
    const ctx = await ctxFor(browser, 390, 844, "light");
    const page = await ctx.newPage();
    const apiRe = p.apiRe ?? /\/api\/nba\/(lockin|matchup|waivers|projections|players)/;
    if (p.setup) await p.setup(page);
    // loading: delay the API, expect a skeleton / busy region, then check layout shift once the data lands
    await page.route(apiRe, async (r) => { await new Promise((s) => setTimeout(s, 1500)); await (p.setup ? r.fallback() : r.continue()).catch(() => {}); });
    await page.addInitScript(() => { window.__cls = 0; new PerformanceObserver((l) => { for (const e of l.getEntries()) if (!e.hadRecentInput) window.__cls += e.value; }).observe({ type: "layout-shift", buffered: true }); });
    await page.goto(BASE + p.path, { waitUntil: "domcontentloaded" });
    await page.waitForTimeout(500);
    const skel = await page.evaluate(() => !!document.querySelector("[aria-busy='true'], .skeleton"));
    await page.waitForFunction((re) => !document.querySelector("[aria-busy='true'], .skeleton") && new RegExp(re, "i").test(document.body.innerText), p.ready, { timeout: 120000 });
    await page.waitForTimeout(800);
    const cls = await page.evaluate(() => window.__cls);
    add(p.id, "7 loading skeleton", "390", "light", p.id === "leagues" || skel, skel ? "skeleton shown while loading" : "no skeleton");
    add(p.id, "7 CLS < 0.1", "390", "light", cls < 0.1, `CLS ${cls.toFixed(3)}`);
    await page.unroute(apiRe);
    // error: API fails
    if (p.id !== "leagues") {
      await page.route(apiRe, (r) => r.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ detail: "boom" }) }));
      await page.goto(BASE + p.path, { waitUntil: "domcontentloaded" });
      await page.waitForFunction(() => document.querySelector("[role=alert]"), null, { timeout: 30000 }).catch(() => {});
      const err = await page.evaluate(() => { const a = document.querySelector("[role=alert]"); return a ? { text: a.innerText.slice(0, 120), retry: /try again/i.test(a.innerText) || !!a.querySelector("button") } : null; });
      add(p.id, "7 error state", "390", "light", !!err && err.retry && !/boom|500|Traceback/i.test(err.text), err ? err.text.replace(/\n/g, " ") : "no alert shown");
      await page.unroute(apiRe);
    }
    // empty
    const emptyMocks = {
      waivers: async (r) => { const j = await (await r.fetch()).json(); await r.fulfill({ json: { ...j, candidates: [], not_droppable: [] } }); },
      lockin: async (r) => { const j = await (await r.fetch()).json(); await r.fulfill({ json: { ...j, recommendations: [] } }); },
      projections: async (r) => { const j = await (await r.fetch()).json(); await r.fulfill({ json: { ...j, players: [] } }); },
    };
    if (p.empty) {
      emptyMocks[p.id] = async (r) => { try { const j = await (await r.fetch()).json(); if (p.fmtPatch) p.fmtPatch(j); p.empty.mutate(j); await r.fulfill({ json: j }); } catch { /* closed */ } };
    }
    if (emptyMocks[p.id]) {
      await page.route(apiRe, emptyMocks[p.id]);
      await page.goto(BASE + p.path, { waitUntil: "domcontentloaded" });
      await page.waitForFunction(() => !document.querySelector("[aria-busy='true'], .skeleton"), null, { timeout: 120000 });
      await page.waitForTimeout(600);
      const txt = await page.evaluate(() => document.querySelector("main")?.innerText ?? "");
      add(p.id, "7 empty state", "390", "light", (p.empty?.re ?? /nothing to lock|no free agents|no players match/i).test(txt), txt.replace(/\n+/g, " ").slice(0, 100));
      await page.unroute(apiRe);
    }
    // stale: load fine, then fail the background refetch and let the refetch interval fire
    if (["lockin", "matchup", "waivers", "projections"].includes(p.id) || p.stale) {
      await page.clock.install();
      await page.goto(BASE + p.path, { waitUntil: "domcontentloaded" });
      await page.waitForFunction((re) => !document.querySelector("[aria-busy='true'], .skeleton") && new RegExp(re, "i").test(document.body.innerText), p.ready, { timeout: 120000 });
      await page.route(apiRe, (r) => r.abort());
      await page.clock.fastForward(11 * 60_000);
      await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange", { bubbles: true })));
      for (let k = 0; k < 4; k++) { await page.waitForTimeout(300); await page.clock.fastForward(8000); } // lets query retries back off
      await page.waitForTimeout(800);
      const stale = await page.evaluate(() => /couldn.t refresh|last data we have/i.test(document.body.innerText));
      const stillThere = await page.evaluate(() => (document.querySelector("main")?.innerText.length ?? 0) > 400);
      add(p.id, "7 stale state", "390", "light", stale && stillThere, stale ? "old data kept with a warning" : "no stale warning after a failed refresh");
    }
    await ctx.close();
  }
}

// ---- 10 keyboard: Escape closes the navigation drawer and focus returns to its trigger
{
  const ctx = await ctxFor(browser, 390, 844, "light");
  const page = await ctx.newPage();
  await load(page, PAGES[0]);
  const trigger = page.getByRole("button", { name: "Open navigation" });
  await trigger.focus();
  await page.keyboard.press("Enter");
  await page.getByRole("dialog", { name: "Navigation" }).waitFor();
  const inside = await page.evaluate(() => !!document.activeElement?.closest("[role=dialog]"));
  await page.keyboard.press("Escape");
  await page.waitForTimeout(200);
  const closed = (await page.getByRole("dialog", { name: "Navigation" }).count()) === 0;
  const back = await page.evaluate(() => document.activeElement?.getAttribute("aria-label") === "Open navigation");
  add("shell", "10 Escape closes drawer, focus returns", "390", "light", closed && back && inside, `focus moved into drawer ${inside}; closed ${closed}; focus back on trigger ${back}`);
  // sport switcher popover
  await page.setViewportSize({ width: 1280, height: 900 });
  const sw = page.getByRole("button", { name: /Sport: Basketball/ });
  await sw.focus();
  await page.keyboard.press("Enter");
  await page.getByRole("listbox", { name: "Sports" }).waitFor();
  await page.keyboard.press("Escape");
  await page.waitForTimeout(200);
  const closed2 = (await page.getByRole("listbox", { name: "Sports" }).count()) === 0;
  const back2 = await page.evaluate(() => /Sport: Basketball/.test(document.activeElement?.getAttribute("aria-label") ?? ""));
  add("shell", "10 Escape closes sport popover, focus returns", "1280", "light", closed2 && back2, `closed ${closed2}; focus back ${back2}`);
  await ctx.close();
}
// ---- 11 Lock-In redesign states: decide-now strip, rule headline, undo toast, live slot, injury chip, plain words.
// The API responses are real; the states the real league is not in right now (a live game, an injury with news and a
// minutes limit, a stale injury feed) are mocked on top of them. POST / DELETE of locks are always mocked, so these
// checks never write to the journal.
if (!filter || "lockin".includes(filter) || "matchup".includes(filter) || "waivers".includes(filter) || "leagues".includes(filter) || "states".includes(filter)) {
  const lockRe = /\/api\/nba\/lockin(\?|$)/;
  const mutateLockin = (fn) => async (r) => { const j = await (await r.fetch()).json(); fn(j); await r.fulfill({ json: j }); };
  const newPage = async (w = 390, h = 844, theme = "light") => { const ctx = await ctxFor(browser, w, h, theme); const page = await ctx.newPage(); return { ctx, page }; };
  const minsAgo = (m) => new Date(Date.now() - m * 60_000).toISOString().replace(/\.\d+Z$/, "Z");
  const LOCKIN = { id: "lockin", path: "/nba/lockin", ready: "Lock decisions|Nothing to lock" };
  const wants = (id) => !filter || id.includes(filter) || "states".includes(filter);

  if (wants("lockin")) {
    // 11a decide-now strip: one row per call, next deadline, tap scrolls to the card
    {
      const { ctx, page } = await newPage();
      const recs = [];
      await page.route(lockRe, mutateLockin((j) => recs.push(...j.recommendations)));
      await load(page, LOCKIN);
      const strip = await page.evaluate(() => {
        const el = document.querySelector("[data-testid=decide-now]");
        return el ? { rows: el.querySelectorAll("ul a").length, text: el.innerText } : null;
      });
      let detail = strip ? `${strip.rows} rows for ${recs.length} calls` : "no strip";
      let pass = !!strip && strip.rows === recs.length && /Next deadline|No game left/.test(strip.text) && /LOCK|WAIT/.test(strip.text);
      if (pass && strip.rows > 0) {
        await page.locator("[data-testid=decide-now] ul a").last().click();
        await page.waitForTimeout(900);
        const vis = await page.evaluate(() => { const a = document.activeElement; const r = a?.getBoundingClientRect(); return { id: a?.id ?? "", inView: !!r && r.top >= 0 && r.top < window.innerHeight }; });
        pass = /^decision-/.test(vis.id) && vis.inView;
        detail += `; tap -> focus ${vis.id || "none"} in view ${vis.inView}`;
      }
      add("lockin", "11 decide-now strip", "390", "light", pass, detail);
      // headline rule on every visible card, the win-chance change said once per card
      const cards = await page.evaluate(() => [...document.querySelectorAll("[id^=decision-]")].filter((c) => c.offsetParent).map((c) => ({ rule: /Lock only at [\d.]+ or more|Points alone say|protect your lead/.test(c.innerText), chance: (c.innerText.match(/points of win chance|about the same/g) ?? []).length })));
      add("lockin", "11 rule headline + one chance line", "390", "light", cards.length > 0 && cards.every((c) => c.rule && c.chance === 1), `${cards.length} cards, ${cards.filter((c) => !c.rule).length} without the rule, ${cards.filter((c) => c.chance !== 1).length} without exactly one chance line`);
      // the rule line never contradicts the call: "Lock only at X" appears only when (call is LOCK) == (banked >= X)
      const contra = await page.evaluate(() => [...document.querySelectorAll("[id^=decision-]")].filter((c) => c.offsetParent).map((c) => {
        const head = c.querySelector("[data-testid=lock-rule]")?.innerText ?? "";
        const call = c.querySelector("[data-testid=lock-rule]")?.getAttribute("data-call");
        const m = head.match(/Lock only at ([\d.]+) or more/);
        const banked = parseFloat((c.innerText.match(/You have\s+([\d.]+)\s+banked/) ?? [])[1]);
        return m ? ((call === "LOCK") !== (banked >= parseFloat(m[1])) ? `${head} vs ${call}, banked ${banked}` : null) : (/Points alone say|protect your lead/.test(head) ? null : `no rule: ${head}`);
      }).filter(Boolean));
      add("lockin", "11 rule never contradicts the call", "390", "light", contra.length === 0, contra.join("; "));
      const words = await page.evaluate(() => document.querySelector("[data-testid=win-words]")?.innerText ?? "");
      add("lockin", "11 headline in words", "390", "light", /\d+% chance to win: you would win (about \d+ weeks? in 10|almost|fewer|nearly)/.test(words), words);
      await ctx.close();
    }

    // 11a2 forced disagreements: WAIT with banked above the bar, LOCK with banked below it
    {
      const { ctx, page } = await newPage();
      await page.route(lockRe, mutateLockin((j) => {
        // every deadline an hour away, so no card sits in a collapsed "later" group (which hides the headline text)
        j.recommendations.forEach((r, i) => { if (r.deadline) r.deadline = new Date(new Date(j.now.slice(0, 16) + "Z").getTime() + 3600_000 + i * 600_000).toISOString().slice(0, 16); });
        const [a, b2] = j.recommendations;
        if (a) { a.action = "WAIT"; a.score = a.v_next + 1; a.p_win_wait = 0.4; a.p_win_lock = 0.3; }
        if (b2) { b2.action = "LOCK"; b2.score = b2.v_next - 1; b2.p_win_lock = 0.6; b2.p_win_wait = 0.5; }
      }));
      await load(page, LOCKIN);
      const heads = await page.evaluate(() => [...document.querySelectorAll("[data-testid=lock-rule]")].slice(0, 2).map((e) => e.innerText));
      const strip = await page.evaluate(() => document.querySelector("[data-testid=decide-now]")?.innerText ?? "");
      add("lockin", "11 disagreement explained", "390", "light", /Points alone say lock; waiting gives a better chance/.test(heads[0] ?? "") && /protect your lead/.test(heads[1] ?? "") && /points say lock, win chance says wait/.test(strip), heads.join(" | "));
      await ctx.close();
    }

    // 11b undo toast: "I already locked this" -> toast with Undo -> DELETE is sent
    {
      const { ctx, page } = await newPage();
      const calls = [];
      await page.route(/\/api\/nba\/lockin\/lock/, async (r) => {
        const req = r.request(); calls.push(`${req.method()} ${new URL(req.url()).search}`);
        await r.fulfill({ json: req.method() === "DELETE" ? { ok: true, removed: [{ week: 5, slot: "PG:0", player_id: "x", game_date: "2026-11-16", points: 1 }] } : { ok: true, lock: { week: 5, slot: "PG:0", player_id: "x", game_date: "2026-11-16", points: 1 } } });
      });
      // every deadline an hour away, so no group is collapsed
      await page.route(lockRe, mutateLockin((j) => { for (const r of j.recommendations) if (r.deadline) r.deadline = new Date(new Date(j.now.slice(0, 16) + "Z").getTime() + 3600_000).toISOString().slice(0, 16); }));
      await load(page, LOCKIN);
      const btn = page.getByRole("button", { name: "I already locked this" }).first();
      let pass = false, detail = "";
      if (await btn.count()) {
        await btn.click();
        const toast = page.locator("[data-testid=undo-toast]");
        await toast.waitFor({ timeout: 5000 }).catch(() => {});
        const shown = (await toast.count()) > 0 && /Recorded .* as locked/.test(await toast.innerText());
        const undoBtn = toast.getByRole("button", { name: "Undo" });
        const size = await undoBtn.boundingBox();
        await undoBtn.click().catch(() => {});
        await page.waitForTimeout(700);
        const undone = calls.some((c) => c.startsWith("DELETE") && /player_id=/.test(c));
        pass = shown && undone && !!size && size.height >= 43.5;
        detail = `toast ${shown}; undo button ${size ? Math.round(size.height) : "?"}px; calls ${calls.join(" | ")}`;
      } else detail = "no lock button (nothing to lock)";
      add("lockin", "11 undo toast", "390", "light", pass, detail);
      await ctx.close();
    }

    // 11c live slot, injury chip with news, amber stale injury line, data age, unmatched notice (mocked on the real response)
    {
      const { ctx, page } = await newPage();
      await page.route(lockRe, mutateLockin((j) => {
        const s = j.slots.find((x) => x.player);
        s.state = "live"; s.locked_game = null; s.credited = 12.5;
        s.games = [{ game_id: "live1", date: j.now.slice(0, 10), tip: j.now, opp: "MIA", home: true, status: "live", points: null, started: true, partial: 12.5, frac_left: 0.41, p_play: 1, proj: { mean: 31.2, p10: 22, p90: 40 } }];
        s.player = { ...s.player, injury: "GTD", injury_info: { status_label: "Game-time decision", status: "gtd", detail: "Right hip soreness", body_part: "Hip", return_date: null, news: "Listed questionable for tonight with right hip soreness.", news_time: minsAgo(12), source: "espn", source_label: "ESPN", reason: "NBA injury report lists him questionable", minutes_cap: { cap: 24, games: 1, why: "minutes restriction" } } };
        j.injury_updated_at = minsAgo(45); j.injury_stale = false;
        j.unmatched = { rostered: ["Test Rookie"], free_agents: [], n_rostered: 1, n_free_agents: 0 };
        j.freshness.age_seconds = 130;
      }));
      await load(page, LOCKIN);
      const t = await page.evaluate(() => ({
        live: document.querySelector("[data-testid=live-slot]")?.innerText ?? "",
        news: document.querySelector("[data-testid=injury-news]")?.innerText ?? "",
        main: document.querySelector("main")?.innerText ?? "",
        freshWarn: (() => { const e = document.querySelector("[data-testid=injury-fresh]"); return e ? { text: e.innerText, amber: /text-warn/.test(e.className) } : null; })(),
        age: document.querySelector("[data-testid=data-age]")?.innerText ?? "",
      }));
      add("lockin", "11 live slot: projected final + clock", "390", "light", /projected final 31\.2/.test(t.live) && /41% of the game left/.test(t.live) && /12\.5 so far/.test(t.live), t.live.replace(/\n/g, " "));
      add("lockin", "11 injury chip + news line", "390", "light", /Game-time decision/.test(t.main) && !/\bGTD\b/.test(t.main) && /12 min ago/.test(t.news) && /minutes limit/.test(t.news), t.news.replace(/\n/g, " ").slice(0, 140));
      add("lockin", "11 injury freshness amber after 30 min", "390", "light", !!t.freshWarn && t.freshWarn.amber && /Injury news updated 45 min ago/.test(t.freshWarn.text), JSON.stringify(t.freshWarn));
      add("lockin", "11 data age from the server", "390", "light", /Numbers from (2|3) min ago/.test(t.age), t.age);
      add("lockin", "11 unmatched notice", "390", "light", /1 player couldn't be matched to a projection: Test Rookie/.test(t.main), "");
      await ctx.close();
    }
  }

  // 11d matchup view switch and heading order; waivers sort statement; leagues format chip
  if (wants("matchup")) {
    const { ctx, page } = await newPage();
    await load(page, { path: "/nba/matchup", ready: "How the week could go" });
    const sw = await page.evaluate(() => { const g = document.querySelector("[role=group][aria-label='Which lineup to show']"); return g ? [...g.querySelectorAll("button")].map((b) => ({ t: b.innerText, h: Math.round(b.getBoundingClientRect().height) })) : null; });
    const before = await page.evaluate(() => document.querySelectorAll("ul[aria-label$='starting slots']").length);
    await page.getByRole("button", { name: "Both", exact: true }).click();
    const both = await page.evaluate(() => document.querySelectorAll("ul[aria-label$='starting slots']").length);
    const heads = await page.evaluate(() => [...document.querySelectorAll("main h1, main h2, main h3")].map((h) => +h.tagName[1]));
    let skip = false; for (let i = 1; i < heads.length; i++) if (heads[i] - heads[i - 1] > 1) skip = true;
    add("matchup", "11 You/Opponent/Both switch", "390", "light", !!sw && sw.length === 3 && sw.every((b) => b.h >= 44) && before === 1 && both === 2, `${JSON.stringify(sw)}; one side by default on a phone: ${before === 1}; both: ${both === 2}`);
    add("matchup", "11 heading order", "390", "light", !skip, `levels ${heads.join("")}`);
    await ctx.close();
  }
  if (wants("waivers")) {
    const { ctx, page } = await newPage();
    await load(page, { path: "/nba/waiver-wire", ready: "Free agents|Waiver" });
    const t = await page.evaluate(() => document.querySelector("main")?.innerText ?? "");
    add("waivers", "11 sort stated, one net headline", "390", "light", /sorted by net points/i.test(t) && /Net points, about 4 weeks/.test(t) && !/vs your best drop/.test(t) && !/loses about 0\.0/.test(t), "");
    await ctx.close();
  }
  if (wants("leagues")) {
    const { ctx, page } = await newPage();
    await load(page, { path: "/leagues?sport=nba", ready: "Leagues" });
    const t = await page.evaluate(() => document.querySelector("main")?.innerText ?? "");
    add("leagues", "11 format chip", "390", "light", /Weekly lock-in/.test(t), "");
    await ctx.close();
  }
}

// ---- 12 Format pages and the Leagues format controls. Real answers, format patched; see mockFormat().
if (!filter || ["cats", "bb", "points", "format", "leagues", "states"].some((k) => k.includes(filter) || filter.includes(k))) {
  const newPage = async (w = 390, h = 844, theme = "light") => { const ctx = await ctxFor(browser, w, h, theme); const page = await ctx.newPage(); return { ctx, page }; };
  const wantsF = (id) => !filter || id.includes(filter) || filter.includes(id.split("-")[0]) || "format".includes(filter) || "states".includes(filter);
  const FP = Object.fromEntries(FORMAT_PAGES.map((p) => [p.id, p]));
  const text = (page) => page.evaluate(() => document.querySelector("main")?.innerText ?? "");
  const navText = (page) => page.evaluate(() => document.querySelector("nav[aria-label=Main]")?.innerText ?? "");
  const SHOTS = process.env.SHOTS ? join(OUT, "shots") : null;
  if (SHOTS) mkdirSync(SHOTS, { recursive: true });
  const shot = async (name, p, extra) => {
    if (!SHOTS) return;
    for (const w of [320, 390, 1280]) {
      const { ctx, page } = await newPage(w, w === 1280 ? 900 : 844, "dark");
      if (extra) await extra(page); else await load(page, p);
      await page.screenshot({ path: join(SHOTS, `${name}-${w}.png`), fullPage: true });
      await ctx.close();
    }
  };

  // 12a routing: which pages each format shows, where the home route lands
  if (wantsF("format-routing")) {
    const cases = [
      { id: "lockin", mock: false, show: ["Lock-In", "Matchup", "Waiver Wire", "Projections"], hide: ["Team Outlook", "Daily Lineup", "Draft Board"], land: /\/nba\/lockin/ },
      { id: "categories", show: ["Matchup", "Daily Lineup", "Waiver Wire", "Projections"], hide: ["Lock-In", "Team Outlook", "Draft Board"], land: /\/nba\/category-matchup/ },
      { id: "bestball", show: ["Team Outlook", "Waiver Wire", "Draft Board", "Projections"], hide: ["Lock-In", "Daily Lineup"], land: /\/nba\/team-outlook/ },
      { id: "points", show: ["Matchup", "Projections"], hide: ["Lock-In", "Daily Lineup", "Team Outlook", "Draft Board", "Waiver Wire"], land: /\/nba\/points-matchup/ },
      { id: "roto", show: ["Projections"], hide: ["Lock-In", "Matchup", "Daily Lineup", "Team Outlook", "Waiver Wire"], land: /\/nba\/projections/ },
    ];
    for (const c of cases) {
      const { ctx, page } = await newPage(1280, 900);
      if (c.mock !== false) await mockFormat(page, c.id);
      await page.goto(BASE + "/nba", { waitUntil: "domcontentloaded" });
      await page.waitForFunction(() => location.pathname !== "/nba" && location.pathname !== "/nba/", null, { timeout: 60000 }).catch(() => {});
      await page.waitForTimeout(500);
      const nav = (await navText(page)).split("\n").map((x) => x.trim()).filter(Boolean);
      const path = new URL(page.url()).pathname;
      const missing = c.show.filter((x) => !nav.includes(x)), extra = c.hide.filter((x) => nav.includes(x));
      add("format", `12 routing ${c.id}: nav fits the format, home lands on its first page`, "1280", "light", missing.length === 0 && extra.length === 0 && c.land.test(path), `lands ${path}; nav ${nav.join("|")}; missing ${missing.join(",")}; should be hidden ${extra.join(",")}`);
      await ctx.close();
    }
    // the remembered format keeps the sidebar right on a reload while the answer is still on its way
    {
      const { ctx, page } = await newPage(1280, 900);
      await mockFormat(page, "categories");
      await page.goto(BASE + "/nba/category-matchup", { waitUntil: "domcontentloaded" });
      await page.waitForFunction(() => /Daily Lineup/.test(document.querySelector("nav[aria-label=Main]")?.innerText ?? ""), null, { timeout: 30000 });
      await page.unroute(isFormatUrl);
      await page.route(isFormatUrl, async (r) => { await new Promise((s) => setTimeout(s, 4000)); await r.fulfill({ json: fmtResp(mkFmt("categories")) }); });
      await page.reload({ waitUntil: "domcontentloaded" });
      await page.waitForTimeout(1200);
      const nav = await navText(page);
      add("format", "12 routing: sidebar keeps the league's format while it reloads", "1280", "light", /Daily Lineup/.test(nav) && !/Lock-In/.test(nav), nav.replace(/\n/g, "|").slice(0, 120));
      await ctx.close();
    }
  }

  // 12b category matchup
  if (wantsF("cats-matchup")) {
    const P = FP["cats-matchup"];
    {
      const { ctx, page } = await newPage();
      await load(page, P);
      const r = await page.evaluate(() => {
        const rows = [...document.querySelectorAll("[data-testid=cat-row]")];
        const main = document.querySelector("main").innerText;
        return {
          n: rows.length, swing: rows.filter((x) => /Swing/.test(x.innerText)).length,
          bars: rows.filter((x) => x.querySelector("[role=img][aria-label^='Chance you win']")).length,
          states: rows.every((x) => /Winning|Likely win|Toss-up|Likely loss|Losing/.test(x.innerText)),
          chances: [...document.querySelectorAll("[data-testid=chance]")].map((x) => parseInt(x.innerText)),
          words: document.querySelector("[data-testid=cats-words]")?.innerText ?? "",
          dist: document.querySelector("[aria-label^='Chance of winning exactly']")?.children.length ?? 0,
          assume: document.querySelector("[data-testid=assumptions]")?.innerText ?? "",
          big: /(^|[^\d.])(99|100|0|1)%/.test(document.querySelector("[data-testid=cats-words]").innerText),
          expected: /Categories you win, on average\s*\n?\s*[\d.]+\s*of 9/i.test(main),
        };
      });
      const real = await (await fetch(`${BASE}/api/nba/cats/matchup?league=${encodeURIComponent(league)}`)).json();
      add("cats-matchup", "12 a row per category with a bar and a state", "390", "light", r.n === real.categories.length && r.bars === r.n && r.states, `${r.n} rows (${real.categories.length} in the API), ${r.bars} bars`);
      add("cats-matchup", "12 swing categories flagged", "390", "light", r.swing === real.categories.filter((c) => c.swing).length, `${r.swing} flagged, API ${real.categories.filter((c) => c.swing).length}`);
      add("cats-matchup", "12 chances shown between 2% and 98%", "390", "light", r.chances.every((c) => c >= 2 && c <= 98) && !r.big, `row chances ${r.chances.join(",")}; 99/100/0/1% text: ${r.big}`);
      add("cats-matchup", "12 headline in words + expected categories", "390", "light", /You would win about \d+% of the time: (about \d weeks? in 10|nearly every week|almost never)/.test(r.words) && r.expected, r.words);
      add("cats-matchup", "12 distribution of categories won", "390", "light", r.dist === real.summary.n_categories + 1, `${r.dist} bars for ${real.summary.n_categories} categories`);
      add("cats-matchup", "12 lineup assumption stated", "390", "light", /Assumes you start your best lineup each day/.test(r.assume), r.assume.slice(0, 80));
      await ctx.close();
    }
    // extremes are clamped and worded
    {
      const { ctx, page } = await newPage();
      await mockFormat(page, "categories", { patch: (j) => { j.categories[0].p_win = 0.999; j.categories[1].p_win = 0.0004; j.summary.p_win = 0.9995; j.summary.p_tie = 0; } });
      await page.goto(BASE + P.path, { waitUntil: "domcontentloaded" });
      await page.waitForFunction(() => document.querySelector("[data-testid=cats-words]"), null, { timeout: 60000 });
      const t = await text(page);
      add("cats-matchup", "12 extremes clamp to 98% / 2% and say very likely / very unlikely", "390", "light", /98%\s*very likely/.test(t) && /2%\s*very unlikely/.test(t) && !/99|100%/.test(t.replace(/\d{3,}/g, "")) && /nearly every week \(very likely\)/.test(t), t.match(/You would win about[^.]*\./)?.[0] ?? "");
      await ctx.close();
    }
    // what-if note when the league is not a categories league
    {
      const { ctx, page } = await newPage();
      await page.route(isFmtData, async (r) => { await r.continue(); });
      await load(page, { path: P.path, ready: "Category by category" });
      const t = await text(page);
      add("cats-matchup", "12 what-if note on a lock-in league", "390", "light", /What-if\. This league plays weekly lock-in/.test(t), t.match(/What-if[^\n]*/)?.[0] ?? "no note");
      await ctx.close();
    }
    await shot("cats-matchup", P);
  }

  // 12c daily lineup
  if (wantsF("cats-lineup")) {
    const P = FP["cats-lineup"];
    const { ctx, page } = await newPage();
    const dates = [];
    page.on("request", (rq) => { const u = new URL(rq.url()); if (u.pathname === "/api/nba/cats/lineup") dates.push(u.searchParams.get("date")); });
    await load(page, P);
    const rows = await page.evaluate(() => ({ n: document.querySelectorAll("[data-testid=lineup-row]").length, change: document.querySelector("[data-testid=lineup-change]")?.innerText ?? "", day: document.querySelector("[data-testid=lineup-day]")?.innerText ?? "" }));
    const real = await (await fetch(`${BASE}/api/nba/cats/lineup?league=${encodeURIComponent(league)}`)).json();
    add("cats-lineup", "12 one row per slot, change vs current lineup", "390", "light", rows.n === real.lineup.length && /Following this lineup, compared with/.test(rows.change) && /categories|About the same/.test(rows.change) && /Assumes you start your best lineup each day/.test(rows.change), `${rows.n} rows (API ${real.lineup.length}); ${rows.change.replace(/\n/g, " ").slice(0, 90)}`);
    const btn = page.getByRole("button", { name: "Next day" });
    const box = await btn.boundingBox();
    await btn.click();
    await page.waitForFunction((d0) => document.querySelector("[data-testid=lineup-day]")?.innerText !== d0, rows.day, { timeout: 30000 }).catch(() => {});
    await page.waitForTimeout(600);
    add("cats-lineup", "12 day arrows are 44px and ask for that day", "390", "light", !!box && box.width >= 43.5 && box.height >= 43.5 && /^\d{4}-\d{2}-\d{2}$/.test(dates.at(-1) ?? ""), `${box ? Math.round(box.width) + "x" + Math.round(box.height) : "?"}; requested ${dates.join(",")}`);
    await ctx.close();
    await shot("cats-lineup", P);
  }

  // 12d category waivers
  if (wantsF("cats-waivers")) {
    const P = FP["cats-waivers"];
    const { ctx, page } = await newPage();
    await load(page, P);
    const r = await page.evaluate(() => ({ n: document.querySelectorAll("[data-testid=cat-candidate]").length, eff: document.querySelectorAll("[data-testid=cat-effect] li").length, t: document.querySelector("main").innerText }));
    add("cats-waivers", "12 candidates with per-category effect, sorted statement", "390", "light", r.n > 0 && r.eff > 0 && /Sorted by the change in categories you are projected to win/.test(r.t) && /(Helps|Hurts) [A-Z0-9%]+/.test(r.t), `${r.n} cards, ${r.eff} effect chips`);
    await page.getByRole("button", { name: /Who to drop/ }).first().click();
    await page.waitForTimeout(300);
    const dr = await page.evaluate(() => document.querySelector("ol[aria-label^='Who to drop']")?.innerText ?? "");
    add("cats-waivers", "12 drop options listed with net change", "390", "light", /Option 1/.test(dr) && /categories this week/.test(dr) && !/\d\.\d{2}/.test(dr), dr.replace(/\n/g, " ").slice(0, 120));
    await ctx.close();
    // every free agent on waivers: the empty state explains it
    {
      const { ctx: c2, page: p2 } = await newPage();
      await mockFormat(p2, "categories", { patch: (j) => { j.candidates = []; j.rules.nightly_run = "03:09 ET"; } });
      await p2.goto(BASE + P.path, { waitUntil: "domcontentloaded" });
      await p2.waitForFunction(() => /Everyone available is on waivers this week/.test(document.body.innerText), null, { timeout: 60000 }).catch(() => {});
      const t = await text(p2);
      add("cats-waivers", "12 everyone-on-waivers empty state explained", "390", "light", /Everyone available is on waivers this week/.test(t) && /until after this week's last\s+game/.test(t) && /next waiver run/.test(t), t.replace(/\n/g, " ").slice(0, 160));
      await c2.close();
    }
    await shot("cats-waivers", P);
  }

  // 12e best ball
  if (wantsF("bb-team")) {
    const P = FP["bb-team"];
    const { ctx, page } = await newPage();
    await load(page, P);
    const real = await (await fetch(`${BASE}/api/nba/bestball/team?league=${encodeURIComponent(league)}`)).json();
    const r = await page.evaluate(() => ({ days: document.querySelectorAll("ul[aria-label='Projected points by day'] > li").length, players: document.querySelectorAll("[data-testid=bb-player]").length, weeks: document.querySelectorAll("ul[aria-label='Next four weeks'] > li").length, hero: document.querySelector("[data-testid=bb-hero]")?.innerText ?? "" }));
    add("bb-team", "12 total with range, days, players, next weeks", "390", "light", /Likely range [\d.]+ to [\d.]+/.test(r.hero) && r.days === real.by_day.length && r.players === real.players.length && r.weeks === real.next_weeks.length + 1, `${r.days} days, ${r.players} players, ${r.weeks} week rows; ${r.hero.replace(/\n/g, " ").slice(0, 80)}`);
    await ctx.close();
    await shot("bb-team", P);
  }
  if (wantsF("bb-waivers")) {
    const P = FP["bb-waivers"];
    const { ctx, page } = await newPage();
    await load(page, P);
    const r = await page.evaluate(() => ({ n: document.querySelectorAll("[data-testid=bb-candidate]").length, t: document.querySelector("main").innerText }));
    await page.getByRole("button", { name: /Who to drop/ }).first().click();
    await page.waitForTimeout(300);
    const dr = await page.evaluate(() => document.querySelector("ol[aria-label^='Who to drop']")?.innerText ?? "");
    add("bb-waivers", "12 candidates, best-lineup change, drops, waivers-off note", "390", "light", r.n > 0 && /Net points, this week and the next four/.test(r.t) && /turn waivers off/.test(r.t) && /Option 1/.test(dr) && !/\d\.\d{2}/.test(dr), `${r.n} cards; ${dr.replace(/\n/g, " ").slice(0, 100)}`);
    await ctx.close();
    await shot("bb-waivers", P);
  }
  if (wantsF("bb-board")) {
    const P = FP["bb-board"];
    const { ctx, page } = await newPage(1280, 900);
    await load(page, P);
    const t = await text(page);
    const heads = await page.evaluate(() => [...document.querySelectorAll("th")].map((h) => h.innerText.trim()));
    add("bb-board", "12 values only: no expert-ranking source stated, no ADP or expert column", "1280", "light", /no source of expert basketball rankings/.test(t) && !heads.some((h) => /ADP|expert|consensus|average draft/i.test(h)) && heads.length > 5, `headers: ${heads.join("|")}`);
    await ctx.close();
    await shot("bb-board", P);
  }

  // 12f points matchup
  if (wantsF("points-matchup")) {
    const P = FP["points-matchup"];
    const { ctx, page } = await newPage();
    await load(page, P);
    const r = await page.evaluate(() => ({ days: document.querySelectorAll("[data-testid=points-day]").length, words: document.querySelector("[data-testid=points-words]")?.innerText ?? "", hero: document.querySelector("[data-testid=points-hero]")?.innerText ?? "" }));
    const real = await (await fetch(`${BASE}/api/nba/points/matchup?league=${encodeURIComponent(league)}`)).json();
    add("points-matchup", "12 chance in words, projected totals with range, day by day", "390", "light", r.days === real.by_day.length && /You would win about \d+% of the time/.test(r.words) && /Likely range/.test(r.hero) && /Assumes each team starts its best lineup|assume each team starts its best lineup/.test(r.hero), `${r.days} days; ${r.words.slice(0, 90)}`);
    await ctx.close();
    await shot("points-matchup", P);
  }

  // 12g Leagues: format chips, evidence in plain words, the manual override, adding an ESPN league
  if (wantsF("leagues") || wantsF("format")) {
    const chips = { lockin: "Weekly lock-in", categories: "H2H categories · 9-cat", bestball: "Best ball", points: "H2H points", roto: "Roto (not supported yet)" };
    for (const [id, want] of Object.entries(chips)) {
      const { ctx, page } = await newPage();
      if (id !== "lockin") await mockFormat(page, id, id === "roto" ? { fmt: { source: "espn settings", verified: true, evidence: ["scoringSettings.scoringType = ROTO", "rosterSettings.lineupLocktimeType = INDIVIDUAL_GAME (a lineup per day)"] } } : {});
      await load(page, { path: "/leagues?sport=nba", ready: "Leagues" });
      await page.waitForFunction((w) => document.body.innerText.includes(w), want, { timeout: 15000 }).catch(() => {});
      const line = await page.evaluate(() => document.querySelector("[data-testid=format-line]")?.innerText ?? "");
      let detail = line.replace(/\n/g, " | ");
      let ok = line.includes(want);
      if (id === "roto") {
        await page.locator("[data-testid=format-line] summary").first().click();
        const ev = await page.evaluate(() => document.querySelector("[data-testid=format-line] details")?.innerText ?? "");
        ok = ok && /rotisserie/i.test(ev) && !/scoringSettings|lineupLocktimeType|ROTO\b/.test(ev);
        detail += " || " + ev.replace(/\n/g, " ");
      }
      add("leagues", `12 format chip: ${want}`, "390", "light", ok, detail.slice(0, 200));
      await ctx.close();
    }
    // Change format: the note, the choices, the PUT body; Sleeper only
    {
      const { ctx, page } = await newPage();
      const puts = await mockFormat(page, "lockin");
      await load(page, { path: "/leagues?sport=nba", ready: "Leagues" });
      await page.getByRole("button", { name: /Change format/ }).click();
      await page.waitForSelector("[data-testid=change-format]");
      const panel = await page.evaluate(() => document.querySelector("[data-testid=change-format]").innerText);
      add("leagues", "12 change format: says Sleeper has no categories or best ball for NBA", "390", "light", /Sleeper itself has no categories or best-ball format for basketball/.test(panel) && /changes nothing in Sleeper/.test(panel), panel.slice(0, 120).replace(/\n/g, " "));
      const small = await smallTargets(page, 44);
      const v = await axeScan(page);
      const over = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      add("leagues", "12 change format panel: axe, 44px targets, no sideways scroll", "390", "light", v.length === 0 && small.length === 0 && over <= 0, `${v.map((x) => x.id).join(",")}; ${small.slice(0, 3).join("; ")}; overflow ${over}`);
      await page.getByRole("radio", { name: /^H2H categories/ }).check();
      await page.getByRole("button", { name: /8 categories/ }).click();
      await page.getByRole("button", { name: "Save format" }).click();
      await page.waitForTimeout(600);
      add("leagues", "12 change format sends the override", "390", "light", puts.length === 1 && puts[0].format === "categories" && puts[0].categories === "8cat", JSON.stringify(puts));
      await page.waitForFunction(() => /H2H categories · 8-cat/.test(document.body.innerText), null, { timeout: 10000 }).catch(() => {});
      const chip = await page.evaluate(() => document.querySelector("[data-testid=format-line]")?.innerText ?? "");
      add("leagues", "12 chip updates after the change", "390", "light", /H2H categories · 8-cat/.test(chip), chip.replace(/\n/g, " | "));
      if (SHOTS) {
        for (const w of [320, 390, 1280]) { await page.setViewportSize({ width: w, height: 900 }); await page.waitForTimeout(150); await page.screenshot({ path: join(SHOTS, `leagues-format-${w}.png`), fullPage: true }); }
      }
      await ctx.close();
    }
    // Add an ESPN league: lookup (a POST, cookies never in a URL or the console), detected format in plain words, pick a team, save
    {
      const { ctx, page } = await newPage();
      const S2 = "TESTCOOKIE_s2_value_123", SWID = "{TEST-SWID-0000}";
      const teams = ["Tall Hoops", "Bench Mob", "Zone Press", "Fast Break"].map((name, i) => ({ team_id: String(i + 1), name, owner: `owner${i + 1}`, wins: i, losses: 3 - i, ties: 0, mine: false }));
      const lookupFx = { league_id: "99001", name: "Mock Hoops League", platform: "espn", season: 2027, size: 4, scoring_type: "H2H_MOST_CATEGORIES", lineups: "weekly", slots: ["PG", "SG", "SF", "PF", "C", "UTIL"], drafted: true, is_active: true, saved: false, teams,
        format: { format: "categories", label: "Head-to-head categories", source: "espn settings", verified: true, evidence: ["scoringSettings.scoringType = H2H_MOST_CATEGORIES", "rosterSettings.lineupLocktimeType = INDIVIDUAL_FIRSTGAME_WEEKLY (one lineup per week)"], period: "week", lineups: "weekly", categories: FMT_KEYS, unknown_categories: ["AFG%"], notes: [], platform: "espn", scoring_type: "H2H_MOST_CATEGORIES" } };
      const seen = { lookups: [], adds: [], urls: [], console: [] };
      page.on("console", (m) => seen.console.push(m.text()));
      page.on("request", (rq) => seen.urls.push(rq.url()));
      await page.route(/\/api\/nba\/leagues\/espn-lookup/, async (r) => {
        const rq = r.request(); seen.lookups.push({ method: rq.method(), url: rq.url(), body: rq.postData() });
        const b = rq.postDataJSON?.() ?? {};
        if (b.league_id === "403") await r.fulfill({ status: 403, json: { detail: "this ESPN league is private: save its espn_s2 and SWID cookies with the league" } });
        else await r.fulfill({ json: lookupFx });
      });
      await page.route((u) => u.pathname === "/api/leagues", async (r) => {
        const rq = r.request();
        if (rq.method() !== "POST") return r.fallback();
        seen.adds.push(rq.postDataJSON());
        const cur = await (await fetch(`${BASE}/api/settings`)).json();
        cur.leagues.push({ key: "espn:99001", platform: "espn", league_id: "99001", name: "Mock Hoops League", sport: "nba", has_credentials: true });
        await r.fulfill({ json: cur });
      });
      await load(page, { path: "/leagues?sport=nba", ready: "Leagues" });
      await page.getByRole("tab", { name: "ESPN" }).click();
      const help = await page.evaluate(() => document.querySelector("[data-testid=espn-cookies]")?.textContent ?? "");
      add("leagues", "12 ESPN add: cookie help says where to find espn_s2 and SWID", "390", "light", /Application/.test(help) && /espn_s2/.test(help) && /SWID/.test(help) && /never shown or logged/.test(help), help.slice(0, 100));
      await page.getByLabel("ESPN league ID").fill("99001");
      await page.locator("[data-testid=espn-cookies] summary").click();
      await page.getByLabel("espn_s2 cookie").fill(S2);
      await page.getByLabel("SWID cookie").fill(SWID);
      await page.getByRole("button", { name: "Look up league" }).click();
      await page.waitForSelector("[data-testid=espn-found]", { timeout: 15000 });
      const found = await page.evaluate(() => document.querySelector("[data-testid=espn-found]").innerText);
      add("leagues", "12 ESPN add: detected format chip, plain-words evidence, ignored categories named", "390", "light", /H2H categories · 9-cat/.test(found) && /ESPN says it is head-to-head, and the team with more categories wins/.test(found) && /Lineups lock once a week/.test(found) && /AFG%/.test(found) && !/scoringSettings|lineupLocktimeType/.test(found), found.replace(/\n/g, " | ").slice(0, 200));
      const small = await smallTargets(page, 44);
      const v = await axeScan(page);
      const over = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      add("leagues", "12 ESPN add (found state): axe, 44px targets, no sideways scroll", "390", "light", v.length === 0 && small.length === 0 && over <= 0, `${v.map((x) => x.id + ": " + x.sample[0]).join(",")}; ${small.slice(0, 4).join("; ")}; overflow ${over}`);
      add("leagues", "12 ESPN add: save disabled until a team is picked", "390", "light", await page.getByRole("button", { name: "Save this league" }).isDisabled(), "");
      await page.getByRole("radio", { name: /Zone Press/ }).check();
      await page.getByRole("button", { name: "Save this league" }).click();
      await page.waitForSelector("text=League saved.", { timeout: 10000 }).catch(() => {});
      const add1 = seen.adds[0] ?? {};
      add("leagues", "12 ESPN add: saved as an NBA ESPN league with the picked team", "390", "light", add1.platform === "espn" && add1.sport === "nba" && add1.team_id === "3" && add1.league_id === "99001" && add1.espn_s2 === S2, JSON.stringify({ ...add1, espn_s2: add1.espn_s2 ? "(sent)" : undefined, swid: add1.swid ? "(sent)" : undefined }));
      const lk = seen.lookups[0] ?? {};
      const leaked = [...seen.urls, ...seen.console].filter((x) => x.includes(S2) || x.includes(SWID) || x.includes(encodeURIComponent(SWID)));
      add("leagues", "12 ESPN add: lookup is a POST and the cookies are in no URL or console line", "390", "light", lk.method === "POST" && !lk.url.includes("espn_s2") && leaked.length === 0, `method ${lk.method}; ${leaked.length} urls/console lines contain a cookie`);
      if (SHOTS) {
        for (const w of [320, 390, 1280]) { await page.setViewportSize({ width: w, height: 900 }); await page.waitForTimeout(150); await page.screenshot({ path: join(SHOTS, `leagues-espn-add-${w}.png`), fullPage: true }); }
      }
      // private league without cookies: a plain message that points at the cookies
      await page.getByLabel("ESPN league ID").fill("403");
      await page.getByRole("button", { name: "Look up league" }).click();
      await page.waitForSelector("[data-testid=espn-error]", { timeout: 10000 }).catch(() => {});
      const e = await page.evaluate(() => document.querySelector("[data-testid=espn-error]")?.innerText ?? "");
      add("leagues", "12 ESPN add: private league error points at the cookies", "390", "light", /private/.test(e) && /cookies/.test(e), e);
      await ctx.close();
    }
  }
}

await browser.close();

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
for (const f of fails) console.log(`FAIL ${f.page} | ${f.item} | ${f.vp} ${f.theme} | ${f.detail}`);
writeFileSync(join(OUT, "nba-checks.json"), JSON.stringify(results, null, 1));
process.exitCode = fails.length ? 1 : 0;
