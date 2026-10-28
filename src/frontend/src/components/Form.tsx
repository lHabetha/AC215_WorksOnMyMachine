// Form pieces shared by the sign-in, invite and users screens.
const field =
  "mt-1.5 block w-full rounded-lg bg-panel px-3 py-2.5 text-ink ring-1 ring-line focus:ring-phosphor/60 focus:outline-none";
export const primary =
  "w-full rounded-lg bg-phosphor py-2.5 font-medium text-ground disabled:bg-raised disabled:text-muted";

export function Field(props: {
  label: string;
  type?: string;
  value: string;
  onChange: (v: string) => void;
  autoComplete: string;
  autoFocus?: boolean;
  hint?: string;
}) {
  return (
    <label className="block">
      <span className="text-sm text-ink-2">{props.label}</span>
      <input
        type={props.type ?? "text"}
        autoComplete={props.autoComplete}
        autoFocus={props.autoFocus}
        value={props.value}
        onChange={(e) => props.onChange(e.target.value)}
        className={field}
      />
      {props.hint && <span className="mt-1 block text-xs text-muted">{props.hint}</span>}
    </label>
  );
}
