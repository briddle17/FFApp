import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { AlertTriangle } from "lucide-react";
import { useApp } from "@/app/context";
import { useInjury } from "@/app/injuries";
import { statusKey } from "@/lib/injury";
import { cn } from "@/lib/cn";
import { initials, pts, range as fmtRange } from "@/lib/format";
import { Badge } from "@/components/ui/Card";
import { InjuryChip, InjuryDetail, InjuryDot } from "@/components/injury";

/** Position colour pulled toward the text colour so labels in it reach 4.5:1 on their own tint in both themes. */
export const readable = (c: string) => `color-mix(in srgb, ${c} 38%, var(--fg))`;

/** Headshot with a coloured initials fallback (D/ST rows have no headshot; broken URLs fall back too). */
export function PlayerAvatar({ name, src, position, size = 36, className }: {
  name: string; src?: string | null; position?: string | null; size?: number; className?: string;
}) {
  const { color } = useApp();
  const [failed, setFailed] = useState(false);
  const c = color(position);
  const showImg = !!src && !failed;
  return (
    <span
      className={cn("relative inline-grid shrink-0 place-items-center overflow-hidden rounded-full font-bold", className)}
      style={{
        width: size, height: size, fontSize: Math.max(10, size * 0.34),
        background: `color-mix(in srgb, ${c} 18%, var(--surface-2))`,
        color: readable(c), boxShadow: `inset 0 0 0 1.5px color-mix(in srgb, ${c} 45%, transparent)`,
      }}
    >
      {showImg ? (
        <img
          src={src!} alt="" loading="lazy" decoding="async" onError={() => setFailed(true)}
          className="size-full object-cover object-top" referrerPolicy="no-referrer"
        />
      ) : position === "DST" ? (
        <span aria-hidden>{name.split(" ")[0].slice(0, 3)}</span>
      ) : (
        <span aria-hidden>{avatarText(name, position)}</span>
      )}
    </span>
  );
}

const POSITION_CODES = new Set(["QB", "RB", "WR", "TE", "K", "PK", "DST", "DEF", "PG", "SG", "SF", "PF", "C", "G", "F"]);
/** Initials, except where they would read as a position: Will Reichard is a kicker, not a "WR". Kickers show "K". */
function avatarText(name: string, position?: string | null): string {
  if (position === "K") return "K";
  const i = initials(name);
  return POSITION_CODES.has(i) && i !== position ? i.slice(0, 1) : i;
}

export function PositionChip({ position, className }: { position: string | null | undefined; className?: string }) {
  const { color } = useApp();
  if (!position) return null;
  const c = color(position);
  // Pull the text colour toward the page's text colour so every position reads at 4.5:1 in both themes (both sports).
  const text = readable(c);
  return (
    <span
      className={cn("inline-flex min-w-[34px] items-center justify-center rounded-md px-1.5 py-0.5 text-[11px] font-bold leading-tight tracking-wide", className)}
      style={{ color: text, background: `color-mix(in srgb, ${c} 16%, transparent)` }}
    >
      {position}
    </span>
  );
}

const INJURY_TONE: Record<string, "bad" | "warn" | "neutral"> = {
  Out: "bad", IR: "bad", Doubtful: "bad", Inactive: "bad", Suspended: "bad", PUP: "bad",
  Questionable: "warn", DNP: "warn", Limited: "warn",
  BYE: "neutral",
};

export function InjuryTag({ status, className }: { status: string | null | undefined; className?: string }) {
  if (!status) return null;
  const label = status === "not on NFL roster" ? "No roster" : status === "unknown id" ? "Unknown" : status;
  return (
    <Badge tone={INJURY_TONE[status] ?? "warn"} className={className} title={`Status: ${status}`}>
      {status !== "BYE" && <AlertTriangle className="size-3" aria-hidden />}
      {label}
    </Badge>
  );
}

