import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { Check, KeyRound, Search } from "lucide-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ApiError, api } from "@/lib/api";
import { useApp } from "@/app/context";
import { FORMAT_WORDS, plainEvidence, plainNote } from "@/lib/nba";
import type { EspnLookupResponse, Settings } from "@/lib/types";
import { Badge, Card, SectionTitle } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Field, TextInput } from "@/components/ui/Form";
import { FormatBadge, RadioRow } from "@/components/nbaformat";

// Add an ESPN basketball league: look it up by id (so we can show the format we detected and why), pick your team, save.
// The two cookies are only for private leagues. They go to the app's own server in a request body, are not kept in any
// query cache, and are never printed.

export function EspnNbaAdd() {
  const { href } = useApp();
  const qc = useQueryClient();
  const [id, setId] = useState("");
  const [s2, setS2] = useState("");
  const [swid, setSwid] = useState("");
  const [team, setTeam] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const needBoth = (!!s2.trim()) !== (!!swid.trim());

  const lookup = useMutation({
    mutationFn: () => api.espnLookup(id.trim(), s2.trim() || undefined, swid.trim() || undefined),
    onSuccess: (r) => { setTeam(r.teams.find((t) => t.mine)?.team_id ?? null); setSaved(null); },
  });
  const add = useMutation({
    mutationFn: (r: EspnLookupResponse) =>
      api.addLeague({ platform: "espn", league_id: r.league_id, name: r.name, sport: "nba", team_id: team ?? undefined, espn_s2: s2.trim() || undefined, swid: swid.trim() || undefined }),
    onSuccess: (s: Settings, r) => {
      qc.setQueryData(["settings"], s);
      setSaved(`espn:${r.league_id}`);
      setS2(""); setSwid("");
      void qc.invalidateQueries({ queryKey: ["lookup"] });
    },
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    if (!id.trim() || needBoth) return;
    setSaved(null);
    lookup.mutate();
  }
  const r = lookup.data;
  const err = lookup.error as Error | null;
  const status = err instanceof ApiError ? err.status : null;

  return (
    <Card>
      <SectionTitle title="Add an ESPN basketball league" hint="Public leagues need only the league ID. ESPN has the formats Sleeper lacks: head-to-head categories and head-to-head points." />
      <form onSubmit={submit} className="grid gap-3 sm:grid-cols-2">
        <Field label="League ID" hint="The number after leagueId= in the address of your league on ESPN.">
          <TextInput label="ESPN league ID" value={id} onChange={(e) => { setId(e.target.value); lookup.reset(); }} inputMode="numeric" placeholder="e.g. 238228" required />
        </Field>
        <div className="hidden sm:block" />
        <details className="rounded-lg border border-line bg-surface-2 px-3 py-1 sm:col-span-2" data-testid="espn-cookies">
          <summary className="flex min-h-11 cursor-pointer select-none items-center gap-2 text-[13px] font-medium"><KeyRound className="size-4" aria-hidden />Private league? Add your ESPN cookies</summary>
          <div className="grid gap-3 pb-3 sm:grid-cols-2">
            <p className="text-[12px] text-muted sm:col-span-2">
              A private league needs two values from your browser that prove you can see it. On fantasy.espn.com while logged in, open your browser's developer tools
              (F12), go to Application (Chrome) or Storage (Firefox), then Cookies, and copy the values of <code className="rounded bg-surface-3 px-1">espn_s2</code> and{" "}
              <code className="rounded bg-surface-3 px-1">SWID</code>. SWID includes the curly braces. They expire after a while, so you may need to repeat this.
              They are kept in <code className="rounded bg-surface-3 px-1">user_settings.json</code> on this computer, used only to read your league from ESPN, and never shown or logged.
              Enter both or neither.
            </p>
            <Field label="espn_s2 cookie"><TextInput label="espn_s2 cookie" type="password" value={s2} onChange={(e) => setS2(e.target.value)} autoComplete="off" placeholder="Long text" /></Field>
            <Field label="SWID cookie"><TextInput label="SWID cookie" type="password" value={swid} onChange={(e) => setSwid(e.target.value)} autoComplete="off" placeholder="{XXXXXXXX-XXXX-...}" /></Field>
          </div>
        </details>
        <div className="flex flex-wrap items-center gap-3 sm:col-span-2">
          <Button type="submit" variant="primary" icon={<Search className="size-4" aria-hidden />} loading={lookup.isPending} disabled={!id.trim() || needBoth}>Look up league</Button>
          {needBoth && <span className="text-[12px] text-warn">Enter both espn_s2 and SWID.</span>}
        </div>
      </form>

      {lookup.isError && (
        <p className="mt-3 text-[13px] text-bad" role="alert" data-testid="espn-error">
          {status === 403 ? "This league is private. Add your two ESPN cookies above and look it up again." : status === 404 ? "ESPN has no basketball league with that ID this season. Check the number." : status === 502 ? "Couldn't reach ESPN right now. Try again in a few minutes." : err?.message}
        </p>
      )}

      {r && (
        <div className="mt-4 space-y-4 border-t border-line pt-4" data-testid="espn-found">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-base font-semibold">{r.name}</h3>
              <Badge>{r.season - 1}&ndash;{String(r.season).slice(2)} season</Badge>
              <Badge>{r.size} teams</Badge>
              {r.saved && <Badge tone="good"><Check className="size-3" aria-hidden />Already saved</Badge>}
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <span className="text-[12px] text-muted">We detected</span>
              <FormatBadge format={r.format} />
              <Badge>{r.lineups === "daily" ? "Lineup changes every day" : "One lineup per week"}</Badge>
            </div>
            <p className="mt-1 text-[13px]">{FORMAT_WORDS[r.format.format]}</p>
            <ul className="mt-1 list-disc space-y-1 pl-5 text-[12px] text-muted" aria-label="How we know the format">
              {r.format.evidence.map((e, i) => <li key={i}>{plainEvidence(e)}</li>)}
              {r.format.notes.map((n, i) => <li key={`n${i}`}>{plainNote(n)}</li>)}
              {r.format.unknown_categories.length > 0 && <li>Categories we can't use yet and will ignore: {r.format.unknown_categories.join(", ")}.</li>}
            </ul>
            {r.format.format === "roto" && <p className="mt-2 text-[13px] text-warn">Rotisserie isn't supported yet. You can still save the league and use the projections.</p>}
            {!r.drafted && <p className="mt-2 text-[13px] text-warn">This league hasn't drafted yet, so there are no rosters to analyse until it does.</p>}
          </div>

          <fieldset>
            <legend className="mb-1 text-[13px] font-medium">Which team is yours?</legend>
            <p className="mb-2 text-[12px] text-muted">{r.teams.some((t) => t.mine) ? "We matched your team from your cookies." : "A public league can't tell us, so pick yours."}</p>
            <div className="grid gap-1.5 sm:grid-cols-2">
              {r.teams.map((t) => (
                <RadioRow key={t.team_id} name="espn-team" value={t.team_id} checked={team === t.team_id} onChange={() => setTeam(t.team_id)}>
                  <span className="flex items-center gap-3">
                    <span className="min-w-0 flex-1 text-[13px]"><span className="block truncate font-semibold">{t.name}</span><span className="block truncate text-[12px] text-muted">{t.owner ?? "No owner"}</span></span>
                    <span className="num text-[12px] text-muted">{t.wins}-{t.losses}{t.ties ? `-${t.ties}` : ""}</span>
                  </span>
                </RadioRow>
              ))}
            </div>
          </fieldset>

          <div className="flex flex-wrap items-center gap-3">
            <Button variant="primary" loading={add.isPending} disabled={!team || r.saved} onClick={() => add.mutate(r)}>Save this league</Button>
            {!team && !r.saved && <span className="text-[12px] text-muted">Pick your team first.</span>}
            {saved && (
              <span className="inline-flex items-center gap-2 text-[13px] text-good" role="status">
                <Check className="size-4" aria-hidden />League saved.
                <Link to={href("/nba", { league: saved })} className="font-medium text-accent underline">Open it</Link>
              </span>
            )}
          </div>
          {add.isError && <p className="text-[13px] text-bad" role="alert">{(add.error as Error).message}</p>}
        </div>
      )}
    </Card>
  );
}
