// "/": the landing page. Short on purpose (stealth for MS2): what it does, one button.
import { Link } from "react-router";
import { Wordmark } from "../components/Bits";

export default function Landing() {
  return (
    <main
      className="flex min-h-dvh flex-col bg-ground px-5"
      style={{
        backgroundImage: "radial-gradient(rgb(54 245 108 / 0.07) 1px, transparent 1px)",
        backgroundSize: "24px 24px",
      }}
    >
      <header className="mx-auto flex w-full max-w-5xl items-center py-5">
        <Wordmark />
      </header>
      <section className="mx-auto flex w-full max-w-5xl flex-1 flex-col justify-center pb-24">
        <h1 className="max-w-2xl text-4xl leading-tight font-medium text-ink sm:text-5xl">
          Search the Earth by what places are like.
        </h1>
        <p className="mt-5 max-w-xl text-lg text-ink-2">
          Describe a kind of place. Earthgrep finds places that look like it across the United States and shows them on
          a map.
        </p>
        <Link
          to="/try"
          className="mt-10 w-fit rounded-lg bg-phosphor px-6 py-3 font-medium text-ground hover:bg-phosphor/90"
        >
          Try now
        </Link>
      </section>
      <footer className="mx-auto w-full max-w-5xl py-5 font-mono text-[11px] text-muted">
        Early preview. Results are similar places, not verified facts.
      </footer>
    </main>
  );
}
