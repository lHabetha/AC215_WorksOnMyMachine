// "/" and "/try": the shared password (frontend-contract 3.1, 4.2). Signed in already: straight on to the app.
import { useEffect, useState, type FormEvent } from "react";
import { useLocation, useNavigate } from "react-router";
import { ApiError, getSession, NetworkError, signIn } from "../api/client";
import { Wordmark } from "../components/Bits";
import { useCountdown } from "../lib/format";

export default function Try() {
  const navigate = useNavigate();
  const asked = (useLocation().state as { next?: unknown } | null)?.next;
  const next = typeof asked === "string" && asked.startsWith("/app") ? asked : "/app"; // only back into the app
  const [checking, setChecking] = useState(true);
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [until, setUntil] = useState<number | null>(null);
  const wait = useCountdown(until);

  useEffect(() => {
    let live = true;
    getSession()
      .then((s) => live && (s.authenticated ? navigate(next, { replace: true }) : setChecking(false)))
      .catch(() => live && setChecking(false));
    return () => {
      live = false;
    };
  }, [navigate, next]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!password || busy || wait > 0) return;
    setBusy(true);
    setError(null);
    try {
      await signIn(password);
      navigate(next, { replace: true });
    } catch (err) {
      setBusy(false);
      if (err instanceof ApiError && err.code === "invalid_password") setError("That password is not right.");
      else if (err instanceof ApiError && err.code === "rate_limited") {
        setUntil(Date.now() + (err.retryAfterS ?? 60) * 1000);
        setError(null);
      } else if (err instanceof NetworkError) setError("Earthgrep can't be reached. Check your connection.");
      else setError(err instanceof Error ? err.message : "Something went wrong. Try again.");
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
            <label className="block">
              <span className="text-sm text-ink-2">Password</span>
              <input
                type="password"
                autoComplete="current-password"
                autoFocus
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="mt-1.5 block w-full rounded-lg bg-panel px-3 py-2.5 text-ink ring-1 ring-line focus:ring-phosphor/60 focus:outline-none"
              />
            </label>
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
            <button
              type="submit"
              disabled={!password || busy || wait > 0}
              className="w-full rounded-lg bg-phosphor py-2.5 font-medium text-ground disabled:bg-raised disabled:text-muted"
            >
              {busy ? "Signing in…" : "Continue"}
            </button>
            <p className="text-xs text-muted">Earthgrep is in a closed preview. Use the password you were given.</p>
            <p className="font-mono text-[11px] text-muted">Results are similar places, not verified facts.</p>
          </form>
        )}
      </div>
    </main>
  );
}
