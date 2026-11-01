import type { ReactNode } from "react";
import { AlertTriangle, Inbox, RotateCw } from "lucide-react";
import { Button } from "./Button";
import { Card, Skeleton } from "./Card";
import { cn } from "@/lib/cn";

export function ErrorState({ error, onRetry, title = "Something went wrong", className }: {
  error: unknown; onRetry?: () => void; title?: string; className?: string;
}) {
  const message = error instanceof Error ? error.message : String(error ?? "Unknown error");
  return (
    <Card className={cn("flex flex-col items-center gap-3 py-10 text-center", className)} role="alert">
      <div className="grid size-11 place-items-center rounded-full bg-bad-soft text-bad">
        <AlertTriangle className="size-5" aria-hidden />
      </div>
      <div>
        <h3 className="text-[15px] font-semibold">{title}</h3>
        <p className="mx-auto mt-1 max-w-md text-[13px] text-muted">{message}</p>
      </div>
      {onRetry && (
        <Button size="sm" icon={<RotateCw className="size-3.5" aria-hidden />} onClick={onRetry}>
          Try again
        </Button>
      )}
    </Card>
  );
}

export function EmptyState({ icon, title, children, action, className }: {
  icon?: ReactNode; title: string; children?: ReactNode; action?: ReactNode; className?: string;
}) {
  return (
    <Card className={cn("flex flex-col items-center gap-3 py-12 text-center", className)}>
      <div className="grid size-11 place-items-center rounded-full bg-accent-soft text-accent">
        {icon ?? <Inbox className="size-5" aria-hidden />}
      </div>
      <div>
        <h3 className="text-[15px] font-semibold">{title}</h3>
        {children && <p className="mx-auto mt-1 max-w-md text-[13px] text-muted">{children}</p>}
      </div>
      {action}
    </Card>
  );
}

export function CardSkeleton({ rows = 3, className }: { rows?: number; className?: string }) {
  return (
    <Card className={cn("space-y-3", className)} aria-busy>
      <Skeleton className="h-5 w-1/3" />
      {Array.from({ length: rows }).map((_, i) => (
        <Skeleton key={i} className="h-4" />
      ))}
    </Card>
  );
}

export function TableSkeleton({ rows = 10 }: { rows?: number }) {
  return (
    <Card padded={false} aria-busy>
      <div className="space-y-px p-3">
        {Array.from({ length: rows }).map((_, i) => (
          <div key={i} className="flex items-center gap-3 py-2">
            <Skeleton className="size-9 rounded-full" />
            <Skeleton className="h-4 w-40" />
            <Skeleton className="ml-auto h-4 w-24" />
            <Skeleton className="hidden h-4 w-32 sm:block" />
          </div>
        ))}
      </div>
    </Card>
  );
}
