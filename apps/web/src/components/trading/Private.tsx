import { splitMoney } from "@/lib/privacy";
import { cn, formatInr, formatUsd } from "@/lib/utils";

/** A money value: blurred while "Hide amounts" is on. Wrap every amount the app shows in this. */
export function Private({ children, className }: { children: React.ReactNode; className?: string }) {
  return <span className={cn("private", className)}>{children}</span>;
}

/** A sentence written by the backend or an agent: only the amounts inside it are blurred.
 * `upTo` shows the first n characters (typing effect) without exposing a half-typed amount. */
export function PrivateText({ text, upTo = Infinity }: { text: string | null | undefined; upTo?: number }) {
  if (!text) return null;
  let at = 0;
  return splitMoney(text).map((s, i) => {
    const shown = s.text.slice(0, Math.max(0, upTo - at));
    at += s.text.length;
    if (!shown) return null;
    return s.money ? <Private key={i}>{shown}</Private> : shown;
  });
}

// These return elements, not strings: use them in JSX, never inside a template literal.
export const rupees = (n: number) => <Private>{formatInr(Math.round(n))}</Private>;
export const dollars = (n: number) => <Private>{formatUsd(n)}</Private>;
