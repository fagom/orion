import { useSyncExternalStore } from "react";

const query = () => window.matchMedia("(max-width: 767px)");

/** True below the `md` breakpoint. Only for what CSS cannot reach (the chart canvas). */
export const usePhone = () =>
  useSyncExternalStore(
    (cb) => {
      const q = query();
      q.addEventListener("change", cb);
      return () => q.removeEventListener("change", cb);
    },
    () => query().matches,
  );
