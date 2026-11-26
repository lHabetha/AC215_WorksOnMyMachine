// "/verify/:token": the link in the mail sent after sign-up (API 1.3.11). Opening it confirms the email; then the
// sign-in screen takes over: straight on to the app when this browser is signed in, else the sign-in form.
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { ApiError, verifyEmail } from "../api/client";
import { Wordmark } from "../components/Bits";

export default function Verify() {
  const { token = "" } = useParams();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    verifyEmail(token) // opening the link twice does no harm (React may run this twice in development)
      .then(() => live && navigate("/", { replace: true, state: { verified: true } }))
      .catch((e: unknown) => live && setError(e instanceof ApiError ? e.message : "This link can't be checked now."));
    return () => {
      live = false;
    };
  }, [token, navigate]);

  return (
    <main className="flex min-h-dvh flex-col items-center justify-center bg-ground px-5">
      <div className="w-full max-w-sm">
        <Wordmark />
        {error ? (
          <div className="mt-8 space-y-4">
            <p className="text-sm text-pin" role="alert">
              {error}
            </p>
            <Link to="/" className="text-sm text-phosphor underline">
              Go to sign in
            </Link>
          </div>
        ) : (
          <p className="mt-8 text-sm text-muted">Confirming your email…</p>
        )}
      </div>
    </main>
  );
}
