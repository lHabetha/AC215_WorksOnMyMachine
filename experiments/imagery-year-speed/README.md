# Older-year image speed (25 Nov 2026)

Why the agent's image checks for an older year are slow outside the US, and what the two flags on branch
`feat/tools-wayback-faster` buy (`wayback_first_releases`, `imagery_year_race_s`; both off by default, see
[docs/imagery.md](../../docs/imagery.md), "Faster older-year chips"). Not a uv project and not run by CI.

**Places.** One dev chat, "Show me deforested areas in Ontario since 2020" (chat `7297d69b`, job `0a27841f`): its 30
OSM forest examples (find_examples checks a "lost" search's examples on a 2020 image) and its 100 round-1 results
(the change check: a 2020 image and the newest one). `places.json` keeps each place's centre and box (the checker's
image width comes from the box), `dev_labels.json` the labels the chat got on dev.

**Where.** The research VM (r7i.2xlarge, us-west-2, like the App VMs), code of `main` 125fd23 and the branch 50df415.
Every run is a fresh process with no `REDIS_URL`, so no chip or metadata cache carries over; 16 fetches at a time
(`AGENT_VISION_CONCURRENCY`). `AGENT_CHECK_ESRI=1` is dev's setting; `=0` drops Esri, so an older year comes from
Sentinel-2 only.

| Script | What |
|---|---|
| `bench_chips.py` | image fetch only, as the checker fetches (`chip_width`, `chip_pixels`, `ToolsChipSource`); times each source by wrapping `sources.SOURCES` and counts Wayback metadata calls |
| `label_check.py` | the production `HaikuChecker` on the same places (packaged prompts and caps, the lenient rule for examples); ~$0.045 per run |
| `compare_labels.py` | agreement between runs and with the dev chat |
| `hansen_score.py` | each run's labels against Hansen Global Forest Change v1.13 (loss 2021-2025) over each result's box |

Raw results (every run's JSON, with per-place timings, sources, labels and Haiku's reasons):
`s3://earthgrep-data-094028239533-usw2/research/anthony/imagery-year-speed-20261125/`. `hansen.json` here is the score
of every label run.

## Speed

Image fetch only (`bench_chips.py`), wall time for the batch:

| Run | 30 examples (2020) | 100 results (2020 + newest) | Wayback metadata calls | Esri images (ex. / res.) |
|---|---|---|---|---|
| Esri on (dev), run 1 | 41.1 s | 81.3 s | 1,330 | 13 / 44 |
| Esri on, run 2 | 17.9 s | 57.1 s | 1,330 | 13 / 44 |
| Sentinel-2 only, runs 1 and 2 | 2.8 s | 28.6 s | 0 | 0 / 0 |
| `wayback_first_releases=3` | 19.6 s | 43.5 s | 587 | 12 / 43 |
| `imagery_year_race_s=4` | 9.3 s | 42.3 s | 1,318 | 0 / 1 |
| both, runs a and b | 9.3 s | 43.2 s, 41.0 s | 536, 551 | 5-6 / 36-41 |

- Wayback asks up to 10 releases per image, all through one semaphore of 10 per process
  (`wayback_metadata_concurrency`), so with 16 images in flight most of the time is queueing (12,600 s of call time
  in run 1, 6,800 s in run 2). It found a 2020-era photo at only 44 % of places; the other 56 % paid the whole
  Wayback attempt and then fell back to Sentinel-2. Run-to-run variation is large (run 2 was twice as fast).
- Sentinel-2 alone: ~0.5 s per image, no errors.
- Asking 3 releases first cuts the calls by 56 % with the same share of Esri images in that run; the race alone
  returns almost only Sentinel-2 (Wayback rarely answers within 4 s while 1,300 calls queue); together, 9 s for the
  examples and about 40 % sharp images in the results.
- With Wayback fast, the change pairs wait on the newest image: in Ontario that is the province's orthophotos
  (`lio_on`, 8 requests at a time per process), 3.9-5.0 s per image when 100 pairs hit it at once. That, not Wayback,
  now bounds the 100 pairs at ~30-43 s.

## Labels

Agreement of the yes/no answers (`compare_labels.py`): a run against its repeat agreed on 94-96 of 100 results and 25-27
of 30 examples; Esri on against Sentinel-2 only on 82-86 and 20-22. So the image source changes about 1 in 6 change
labels, more than Haiku's own noise.

Against Hansen (a result is "lost" when >= 20 % of its box lost forest in 2021-2025; 60 of 100 are):

| Run | Esri images (results) | Accuracy | Precision | Recall |
|---|---|---|---|---|
| Esri on, run 1 | 43 | 0.67 | 0.68 | 0.87 |
| Esri on, run 2 | 43 | 0.65 | 0.66 | 0.85 |
| Sentinel-2 only, run 1 | 0 | 0.63 | 0.66 | 0.80 |
| Sentinel-2 only, run 2 | 0 | 0.61 | 0.65 | 0.77 |
| both flags | 38 | 0.62 | 0.65 | 0.82 |
| `wayback_first_releases=3` | 21 | 0.59 | 0.64 | 0.72 |
| dev chat | 0 (Sentinel-2) | 0.64 | 0.67 | 0.80 |

The same order holds with the line at 10 % and 40 %. Where the two Esri runs and the two Sentinel-2 runs each agreed
but disagreed with each other (12 results), Esri matched Hansen 8 times. **But the differences are within noise**: with
100 places one accuracy has a standard error of ~5 points, and 8 of 12 is not significant (two-sided p ~0.4). The
sharp images may help a little; this experiment cannot show it. The `wayback_first_releases=3` label run happened to
get only 21 Esri images (its timing run got 43), another sign of how much Wayback varies between runs. The examples
cannot be scored well: only 8 of the 30 OSM outlines' boxes are mostly forest by Hansen (the box takes in what is
around the outline); every run scored ~0.6.

Two things the runs turned up besides speed:
- Result 1 (93 % loss by Hansen) is labelled "lost" on the sharp 2020 image both times and "not lost" on Sentinel-2
  (and in the dev chat), with a reason that describes the clearcut: Haiku reads the 10 m pair wrong there.
- None of the 100 newest images (`lio_on`) has a capture date, so the change check cannot tell whether its "after"
  image is newer than 2020; parts of Ontario's orthophotos are older. Not confirmed as a cause of any wrong label.

## Conclusion

Speed: Wayback's metadata lookups are the cost, and the flags cut it (examples 18-41 s -> 9 s with both). Quality: not
shown to depend on the source at this sample size. Before turning either flag on in dev: the same comparison on more
places and other queries, and a look at `lio_on`'s concurrency and missing dates.

Data: Hansen/UMD/Google/USGS/NASA, Global Forest Change 2000-2025 v1.13 (CC-BY 4.0); OSM outlines (c) OpenStreetMap
contributors (ODbL). Imagery: Esri World Imagery Wayback, Copernicus Sentinel data, Ontario orthophotos (Open
Government Licence - Ontario).
