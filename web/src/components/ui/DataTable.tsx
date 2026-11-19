import { useMemo, useRef, useState, type ReactNode } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { ArrowDown, ArrowUp } from "lucide-react";
import { cn } from "@/lib/cn";

export interface Column<T> {
  id: string;
  header: ReactNode;
  /** Accessible / tooltip text for abbreviated headers. */
  title?: string;
  cell: (row: T) => ReactNode;
  /** Return a comparable value to make the column sortable. null sorts last. */
  sort?: (row: T) => number | string | null | undefined;
  align?: "left" | "right" | "center";
  /** Pixel width (table-layout is fixed so virtualized rows never jitter). */
  width?: number;
  /** Pin to the left edge when scrolling horizontally (use for the first column). */
  sticky?: boolean;
  /** Sort descending first when the header is clicked (good for stats). */
  descFirst?: boolean;
}

interface Props<T> {
  rows: T[];
  columns: Column<T>[];
  rowKey: (row: T, index: number) => string;
  defaultSort?: { id: string; dir: "asc" | "desc" };
  onRowClick?: (row: T) => void;
  rowHeight?: number;
  /** Enables a scroll container of this max height and row virtualization. */
  maxHeight?: number | string;
  rowClassName?: (row: T) => string | undefined;
  empty?: ReactNode;
  caption?: string;
  dense?: boolean;
}

export function DataTable<T>({
  rows, columns, rowKey, defaultSort, onRowClick, rowHeight = 52, maxHeight, rowClassName, empty, caption, dense,
}: Props<T>) {
  const [sort, setSort] = useState(defaultSort ?? null);
  const scrollRef = useRef<HTMLDivElement>(null);

  const sorted = useMemo(() => {
    if (!sort) return rows;
    const col = columns.find((c) => c.id === sort.id);
    if (!col?.sort) return rows;
    const get = col.sort;
    const dir = sort.dir === "asc" ? 1 : -1;
    return [...rows].sort((a, b) => {
      const x = get(a), y = get(b);
      const xn = x === null || x === undefined, yn = y === null || y === undefined;
      if (xn && yn) return 0;
      if (xn) return 1;
      if (yn) return -1;
      if (typeof x === "string" && typeof y === "string") return x.localeCompare(y) * dir;
      return ((x as number) - (y as number)) * dir;
    });
  }, [rows, columns, sort]);

  const virtual = maxHeight !== undefined;
  const rv = useVirtualizer({
    count: virtual ? sorted.length : 0,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => rowHeight,
    overscan: 14,
  });

  const totalWidth = columns.reduce((s, c) => s + (c.width ?? 96), 0);
  const items = virtual ? rv.getVirtualItems() : sorted.map((_, i) => ({ index: i, start: 0, end: 0 }));
  const padTop = virtual && items.length ? items[0].start : 0;
  const padBottom = virtual && items.length ? rv.getTotalSize() - items[items.length - 1].end : 0;
  const colSpan = columns.length;

  function toggle(c: Column<T>) {
    if (!c.sort) return;
    setSort((s) => {
      if (s?.id !== c.id) return { id: c.id, dir: c.descFirst ? "desc" : "asc" };
      return { id: c.id, dir: s.dir === "asc" ? "desc" : "asc" };
    });
  }

  const cellPad = dense ? "px-2.5" : "px-3";

  return (
    <div
      ref={scrollRef}
      tabIndex={0}
      role="region"
      aria-label={caption ? `${caption}, scrolls sideways` : "Table, scrolls sideways"}
      className="overflow-auto rounded-xl border border-line bg-surface shadow-card"
      style={virtual ? { maxHeight } : undefined}
    >
      <table className="border-collapse text-[13px]" style={{ tableLayout: "fixed", width: "100%", minWidth: totalWidth }}>
        {caption && <caption className="sr-only">{caption}</caption>}
        <colgroup>
          {columns.map((c) => (
            <col key={c.id} style={{ width: c.width ?? 96 }} />
          ))}
        </colgroup>
        <thead className="sticky top-0 z-10">
          <tr>
            {columns.map((c) => {
              const active = sort?.id === c.id;
              return (
                <th
                  key={c.id}
                  scope="col"
                  title={c.title}
                  aria-sort={active ? (sort!.dir === "asc" ? "ascending" : "descending") : undefined}
                  className={cn(
                    "h-10 border-b border-line bg-surface-2 text-[11px] font-semibold uppercase tracking-wide text-muted",
                    cellPad,
                    c.align === "right" ? "text-right" : c.align === "center" ? "text-center" : "text-left",
                    c.sticky && "sticky left-0 z-20",
                  )}
                >
                  {c.sort ? (
                    <button
                      type="button"
                      onClick={() => toggle(c)}
                      className={cn(
                        "inline-flex cursor-pointer items-center gap-1 uppercase tracking-wide hover:text-fg",
                        active && "text-fg",
                        c.align === "right" && "flex-row-reverse",
                      )}
                    >
                      {c.header}
                      {active ? (
                        sort!.dir === "asc" ? <ArrowUp className="size-3" aria-hidden /> : <ArrowDown className="size-3" aria-hidden />
                      ) : (
                        <span className="size-3" />
                      )}
                    </button>
                  ) : (
                    c.header
                  )}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {padTop > 0 && (
            <tr aria-hidden style={{ height: padTop }}>
              <td colSpan={colSpan} />
            </tr>
          )}
          {items.map((vi) => {
            const row = sorted[vi.index];
            return (
              <tr
                key={rowKey(row, vi.index)}
                onClick={onRowClick ? () => onRowClick(row) : undefined}
                style={{ height: rowHeight }}
                className={cn(
                  "group border-b border-line last:border-0",
                  onRowClick && "cursor-pointer hover:bg-surface-2",
                  rowClassName?.(row),
                )}
              >
                {columns.map((c) => (
                  <td
                    key={c.id}
                    className={cn(
                      "overflow-hidden align-middle",
                      cellPad,
                      c.align === "right" ? "text-right" : c.align === "center" ? "text-center" : "text-left",
                      c.sticky && "sticky left-0 z-[1] bg-surface group-hover:bg-surface-2",
                    )}
                  >
                    {c.cell(row)}
                  </td>
                ))}
              </tr>
            );
          })}
          {padBottom > 0 && (
            <tr aria-hidden style={{ height: padBottom }}>
              <td colSpan={colSpan} />
            </tr>
          )}
        </tbody>
      </table>
      {sorted.length === 0 && <div className="p-8 text-center text-[13px] text-muted">{empty ?? "Nothing to show."}</div>}
    </div>
  );
}
