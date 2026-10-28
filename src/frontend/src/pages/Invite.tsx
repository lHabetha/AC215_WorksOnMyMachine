// "/invite/:token": an invite link (pick a name and password, which creates the account) or a password reset link
// (pick a new password). Either way the person is signed in afterwards and goes on to the app.
import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { acceptInvite, ApiError, getInvite, type InviteInfo } from "../api/client";
import { Wordmark } from "../components/Bits";
import { Field, primary } from "../components/Form";
import { failure } from "../lib/failure";
import { useCountdown } from "../lib/format";

export default function Invite() {
  const { token = "" } = useParams();
  const navigate = useNavigate();
  const [invite, setInvite] = useState<InviteInfo | null>(null);
  const [gone, setGone] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [until, setUntil] = useState<number | null>(null);
  const wait = useCountdown(until);

  useEffect(() => {
    let live = true;
    getInvite(token)
      .then((i) => live && setInvite(i))
      .catch((e: unknown) => live && setGone(e instanceof ApiError ? e.message : "This link can't be checked now."));
    return () => {
      live = false;
    };
  }, [token]);

  const isNew = invite?.kind === "invite";
  const mismatch = again.length > 0 && again !== password;
  const ready = password.length >= 10 && again === password && (!isNew || name.trim());

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!ready || busy || wait > 0) return;
    setBusy(true);
    setError(null);
    try {
      await acceptInvite(token, isNew ? { name: name.trim(), password } : { password });
      navigate("/app", { replace: true });
    } catch (err) {
      setBusy(false);
      setError(failure(err, setUntil));
    }
  }

  return (
    <main className="flex min-h-dvh flex-col items-center justify-center bg-ground px-5">
      <div className="w-full max-w-sm">
        <Wordmark />
        {gone ? (
          <div className="mt-8 space-y-4">
            <p className="text-sm text-pin" role="alert">
              {gone}
            </p>
            <Link to="/" className="text-sm text-phosphor underline">
              Go to sign in
            </Link>
          </div>
        ) : !invite ? (
          <p className="mt-8 text-sm text-muted">Checking the link…</p>
        ) : (
          <form onSubmit={submit} className="mt-8 space-y-4">
            <p className="text-sm text-ink-2">
              {isNew ? "You're invited to Earthgrep as " : "Set a new password for "}
              <span className="text-ink">{invite.email}</span>.
            </p>
            {/* hidden username field so password managers save the pair */}
            <input type="email" autoComplete="username" value={invite.email} readOnly hidden />
            {isNew && <Field label="Your name" autoComplete="name" autoFocus value={name} onChange={setName} />}
            <Field
              label="New password"
              type="password"
              autoComplete="new-password"
              autoFocus={!isNew}
              value={password}
              onChange={setPassword}
              hint="At least 10 characters."
            />
            <Field label="Again" type="password" autoComplete="new-password" value={again} onChange={setAgain} />
            {mismatch && <p className="text-sm text-amber">The two passwords differ.</p>}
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
              {busy ? "Saving…" : isNew ? "Create account" : "Set password"}
            </button>
          </form>
        )}
      </div>
    </main>
  );
}
