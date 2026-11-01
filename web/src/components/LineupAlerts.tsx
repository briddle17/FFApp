import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { AlertTriangle, ArrowRight, Bell, BellOff, ChevronDown, ChevronUp, RefreshCw, UserPlus } from "lucide-react";
import { useApp } from "@/app/context";
import { useAlerts } from "@/app/hooks";
import type { LineupAlert } from "@/lib/types";
import { pts } from "@/lib/format";
import { cn } from "@/lib/cn";
import { Badge, Card } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { PositionChip } from "@/components/player";

const SEEN_KEY = "ffapp.alerts.notified";
const NOTIFY_KEY = "ffapp.alerts.notify";

const store = {
  get(k: string): string | null { try { return localStorage.getItem(k); } catch { return null; } },
  set(k: string, v: string) { try { localStorage.setItem(k, v); } catch { /* private mode: ignore */ } },
};

function kickoffText(min: number | null): string {
  if (min === null) return "";
  if (min < 0) return "kicked off";
  if (min < 60) return `kicks off in ${min} min`;
  if (min < 24 * 60) return `kicks off in ${Math.floor(min / 60)}h ${min % 60}m`;
  return `kicks off in ${Math.round(min / 60 / 24)} day${min >= 36 * 60 ? "s" : ""}`;
}

const tone = (a: LineupAlert) => (a.level === "out" ? "bad" : a.level === "doubtful" ? "warn" : "neutral") as "bad" | "warn" | "neutral";

/** One alert: who, why, when, and the swap. */
function AlertRow({ a }: { a: LineupAlert }) {
  const { sportHref } = useApp();
  const swap = a.bench ?? a.free_agent;
  return (
    <li className="flex flex-col gap-2 border-b border-line px-3 py-2.5 last:border-b-0 sm:flex-row sm:items-center">
      <div className="flex min-w-0 flex-1 items-center gap-2">
        <PositionChip position={a.player.position} className="shrink-0" />
        <div className="min-w-0 leading-tight">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="truncate text-[13px] font-semibold">{a.player.name}</span>
            <Badge tone={tone(a)} title={`Source: ${a.source}`}>{a.status}</Badge>
            <span className="text-[11px] text-subtle">{a.player.slot} · {a.league_name}</span>
          </div>
          <div className="mt-0.5 truncate text-[11px] text-muted" title={a.detail ?? undefined}>
            {kickoffText(a.minutes_to_kickoff)}{a.detail ? ` · ${a.detail}` : ""}
          </div>
        </div>
      </div>
      <div className="flex shrink-0 flex-wrap items-center gap-2 text-[12px]">
        {a.bench && (
          <span className="inline-flex items-center gap-1" title="Best eligible bench player whose game has not started">
            <ArrowRight className="size-3.5 text-good" aria-hidden />start <b>{a.bench.name}</b> <span className="num text-muted">{pts(a.bench.proj)}</span>
          </span>
        )}
        {a.free_agent && (
          <span className="inline-flex items-center gap-1" title="Best free agent at this slot whose game has not started">
            <UserPlus className="size-3.5 text-accent" aria-hidden />or add <b>{a.free_agent.name}</b> <span className="num text-muted">{pts(a.free_agent.proj)}</span>
          </span>
        )}
        {!swap && <span className="text-muted">No playable replacement on your bench</span>}
        <Link to={sportHref(`optimizer?lg=${encodeURIComponent(a.league_key)}`)}>
          <Button size="sm" variant="ghost">Optimizer<ArrowRight className="size-3.5" aria-hidden /></Button>
        </Link>
      </div>
    </li>
  );
}

/** Browser notifications for new out/doubtful alerts while any app tab is open. */
function useNotifications(alerts: LineupAlert[]) {
  const supported = typeof window !== "undefined" && "Notification" in window;
  const [enabled, setEnabled] = useState(() => supported && store.get(NOTIFY_KEY) === "1" && Notification.permission === "granted");
  const first = useRef(true);
  useEffect(() => {
    if (!enabled) return;
    const seen = new Set<string>(JSON.parse(store.get(SEEN_KEY) ?? "[]"));
    const fresh = alerts.filter((a) => a.level !== "questionable" && !seen.has(a.id));
    // Do not fire for everything already on screen the first time notifications are turned on.
    if (!first.current) {
      for (const a of fresh) {
        const swap = a.bench ? ` Start ${a.bench.name}?` : a.free_agent ? ` Add ${a.free_agent.name}?` : "";
        try { new Notification(`${a.player.name}: ${a.status}`, { body: `${a.league_name}, ${a.player.slot}, ${kickoffText(a.minutes_to_kickoff)}.${swap}`, tag: a.id }); } catch { /* ignore */ }
      }
    }
    first.current = false;
    for (const a of alerts) seen.add(a.id);
    store.set(SEEN_KEY, JSON.stringify([...seen].slice(-300)));
  }, [alerts, enabled]);
  const toggle = async () => {
    if (!supported) return;
    if (enabled) { setEnabled(false); store.set(NOTIFY_KEY, "0"); return; }
    const p = Notification.permission === "granted" ? "granted" : await Notification.requestPermission();
    const on = p === "granted";
    first.current = true;
    setEnabled(on);
    store.set(NOTIFY_KEY, on ? "1" : "0");
  };
  return { supported, enabled, toggle };
}

