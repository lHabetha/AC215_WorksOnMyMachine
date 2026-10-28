// "/" and "/try": sign in with email and password (frontend-contract 3.1, 4.2). Signed in already: straight on to the
// app. While Earthgrep has no accounts yet, the same screen creates the first admin, unlocked by the old shared password.
import { useEffect, useState, type FormEvent } from "react";
import { useLocation, useNavigate } from "react-router";
import { ApiError, getSession, setupFirstAdmin, signIn } from "../api/client";
import { Wordmark } from "../components/Bits";
import { Field, primary } from "../components/Form";
import { failure } from "../lib/failure";
import { useCountdown } from "../lib/format";

export default function Try() {
  const navigate = useNavigate();
  const asked = (useLocation().state as { next?: unknown } | null)?.next;
  const next = typeof asked === "string" && asked.startsWith("/app") ? asked : "/app"; // only back into the app
  const [checking, setChecking] = useState(true);
  const [setup, setSetup] = useState(false);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [setupPassword, setSetupPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [until, setUntil] = useState<number | null>(null);
  const wait = useCountdown(until);

  useEffect(() => {
    let live = true;
    getSession()
      .then((s) => {
        if (!live) return;
        if (s.authenticated) navigate(next, { replace: true });
        else {
          setSetup(s.setup_required ?? false);
          setChecking(false);
        }
      })
      .catch(() => live && setChecking(false));
    return () => {
      live = false;
    };
  }, [navigate, next]);

  const ready = email.trim() && password && (!setup || (name.trim() && setupPassword));

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!ready || busy || wait > 0) return;
    setBusy(true);
    setError(null);
    try {
      if (setup)
        await setupFirstAdmin({ setup_password: setupPassword, email: email.trim(), name: name.trim(), password });
      else await signIn(email.trim(), password);
      navigate(next, { replace: true });
    } catch (err) {
      setBusy(false);
      if (err instanceof ApiError && err.code === "invalid_password") setError(err.message);
      else if (err instanceof ApiError && err.code === "conflict") {
        setSetup(false); // someone else set up the first account meanwhile
        setError(err.message);
      } else setError(failure(err, setUntil));
    }
  }

  return (
    <main className="flex min-h-dvh flex-col items-center justify-center bg-ground px-5">
      <div className="w-full max-w-sm">
        <Wordmark />
        {checking ? (
          <p className="mt-8 text-sm text-muted">Checking…</p>
        ) : (
          <form onSubmit={submit} className="mt-8 space-y-4">
            {setup && (
              <>
                <p className="text-sm text-ink-2">
                  Earthgrep has no accounts yet. Create the first admin account with the shared password.
                </p>
                <Field
                  label="Shared password"
                  type="password"
                  autoComplete="off"
                  autoFocus
                  value={setupPassword}
                  onChange={setSetupPassword}
                />
                <Field label="Your name" autoComplete="name" value={name} onChange={setName} />
              </>
            )}
            <Field
              label="Email"
              type="email"
              autoComplete="username"
              autoFocus={!setup}
              value={email}
              onChange={setEmail}
            />
            <Field
              label={setup ? "New password" : "Password"}
              type="password"
              autoComplete={setup ? "new-password" : "current-password"}
              value={password}
              onChange={setPassword}
              hint={setup ? "At least 10 characters." : undefined}
            />
            {wait > 0 && (
              <p className="text-sm text-amber" role="alert">
                Too many attempts. Wait {wait} s.
              </p>
            )}
            {error && (
              <p className="text-sm text-pin" role="alert">
                {error}
              </p>
            )}
            <button type="submit" disabled={!ready || busy || wait > 0} className={primary}>
              {busy ? "Signing in…" : setup ? "Create account" : "Sign in"}
            </button>
            <p className="text-xs text-muted">
              Earthgrep is in a closed preview. Accounts are by invitation; ask an admin for a link, also if you forgot
              your password.
            </p>
            <p className="font-mono text-[11px] text-muted">Results are similar places, not verified facts.</p>
          </form>
        )}
      </div>
    </main>
  );
}
