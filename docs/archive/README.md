# docs/archive

Historical documents, kept for the record. Nothing here is current; see [`../README.md`](../README.md) for what replaced each one.

| file | date | superseded by |
|---|---|---|
| [`project-description.md`](project-description.md) | Sep 2026 | root `README.md`, `docs/CONTEXT.md`, the MS1 proposal in `docs/milestones/ms1/` |
| [`ideas-shortlist.md`](ideas-shortlist.md) | 10 Sep 2026 | the MS1 proposal |

## Large files moved to the bucket

These PDFs were over 5 MB and were removed from the tree on 19 Oct 2026. They are still in git history, and the HTML version of each stays in [`docs/reports/`](../reports/).

| file | size | bucket path | HTML in the repo |
|---|---|---|---|
| test 6 report (OSM airports) | 16.2 MB | `gs://earthgrep-dev-layers/reports/2026-09-24-test6-osm-airports.pdf` | [`2026-09-24-test6-osm-airports.html`](../reports/2026-09-24-test6-osm-airports.html) |
| test 5 report (seed objects) | 7.1 MB | `gs://earthgrep-dev-layers/reports/2026-09-24-test5-seed-objects.pdf` | [`2026-09-24-test5-seed-objects.html`](../reports/2026-09-24-test5-seed-objects.html) |

Download (project `earthgrep-dev`): `CLOUDSDK_ACTIVE_CONFIG_NAME=earthgrep gcloud storage cp gs://earthgrep-dev-layers/reports/<file> .`
