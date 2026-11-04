// A download card's button (FileCards): fetch the file the agent wrote with the session, then save it under its name.
import { ApiError } from "../api/client";
import type { components } from "../api/schema";
import { saveBlob } from "../lib/export";
import { FILE_WORDS } from "../lib/words";

export type FileData = components["schemas"]["FileData"];
export type Fetch = (url: string) => Promise<Blob>;

/** Fetches the file and saves it under its name; the error to show, or null when it worked. */
export async function getFile(f: FileData, fetch: Fetch, save = saveBlob): Promise<string | null> {
  try {
    save(f.name, await fetch(f.url));
    return null;
  } catch (e) {
    return e instanceof ApiError ? e.message : FILE_WORDS.failed;
  }
}