/** Banner across every page when a starter will not play. */
export function AlertBanner() {
  const q = useAlerts();
  const alerts = useMemo(() => q.data?.alerts ?? [], [q.data]);
  const urgent = alerts.filter((a) => a.level !== "questionable");
  const notify = useNotifications(alerts);
  const [open, setOpen] = useState(false);
  if (urgent.length === 0) return null;
  const lead = urgent[0];
  return (
    <div className="mb-4 overflow-hidden rounded-xl border border-bad/40 bg-bad-soft" role="alert">
      <div className="flex flex-wrap items-center gap-2 px-3 py-2 text-[13px]">
        <AlertTriangle className="size-4 shrink-0 text-bad" aria-hidden />
        <span className="min-w-0 flex-1">
          <b>{lead.player.name}</b> ({lead.status}) is in your {lead.league_name} lineup
          {lead.bench ? <> — start <b>{lead.bench.name}</b> instead</> : lead.free_agent ? <> — add <b>{lead.free_agent.name}</b></> : null}.
          {urgent.length > 1 && <span className="text-muted"> +{urgent.length - 1} more</span>}
        </span>
        {notify.supported && (
          <Button size="sm" variant="ghost" onClick={notify.toggle} title="Pop-up alerts while an app tab is open">
            {notify.enabled ? <BellOff className="size-3.5" aria-hidden /> : <Bell className="size-3.5" aria-hidden />}
            {notify.enabled ? "Mute" : "Notify me"}
          </Button>
        )}
        <Button size="sm" variant="ghost" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
          {open ? <ChevronUp className="size-3.5" aria-hidden /> : <ChevronDown className="size-3.5" aria-hidden />}{open ? "Hide" : "Details"}
        </Button>
      </div>
      {open && <ul className="border-t border-bad/30 bg-surface">{urgent.map((a) => <AlertRow key={a.id} a={a} />)}</ul>}
    </div>
  );
}

/** Full list (Dashboard): every alert, questionable heads-ups included. */
export function AlertList() {
  const q = useAlerts();
  const d = q.data;
  const alerts = d?.alerts ?? [];
  const notify = useNotifications(alerts);
  if (!d) return null;
  const checked = d.checked_at ? new Date(d.checked_at) : null;
  return (
    <Card padded={false} className="overflow-hidden">
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-3 py-2.5">
        <h3 className="text-[14px] font-semibold">Lineup alerts</h3>
        {alerts.length === 0
          ? <Badge tone="good">All starters active</Badge>
          : <Badge tone={alerts.some((a) => a.level !== "questionable") ? "bad" : "warn"}>{alerts.length}</Badge>}
        <span className="ml-auto text-[11px] text-subtle" title={`Checks every ${Math.round(d.interval / 60)} min${d.polling ? "" : " (background checker off: checks when you open the app)"}, every 5 min in the 2 hours before a kickoff`}>
          {checked ? `checked ${checked.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}` : ""}
        </span>
        <Button size="sm" variant="ghost" onClick={() => q.refetchFresh()} disabled={q.isFetching} title="Re-sync lineups and injury news now">
          <RefreshCw className={cn("size-3.5", q.isFetching && "animate-spin")} aria-hidden />Check now
        </Button>
        {notify.supported && (
          <Button size="sm" variant="ghost" onClick={notify.toggle}>
            {notify.enabled ? <BellOff className="size-3.5" aria-hidden /> : <Bell className="size-3.5" aria-hidden />}{notify.enabled ? "Mute" : "Notify me"}
          </Button>
        )}
      </div>
      {alerts.length === 0 ? (
        <p className="px-3 py-3 text-[12px] text-muted">No starter is out, doubtful or questionable in your saved leagues. Inactives come out about 90 minutes before each kickoff; this checks every 5 minutes then.</p>
      ) : (
        <ul>{alerts.map((a) => <AlertRow key={a.id} a={a} />)}</ul>
      )}
      {d.errors.length > 0 && <p className="border-t border-line px-3 py-2 text-[11px] text-warn">{d.errors.join(" · ")}</p>}
    </Card>
  );
}
