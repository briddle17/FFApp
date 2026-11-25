import type { InputHTMLAttributes, ReactNode, SelectHTMLAttributes } from "react";
import { ChevronDown, Search } from "lucide-react";
import { cn } from "@/lib/cn";

export function Select({ className, children, label, ...rest }: SelectHTMLAttributes<HTMLSelectElement> & { label: string }) {
  return (
    <div className={cn("relative inline-flex min-w-0", className)}>
      <select
        aria-label={label}
        className="h-9 w-full min-w-0 cursor-pointer appearance-none truncate rounded-lg border border-line-strong bg-surface-2 pl-3 pr-8 text-sm text-fg transition hover:bg-surface-3"
        {...rest}
      >
        {children}
      </select>
      <ChevronDown className="pointer-events-none absolute right-2.5 top-1/2 size-4 -translate-y-1/2 text-subtle" aria-hidden />
    </div>
  );
}

export function TextInput({ className, label, icon, ...rest }: InputHTMLAttributes<HTMLInputElement> & { label: string; icon?: ReactNode }) {
  return (
    <div className={cn("relative", className)}>
      {icon && <span className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-subtle">{icon}</span>}
      <input
        aria-label={label}
        className={cn(
          "h-9 w-full rounded-lg border border-line-strong bg-surface-2 text-sm text-fg placeholder:text-subtle transition hover:bg-surface-3 focus:bg-surface-2",
          icon ? "pl-8 pr-3" : "px-3",
        )}
        {...rest}
      />
    </div>
  );
}

export function SearchInput(props: Omit<InputHTMLAttributes<HTMLInputElement>, "type"> & { label: string }) {
  return <TextInput type="search" icon={<Search className="size-4" aria-hidden />} {...props} />;
}

export function Field({ label, hint, children, className }: { label: string; hint?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <label className={cn("block", className)}>
      <span className="mb-1 block text-[12px] font-medium text-muted">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-[12px] text-subtle">{hint}</span>}
    </label>
  );
}

export function Switch({ checked, onChange, label }: { checked: boolean; onChange: (v: boolean) => void; label: string }) {
  return (
    <label className="inline-flex cursor-pointer select-none items-center gap-2 text-[13px] text-muted hover:text-fg">
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={label}
        onClick={() => onChange(!checked)}
        className={cn("relative h-5 w-9 shrink-0 rounded-full transition", checked ? "bg-accent-strong" : "bg-surface-3 border border-line-strong")}
      >
        <span className={cn("absolute top-0.5 size-4 rounded-full bg-white shadow transition-all", checked ? "left-[18px]" : "left-0.5")} />
      </button>
      <span>{label}</span>
    </label>
  );
}

/** Segmented control / tab strip. */
export function Segmented<T extends string>({ value, onChange, options, label, className }: {
  value: T; onChange: (v: T) => void; options: { value: T; label: ReactNode }[]; label: string; className?: string;
}) {
  return (
    <div role="tablist" aria-label={label} className={cn("inline-flex rounded-lg border border-line bg-surface-2 p-0.5", className)}>
      {options.map((o) => (
        <button
          key={o.value}
          role="tab"
          type="button"
          aria-selected={value === o.value}
          onClick={() => onChange(o.value)}
          className={cn(
            "cursor-pointer rounded-md px-3 py-1.5 text-[13px] font-medium transition",
            value === o.value ? "bg-surface text-fg shadow-sm ring-1 ring-line-strong" : "text-muted hover:text-fg",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function ToggleChip({ active, onClick, children, color, label }: {
  active: boolean; onClick: () => void; children: ReactNode; color?: string; label?: string;
}) {
  return (
    <button
      type="button"
      aria-pressed={active}
      aria-label={label}
      onClick={onClick}
      style={active && color ? { borderColor: color, color: `color-mix(in srgb, ${color} 38%, var(--fg))`, background: `color-mix(in srgb, ${color} 14%, transparent)` } : undefined}
      className={cn(
        "h-8 cursor-pointer rounded-full border px-3 text-[13px] font-semibold transition",
        active ? (color ? "" : "border-accent bg-accent-soft text-accent") : "border-line-strong text-muted hover:text-fg hover:bg-surface-2",
      )}
    >
      {children}
    </button>
  );
}
