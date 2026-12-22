import { Suspense, useEffect, useRef, useState } from "react";
import { NavLink, Outlet, matchPath, useLocation } from "react-router-dom";
import { AlertBanner } from "@/components/LineupAlerts";
import { Check, ChevronLeft, ChevronRight, ChevronsUpDown, Menu, Moon, RefreshCw, SlidersHorizontal, Sun, X } from "lucide-react";
import { useApp } from "./context";
import { useActiveFormat, useRefresh } from "./hooks";
import { InjuryProvider } from "./injuries";
import { BRAND_ICON, PAGES, SPORT_ICONS, navSections, pagePath } from "./pages";
import { Button, IconButton } from "@/components/ui/Button";
import { Select } from "@/components/ui/Form";
import { CardSkeleton } from "@/components/ui/States";
import { cn } from "@/lib/cn";

function useTheme() {
  const [theme, setTheme] = useState<"dark" | "light">(() =>
    document.documentElement.dataset.theme === "light" ? "light" : "dark");
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem("ff.theme", theme); } catch { /* storage unavailable */ }
  }, [theme]);
  return { theme, toggle: () => setTheme((t) => (t === "dark" ? "light" : "dark")) };
}

function useCurrentPage() {
  const { pathname } = useLocation();
  const { sport } = useApp();
  return PAGES.find((p) => matchPath({ path: pagePath(p, sport.id), end: true }, pathname));
}

/** Dialog focus handling shared by the nav drawer and the filter sheet: focus moves in, Tab stays inside, Escape closes,
 * and focus goes back to whatever opened it. */
function useDialogFocus(ref: React.RefObject<HTMLElement | null>, open: boolean, onClose: () => void) {
  useEffect(() => {
    if (!open) return;
    const opener = document.activeElement as HTMLElement | null;
    ref.current?.querySelector<HTMLElement>("button, a[href], select")?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") { onClose(); return; }
      if (e.key !== "Tab" || !ref.current) return;
      const f = [...ref.current.querySelectorAll<HTMLElement>("button:not([disabled]), a[href], select:not([disabled]), [tabindex]:not([tabindex='-1'])")];
      if (f.length === 0) return;
      const first = f[0], last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    };
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("keydown", onKey); opener?.focus(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
}

function Brand() {
  const Icon = BRAND_ICON;
  return (
    <div className="flex items-center gap-2.5">
      <div className="grid size-8 place-items-center rounded-lg bg-accent-strong text-white shadow-sm">
        <Icon className="size-[18px]" aria-hidden />
      </div>
      <div className="leading-tight">
        <div className="text-[14px] font-bold tracking-tight">FantasyProjections</div>
        <div className="text-[11px] text-subtle">Projection lab</div>
      </div>
    </div>
  );
}

function SportSwitcher() {
  const { sports, sport, setSport } = useApp();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const btnRef = useRef<HTMLButtonElement>(null);
  const Icon = SPORT_ICONS[sport.icon] ?? SPORT_ICONS.trophy;
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { setOpen(false); btnRef.current?.focus(); } };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("mousedown", onDown); document.removeEventListener("keydown", onKey); };
  }, [open]);
  return (
    <div ref={ref} className="relative">
      <button
        ref={btnRef}
        type="button"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={`Sport: ${sport.name}. Change sport`}
        onClick={() => setOpen((o) => !o)}
        className="flex w-full cursor-pointer items-center gap-2.5 rounded-xl border border-line-strong bg-surface-2 px-3 py-2 text-left transition hover:bg-surface-3"
      >
        <span className="grid size-7 place-items-center rounded-lg bg-accent-soft text-accent"><Icon className="size-4" aria-hidden /></span>
        <span className="min-w-0 flex-1">
          <span className="block text-[11px] uppercase tracking-wide text-subtle">Sport</span>
          <span className="block truncate text-sm font-semibold">{sport.name}</span>
        </span>
        <ChevronsUpDown className="size-4 text-subtle" aria-hidden />
      </button>
      {open && (
        <ul role="listbox" aria-label="Sports" className="absolute left-0 right-0 z-30 mt-1.5 rounded-xl border border-line-strong bg-surface p-1 shadow-card">
          {sports.map((s) => {
            const I = SPORT_ICONS[s.icon] ?? SPORT_ICONS.trophy;
            return (
              <li key={s.id} role="option" aria-selected={s.id === sport.id}>
                <button
                  type="button"
                  onClick={() => { setOpen(false); if (s.id !== sport.id) setSport(s.id); }}
                  className="flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-sm hover:bg-surface-2"
                >
                  <I className="size-4 text-accent" aria-hidden />
                  <span className="flex-1">{s.name}</span>
                  {s.id === sport.id && <Check className="size-4 text-accent" aria-hidden />}
                </button>
              </li>
            );
          })}
          <li className="px-2.5 py-2 text-[12px] text-subtle" aria-hidden>More sports coming soon</li>
        </ul>
      )}
    </div>
  );
}

