/** Which Overview to show: the full page or the quiet screen. Remembered per browser and synced across tabs. */
import { useSyncExternalStore } from "react";

export type OverviewView = "full" | "quiet";

const KEY = "orion.overview.view";
const listeners = new Set<() => void>();

function stored(): OverviewView {
  try {
    return localStorage.getItem(KEY) === "quiet" ? "quiet" : "full";
  } catch {
    return "full";
  }
}

let view = stored();

function apply(next: OverviewView) {
  view = next;
  listeners.forEach((l) => l());
}

export function setOverviewView(next: OverviewView) {
  try {
    localStorage.setItem(KEY, next);
  } catch {
    /* private mode */
  }
  apply(next);
}

window.addEventListener("storage", (e) => {
  if (e.key === KEY || e.key === null) apply(stored());
});

export const useOverviewView = () =>
  useSyncExternalStore((l) => {
    listeners.add(l);
    return () => void listeners.delete(l);
  }, () => view);
