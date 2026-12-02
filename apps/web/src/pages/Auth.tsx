import { useQueryClient } from "@tanstack/react-query";
import { Eye, EyeOff, Loader2 } from "lucide-react";
import { type FormEvent, type ReactNode, useEffect, useState } from "react";

import { useAuthAction, useAuthStatus } from "@/api/client";
import { OrionLogo } from "@/components/brand/Logo";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

/** Shows setup or sign-in instead of the app until there is a session (when sign-in is enabled). */
export function AuthGate({ children }: { children: ReactNode }) {
  const status = useAuthStatus();
  const qc = useQueryClient();
  useEffect(() => {
    const onOut = () => void qc.invalidateQueries({ queryKey: ["auth"] });
    window.addEventListener("orion:signed-out", onOut);
    return () => window.removeEventListener("orion:signed-out", onOut);
  }, [qc]);

  if (status.isError) {
    return (
      <Screen subtitle="Can't reach the Orion server. It may be restarting.">
        <Button className="w-full" variant="outline" onClick={() => void status.refetch()}>Try again</Button>
      </Screen>
    );
  }
  if (!status.data) {
    return (
      <Screen>
        <Loader2 className="mx-auto size-5 animate-spin text-muted-foreground" />
      </Screen>
    );
  }
  const s = status.data;
  if (s?.enabled && s.needs_setup) return <SetupScreen />;
  if (s?.enabled && !s.user) return <LoginScreen />;
  return <>{children}</>;
}

function Screen({ children, subtitle }: { children: ReactNode; subtitle?: string }) {
  return (
    <div className="grid min-h-screen place-items-center bg-background px-4 text-foreground">
      <div className="w-full max-w-sm">
        <div className="mb-8 flex flex-col items-center gap-3 text-center">
          <OrionLogo size="lg" name="Orion" />
          {subtitle && <p className="text-sm text-muted-foreground">{subtitle}</p>}
        </div>
        {children}
      </div>
    </div>
  );
}

function Field({ label, type = "text", value, onChange, autoComplete, hint }: {
  label: string; type?: string; value: string; onChange: (v: string) => void; autoComplete?: string; hint?: string;
}) {
  const [show, setShow] = useState(false);
  const isPw = type === "password";
  return (
    <label className="flex flex-col gap-1.5 text-sm">
      <span className="text-muted-foreground">{label}</span>
      <span className="relative">
        <input
          type={isPw && show ? "text" : type}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          autoComplete={autoComplete}
          required
          className="h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/30"
        />
        {isPw && (
          <button type="button" onClick={() => setShow((v) => !v)} aria-label={show ? "Hide password" : "Show password"}
                  className="absolute top-1/2 right-2 -translate-y-1/2 text-muted-foreground hover:text-foreground">
            {show ? <EyeOff className="size-4" /> : <Eye className="size-4" />}
          </button>
        )}
      </span>
      {hint && <span className="text-[11px] text-muted-foreground">{hint}</span>}
    </label>
  );
}

const RULES: [string, (p: string) => boolean][] = [
  ["8+ characters", (p) => p.length >= 8],
  ["upper & lower case", (p) => /[A-Z]/.test(p) && /[a-z]/.test(p)],
  ["a number", (p) => /\d/.test(p)],
  ["a symbol", (p) => /[^A-Za-z0-9]/.test(p)],
];

function SetupScreen() {
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const setup = useAuthAction<{ username: string; email: string; password: string }>("/auth/setup");
  const ok = RULES.every(([, f]) => f(password)) && password === confirm;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (ok) setup.mutate({ username, email, password });
  };
  return (
    <Screen subtitle="First-time setup: create the administrator account. This screen is shown only once.">
      <form onSubmit={submit} className="flex flex-col gap-4 rounded-lg border border-border p-6">
        <Field label="Username" value={username} onChange={setUsername} autoComplete="username"
               hint="3–32 letters, numbers, dot, dash or underscore" />
        <Field label="Email" type="email" value={email} onChange={setEmail} autoComplete="email" />
        <Field label="Password" type="password" value={password} onChange={setPassword} autoComplete="new-password" />
        <ul className="-mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[11px]">
          {RULES.map(([label, f]) => (
            <li key={label} className={cn(f(password) ? "text-pnl-up" : "text-muted-foreground")}>
              {f(password) ? "✓" : "·"} {label}
            </li>
          ))}
        </ul>
        <Field label="Confirm password" type="password" value={confirm} onChange={setConfirm} autoComplete="new-password" />
        {confirm && confirm !== password && <p className="-mt-2 text-xs text-destructive">Passwords don't match</p>}
        {setup.error && <p className="text-sm text-destructive">{setup.error.message}</p>}
        <Button type="submit" disabled={!ok || setup.isPending}>
          {setup.isPending && <Loader2 className="size-4 animate-spin" />} Create account
        </Button>
      </form>
    </Screen>
  );
}

function LoginScreen() {
  const [login, setLogin] = useState("");
  const [password, setPassword] = useState("");
  const signIn = useAuthAction<{ login: string; password: string }>("/auth/login");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    signIn.mutate({ login, password });
  };
  return (
    <Screen subtitle="Sign in to your trading firm">
      <form onSubmit={submit} className="flex flex-col gap-4 rounded-lg border border-border p-6">
        <Field label="Email or username" value={login} onChange={setLogin} autoComplete="username" />
        <Field label="Password" type="password" value={password} onChange={setPassword} autoComplete="current-password" />
        {signIn.error && <p className="text-sm text-destructive">{signIn.error.message}</p>}
        <Button type="submit" disabled={signIn.isPending}>
          {signIn.isPending && <Loader2 className="size-4 animate-spin" />} Sign in
        </Button>
      </form>
    </Screen>
  );
}
