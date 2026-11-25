// Accessibility / design-checklist checks for the basketball pages, run against a live app.
//   BASE_URL=http://127.0.0.1:8012 node scripts/nba-checks.mjs [pageFilter]
// Needs: the API serving web/dist (npm run build first) with the saved basketball league, and Playwright's chromium.
// axe-core is NOT a dependency: it is read from AXE_PATH (a local axe.min.js) or, failing that, from a CDN.
// Checks (numbers are the items of the design guide's done-checklist):
//   1 axe (serious/critical, light + dark)   3 tap targets >= 44px on phones   4 no sideways scroll at 320px, no tables on phones
//   6 reduced motion (no running animations)  7 loading / empty / error / stale states and layout shift (CLS < 0.1)
//   8 number format (no N/A, no hyphen minus, no 2-decimal points)   9 jargon scan   10 keyboard (focus ring, Escape returns focus)
import { chromium } from "@playwright/test";
import { existsSync, writeFileSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const BASE = process.env.BASE_URL ?? "http://127.0.0.1:8000";
const OUT = process.env.OUT_DIR ?? join(dirname(fileURLToPath(import.meta.url)), "..", "screenshots");
const AXE_DEFAULT = "C:/Users/brenn/Desktop/Personal Projects/FFApp/FFApp/user app test/shared/web/node_modules/axe-core/axe.min.js";
const AXE_PATH = process.env.AXE_PATH ?? AXE_DEFAULT;
const AXE_CDN = "https://cdnjs.cloudflare.com/ajax/libs/axe-core/4.10.2/axe.min.js";
const filter = process.argv[2];
mkdirSync(OUT, { recursive: true });

const settings = await (await fetch(`${BASE}/api/settings`)).json();
const league = settings.leagues.find((l) => l.sport === "nba")?.key;
if (!league) throw new Error("no saved basketball league");
const proj = await (await fetch(`${BASE}/api/nba/projections?league=${encodeURIComponent(league)}`)).json();
const star = proj.players.slice().sort((a, b) => b.proj - a.proj)[0];

const PAGES = [
  { id: "lockin", path: "/nba/lockin", ready: "Lock decisions|Nothing to lock" },
  { id: "matchup", path: "/nba/matchup", ready: "How the week could go" },
  { id: "projections", path: "/nba/projections", ready: "players" },
  { id: "player", path: `/nba/players/${star.player_id}`, ready: "Games left this week" },
  { id: "waivers", path: "/nba/waiver-wire", ready: "Free agents|Waiver" },
  { id: "leagues", path: "/leagues?sport=nba", ready: "Leagues" },
].filter((p) => !filter || p.id.includes(filter));

const JARGON = /\bP(?:10|50|90)\b|percentile|\bEV\b|\bev_|p_win|p_play|threshold|\b0\.\d{2}\b(?!\d)|5\s?[–-]\s?95\s?%|\bMAE\b|Brier|\bSOS\b|all-play|win probability/i;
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
    const apiRe = /\/api\/nba\/(lockin|matchup|waivers|projections|players)/;
    // loading: delay the API, expect a skeleton / busy region, then check layout shift once the data lands
    await page.route(apiRe, async (r) => { await new Promise((s) => setTimeout(s, 1500)); await r.continue().catch(() => {}); });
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
    if (emptyMocks[p.id]) {
      await page.route(apiRe, emptyMocks[p.id]);
      await page.goto(BASE + p.path, { waitUntil: "domcontentloaded" });
      await page.waitForFunction(() => !document.querySelector("[aria-busy='true'], .skeleton"), null, { timeout: 120000 });
      await page.waitForTimeout(600);
      const txt = await page.evaluate(() => document.querySelector("main")?.innerText ?? "");
      add(p.id, "7 empty state", "390", "light", /nothing to lock|no free agents|no players match/i.test(txt), txt.replace(/\n+/g, " ").slice(0, 100));
      await page.unroute(apiRe);
    }
    // stale: load fine, then fail the background refetch and let the refetch interval fire
    if (["lockin", "matchup", "waivers", "projections"].includes(p.id)) {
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
