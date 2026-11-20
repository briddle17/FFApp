import { useSyncExternalStore } from "react";

/** Live `window.matchMedia(query).matches`. False where matchMedia does not exist. */
export function useMedia(query: string): boolean {
  return useSyncExternalStore(
    (notify) => {
      if (typeof window === "undefined" || !window.matchMedia) return () => {};
      const m = window.matchMedia(query);
      m.addEventListener("change", notify);
      return () => m.removeEventListener("change", notify);
    },
    () => (typeof window !== "undefined" && !!window.matchMedia && window.matchMedia(query).matches),
    () => false,
  );
}

/** Phones: under Tailwind's `sm` (640px). Tables become card rows below this. */
export const useIsPhone = () => useMedia("(max-width: 639px)");
