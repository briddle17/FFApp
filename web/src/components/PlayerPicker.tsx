import { useId, useMemo, useRef, useState } from "react";
import { Plus } from "lucide-react";
import type { PlayerRow } from "@/lib/types";
import { pts } from "@/lib/format";
import { SearchInput } from "@/components/ui/Form";
import { PlayerAvatar, PositionChip, InjuryTag } from "./player";

/** Type-ahead player search. Calls onPick with the chosen player; hides players already in `exclude`. */
export function PlayerPicker({ players, exclude, onPick, label, placeholder = "Add a player" }: {
  players: PlayerRow[]; exclude: Set<string>; onPick: (p: PlayerRow) => void; label: string; placeholder?: string;
}) {
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const listId = useId();
  const [active, setActive] = useState(0);
  const results = useMemo(() => {
    const s = q.trim().toLowerCase();
    return players
      .filter((p) => !exclude.has(p.player_id) && p.proj > 0 && (!s || p.name.toLowerCase().includes(s) || (p.team ?? "").toLowerCase() === s))
      .sort((a, b) => b.proj - a.proj)
      .slice(0, 8);
  }, [players, exclude, q]);
  const pick = (p: PlayerRow) => { onPick(p); setQ(""); setActive(0); };
  const optId = (i: number) => `${listId}-opt-${i}`;
  const showList = open && results.length > 0;

  return (
    <div
      ref={wrap}
      className="relative"
      onBlur={(e) => { if (!wrap.current?.contains(e.relatedTarget as Node)) setOpen(false); }}
      onKeyDown={(e) => {
        if (e.key === "Escape") setOpen(false);
        else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
          // Combobox keys: arrows move through the suggestions, Enter picks the highlighted one.
          e.preventDefault();
          setOpen(true);
          setActive((i) => (results.length === 0 ? 0 : (i + (e.key === "ArrowDown" ? 1 : -1) + results.length) % results.length));
        } else if (e.key === "Enter" && showList && results[active]) { e.preventDefault(); pick(results[active]); }
      }}
    >
      <SearchInput
        label={label} placeholder={placeholder} value={q} autoComplete="off"
        role="combobox" aria-autocomplete="list" aria-haspopup="listbox"
        aria-expanded={showList} aria-controls={listId} aria-activedescendant={showList ? optId(Math.min(active, results.length - 1)) : undefined}
        onFocus={() => setOpen(true)}
        onChange={(e) => { setQ(e.target.value); setOpen(true); setActive(0); }}
      />
      {showList && (
        <ul id={listId} role="listbox" aria-label={label} className="absolute left-0 right-0 z-30 mt-1 max-h-80 overflow-auto rounded-xl border border-line-strong bg-surface p-1 shadow-card">
          {results.map((p, i) => (
            <li
              key={p.player_id} id={optId(i)} role="option" aria-selected={i === active}
              onMouseDown={(e) => e.preventDefault()} onMouseEnter={() => setActive(i)} onClick={() => pick(p)}
            >
              <div className={`flex min-h-11 w-full cursor-pointer items-center gap-2.5 rounded-lg px-2 py-1.5 text-left hover:bg-surface-2 ${i === active ? "bg-surface-2" : ""}`}>
                <PlayerAvatar name={p.name} src={p.headshot} position={p.position} size={28} />
                <span className="min-w-0 flex-1 truncate text-[13px] font-medium">{p.name}</span>
                <InjuryTag status={p.injury} />
                <PositionChip position={p.position} />
                <span className="w-9 text-[12px] text-muted">{p.team}</span>
                <span className="num w-10 text-right text-[13px] font-semibold">{pts(p.proj)}</span>
                <Plus className="size-4 text-accent" aria-hidden />
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
