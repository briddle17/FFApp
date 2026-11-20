import { useEffect, useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, KeyRound, Link2, Search, Star, Trash2, UserRound } from "lucide-react";
import { api } from "@/lib/api";
import { useApp } from "@/app/context";
import type { LeagueIn, Settings } from "@/lib/types";
import { useTitle } from "@/lib/useTitle";
import { cn } from "@/lib/cn";
import { Badge, Card, SectionTitle } from "@/components/ui/Card";
import { Button, IconButton } from "@/components/ui/Button";
import { Field, Segmented, TextInput } from "@/components/ui/Form";
import { EmptyState, ErrorState } from "@/components/ui/States";
import { PageHeader } from "@/components/ui/PageHeader";
import { LeagueFormatLine } from "@/components/LeagueFormat";
import { EspnNbaAdd } from "@/components/EspnNbaAdd";

const PLATFORM: Record<string, string> = { sleeper: "Sleeper", espn: "ESPN" };

function useSettingsMutation<T>(fn: (v: T) => Promise<Settings>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (s) => {
      qc.setQueryData(["settings"], s);
      // Anything league-derived is stale now.
      void qc.invalidateQueries({ predicate: (q) => ["today", "receipts", "league", "optimizer", "nba-format"].includes(String(q.queryKey[0])) || /^(nba-|cats-|bb-|points-)/.test(String(q.queryKey[0])) });
    },
  });
}

function SavedLeagues() {
  const { settings, sport } = useApp();
  const [confirm, setConfirm] = useState<string | null>(null);
  const setDefault = useSettingsMutation((key: string) => api.patchSettings({ default: key }));
  const remove = useSettingsMutation((key: string) => api.deleteLeague(key));
  const leagues = settings.leagues;
  const err = setDefault.error ?? remove.error;

  return (
    <Card>
      <SectionTitle title="Saved leagues" hint={leagues.length ? "The starred league is used by default for scoring and the optimizer." : undefined} />
      {leagues.length === 0 ? (
        <EmptyState title="No leagues saved" icon={<Link2 className="size-5" aria-hidden />} className="border-0 bg-transparent py-8 shadow-none">
          Add a Sleeper or ESPN league below. {sport.name} leagues power Today, matchups and the optimizer.
        </EmptyState>
      ) : (
        <ul className="divide-y divide-line">
          {leagues.map((l) => {
            const isDefault = settings.default === l.key;
            return (
              <li key={l.key} className="flex flex-wrap items-center gap-3 py-3">
                <IconButton
                  label={isDefault ? `${l.name} is the default league` : `Make ${l.name} the default league`}
                  onClick={() => !isDefault && setDefault.mutate(l.key)}
                  className={cn(isDefault && "text-warn hover:text-warn")}
                  aria-pressed={isDefault}
                >
                  <Star className={cn("size-[18px]", isDefault && "fill-current")} aria-hidden />
                </IconButton>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="truncate text-sm font-semibold">{l.name}</span>
                    <Badge tone={l.platform === "espn" ? "bad" : "accent"}>{PLATFORM[l.platform] ?? l.platform}</Badge>
                    {isDefault && <Badge tone="warn">Default</Badge>}
                    {l.has_credentials && <Badge tone="good"><KeyRound className="size-3" aria-hidden />Private access</Badge>}
                  </div>
                  <div className="num mt-0.5 truncate text-[12px] text-subtle">ID {l.league_id} &middot; {l.sport.toUpperCase()}</div>
                </div>
                {confirm === l.key ? (
                  <div className="flex items-center gap-2">
                    <span className="text-[13px] text-muted">Remove?</span>
                    <Button variant="danger" size="sm" loading={remove.isPending} onClick={() => remove.mutate(l.key, { onSettled: () => setConfirm(null) })}>Remove</Button>
                    <Button variant="ghost" size="sm" onClick={() => setConfirm(null)}>Cancel</Button>
                  </div>
                ) : (
                  <IconButton label={`Remove ${l.name}`} onClick={() => setConfirm(l.key)} className="hover:text-bad"><Trash2 className="size-4" aria-hidden /></IconButton>
                )}
                {l.sport === "nba" && <LeagueFormatLine l={l} />}
              </li>
            );
          })}
        </ul>
      )}
      {err && <p className="mt-3 text-[13px] text-bad" role="alert">{(err as Error).message}</p>}
    </Card>
  );
}

