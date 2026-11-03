// The files the agent wrote in a turn (make_file, `file` events): one card each under the answer, saying what it is,
// how many places it holds and its size, with a Download button that fetches it with the session
// (GET /chats/{chat_id}/files/{file_id}) and hands it to the browser under its own name.
import { useState } from "react";
import { fetchFile } from "../api/client";
import { count, FILE_WORDS, fileSize } from "../lib/words";
import { getFile, type Fetch, type FileData } from "./getFile";

export default function FileCards({ files, fetch = fetchFile }: { files: FileData[]; fetch?: Fetch }) {
  if (!files.length) return null;
  return (
    <ul className="file-cards">
      {files.map((f) => (
        <FileCard key={f.file_id} file={f} fetch={fetch} />
      ))}
    </ul>
  );
}

function FileCard({ file: f, fetch }: { file: FileData; fetch: Fetch }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const save = async () => {
    setBusy(true);
    setError(null);
    setError(await getFile(f, fetch));
    setBusy(false);
  };
  return (
    <li className={`file-card f-${f.format}`}>
      <span className="file-kind">{FILE_WORDS.kind[f.format] ?? f.format.toUpperCase()}</span>
      <span className="file-name" title={f.name}>
        {f.name}
      </span>
      <span className="file-meta num">
        {count(f.places, "place")} · {fileSize(f.size)}
      </span>
      <button type="button" className="file-get" onClick={() => void save()} disabled={busy}>
        {busy ? FILE_WORDS.downloading : FILE_WORDS.download}
      </button>
      {error && (
        <span className="file-error" role="alert">
          {error}
        </span>
      )}
    </li>
  );
}
