// "/app/users" (admins): everyone with an account, invite someone, make a password reset link, disable or re-enable
// an account, make someone admin. Links are not emailed: the admin copies the link and sends it themselves.
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import {
  ApiError,
  createInvite,
  getSession,
  listUsers,
  SessionExpired,
  updateUser,
  type InviteCreated,
  type UserInfo,
} from "../api/client";
import { CopyButton, Wordmark } from "../components/Bits";
import { Field } from "../components/Form";

const when = (iso?: string | null) =>
  iso
    ? new Date(iso).toLocaleString("en-US", {
        timeZone: "America/New_York",
        dateStyle: "medium",
        timeStyle: "short",
      }) + " ET"
    : "never";

const small = "rounded-md px-2 py-1 text-[12px] ring-1 ring-line text-ink-2 hover:text-ink disabled:opacity-50";

export default function Users() {
  const navigate = useNavigate();
  const [me, setMe] = useState<UserInfo | null>(null);
  const [users, setUsers] = useState<UserInfo[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [email, setEmail] = useState("");
  const [admin, setAdmin] = useState(false);
  const [link, setLink] = useState<InviteCreated | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const fail = useCallback(
    (e: unknown) => {
      if (e instanceof SessionExpired) navigate("/try", { replace: true, state: { next: "/app/users" } });
      else setError(e instanceof Error ? e.message : String(e));
    },
    [navigate],
  );

  useEffect(() => {
    getSession()
      .then((s) => {
        if (!s.authenticated || !s.user || s.user.email_verified === false) throw new SessionExpired();
        setMe(s.user);
        if (s.user.role === "admin") return listUsers().then((l) => setUsers(l.users));
      })
      .catch(fail);
  }, [fail]);

  async function invite(target: string, role: "admin" | "member" = "member") {
    setBusy(target);
    setError(null);
    try {
      setLink(await createInvite({ email: target.trim(), role }));
      setEmail("");
      setAdmin(false);
    } catch (e) {
      fail(e instanceof ApiError && e.code === "validation_error" ? new Error("That email is not valid.") : e);
    } finally {
      setBusy(null);
    }
  }

  async function change(
    u: UserInfo,
    body: { role?: "admin" | "member"; status?: "active" | "disabled"; email_verified?: boolean },
  ) {
    setBusy(u.id);
    setError(null);
    try {
      const updated = await updateUser(u.id, body);
      setUsers((all) => all?.map((x) => (x.id === u.id ? updated : x)) ?? null);
    } catch (e) {
      fail(e);
    } finally {
      setBusy(null);
    }
  }

  const url = link ? location.origin + link.path : "";

  return (
    <main className="min-h-dvh bg-ground px-5 py-8">
      <div className="mx-auto w-full max-w-2xl space-y-8">
        <header className="flex items-center justify-between">
          <Link to="/app" aria-label="Back to the app">
            <Wordmark />
          </Link>
          <Link to="/app" className="text-sm text-ink-2 hover:text-ink">
            Back to search
          </Link>
        </header>
        <h1 className="text-lg text-ink">Accounts</h1>
        {error && (
          <p className="text-sm text-pin" role="alert">
            {error}
          </p>
        )}
        {me && me.role !== "admin" && <p className="text-sm text-ink-2">Only admins can manage accounts.</p>}

        {me?.role === "admin" && (
          <section className="space-y-3">
            <h2 className="text-sm text-ink-2">Invite someone</h2>
            <form
              className="space-y-3"
              onSubmit={(e: FormEvent) => {
                e.preventDefault();
                if (email.trim()) void invite(email, admin ? "admin" : "member");
              }}
            >
              <Field label="Email" type="email" autoComplete="off" value={email} onChange={setEmail} />
              <label className="flex items-center gap-2 text-sm text-ink-2">
                <input type="checkbox" checked={admin} onChange={(e) => setAdmin(e.target.checked)} />
                Admin (can invite and manage accounts)
              </label>
              <button type="submit" disabled={!email.trim() || busy !== null} className={small}>
                Make invite link
              </button>
            </form>
            {link && (
              <div className="space-y-2 rounded-lg bg-panel p-3 ring-1 ring-line" role="status">
                <p className="text-sm text-ink-2">
                  {link.kind === "invite" ? "Invite" : "Password reset"} link for{" "}
                  <span className="text-ink">{link.email}</span>. Send it to them yourself; it works once, until{" "}
                  {when(link.expires_at)}.
                </p>
                <div className="flex items-center gap-2">
                  <code className="min-w-0 flex-1 truncate font-mono text-[12px] text-ink">{url}</code>
                  <CopyButton text={url} className={small} />
                </div>
              </div>
            )}
          </section>
        )}

        {users && (
          <section className="space-y-2">
            <h2 className="text-sm text-ink-2">Everyone ({users.length})</h2>
            <ul className="divide-y divide-line rounded-lg bg-panel ring-1 ring-line">
              {users.map((u) => (
                <li key={u.id} className="flex flex-wrap items-center gap-x-3 gap-y-2 px-3 py-2.5">
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm text-ink">
                      {u.name}
                      {u.role === "admin" && <span className="ml-2 text-[11px] text-phosphor">admin</span>}
                      {u.status === "disabled" && <span className="ml-2 text-[11px] text-pin">disabled</span>}
                      {u.email_verified === false && (
                        <span className="ml-2 text-[11px] text-amber">email not confirmed</span>
                      )}
                    </p>
                    <p className="truncate text-[12px] text-muted">
                      {u.email} · last sign-in {when(u.last_login_at)}
                    </p>
                  </div>
                  {u.id !== me?.id && (
                    <div className="flex gap-1.5">
                      {u.email_verified === false && (
                        <button
                          type="button"
                          className={small}
                          disabled={busy !== null}
                          onClick={() => change(u, { email_verified: true })}
                        >
                          Mark confirmed
                        </button>
                      )}
                      <button type="button" className={small} disabled={busy !== null} onClick={() => invite(u.email)}>
                        Reset link
                      </button>
                      <button
                        type="button"
                        className={small}
                        disabled={busy !== null}
                        onClick={() => change(u, { role: u.role === "admin" ? "member" : "admin" })}
                      >
                        {u.role === "admin" ? "Make member" : "Make admin"}
                      </button>
                      <button
                        type="button"
                        className={small}
                        disabled={busy !== null}
                        onClick={() => change(u, { status: u.status === "active" ? "disabled" : "active" })}
                      >
                        {u.status === "active" ? "Disable" : "Enable"}
                      </button>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>
    </main>
  );
}