function SidebarContent({ onNavigate }: { onNavigate?: () => void }) {
  const { sport, href } = useApp();
  const fmt = useActiveFormat();
  const sections = navSections(sport.features, fmt.id);
  return (
    <div className="flex h-full flex-col gap-5 p-4">
      <Brand />
      <SportSwitcher />
      <nav aria-label="Main" className="flex-1 space-y-5 overflow-y-auto">
        {sections.map((s) => (
          <div key={s.name}>
            <div className="mb-1.5 px-2 text-[11px] font-semibold uppercase tracking-wider text-subtle">{s.name}</div>
            <ul className="space-y-0.5">
              {s.pages.map((p) => {
                const Icon = p.icon;
                return (
                  <li key={p.id}>
                    <NavLink
                      to={href(pagePath(p, sport.id))}
                      onClick={onNavigate}
                      className={({ isActive }) =>
                        cn(
                          "flex items-center gap-3 rounded-lg px-2.5 py-2 text-sm font-medium transition",
                          isActive ? "bg-accent-soft text-accent" : "text-muted hover:bg-surface-2 hover:text-fg",
                        )
                      }
                    >
                      <Icon className="size-[18px]" aria-hidden />
                      {p.label}
                    </NavLink>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </nav>
      <div className="rounded-xl border border-line bg-surface-2 p-3 text-[12px] text-muted">
        {sport.id === "nba"
          ? "Data: ESPN box scores (sportsdataverse) + Sleeper. Projections refresh every 15 minutes."
          : "Data: nflverse + Vegas lines. Projections refresh every 15 minutes."}
        <div className="mt-1.5 text-subtle" title="App version (alpha: features and numbers may still change)">v{__APP_VERSION__}</div>
      </div>
    </div>
  );
}

function WeekStepper() {
  const { season, week, sport, setWeek, setSeason } = useApp();
  const seasons: number[] = [];
  for (let y = sport.season; y >= sport.first_season; y--) seasons.push(y);
  return (
    <div className="flex items-center gap-2">
      <Select label="Season" value={season} onChange={(e) => setSeason(Number(e.target.value))} className="w-[88px]">
        {seasons.map((y) => <option key={y} value={y}>{y}</option>)}
      </Select>
      <div className="flex items-center rounded-lg border border-line-strong bg-surface-2" role="group" aria-label="Week">
        <IconButton label="Previous week" size="md" disabled={week <= 1} onClick={() => setWeek(week - 1)}>
          <ChevronLeft className="size-4" aria-hidden />
        </IconButton>
        <span className="num min-w-[64px] text-center text-sm font-semibold" aria-live="polite">Week {week}</span>
        <IconButton label="Next week" size="md" disabled={week >= sport.max_week} onClick={() => setWeek(week + 1)}>
          <ChevronRight className="size-4" aria-hidden />
        </IconButton>
      </div>
    </div>
  );
}

function ScoringPicker() {
  const { sport, leagues, scoring, setScoring } = useApp();
  const value = `${scoring.kind}:${scoring.value}`;
  return (
    <Select
      label="Scoring source"
      value={value}
      onChange={(e) => {
        const i = e.target.value.indexOf(":");
        setScoring({ kind: e.target.value.slice(0, i) as "preset" | "league", value: e.target.value.slice(i + 1) });
      }}
      className="w-full min-w-[150px] max-w-[240px] sm:w-[200px]"
    >
      <optgroup label="Scoring presets">
        {sport.scoring_presets.map((p) => <option key={p} value={`preset:${p}`}>{p}</option>)}
      </optgroup>
      {leagues.length > 0 && (
        <optgroup label="My leagues">
          {leagues.map((l) => <option key={l.key} value={`league:${l.key}`}>{l.name}</option>)}
        </optgroup>
      )}
    </Select>
  );
}

/** Phones: the league the pages show. Scoring presets live in the filter sheet; a preset in use shows as its own entry. */
function LeagueSelect({ className }: { className?: string }) {
  const { leagues, scoring, setScoring } = useApp();
  const value = scoring.kind === "league" ? scoring.value : "preset";
  return (
    <Select
      label="League"
      value={value}
      onChange={(e) => { if (e.target.value !== "preset") setScoring({ kind: "league", value: e.target.value }); }}
      className={className}
    >
      {scoring.kind === "preset" && <option value="preset">Scoring: {scoring.value}</option>}
      {leagues.map((l) => <option key={l.key} value={l.key}>{l.name}</option>)}
    </Select>
  );
}

function WeekSelect({ className }: { className?: string }) {
  const { week, sport, setWeek } = useApp();
  const weeks: number[] = [];
  for (let w = 1; w <= sport.max_week; w++) weeks.push(w);
  return (
    <Select label="Week" value={week} onChange={(e) => setWeek(Number(e.target.value))} className={className}>
      {weeks.map((w) => <option key={w} value={w}>Week {w}</option>)}
    </Select>
  );
}

/** Phones: season, scoring rules, refresh and theme in one bottom sheet, so the header stays a single row. */
function FilterSheet({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { sport, leagues, defaultLeague, season, setSeason, scoring, setScoring } = useApp();
  const refresh = useRefresh();
  const { theme, toggle } = useTheme();
  const ref = useRef<HTMLDivElement>(null);
  useDialogFocus(ref, open, onClose);
  if (!open) return null;
  const seasons: number[] = [];
  for (let y = sport.season; y >= sport.first_season; y--) seasons.push(y);
  const own = scoring.kind === "league" ? scoring.value : (defaultLeague ?? leagues[0])?.key;
  return (
    <div className="fixed inset-0 z-50 sm:hidden">
      <div className="absolute inset-0 bg-black/60" onClick={onClose} aria-hidden />
      <div ref={ref} role="dialog" aria-modal aria-label="Season and scoring" className="absolute inset-x-0 bottom-0 rounded-t-2xl border-t border-line-strong bg-surface p-4 pb-6 shadow-2xl">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-base font-semibold">Season and scoring</h2>
          <IconButton label="Close" onClick={onClose}><X className="size-5" aria-hidden /></IconButton>
        </div>
        <div className="space-y-3">
          <div>
            <span className="mb-1 block text-[12px] font-medium text-muted" aria-hidden>Season</span>
            <Select label="Season" value={season} onChange={(e) => setSeason(Number(e.target.value))} className="w-full">
              {seasons.map((y) => <option key={y} value={y}>{y}</option>)}
            </Select>
          </div>
          <div>
            <span className="mb-1 block text-[12px] font-medium text-muted" aria-hidden>Scoring rules</span>
            <Select
              label="Scoring rules"
              value={scoring.kind === "league" ? "league" : `preset:${scoring.value}`}
              onChange={(e) => {
                const v = e.target.value;
                if (v === "league") { if (own) setScoring({ kind: "league", value: own }); }
                else setScoring({ kind: "preset", value: v.slice("preset:".length) });
              }}
              className="w-full"
            >
              {own && <option value="league">My league&rsquo;s own rules</option>}
              {sport.scoring_presets.map((p) => <option key={p} value={`preset:${p}`}>{p}</option>)}
            </Select>
          </div>
          <div className="flex gap-2 pt-1">
            <Button className="flex-1" onClick={() => refresh.mutate()} disabled={refresh.isPending} icon={<RefreshCw className={cn("size-4", refresh.isPending && "animate-spin")} aria-hidden />}>
              {refresh.isPending ? "Refreshing" : "Refresh data"}
            </Button>
            <Button className="flex-1" onClick={toggle} icon={theme === "dark" ? <Sun className="size-4" aria-hidden /> : <Moon className="size-4" aria-hidden />}>
              {theme === "dark" ? "Light theme" : "Dark theme"}
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}

function ThemeAndRefresh() {
  const { theme, toggle } = useTheme();
  const refresh = useRefresh();
  return (
    <div className="flex items-center gap-1.5">
      <IconButton
        label={refresh.isPending ? "Refreshing" : "Refresh data"}
        variant="secondary"
        onClick={() => refresh.mutate()}
        disabled={refresh.isPending}
      >
        <RefreshCw className={cn("size-4", refresh.isPending && "animate-spin")} aria-hidden />
      </IconButton>
      <IconButton label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"} variant="secondary" onClick={toggle}>
        {theme === "dark" ? <Sun className="size-4" aria-hidden /> : <Moon className="size-4" aria-hidden />}
      </IconButton>
    </div>
  );
}

function Topbar({ onMenu }: { onMenu: () => void }) {
  const page = useCurrentPage();
  const { sport, season, scoring } = useApp();
  const showCtx = page?.context === "full";
  const [sheet, setSheet] = useState(false);
  const { pathname } = useLocation();
  useEffect(() => setSheet(false), [pathname]);
  const filtered = season !== sport.season || scoring.kind === "preset";
  return (
    <header className="sticky top-0 z-20 border-b border-line bg-bg/85 backdrop-blur supports-[backdrop-filter]:bg-bg/70">
      {/* Phone: one 56px row, league + week + a sheet for season and scoring. */}
      <div className="mx-auto flex h-14 max-w-[1500px] items-center gap-2 px-3 sm:hidden" data-phone-header>
        <IconButton label="Open navigation" onClick={onMenu}><Menu className="size-5" aria-hidden /></IconButton>
        {showCtx ? (
          <>
            <LeagueSelect className="min-w-0 flex-1" />
            <WeekSelect className="w-[104px] shrink-0" />
            <IconButton label={filtered ? "Season and scoring (changed from default)" : "Season and scoring"} variant="secondary" className="relative shrink-0" onClick={() => setSheet(true)}>
              <SlidersHorizontal className="size-4" aria-hidden />
              {filtered && <span className="absolute right-1 top-1 size-2 rounded-full bg-accent" aria-hidden />}
            </IconButton>
            <FilterSheet open={sheet} onClose={() => setSheet(false)} />
          </>
        ) : (
          <>
            <div className="mr-auto"><Brand /></div>
            <ThemeAndRefresh />
          </>
        )}
      </div>
      {/* Tablet and desktop: the full controls. */}
      <div className="mx-auto hidden max-w-[1500px] flex-wrap items-center gap-x-3 gap-y-2 px-6 py-2.5 sm:flex">
        <IconButton label="Open navigation" className="lg:hidden" onClick={onMenu}><Menu className="size-5" aria-hidden /></IconButton>
        <div className="mr-auto flex items-center gap-2 lg:hidden"><Brand /></div>
        <div className={cn("order-last flex w-full flex-wrap items-center gap-2 lg:order-none lg:mr-auto lg:w-auto", !showCtx && "hidden lg:flex")}>
          {showCtx && (
            <>
              <WeekStepper />
              <ScoringPicker />
            </>
          )}
        </div>
        <ThemeAndRefresh />
      </div>
    </header>
  );
}

export function Shell() {
  const [drawer, setDrawer] = useState(false);
  const { pathname } = useLocation();
  const { sport } = useApp();
  useEffect(() => setDrawer(false), [pathname]);
  const drawerRef = useRef<HTMLElement>(null);
  useDialogFocus(drawerRef, drawer, () => setDrawer(false));

  return (
    <InjuryProvider>
    <div className="min-h-full" data-sport={sport.id}>
      <aside className="fixed inset-y-0 left-0 z-30 hidden w-64 border-r border-line bg-surface lg:block" aria-label="Sidebar">
        <SidebarContent />
      </aside>

      {drawer && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div className="absolute inset-0 bg-black/60" onClick={() => setDrawer(false)} aria-hidden />
          <aside ref={drawerRef} className="absolute inset-y-0 left-0 w-72 max-w-[85vw] border-r border-line bg-surface shadow-2xl" role="dialog" aria-modal aria-label="Navigation">
            <IconButton label="Close navigation" className="absolute right-2 top-3" onClick={() => setDrawer(false)}>
              <X className="size-5" aria-hidden />
            </IconButton>
            <SidebarContent onNavigate={() => setDrawer(false)} />
          </aside>
        </div>
      )}

      <div className="lg:pl-64">
        <Topbar onMenu={() => setDrawer(true)} />
        <main className="mx-auto max-w-[1500px] px-3 py-5 sm:px-6 sm:py-7">
          <AlertBanner />
          <Suspense fallback={<CardSkeleton rows={6} />}>
            <Outlet />
          </Suspense>
        </main>
      </div>
    </div>
    </InjuryProvider>
  );
}
