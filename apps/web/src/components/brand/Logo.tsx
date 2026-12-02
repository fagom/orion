import { cn } from "@/lib/utils";

/** Orion's mark: the three belt stars rising, with Betelgeuse and Rigel at the corners. */
export function OrionMark({ className, title = "Orion" }: { className?: string; title?: string }) {
  return (
    <svg viewBox="0 0 64 64" role="img" aria-label={title} className={cn("size-7 shrink-0", className)}>
      <defs>
        <linearGradient id="orion-bg" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#0f2e24" />
          <stop offset="1" stopColor="#06140f" />
        </linearGradient>
      </defs>
      <rect width="64" height="64" rx="15" fill="url(#orion-bg)" />
      <rect x="1" y="1" width="62" height="62" rx="14" fill="none" stroke="var(--orion-accent, #34d399)" strokeOpacity=".4" strokeWidth="2" />
      <path d="M20 41 L44 23" stroke="var(--orion-accent, #34d399)" strokeOpacity=".6" strokeWidth="2.4" strokeLinecap="round" />
      <circle cx="18" cy="16" r="5.2" fill="#fbbf77" />
      <circle cx="47" cy="48" r="4.4" fill="#bae6fd" />
      <circle cx="22" cy="39.5" r="4" fill="#ecfdf5" />
      <circle cx="32" cy="32" r="4" fill="#ecfdf5" />
      <circle cx="42" cy="24.5" r="4" fill="#ecfdf5" />
    </svg>
  );
}

/** Mark + name, for the sidebar and the sign-in screens. */
export function OrionLogo({ name = "Orion Capital", className, size = "md" }: { name?: string; className?: string; size?: "md" | "lg" }) {
  return (
    <span className={cn("inline-flex items-center gap-2.5", className)}>
      <OrionMark className={size === "lg" ? "size-11" : "size-7"} />
      <span className={cn("font-semibold tracking-tight", size === "lg" ? "text-xl" : "text-sm")}>{name}</span>
    </span>
  );
}