/** Avatar + name (linked to player detail) + secondary line. */
export function PlayerCell({ id, name, headshot, position, team, opp, injury, sub, size = 34, injuryDetail }: {
  id?: string | null; name: string; headshot?: string | null; position?: string | null; team?: string | null;
  opp?: string | null; injury?: string | null; sub?: ReactNode; size?: number;
  /** Football: also show the practice line, chance to play and latest news under the name. */
  injuryDetail?: boolean;
}) {
  const { sportHref } = useApp();
  const info = useInjury(id);
  const empty = name === "(empty)";
  const nameEl = id && !empty ? (
    <Link to={sportHref(`players/${encodeURIComponent(id)}`)} className="truncate font-semibold hover:text-accent hover:underline" onClick={(e) => e.stopPropagation()}>
      {name}
    </Link>
  ) : (
    <span className={cn("truncate font-semibold", empty && "font-normal italic text-bad")}>{name}</span>
  );
  return (
    <div className="flex min-w-0 items-center gap-2.5">
      {!empty && <PlayerAvatar name={name} src={headshot} position={position} size={size} />}
      <div className="min-w-0 leading-tight">
        <div className="flex min-w-0 items-center gap-1.5">
          {nameEl}
          {info && statusKey(info) ? <InjuryChip info={info} className="shrink-0" /> : <InjuryTag status={injury} className="shrink-0" />}
          <InjuryDot id={id} />
        </div>
        <div className="mt-0.5 flex items-center gap-1.5 text-[12px] text-muted">
          {sub ?? (
            <>
              {position && <span className="font-semibold" style={{ color: undefined }}>{position}</span>}
              {team && <span>{team}</span>}
              {opp && <span className="text-subtle">{opp === "BYE" ? "BYE" : `vs ${opp}`}</span>}
            </>
          )}
        </div>
        {injuryDetail && info && <InjuryDetail info={info} compact className="mt-0.5" />}
      </div>
    </div>
  );
}

/**
 * Likely-range (P10-P90) bar with the projection marker, plus an actual-score dot once the game is locked.
 * `max` is the scale's upper bound so rows in the same table are comparable.
 */
export function RangeBar({ p10, p90, proj, actual, max, position, labels = false, className }: {
  p10: number | null; p90: number | null; proj: number | null; actual?: number | null; max: number;
  position?: string | null; labels?: boolean; className?: string;
}) {
  const { color, sport } = useApp();
  const nba = sport.id === "nba";
  if (p10 === null || p90 === null || proj === null || !max) return <span className="text-subtle">{nba ? "—" : "–"}</span>;
  const c = color(position);
  const x = (v: number) => `${Math.min(100, Math.max(0, (v / max) * 100))}%`;
  const hasActual = actual !== null && actual !== undefined;
  const title = `Likely range: ${fmtRange(p10, p90)}  |  Projection ${pts(proj)}${hasActual ? `  |  Actual ${pts(actual)}` : ""}`;
  return (
    <div className={cn("flex items-center gap-2", className)} title={title} role="img" aria-label={title}>
      <div className="relative h-5 min-w-[72px] flex-1">
        <div className="absolute inset-x-0 top-1/2 h-[3px] -translate-y-1/2 rounded-full bg-surface-3" />
        <div
          className="absolute top-1/2 h-2 -translate-y-1/2 rounded-full"
          style={{ left: x(p10), width: `calc(${x(p90)} - ${x(p10)})`, background: `color-mix(in srgb, ${c} 45%, transparent)`, boxShadow: `inset 0 0 0 1px color-mix(in srgb, ${c} 70%, transparent)` }}
        />
        <div className="absolute top-1/2 h-4 w-[3px] -translate-x-1/2 -translate-y-1/2 rounded-full bg-fg" style={{ left: x(proj) }} />
        {hasActual && (
          <div
            className="absolute top-1/2 size-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-surface bg-accent ring-1 ring-accent"
            style={{ left: x(actual!) }}
          />
        )}
      </div>
      {labels && <span className="num w-[58px] shrink-0 text-right text-[11px] text-subtle">{`${Math.round(p10)}–${Math.round(p90)}`}</span>}
    </div>
  );
}
