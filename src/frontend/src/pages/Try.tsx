// "/" and "/try": sign in with email and password (frontend-contract 3.1, 4.2), make an account, or ask for a reset
// link. Signed in already: straight on to the app. While Earthgrep has no accounts yet, the same screen creates the
// first admin, unlocked by the old shared password. Signed in with an email not confirmed yet (API 1.3.11): a "check
// your inbox" screen until the mailed link is opened, which this screen notices by itself.
import { useEffect, useState, type FormEvent } from "react";
import { useLocation, useNavigate } from "react-router";
import {
  ApiError,
  forgotPassword,
  getSession,
  resendVerifyEmail,
  setupFirstAdmin,
  signIn,
  signOut,
  signup,
  type Session,
  type UserInfo,
} from "../api/client";
import { Wordmark } from "../components/Bits";
import { Field, primary } from "../components/Form";
import { failure } from "../lib/failure";
import { useCountdown } from "../lib/format";

type Mode = "signin" | "signup" | "forgot";
const SWITCH = "text-sm text-phosphor underline";
const RECHECK_MS = 4000; // how often the inbox screen asks whether the link was opened

/** Signed in, but the email is not confirmed yet (older APIs leave email_verified out: confirmed). */
const unverified = (s: Session) => (s.authenticated && s.user?.email_verified === false ? s.user : null);

export default function Try() {
  const navigate = useNavigate();
  const state = useLocation().state as { next?: unknown; verified?: unknown } | null;
  const asked = state?.next;
  const justVerified = state?.verified === true;
  // Only back into the app: its search mode ("/app...") or its assessor mode ("/assessor...").
  const next = typeof asked === "string" && /^\/(app|assessor)(\/|\?|$|2)/.test(asked) ? asked : "/app";
  const [checking, setChecking] = useState(true);
  const [waiting, setWaiting] = useState<UserInfo | null>(null);
  const [setup, setSetup] = useState(false);
  const [email, setEmail] = useState("");
  const [mode, setMode] = useState<Mode>("signin");
  const [mailed, setMailed] = useState(false);
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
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
        const u = unverified(s);
        if (u) {
          setWaiting(u);
          setChecking(false);
        } else if (s.authenticated) navigate(next, { replace: true });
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

  const creating = !setup && mode === "signup";
  const forgetting = !setup && mode === "forgot";
  const mismatch = creating && again.length > 0 && again !== password;
  const ready = forgetting
    ? email.trim()
    : creating
      ? email.trim() && password.length >= 4 && again === password
      : email.trim() && password && (!setup || (name.trim() && setupPassword));

  function go(to: Mode) {
    setMode(to);
    setError(null);
    setMailed(false);
    setAgain("");
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!ready || busy || wait > 0) return;
    setBusy(true);
    setError(null);
    try {
      if (forgetting) {
        await forgotPassword(email.trim());
        setBusy(false);
        setMailed(true);
        return;
      }
      if (setup)
        await setupFirstAdmin({ setup_password: setupPassword, email: email.trim(), name: name.trim(), password });
      else if (creating) await signup({ email: email.trim(), password });
      else await signIn(email.trim(), password);
      const u = unverified(await getSession());
      if (u) {
        setBusy(false);
        setPassword("");
        setAgain("");
        setWaiting(u);
      } else navigate(next, { replace: true });
    } catch (err) {
      setBusy(false);
      if (err instanceof ApiError && err.code === "invalid_password") setError(err.message);
      else if (err instanceof ApiError && err.code === "conflict") {
        setSetup(false); // someone else set up the first account meanwhile, or the email has an account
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
        ) : waiting ? (
          <CheckInbox
            user={waiting}
            onVerified={() => navigate(next, { replace: true })}
            onSignedOut={() => {
              setWaiting(null);
              go("signin");
            }}
          />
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
            {!forgetting && (
              <Field
                label={setup || creating ? "New password" : "Password"}
                type="password"
                autoComplete={setup || creating ? "new-password" : "current-password"}
                value={password}
                onChange={setPassword}
                hint={setup || creating ? "At least 4 characters." : undefined}
              />
            )}
            {creating && (
              <Field label="Again" type="password" autoComplete="new-password" value={again} onChange={setAgain} />
            )}
            {mismatch && <p className="text-sm text-amber">The two passwords differ.</p>}
            {justVerified && mode === "signin" && !setup && (
              <p className="text-sm text-phosphor" role="status">
                Your email is confirmed. Sign in to start.
              </p>
            )}
            {mailed && (
              <p className="text-sm text-ink-2" role="status">
                If that email has an account, a reset link is on its way. It works for 2 hours.
              </p>
            )}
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
              {busy ? "One moment…" : forgetting ? "Send reset link" : setup || creating ? "Create account" : "Sign in"}
            </button>
            {!setup && (
              <div className="flex justify-between">
                {mode === "signin" ? (
                  <>
                    <button type="button" className={SWITCH} onClick={() => go("signup")}>
                      Create an account
                    </button>
                    <button type="button" className={SWITCH} onClick={() => go("forgot")}>
                      Forgot password?
                    </button>
                  </>
                ) : (
                  <button type="button" className={SWITCH} onClick={() => go("signin")}>
                    Back to sign in
                  </button>
                )}
              </div>
            )}
            <p className="font-mono text-[11px] text-muted">Results are similar places, not verified facts.</p>
          </form>
        )}
      </div>
    </main>
  );
}

/** Signed in with an email that is not confirmed yet: wait for the mailed link (checked every few seconds). */
function CheckInbox(props: { user: UserInfo; onVerified: () => void; onSignedOut: () => void }) {
  const { onVerified } = props;
  const [sent, setSent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [until, setUntil] = useState<number | null>(null);
  const wait = useCountdown(until);

  useEffect(() => {
    const t = setInterval(() => {
      getSession()
        .then((s) => s.authenticated && !unverified(s) && onVerified())
        .catch(() => undefined); // offline for a moment: the next check tries again
    }, RECHECK_MS);
    return () => clearInterval(t);
  }, [onVerified]);

  async function resend() {
    setBusy(true);
    setError(null);
    setSent(false);
    try {
      await resendVerifyEmail();
      setSent(true);
    } catch (err) {
      setError(failure(err, setUntil));
    } finally {
      setBusy(false);
    }
  }

  async function out() {
    await signOut().catch(() => undefined);
    props.onSignedOut();
  }

  return (
    <div className="mt-8 space-y-4">
      <h1 className="text-lg text-ink">Check your inbox</h1>
      <p className="text-sm text-ink-2">
        We sent a link to <span className="text-ink">{props.user.email}</span>. Open it to confirm your email and start
        using Earthgrep. This page goes on by itself once you have.
      </p>
      {sent && (
        <p className="text-sm text-ink-2" role="status">
          A new link is on its way. It can take a minute. Look in your spam folder too.
        </p>
      )}
      {wait > 0 && (
        <p className="text-sm text-amber" role="alert">
          Too many mails. Wait {wait} s.
        </p>
      )}
      {error && wait === 0 && (
        <p className="text-sm text-pin" role="alert">
          {error}
        </p>
      )}
      <button type="button" disabled={busy || wait > 0} onClick={resend} className={primary}>
        {busy ? "Sending…" : "Send the link again"}
      </button>
      <button type="button" className={SWITCH} onClick={out}>
        Sign out
      </button>
    </div>
  );
}
