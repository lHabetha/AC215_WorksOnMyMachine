"""Resolution levels and the multi-tier search configuration.

A level is named by its cell size in metres: l10, l20, l40, l80, l160, l320.
The AEF COGs are 10 m native and carry internal overviews at every power of two; the dataset README says the
overviews are the mean of the child vectors re-normalised to unit length, so level 10 * 2**k m is read directly
from overview k with no pooling code of our own
(https://developers.google.com/earth-engine/guides/aef_on_gcs_readme).

Which levels the search tiers use is [open] (docs/decisions.md D3): fine 10 or 20 m, ANN 40 or 80 m, and an
optional 320 m coarse pass. Code must take levels from SearchTiers / config, never hard-code them.
"""

from __future__ import annotations

from dataclasses import dataclass

NATIVE_M = 10


def factor(level_m: int) -> int:
    """Downsampling factor of a level relative to the native 10 m grid (l80 -> 8)."""
    f, rem = divmod(level_m, NATIVE_M)
    if rem or f < 1 or f & (f - 1):
        raise ValueError(f"level must be 10 m times a power of two, got {level_m}")
    return f


def overview_index(level_m: int) -> int:
    """k such that level_m == 10 * 2**k (0 = full resolution)."""
    return factor(level_m).bit_length() - 1


def layer_name(level_m: int) -> str:
    factor(level_m)
    return f"l{level_m}"


@dataclass(frozen=True)
class SearchTiers:
    """Levels used by the search path, coarse to fine. coarse_m=None skips the coarse pass.

    Defaults are provisional [open]: 320 m brute force in RAM, ANN over 80 m, refine at 20 m.
    """

    ann_m: int = 80
    fine_m: int = 20
    coarse_m: int | None = 320

    def __post_init__(self):
        levels = [lv for lv in (self.coarse_m, self.ann_m, self.fine_m) if lv is not None]
        for lv in levels:
            factor(lv)
        if levels != sorted(levels, reverse=True) or len(set(levels)) != len(levels):
            raise ValueError(f"tiers must be strictly coarse to fine, got {levels}")

    @property
    def levels(self) -> list[int]:
        return [lv for lv in (self.coarse_m, self.ann_m, self.fine_m) if lv is not None]
