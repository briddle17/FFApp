import { useState } from "react";
import { Check, ChevronDown, Settings2 } from "lucide-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useLeagueFormat } from "@/app/hooks";
import { api } from "@/lib/api";
import { FORMAT_WORDS, formatChip, plainEvidence, plainNote } from "@/lib/nba";
import type { LeagueSetting, NbaFormatBody, NbaFormatResponse } from "@/lib/types";
import { cn } from "@/lib/cn";
import { Badge } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { FormatBadge, RadioRow } from "@/components/nbaformat";

// The league's format on the Leagues page: the chip, how we know, and (Sleeper leagues) a manual override.

type Choice = "auto" | "lockin" | "categories" | "bestball";
const CHOICES: { id: Choice; label: string; blurb: string }[] = [
  { id: "auto", label: "Detect it", blurb: "Use what Sleeper's settings say." },
  { id: "lockin", label: "Weekly lock-in", blurb: FORMAT_WORDS.lockin },
  { id: "categories", label: "H2H categories", blurb: FORMAT_WORDS.categories },
  { id: "bestball", label: "Best ball", blurb: FORMAT_WORDS.bestball },
];

function currentChoice(f: NbaFormatResponse): Choice {
  const o = f.override?.format;
  return o === "lockin" || o === "categories" || o === "bestball" ? o : "auto";
}

function ChangeFormat({ l, f, onDone }: { l: LeagueSetting; f: NbaFormatResponse; onDone: () => void }) {
  const qc = useQueryClient();
  const [choice, setChoice] = useState<Choice>(currentChoice(f));
  const [cats, setCats] = useState<"9cat" | "8cat">(f.override?.categories === "8cat" ? "8cat" : "9cat");
  const [period, setPeriod] = useState<"week" | "day">(f.override?.period === "day" ? "day" : "week");
  const save = useMutation({
    mutationFn: (body: NbaFormatBody) => api.nbaSetFormat(l.key, body),
    onSuccess: (data) => {
      qc.setQueryData(["nba-format", l.key], data);
      // Everything computed under the old format is stale now.
      void qc.invalidateQueries({ predicate: (q) => /^(nba-|cats-|bb-|points-)/.test(String(q.queryKey[0])) && q.queryKey[0] !== "nba-format" });
      onDone();
    },
  });
  const submit = () => save.mutate(
    choice === "auto" ? { format: null }
      : choice === "categories" ? { format: "categories", categories: cats }
        : choice === "bestball" ? { format: "bestball", period }
          : { format: "lockin" },
  );
  const name = `format-${l.key}`;
  return (
    <div className="mt-3 rounded-xl border border-line bg-surface-2 p-3" data-testid="change-format">
      <p className="mb-3 text-[13px] text-muted">
        Sleeper itself has no categories or best-ball format for basketball: every Sleeper league is weekly lock-in. Change this only if you play another format by a rule
        outside Sleeper, for example a group that agrees to score by categories. It tells this app how to read the league, and changes nothing in Sleeper.
      </p>
      <fieldset>
        <legend className="mb-1 text-[12px] font-medium text-muted">League format</legend>
        <div className="space-y-1.5">
          {CHOICES.map((c) => (
            <RadioRow key={c.id} name={name} value={c.id} checked={choice === c.id} onChange={() => setChoice(c.id)}>
              <span className="block text-[13px] font-semibold">{c.label}</span><span className="block text-[13px] text-muted">{c.blurb}</span>
            </RadioRow>
          ))}
        </div>
      </fieldset>
      {choice === "categories" && (
        <div className="mt-3 flex flex-wrap items-center gap-2" role="group" aria-label="Which categories">
          <span className="text-[12px] text-muted">Categories</span>
          {(["9cat", "8cat"] as const).map((x) => (
            <button key={x} type="button" aria-pressed={cats === x} onClick={() => setCats(x)}
              className={cn("min-h-11 cursor-pointer rounded-lg border px-3 text-[13px] font-medium", cats === x ? "border-accent bg-accent-soft text-accent" : "border-line-strong text-muted")}>
              {x === "9cat" ? "9 categories" : "8 categories (no turnovers)"}
            </button>
          ))}
        </div>
      )}
      {choice === "bestball" && (
        <div className="mt-3 flex flex-wrap items-center gap-2" role="group" aria-label="How often the best lineup is taken">
          <span className="text-[12px] text-muted">The best lineup is taken</span>
          {(["week", "day"] as const).map((x) => (
            <button key={x} type="button" aria-pressed={period === x} onClick={() => setPeriod(x)}
              className={cn("min-h-11 cursor-pointer rounded-lg border px-3 text-[13px] font-medium", period === x ? "border-accent bg-accent-soft text-accent" : "border-line-strong text-muted")}>
              {x === "week" ? "For the whole week" : "Every day"}
            </button>
          ))}
        </div>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <Button variant="primary" loading={save.isPending} onClick={submit}>Save format</Button>
        <Button variant="ghost" onClick={onDone}>Cancel</Button>
      </div>
      {save.isError && <p className="mt-2 text-[13px] text-bad" role="alert">{(save.error as Error).message}</p>}
    </div>
  );
}

/** Chip + how-we-know + (Sleeper) the "Change format" control for one saved basketball league. */
export function LeagueFormatLine({ l }: { l: LeagueSetting }) {
  const q = useLeagueFormat(l.key);
  const [editing, setEditing] = useState(false);
  const f = q.data;
  const canChange = l.platform === "sleeper";
  return (
    <div className="mt-2 w-full" data-testid="format-line">
      <div className="flex flex-wrap items-center gap-2">
        {q.isLoading && <Badge>Checking format…</Badge>}
        {q.isError && <Badge tone="warn" title="We couldn't read the format, so the league is treated as weekly lock-in.">{formatChip(null)} (assumed)</Badge>}
        {f && <FormatBadge format={f} />}
        {f && !f.verified && <Badge tone="warn" title="Nothing in the league settings confirmed this, so it is our best guess.">Best guess</Badge>}
        {f && f.verified && f.source === "saved override" && <Badge tone="good"><Check className="size-3" aria-hidden />Set by you</Badge>}
        {canChange && f && (
          <button type="button" aria-expanded={editing} onClick={() => setEditing((v) => !v)}
            className="inline-flex min-h-11 cursor-pointer items-center gap-1.5 rounded-lg px-1 text-[13px] font-medium text-accent hover:underline lg:min-h-8">
            <Settings2 className="size-4" aria-hidden />Change format<ChevronDown className={cn("size-4", editing && "rotate-180")} aria-hidden />
          </button>
        )}
      </div>
      {f && (
        <details className="mt-0.5 text-[12px] text-muted">
          <summary className="flex min-h-11 cursor-pointer select-none items-center font-medium lg:min-h-8">How we know</summary>
          <ul className="mb-1 list-disc space-y-1 pl-5">
            {f.evidence.map((e, i) => <li key={i}>{plainEvidence(e)}</li>)}
            {f.format === "roto" && <li>{FORMAT_WORDS.roto}</li>}
            {f.notes.map((n, i) => <li key={`n${i}`}>{plainNote(n)}</li>)}
          </ul>
        </details>
      )}
      {editing && f && <ChangeFormat l={l} f={f} onDone={() => setEditing(false)} />}
    </div>
  );
}
