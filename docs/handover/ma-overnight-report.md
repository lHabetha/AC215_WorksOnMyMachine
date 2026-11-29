# Morning report: assessor mode (overnight, 29 Nov 2026)

**Final version, 9:00 AM ET.** Times are Boston ET.

## 1. What you must do

1. **The Anthropic usage limit.** The team's workspace reached its own usage limit at about 4:10 AM ("You will regain access on
   2026-12-01 at 00:00", time zone not stated). **My batches added to it** ($21.17, see section 4), and I do not know how much
   was used before tonight. The agent on app and dev is built to switch to the fallback key on this error, but **I did not test
   that switch**. Please try one search on app.earthgrep.com. If you want the full first look sooner, raise the limit in
   the Anthropic console. I have made no paid calls since then, and I have not used the fallback key.
2. **Between about 2:48 and 2:51 AM, my 80 parallel Haiku calls reached the organisation's limit on concurrent requests,**
   which app and dev share. Users may have seen slow or failed answers. I stopped the run. Direct calls are now limited to 8
   at a time, and bulk work goes through the Batch API.
3. **GitHub Actions is still blocked by its billing limit** (known: file 01 says no minutes until 1 Dec). The checks on all my
   PRs show as failed. On #385, GitHub says the jobs never started. The local checks replaced them. The only failure is `test_prune_builds`,
   which also fails on this Mac on unchanged `main`, so **I have not shown that it passes on Linux**. Before the MS4 cut,
   please run `make ci-local` on a Linux machine, or look at CI when the minutes are back.
4. **Decide if you want to show this to assessors.** It is not on app.earthgrep.com; that stays with you. Read section 3 first: it
   is careful about what it flags, but it misses about half of the changes. Two thirds of Barnstable and the other 14 towns
   have had no full first look.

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
  to CSV, and a property prints on one white page.
- I checked the final release on dev at 1440 px and at phone width (390 px): the three addresses, two area questions and
  a printed property. Five more questions went through the API. Nothing runs off the side on the phone. The browser log shows
  one missing MassGIS background map tile at a wide zoom. It changes nothing.
- app.earthgrep.com is unchanged, and a release to it keeps the mode off (`app.env`).

**How much is checked** (release `ma-20261129f`, live on dev):

| | Properties |
|---|---|
| Likely change | 1,992 |
| Possible change (marked, ranked lower) | 252 |
| No visible change | 7,865 |
| Not checked yet | 150,809 |

- **Barnstable:** 9,124 of 26,873 properties have a result: 1,022 likely, 237 possible and 7,865 "No visible change".
  17,749 are not checked. About a third had a first look at the whole property. Only there can the app say "No
  visible change".
- **The other 14 towns and the rest of Barnstable:** I only checked places where MassGIS drew a building outline from its 2025 photo (970 likely
  and 15 possible changes in the other towns). Pools, decks and other changes have not been looked for there, and the app says so.
  **So "pools in Chatham" finds 0 because nothing looked for pools there.**

## 3. Methods and numbers

The full table and its limits are in [`EVALUATION.md`](../../experiments/ma-assessor/EVALUATION.md); the decision is D47.
I set the method on the DEV half, froze it, then scored the TEST half once (349 properties). **All numbers below are
TEST unless they say DEV.** Brackets are 90 % intervals. AP is average precision, for any change. The product uses its
"likely" cut-off. The others use their best F1 cut-off from DEV.

| Method | AP | Precision | Recall |
|---|---|---|---|
| **First look, then a close-up check (the product, "likely")** | 0.61 (0.56-0.74) | **0.99** (0.97-1.00) | 0.48 (0.37-0.59) |
| One look, Sonnet | 0.66 (0.58-0.76) | 0.49 | 0.71 |
| Best mix of classic and trained models (M + A + B + E) | 0.61 (0.50-0.72) | 0.55 | 0.56 |
| First look, then a Sonnet close-up check | 0.60 (0.54-0.72) | 0.63 | 0.71 |
| One look, Haiku (4 runs) | 0.42-0.49 | 0.35-0.44 | 0.45-0.69 |
| Two-photo network / classic / building segmentation | 0.44 / 0.34 / 0.34 | 0.40 / 0.30 / 0.22 | 0.41 / 0.55 / 0.56 |
| MassGIS outlines / pool detector | 0.26 / 0.23 | 0.35 / 0.40 | 0.18 / 0.08 |

