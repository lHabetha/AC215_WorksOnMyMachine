import { ApiError, NetworkError } from "../api/client";

/** The message to show for a failed sign-in, setup or invite call (null: the countdown says it). */
export function failure(err: unknown, setUntil: (t: number) => void): string | null {
  if (err instanceof ApiError && err.code === "rate_limited") {
    setUntil(Date.now() + (err.retryAfterS ?? 60) * 1000);
    return null;
  }
  if (err instanceof ApiError && err.code === "validation_error")
    return "Check the fields: a valid email, and a password of at least 10 characters.";
  if (err instanceof NetworkError) return "Earthgrep can't be reached. Check your connection.";
  return err instanceof Error ? err.message : "Something went wrong. Try again.";
}
