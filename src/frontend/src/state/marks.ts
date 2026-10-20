// The user's Yes or No on places, kept in this browser (localStorage "eg.marks.v1") until the API takes feedback.
import { useCallback, useState } from "react";

export type Mark = "right" | "wrong";
const KEY = "eg.marks.v1";

function load(): Record<string, Mark> {
  try {
    const m = JSON.parse(localStorage.getItem(KEY) ?? "{}") as unknown;
    return m && typeof m === "object" ? (m as Record<string, Mark>) : {};
  } catch {
    return {};
  }
}

export function useMarks() {
  const [marks, setMarks] = useState(load);
  /** The same answer twice takes it back. */
  const mark = useCallback(
    (key: string, value: Mark) =>
      setMarks((m) => {
        const next = { ...m };
        if (next[key] === value) delete next[key];
        else next[key] = value;
        try {
          localStorage.setItem(KEY, JSON.stringify(next));
        } catch {
          // private mode or full: marks last for this page only
        }
        return next;
      }),
    [],
  );
  return { marks, mark };
}
