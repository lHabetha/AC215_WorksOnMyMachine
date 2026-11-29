// The one input of assessor mode. An address opens a property; anything else is a question about an area. The list
// under it always says what Enter will do: the top row is what Enter does, and it carries the "Enter" mark. A text
// that starts with a house number puts addresses first; any other text puts the area search first. Addresses are
// looked up on Earthgrep's own API only.
import { Fragment, useEffect, useId, useRef, useState } from "react";
import { suggest, type Suggestion } from "./api";
import { looksLikeAddress } from "./route";
import { MATCH_WORD, place, TEXT } from "./words";

type Option = { type: "address"; item: Suggestion } | { type: "ask" };

interface Props {
  shown: string; // the text of what is open now (a question, or an address); follows the address bar
  onOpen: (s: Suggestion) => void;
  onAsk: (q: string) => void;
  autoFocus?: boolean;
  onProblem?: (e: unknown) => void; // the lookup failed (session ended, offline)
}

export default function SearchBox({ shown, onOpen, onAsk, autoFocus, onProblem }: Props) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const [text, setText] = useState(shown);
  const [seen, setSeen] = useState(shown);
  if (shown !== seen) {
    setSeen(shown);
    setText(shown);
  }
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<Suggestion[]>([]);
  const [itemsFor, setItemsFor] = useState("");
  const [active, setActive] = useState(0);
  const [wantEnter, setWantEnter] = useState(false);

  const q = text.trim();
  const addressFirst = looksLikeAddress(q);
  const loading = q.length >= 2 && itemsFor !== q;
  const fresh = itemsFor === q ? items : [];
  const addresses: Option[] = fresh.map((item) => ({ type: "address", item }));
  const ask: Option[] = q.length >= 2 ? [{ type: "ask" }] : [];
  const options = addressFirst ? [...addresses, ...ask] : [...ask, ...addresses];
  const at = Math.min(active, Math.max(0, options.length - 1));

  useEffect(() => {
    if (q.length < 2 || !open) return;
    const ctl = new AbortController();
    const timer = setTimeout(() => {
      suggest(q, ctl.signal)
        .then((r) => {
          setItems(r.items ?? []);
          setItemsFor(q);
        })
        .catch((e: unknown) => {
          if (ctl.signal.aborted) return;
          setItems([]);
          setItemsFor(q);
          onProblem?.(e);
        });
    }, 130);
    return () => {
      clearTimeout(timer);
      ctl.abort();
    };
  }, [q, open, onProblem]);

  const choose = (o: Option | undefined) => {
    if (!o) return;
    setOpen(false);
    setWantEnter(false);
    if (o.type === "address") {
      setText(o.item.address);
      onOpen(o.item);
    } else onAsk(q);
  };

  // Enter came before the addresses did: open the first one as soon as it is here. When there is none, the list
  // stays open and says so; it does not quietly turn the address into an area search.
  const first = options[0];
  useEffect(() => {
    if (!wantEnter || loading) return;
    queueMicrotask(() => {
      setWantEnter(false);
      if (first?.type === "address") choose(first);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- acts once, when the lookup ends
  }, [wantEnter, loading]);

  const key = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!open) return setOpen(true);
      if (!options.length) return;
      const d = e.key === "ArrowDown" ? 1 : -1;
      setActive((at + d + options.length) % options.length);
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (q.length < 2) return;
      if (open && addressFirst && loading) return setWantEnter(true);
      if (!open && addressFirst && itemsFor !== q) {
        setOpen(true);
        return setWantEnter(true);
      }
      choose(open ? options[at] : options[0]);
    } else if (e.key === "Escape") {
      if (open) {
        e.preventDefault();
        e.stopPropagation();
        setOpen(false);
      } else input.current?.blur();
    } else if (e.key === "Home" && open && options.length && e.altKey) setActive(0);
  };

  const showList = open && q.length >= 2;
  const optionId = (i: number) => `${id}-o${i}`;
  return (
    <div className="sb" role="search" data-open={showList || undefined}>
      <label className="sr" htmlFor={`${id}-in`}>
        {TEXT.inputLabel}
      </label>
      <svg className="sb-icon" viewBox="0 0 16 16" aria-hidden="true">
        <circle cx="7" cy="7" r="4.5" />
        <path d="M10.5 10.5 14 14" />
      </svg>
      <input
        ref={input}
        id={`${id}-in`}
        type="text"
        role="combobox"
        aria-expanded={showList}
        aria-controls={`${id}-list`}
        aria-autocomplete="list"
        aria-activedescendant={showList && options.length ? optionId(at) : undefined}
        autoComplete="off"
        autoCorrect="off"
        autoCapitalize="off"
        spellCheck={false}
        enterKeyHint="search"
        placeholder={TEXT.inputHint}
        value={text}
        autoFocus={autoFocus}
        onChange={(e) => {
          setText(e.target.value);
          setActive(0);
          setOpen(true);
        }}
        onFocus={() => q !== shown && setOpen(true)}
        onClick={() => q.length >= 2 && setOpen(true)}
        onBlur={() => {
          setOpen(false);
          setWantEnter(false);
        }}
        onKeyDown={key}
      />
      {text && (
        <button
          type="button"
          className="sb-clear"
          aria-label="Clear"
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => {
            setText("");
            setOpen(false);
            input.current?.focus();
          }}
        >
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <path d="m4 4 8 8M12 4l-8 8" />
          </svg>
        </button>
      )}
      <ul id={`${id}-list`} className="sb-list" role="listbox" aria-label="What Enter will open" hidden={!showList}>
        {showList &&
          options.map((o, i) => {
            const before = options[i - 1];
            const match = o.type === "address" ? (o.item.match ?? "exact") : "";
            const heading =
              o.type === "address" &&
              MATCH_WORD[match] &&
              (before?.type !== "address" || (before.item.match ?? "exact") !== match)
                ? MATCH_WORD[match]
                : null;
            return (
              <Fragment key={o.type === "ask" ? "ask" : o.item.id}>
                {heading && (
                  <li className="sb-head" role="presentation">
                    {heading}
                  </li>
                )}
                <li
                  id={optionId(i)}
                  role="option"
                  aria-selected={i === at}
                  className="sb-opt"
                  data-type={o.type}
                  onMouseDown={(e) => e.preventDefault()}
                  onMouseMove={() => i !== at && setActive(i)}
                  onClick={() => choose(o)}
                >
                  {o.type === "ask" ? (
                    <span className="sb-main">
                      <span className="sb-kind">{TEXT.searchArea}</span>
                      {q}
                    </span>
                  ) : (
                    <span className="sb-main">
                      {o.item.address}
                      <span className="sb-place">{place(o.item)}</span>
                    </span>
                  )}
                  {i === at && (
                    <span className="sb-does" aria-hidden="true">
                      {o.type === "ask" ? TEXT.searchArea : TEXT.openProperty}
                      <kbd>Enter</kbd>
                    </span>
                  )}
                </li>
              </Fragment>
            );
          })}
        {showList && addressFirst && (loading || !addresses.length) && (
          <li className="sb-none" role="presentation">
            {loading ? "Looking up addresses" : TEXT.noAddress}
          </li>
        )}
      </ul>
    </div>
  );
}
