import { Navigate, Outlet, Route, Routes, useParams } from "react-router-dom";
import { AppProvider, useApp } from "./context";
import { useActiveFormat } from "./hooks";
import { PAGES, homePage } from "./pages";
import { Shell } from "./Shell";
import { EmptyState } from "@/components/ui/States";
import { Button } from "@/components/ui/Button";
import { Link } from "react-router-dom";
import { Compass } from "lucide-react";
import { Skeleton } from "@/components/ui/Card";

/** Guards /:sport/* - unknown sport -> 404; unsupported feature -> friendly message. */
function SportRoute({ feature }: { feature?: string }) {
  const { sport } = useApp();
  const { sport: param } = useParams();
  if (param !== sport.id) return <NotFound />;
  if (feature && !sport.features.includes(feature)) {
    return (
      <EmptyState title={`Not available for ${sport.name}`}>This page isn't supported for the selected sport yet.</EmptyState>
    );
  }
  return <Outlet />;
}

function NotFound() {
  const { sport, href } = useApp();
  const fmt = useActiveFormat();
  const home = homePage(sport.features, fmt.id);
  return (
    <EmptyState
      icon={<Compass className="size-5" aria-hidden />}
      title="Page not found"
      action={<Link to={href(`/${sport.id}/${home?.path ?? "today"}`)}><Button variant="primary">Back to {home?.label ?? "Today"}</Button></Link>}
    >
      We couldn't find that page.
    </EmptyState>
  );
}

function Home() {
  const { sport, href } = useApp();
  const fmt = useActiveFormat();
  // A basketball league's first page depends on its format: wait for the answer (or the remembered one) before choosing.
  if (fmt.pending) return <div className="mx-auto max-w-lg space-y-3 p-6 pt-24" aria-busy aria-label="Loading"><Skeleton className="h-8 w-40" /><Skeleton className="h-24" /></div>;
  return <Navigate to={href(`/${sport.id}/${homePage(sport.features, fmt.id)?.path ?? "today"}`)} replace />;
}

function Routed() {
  return (
    <Routes>
      <Route element={<Shell />}>
        <Route index element={<Home />} />
        {/* Global pages: /<path> */}
        {PAGES.filter((p) => p.scope === "global").map((p) => (
          <Route key={p.id} path={p.path} element={<p.component />} />
        ))}
        {/* Sport-scoped pages: /:sport/<path>, generated from the registry */}
        <Route path=":sport">
          <Route index element={<Home />} />
          {/* Today replaced the dashboard (0.4.0-alpha.5); old links land on it. */}
          <Route path="dashboard" element={<Home />} />
          {/* Leagues is a global page; /nfl/leagues and /nba/leagues are natural guesses, so send them there. */}
          <Route path="leagues" element={<Navigate to="/leagues" replace />} />
          {PAGES.filter((p) => p.scope === "sport").map((p) => (
            <Route key={p.id} element={<SportRoute feature={p.feature} />}>
              <Route path={p.path} element={<p.component />} />
            </Route>
          ))}
          <Route path="*" element={<NotFound />} />
        </Route>
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}

export function App() {
  return (
    <AppProvider>
      <Routed />
    </AppProvider>
  );
}