function SleeperAdd() {
  const { settings, sport } = useApp();
  const [username, setUsername] = useState(settings.sleeper_username ?? "");
  const [lookupName, setLookupName] = useState<string | null>(null);
  useEffect(() => { if (settings.sleeper_username && !username) setUsername(settings.sleeper_username); }, [settings.sleeper_username]); // eslint-disable-line react-hooks/exhaustive-deps

  const lookup = useQuery({
    queryKey: ["lookup", sport.id, lookupName],
    queryFn: () => api.lookup(sport.id, lookupName!),
    enabled: !!lookupName,
    retry: false,
    staleTime: 60_000,
  });
  const add = useSettingsMutation((l: { league_id: string; name: string }) =>
    api.addLeague({ platform: "sleeper", league_id: l.league_id, name: l.name, sport: sport.id }));
  const qc = useQueryClient();
  const saveName = useSettingsMutation((u: string) => api.patchSettings({ sleeper_username: u }));

  function submit(e: FormEvent) {
    e.preventDefault();
    const u = username.trim();
    if (!u) return;
    setLookupName(u);
    if (u !== settings.sleeper_username) saveName.mutate(u);
  }

  return (
    <Card>
      <SectionTitle title={`Add a Sleeper ${sport.name.toLowerCase()} league`} hint={`Public API, no password needed. Your username also identifies which team is yours. Leagues are saved as ${sport.name.toLowerCase()} leagues; use the sport toggle above to add another kind.`} />
      <form onSubmit={submit} className="flex flex-wrap items-end gap-2">
        <Field label="Sleeper username" className="min-w-0 flex-1 basis-56">
          <TextInput label="Sleeper username" icon={<UserRound className="size-4" aria-hidden />} value={username} onChange={(e) => setUsername(e.target.value)} placeholder="e.g. Briddle17" autoComplete="off" />
        </Field>
        <Button type="submit" variant="primary" icon={<Search className="size-4" aria-hidden />} loading={lookup.isFetching} disabled={!username.trim()}>Find leagues</Button>
      </form>
      {lookup.isError && <p className="mt-3 text-[13px] text-bad" role="alert">{(lookup.error as Error).message}</p>}
      {lookup.data && (
        <ul className="mt-4 divide-y divide-line rounded-xl border border-line">
          {lookup.data.length === 0 && <li className="p-4 text-[13px] text-muted">No leagues found for this season.</li>}
          {lookup.data.map((l) => {
            const isSaved = l.saved || settings.leagues.some((s) => s.key === `sleeper:${l.league_id}`);
            return (
              <li key={l.league_id} className="flex flex-wrap items-center gap-3 p-3">
                <div className="min-w-0 flex-1">
                  <div className="truncate text-sm font-semibold">{l.name}</div>
                  <div className="num text-[12px] text-subtle">ID {l.league_id}</div>
                </div>
                {isSaved ? (
                  <Badge tone="good"><Check className="size-3" aria-hidden />Saved</Badge>
                ) : (
                  <Button size="sm" variant="primary" loading={add.isPending && add.variables?.league_id === l.league_id}
                    onClick={() => add.mutate({ league_id: l.league_id, name: l.name }, { onSuccess: () => void qc.invalidateQueries({ queryKey: ["lookup"] }) })}>
                    Save league
                  </Button>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {add.isError && <p className="mt-3 text-[13px] text-bad" role="alert">{(add.error as Error).message}</p>}
    </Card>
  );
}

function EspnAdd() {
  const { sport } = useApp();
  const [form, setForm] = useState({ league_id: "", name: "", espn_s2: "", swid: "" });
  const [done, setDone] = useState(false);
  const add = useSettingsMutation((body: LeagueIn) => api.addLeague(body));
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => { setDone(false); setForm((f) => ({ ...f, [k]: e.target.value })); };
  const needBoth = (!!form.espn_s2.trim()) !== (!!form.swid.trim());

  function submit(e: FormEvent) {
    e.preventDefault();
    if (!form.league_id.trim() || needBoth) return;
    add.mutate(
      {
        platform: "espn", league_id: form.league_id.trim(), name: form.name.trim() || undefined, sport: sport.id,
        espn_s2: form.espn_s2.trim() || undefined, swid: form.swid.trim() || undefined,
      },
      { onSuccess: () => { setDone(true); setForm({ league_id: "", name: "", espn_s2: "", swid: "" }); } },
    );
  }

  return (
    <Card>
      <SectionTitle title="Add an ESPN league" hint="Public leagues need only the league ID. Private leagues also need two cookies from a logged-in browser." />
      <form onSubmit={submit} className="grid gap-3 sm:grid-cols-2">
        <Field label="League ID"><TextInput label="ESPN league ID" value={form.league_id} onChange={set("league_id")} inputMode="numeric" placeholder="e.g. 123456" required /></Field>
        <Field label="Display name (optional)"><TextInput label="Display name" value={form.name} onChange={set("name")} placeholder="My ESPN league" /></Field>
        <Field label="espn_s2 cookie (private leagues)"><TextInput label="espn_s2 cookie" type="password" value={form.espn_s2} onChange={set("espn_s2")} autoComplete="off" placeholder="Optional" /></Field>
        <Field label="SWID cookie (private leagues)"><TextInput label="SWID cookie" type="password" value={form.swid} onChange={set("swid")} autoComplete="off" placeholder="{XXXXXXXX-...}" /></Field>
        <p className="flex items-start gap-2 text-[12px] text-subtle sm:col-span-2">
          <KeyRound className="mt-0.5 size-3.5 shrink-0" aria-hidden />
          If provided, the cookies are remembered in <code className="rounded bg-surface-3 px-1">user_settings.json</code> on this computer only and are used solely to read your league from ESPN.
          Provide both cookies or neither.
        </p>
        <div className="flex items-center gap-3 sm:col-span-2">
          <Button type="submit" variant="primary" loading={add.isPending} disabled={!form.league_id.trim() || needBoth}>Save ESPN league</Button>
          {needBoth && <span className="text-[12px] text-warn">Enter both espn_s2 and SWID.</span>}
          {done && <span className="inline-flex items-center gap-1 text-[13px] text-good"><Check className="size-4" aria-hidden />League saved</span>}
        </div>
      </form>
      {add.isError && <p className="mt-3 text-[13px] text-bad" role="alert">{(add.error as Error).message}</p>}
    </Card>
  );
}

export default function Leagues() {
  useTitle("Leagues");
  const { settings, sport, sports } = useApp();
  const [, setParams] = useSearchParams();
  const [pick, setTab] = useState<"sleeper" | "espn">("sleeper");
  // Both sports can add Sleeper or ESPN leagues; ESPN basketball has its own lookup (it detects the league's format).
  const tab = pick;
  const q = useQuery({ queryKey: ["settings"], queryFn: api.settings });
  return (
    <div className="fade-in">
      <PageHeader
        icon={<Link2 className="size-5" aria-hidden />}
        title="Leagues"
        description="Connect the leagues you play in. Scoring rules and rosters sync automatically."
        meta={settings.sleeper_username ? <Badge><UserRound className="size-3" aria-hidden />Sleeper: {settings.sleeper_username}</Badge> : undefined}
      />
      {sports.length > 1 && (
        <div className="mb-4 flex flex-wrap items-center gap-2">
          <span className="text-[13px] text-muted">Adding leagues for</span>
          <Segmented
            label="Sport"
            value={sport.id}
            onChange={(id) => {
              try { localStorage.setItem("ff.sport", id); } catch { /* storage unavailable */ }
              setParams((p) => { const n = new URLSearchParams(p); n.set("sport", id); return n; }, { replace: true });
            }}
            options={sports.map((s) => ({ value: s.id, label: s.name }))}
          />
        </div>
      )}
      {q.isError && <ErrorState error={q.error} onRetry={() => q.refetch()} />}
      <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)]">
        <SavedLeagues />
        <div className="space-y-3">
          <Segmented label="Platform" value={tab} onChange={setTab} options={[{ value: "sleeper", label: "Sleeper" }, { value: "espn", label: "ESPN" }]} />
          {tab === "sleeper" ? <SleeperAdd /> : sport.id === "nba" ? <EspnNbaAdd /> : <EspnAdd />}
        </div>
      </div>
    </div>
  );
}