**Why this method won:** not because of AP, where TEST shows no clear winner. It won because an assessor has to trust each
"likely" result. On DEV, when precision must be at least 95 %, it finds **53 %** of the changes; every other method finds 9 % at most. (The
cut-offs for this comparison were picked on the same DEV data. I added it after the TEST run, and it changed nothing.)

**What the numbers mean for you (TEST):**
- **"Likely" was right 99 % of the time, but the product found only 48 % of the changes.** It found all 5 new buildings, and
  73 % of additions (DEV: 33 %), 54 % of pools (72 %), 43 % of decks (44 %), 38 % of outbuildings (53 %) and 31 % of solar
  panels (39 %). These groups are small (5 to 36 properties), so the numbers move a lot between the halves.
- **"No visible change" was right for 90 %** (86-93 %). About 1 in 10 of those properties does have a change.
- **Size:** median error 10 %, 78 % within 30 % (87 changes). One in ten is off by 89 % or more. Every outline and label is
  Claude's, and no one measured anything on the ground.
- **The last 1,602 close-up checks raised the recall on DEV from 0.39 to 0.51.**

**Do not quote these numbers to a customer without saying how they were made.** The labellers, the third look and the
checkers are all Claude models, so they can share mistakes. The two labellers agreed on 76 % of the views (kappa 0.57). Of 484 disputed
findings, 212 stayed unsure and count neither way. Nobody has checked anything on site, and all labels are from Barnstable. Have an assessor
check a sample first.

## 4. Cost and servers

- **Anthropic API: $21.17** (Sonnet $15.34, Haiku $5.83). Everything is in my log. I cancelled two batches of 1,846 requests
  before they showed any results. If any had already run, they are not in this total. I made no paid calls after about 4:10 AM.
- **AWS: about $22** (rough: server hours at the on-demand price), so about $43 with the API, below the $100 line. This leaves out S3
  storage. The 47 GB of photos cost about $1 a month. I have not priced the packs, releases and work files.
- **Servers:**

| Server | State |
|---|---|
| `ma-night-batch` (`i-05826ec4db147c4a5`, c6id.16xlarge, about $3.23 an hour) | **terminated at 8:53 AM**, after about 6.7 hours. Its disk was set to delete with it |

  I started no other server, and no server or disk tagged `Owner=ma-night` is left. Before it stopped, I copied the two
  build inputs that were only on it to `s3://earthgrep-data-094028239533-usw2/research/ma-night/final-v1/` (checksums
  match), so the next release can be built on a new server.
- **Claude plans:** your weekly usage went from 9 % to 49 % (8:54 AM). That includes anything else that ran on your account. Your limit to
  start ending was 70 %. Harvard built the backend, most of the interface and some of the labels. It reached its 5-hour limit at
  about 3:17 AM and again at about 7:25 AM (it resets at 12:10 PM). The last 79 labels, the third look and 1,602 close-up checks ran on
  your plan.

## 5. Not done, and next

1. **The first look for the rest of Barnstable** (about 18,200 views, about $9) **and the other 14 towns** (136,321 views,
   about $68). **Stage 3 (the whole Cape) is only partly done:** every property has aligned photos, but only Barnstable
   was partly searched for pools, decks and other changes. This needs the API: the limit ends on 1 Dec, or sooner if you raise it. I considered using
   agents for Barnstable without the API. I estimated about 47 % of your weekly usage (5,500 sheets), plus close-ups, so I stopped
   before any agent ran. The close-up checks after the first look are the bigger cost, and there is no API price for the agents' method yet.
2. **More recall.** Additions, decks and solar panels need more pointers. One untested idea is to use the model
   mix as extra pointers. TEST has been used, so any new method needs new labels for a fair test.
3. **Before you sell it:** have an assessor check a sample on site, and let legal check the ImageNet-trained weights if a
   trained model is ever used (the live product uses none).
4. **The Claude reader for area questions** has never run with the real API. Rules read them for now.

## 6. The AWS login

You signed in once in the Claude app's browser. At 1:40 AM I renewed the CLI login there **without Google**, once as a
test and once for real. The CLI then renewed its 15-minute keys by itself, and the login still worked at 8:54 AM. **I do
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
- **The labellers shared a temp folder** and overwrote each other's helper scripts. A check of all 1,432 labels
  found no problem. One labeller deleted an empty `/tmp/null` outside the project, so anything it held
  before is lost.
- I never touched your `Pulumi.prod.yaml` change, never ran Pulumi, and deleted nothing in S3.
