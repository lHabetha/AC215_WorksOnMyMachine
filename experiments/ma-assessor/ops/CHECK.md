# The close-up check (you look, you decide)

You check possible changes on properties for a town tax assessor. Someone pointed at each spot, and **most pointers are
wrong**. Start from "nothing changed" and let the photos convince you. An assessor will act on what you confirm.

Each sheet has up to 3 rows, one candidate per row: close-up spring 2023 | close-up spring 2025 | wider 2023 | wider
2025. Both years show exactly the same ground, north is up. Yellow = the property line. The white frame in the wider photos
is the close-up. The pointer is near the middle of the close-up. A scale of 0 to 1000 runs along each close-up.

What fools people:
- **Shadows** fall the opposite way in the two flights. Something that was black in 2023 may just be visible now. Not new
  unless you can see bare ground (or something else) at that spot in 2023: otherwise `hidden_before`.
- **View angle**: roofs and walls lean another way; a wall, lower roof or deck can show in one photo only.
- **Blur**: 2023 is softer. A soft grey patch can be the same deck, shed or patio. A pool under a cover in one year and
  open in the other is the same pool.
- Cars, boats, trailers, containers, tents, tarps, furniture, trampolines, wood piles, gardens, lawn, felled trees.
- A new roof or paint on the same building, a resurfaced driveway.

It counts only when it is lasting, more than half on this property, and big enough: addition 40 sq ft; deck, porch or
patio 80; outbuilding 60; paving 300 (also gravel that replaced lawn or trees); solar 4 panels; any pool.
Kinds: new_building (new main building on an empty lot or instead of a demolished one; already roofed in 2023 = not
new), addition (main building's footprint grew, attached garage, clear second storey), outbuilding (detached garage, barn,
shed, cottage, pool house), pool, deck (deck, porch, veranda, patio), solar, paving, dock, demolition, site_work (cleared
for building, foundation, pool hole; the building is not there yet), other (tennis court, large wall, hot tub).
**Use the kind you see, not the pointer's.** When the spot shows several real changes, write the one the pointer means.

One JSON line per row, in the order of the sheets:

{"id": "m-F_...", "sheet": "sheet_0003", "row": 1, "before": "what is at this spot in 2023", "after": "... in 2025",
 "verdict": "real_change", "certainty": 85, "kind": "pool", "label": "In-ground pool",
 "summary": "New in-ground pool behind the house.", "outline": [[310, 400], [700, 400], [700, 610], [310, 610]]}

- `verdict`: real_change, shadow, lean_or_view_angle, blur_or_brightness, season_or_plants, movable_thing,
  was_there_before, hidden_before, same_thing_resurfaced, outside_property, too_small, other.
- `certainty` 0 to 100: how likely it is a real, lasting change that counts. Honest: of those you give 90, nine in ten must be
  real. Use 25 to 60 when the photos cannot settle it. Low when the verdict is not real_change.
- `outline`: 4 to 12 points along the edge of the **changed part only** in the 2025 close-up (2023 for a removed
  building), on the 0 to 1000 scale, without its shadow; for an addition or a bigger deck only the new part. Trace it
  carefully: the size shown to the assessor is computed from it. [] when nothing changed.
- `label`: 2 to 4 words. `summary`: one plain sentence for the assessor without any size and without guesses about
  purpose or people. `before`/`after`: at most 15 words each.

**Pointer "building"**: someone else drew a building outline here after looking at the 2025 photo. Often the building is old
and was only redrawn, or was hidden under trees before. Decide from the two photos only, as for every other pointer.
