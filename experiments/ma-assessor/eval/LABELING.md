# How the evaluation set is labelled

Two labellers look at each view on their own, **without seeing the output of any method**, and follow these rules. A
third look settles every disagreement. The labellers are Claude models (Opus 5.5 and Fable 5.2), not people, and the
final review is by Claude too. No town or site visit has confirmed a label. Say so wherever the numbers are used.

Picture: 2023 left (15 cm), 2025 right (7.5 cm), the same ground, north up, the parcel in yellow, a scale of 0 to 1000
on the edges of each photo.

## A change counts when all of this is true

1. It is a lasting physical change between the two photos, not a change of light, season or camera.
2. More than half of it is inside the yellow line. (Also inside when a building or pool clearly belongs to this parcel
   and only leans over the line.) Something mostly on a neighbour's lot does not count: put it in `note`.
3. It could matter for the assessed value. Smallest sizes: addition 40 sq ft; deck, porch or patio 80 sq ft (new or
   grown by that much); outbuilding 60 sq ft; paving 300 sq ft (new or grown); solar 4 panels; any pool.

| kind | Use it for | Not for |
|---|---|---|
| new_building | a new main building on a lot without one, or one that replaced a demolished main building | a garage or shed |
| addition | the footprint of the main building grew; an attached garage was added; a one-storey part clearly got a second storey | a roof that only leans differently |
| outbuilding | a new detached garage, barn, shed, cottage, greenhouse, pool house | tents, tarps, containers, boats |
| pool | a new in-ground or above-ground pool (under a cover too), or one replaced by a clearly bigger one; a hot tub alone is `other` | covered against open |
| deck | a new or bigger deck, porch, veranda or patio | a deck that was only blurred, shaded or repainted |
| solar | new panels on a roof or the ground | skylights, dark roofs |
| paving | a new or clearly bigger driveway, parking area or court, also gravel that replaced lawn or trees | resurfacing, wet or bright asphalt |
| dock | a new or clearly longer dock or pier | floats taken out for the winter |
| demolition | a building that is gone (also when a new one stands there: label both) | a removed tent |
| site_work | ground cleared for building, a foundation, a hole for a pool, or a building site whose main thing is not there yet in 2025 | gardening, a few felled trees |
| other | another clear change that matters for the value, such as a tennis court, a large wall or a hot tub | |

- A building under construction in both photos: label what was added (a frame or walls in 2023 and a finished house in
  2025 = `new_building`, note "under construction in 2023"). Already roofed in 2023 = not new.
- A new house with a new driveway and patio: one entry per thing, each with its own polygon.
- A new roof cover, repainting, or a pool cover taken on or off is no change.
- Hidden under trees or deep shadow in one photo, and no way to tell: do not guess. `unclear` with a note.

## What to write for each view

```json
{"parcel_id": "F_...", "view": 0, "verdict": "change | none | unclear",
 "changes": [{"kind": "pool", "what": "in-ground pool behind the house, dark cover", "sure": true,
              "where": [[610, 420], [700, 420], [700, 480], [610, 480]]}],
 "note": ""}
```

- `verdict` is `change` when at least one entry is `sure`; `unclear` when there are only unsure entries or it cannot be
  seen; otherwise `none`. `sure`: you would tell an assessor to go and look, and expect to be right 9 times out of 10.
- `where`: the outline of the **changed part only** in the 2025 photo (2023 photo for a demolition), 3 to 12 points,
  in the 0 to 1000 scale. For an addition, trace only the new part. Sizes are computed from this outline.
- Most views have no change. Look anyway: go round the house, then the yard, then the edges. Compare shapes and their
  places next to fixed things, not colours. When a spot looks different, zoom in (crop both photos at that spot and
  enlarge them) before you decide.
