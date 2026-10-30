// Status words just above the composer while a turn runs: Linus's 80 phrases, verbatim (status-words-v2, 30 Oct).
// A new one every 4.5 s, random without repeats until all are used, typed in character by character (the whole
// phrase in under 1 s), then "…" unless the phrase already ends in its own punctuation. Edit the list freely.

export const ALL_WORDS: readonly string[] = [
  "Asking the internet, respectfully",
  "Consulting the compass",
  "Squinting from satellites",
  "Holding the map to the light",
  "Double-checking with a magnifying glass",
  "Telling lookalikes apart",
  "Finding",
  "Locating",
  "Searching",
  "Advancing",
  "Exploring",
  "Calling Dora the Explorer",
  "Asking National Geographic for help",
  "Hacking into satellites",
  "Scouting",
  "Mapping",
  "Wayfinding",
  "Orienteering",
  "Geolocating",
  "Pathfinding",
  "Circumnavigating",
  "Roaming",
  "Trekking",
  "Prospecting",
  "Dowsing",
  "Pinpointing",
  "Orbiting",
  "Island-hopping",
  "Pixel-peeping",
  "Acclimatizing",
  "Reticulating coastlines",
  "Dead-reckoning (badly)",
  "Bribing a pigeon for directions",
  "Getting the Moon's second opinion",
  "Consulting a very old atlas",
  "Failing to refold the map",
  "Holding the map upside down",
  "Finding the you-are-here dot",
  "Ignoring the GPS voice",
  "Arguing with the GPS",
  "Circling the roundabout again",
  "Taking the scenic route",
  "Walking in circles, confidently",
  "Insisting we're not lost",
  "Stopping to ask directions",
  "Trusting the napkin map",
  "Double-checking which way is north",
  "Zooming and enhancing",
  "Shooing clouds out of frame",
  "Telling snow from clouds",
  "Mistaking cows for boulders",
  "Subtracting the atmosphere",
  "Correcting for Earth's curvature",
  "Peeking in near-infrared",
  "Sniffing spectral signatures",
  "Wait, the earth is flat?!",
  "Adjusting for continental drift",
  "Spinning the globe dramatically",
  "Venturing where dragons be",
  "Going boldly off the map",
  "Ruling out El Dorado",
  "Spotting Waldo, finally",
  "Phoning a friend at NASA",
  "Cc'ing the Royal Geographical Society",
  "Releasing the carrier pigeons",
  "Asking an albatross about tailwinds",
  "Following a suspiciously confident duck",
  "Interviewing a well-traveled tortoise",
  "Riding the jet stream",
  "Reading messages in bottles",
  "Consulting the tide tables",
  "Tapping the compass glass",
  "Marking the spot with X",
  "Pacing ten steps north",
  "Claiming the window seat",
  "Writing postcards from orbit",
  "Renting a very patient camel",
  'Learning "where" in 40 languages',
  "Navigating by vibes alone",
  "Inflating the hot-air balloon",
];
export const STATUS_EVERY_MS = 4500;
/** Typing: about 30 ms a character, faster for long phrases so each one is typed within TYPE_TOTAL_MS. */
export const TYPE_CHAR_MS = 30;
export const TYPE_TOTAL_MS = 900;
export const typeStepMs = (phrase: string) => Math.min(TYPE_CHAR_MS, TYPE_TOTAL_MS / Math.max(1, phrase.length));

/** A bag of words drawn at random without repeats; it refills when empty, never repeating the last word first. */
function bag(words: readonly string[], rng: () => number) {
  let left: string[] = [];
  let last: string | null = null;
  return () => {
    if (!left.length) left = words.filter((w) => w !== last || words.length === 1);
    const i = Math.floor(rng() * left.length);
    const w = left.splice(i, 1)[0]!;
    last = w;
    return w;
  };
}

/** What follows a typed phrase: "…", unless it already ends in punctuation ("Wait, the earth is flat?!"). */
export const ending = (phrase: string) => (/[.!?…]$/.test(phrase) ? "" : "…");

/** next() gives the next phrase from the whole pool (without its ending: the typing adds it at the end). */
export function statusWords(rng: () => number = Math.random) {
  return bag(ALL_WORDS, rng);
}
