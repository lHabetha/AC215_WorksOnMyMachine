// After a deploy the page may still run the old app: when /health names a different version than this bundle was
// built from (VITE_APP_VERSION, the image's git sha), a small banner offers a reload. Checked every 2 min and when
// the tab comes back; nothing shows in development (version "dev" or unset) or on the mock.
import { useEffect, useState } from "react";
import { getHealth } from "../api/client";
import { CHAT_WORDS } from "../lib/words";
import { isNewVersion, real } from "./version";

const BUNDLE = import.meta.env.VITE_APP_VERSION ?? "";

export default function VersionBanner() {
  const [server, setServer] = useState<string | null>(null);
  useEffect(() => {
    if (!real(BUNDLE)) return;
    let live = true;
    const check = () =>
      getHealth().then(
        (h) => live && setServer(h.version ?? null),
        () => undefined,
      );
    void check();
    const t = setInterval(() => !document.hidden && void check(), 120_000);
    const back = () => !document.hidden && void check();
    document.addEventListener("visibilitychange", back);
    return () => {
      live = false;
      clearInterval(t);
      document.removeEventListener("visibilitychange", back);
    };
  }, []);
  if (!isNewVersion(BUNDLE, server)) return null;
  return (
    <div className="eg2-banner" role="status">
      {CHAT_WORDS.newVersion}
      <button type="button" onClick={() => location.reload()}>
        {CHAT_WORDS.reload}
      </button>
    </div>
  );
}
