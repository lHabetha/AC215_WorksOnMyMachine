# Morning report: assessor mode (overnight, 29 Nov 2026)

**Interim version, 6:30 AM ET.** Work goes on. All accuracy numbers are preliminary. Times are Boston ET.

## 1. What you must do

1. **The Anthropic usage limit.** The team's workspace reached its own usage limit at about 4:10 AM ("You will regain access on
   2026-12-01 at 00:00", time zone not stated). **My batches added to it** ($21.17, see section 4), and I do not know how much
   was used before tonight. The agent on app and dev is built to switch to the fallback key on this error, but **I did not test
   that switch**. Please try one search on app.earthgrep.com. If you want the full first look sooner, raise the limit in
   the Anthropic console. I have made no paid calls since then, and I have not used the fallback key.
2. **Between about 2:48 and 2:51 AM, my 80 parallel Haiku calls reached the organisation's limit on concurrent requests,**
   which app and dev share. Users may have seen slow or failed answers. I stopped the run. Direct calls are now limited to 8
   at a time, and bulk work goes through the Batch API.
3. Nothing else.

## 2. What is live, and how to try it

Open **https://dev.earthgrep.com**, sign in, and click **Assessor** at the top (next to Search). The direct link is
https://dev.earthgrep.com/assessor.

- **Try these addresses:** `49 Brant Way, Hyannis` (a new pool and a bigger patio), `25 Shorey Road, Hyannis` (a covered pool)
  and `328 Pheasant Hill Circle, Cotuit` (no visible change).
- **Try these questions:** `properties in Hyannis that built a pool`, `biggest additions in Barnstable`,
  `new houses in Chatham`.
- Every address on Cape Cod opens the aligned 2023 and 2025 photos with the lot line. Addresses work however people write
  them (99.9 % in the top five for other spellings, 99.7 % with one typo; one of the two test seeds was partly used for
  tuning).
- You can mark each change Confirmed, Not a change or Follow up, with a note. Reviews survive new releases. Lists export
  to CSV, and a property can be printed (print layout not fully checked).
- app.earthgrep.com is unchanged, and a release to it keeps the mode off (`app.env`).

**How much is checked** (release `ma-20261129d`; dev switches to it with the PR that brings this report):

| | Properties |
|---|---|
| Likely change | 1,687 |
| Possible change (marked, ranked lower) | 163 |
| No visible change | 6,940 |
| Not checked yet | 152,128 |

- **About a third of Barnstable** had a first look at the whole property. Only there can the app say "No visible
  change".
- **Everywhere else** (the rest of Barnstable and the other 14 towns), I only checked places where MassGIS drew a building
  outline from its 2025 photo. Pools, decks and other changes have not been looked for there, and the app says so.

## 3. Methods and numbers

The full table and its limits are in [`EVALUATION.md`](../../experiments/ma-assessor/EVALUATION.md); the decision is D47.

| Method (DEV half, any change) | Average precision |
|---|---|
| **First look, then a close-up check (the product)** | **0.66** |
| First look, then a Sonnet close-up check | 0.60 |
| One look: Sonnet / Haiku | 0.53 / 0.41-0.45 |
| Best mix of classic and trained models | 0.47 |
| Classic / two-photo network / building segmentation / MassGIS outlines / pools | 0.35 / 0.34 / 0.26 / 0.25 / 0.14 |

**Why the winner:** one look finds many spots but is wrong too often. A close-up of each spot fixes that. **"Likely" changes are
right 99 % of the time (95-100 %), but the product finds only 46 % of the changes (35-58 %)**, even where it had a full first look.
It found all 8 labelled new buildings, 73 % of outbuildings, 70 % of pools, 30 % of decks and 26 % of additions. The median size error is
6 %. "No visible change" was right for 94 %.

**Do not quote these numbers to a customer yet.** The rows do not use exactly the same data, the labels are not final, and
the test half is unused. Labellers and checkers are all Claude models, so they can share mistakes. Nobody has checked
anything on site, and all labels are from Barnstable.

## 4. Cost and servers (so far)

- **Anthropic API: $21.17** (Sonnet $15.34, Haiku $5.83). Everything is in my log. I cancelled two batches of 1,846 requests before they showed any results. If any had already run, they are not
  in this total.
- **AWS: about $14** at 6:25 AM, rough. One server, `ma-night-batch` (`i-05826ec4db147c4a5`, c6id.16xlarge, about $3.23 an hour,
  started about 2:08 AM). **It is still running** because it builds the releases. It terminates itself after 24 hours. S3
  storage for the photos, packs and work files is not in this estimate.
- **Claude plans:** your weekly usage went from 9 % to 38 % (6:12 AM). Harvard built the backend, most of the interface and
  some labels, then reached its 5-hour limit at about 3:17 AM (it resets at 7:10 AM).

## 5. Not done yet, and next

1. **Final labels and the one test run:** 234 second labels, then a third look at every disputed finding (168 in the random
   part, more in the rest).
2. **2,396 more close-up checks in Barnstable.** 1,319 properties still wait for one before they can get a result.
3. **The first look** for the rest of Barnstable (about 18,200 views, about $9) and the other 14 towns (136,321 views, about $68). It needs the API. The
   close-up checks after it are the bigger cost: there is no API price for the agents' method yet.
4. **Higher recall** for additions, decks and solar panels. Checking more of the weaker pointers helped so far.
5. **Before you sell it:** have an assessor check a sample on site, and let legal check the ImageNet-trained weights if a trained model
   is ever used (the live product uses none).
6. The area question is read by rules while the API limit is on. The Claude version has never run with the real API.

## 6. The AWS login

You signed in once in the Claude app's browser. At 1:40 AM I renewed the CLI login there **without Google**, once as a
test and once for real. The CLI then renewed its 15-minute keys by itself, and the login still worked at 6:18 AM. **I do
not know when the browser session ends, and I have not renewed the login after it ended.** If AWS asks for Google
again, it needs you. Do not open the AWS console from the portal in that browser: the pop-up blocks me, and only you can
close it. Long jobs run on the server with its own role, so they do not need the login.

## Also worth knowing

- **MassGIS's `parcel_backup/` folder** can be read by anyone and holds database backups. They are not a published product, so I
  did not open or use them.
- **Town records have different ages** (Chatham FY2018, Falmouth FY2022, Barnstable FY2026). The app shows the year and never
  claims that something is or is not on the record.
- **One backend test fails on this Mac** (`test_prune_builds`), on unchanged `main` too: its script uses `df --output`, which
  macOS does not have. I have not shown that it passes on Linux.
- **The labellers shared a temp folder** and overwrote each other's helper scripts. I checked all 1,198 labels that were
  done at 3:53 AM and found no problem. One labeller deleted an empty `/tmp/null` outside the project, so anything it held
  before is lost.
- I never touched your `Pulumi.prod.yaml` change, never ran Pulumi, and deleted nothing in S3.
