import type { ReactNode } from "react";

/** Consistent page title block: icon tile, title, one-line description, optional right-aligned actions. */
export function PageHeader({ title, description, icon, actions, meta }: {
  title: ReactNode; description?: ReactNode; icon?: ReactNode; actions?: ReactNode; meta?: ReactNode;
}) {
  return (
    <header className="mb-5 flex flex-wrap items-start justify-between gap-x-4 gap-y-3 sm:mb-6">
      <div className="flex min-w-0 items-start gap-3">
        {icon && <div className="mt-0.5 grid size-10 shrink-0 place-items-center rounded-xl bg-accent-soft text-accent">{icon}</div>}
        <div className="min-w-0">
          <h1 className="truncate text-xl font-bold tracking-tight sm:text-2xl">{title}</h1>
          {description && <p className="mt-0.5 max-w-2xl text-[13px] text-muted sm:text-sm">{description}</p>}
          {meta && <div className="mt-2 flex flex-wrap items-center gap-2">{meta}</div>}
        </div>
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </header>
  );
}
