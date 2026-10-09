"""Links that let a human check any result by eye (every reported number gets a coordinate, a chip and a map link).
Moved from experiments/first-tests/aef.py."""

from __future__ import annotations

import math


def gmaps_link(lat: float, lon: float, alt_m: int = 3000) -> str:
    """Google Maps, satellite layer, pin on the point."""
    return f"https://www.google.com/maps/place/{lat:.5f},{lon:.5f}/@{lat:.5f},{lon:.5f},{alt_m}m/data=!3m1!1e3"


def gearth_link(lat: float, lon: float, alt_m: int = 3000) -> str:
    return f"https://earth.google.com/web/@{lat:.5f},{lon:.5f},0a,{alt_m}d,35y,0h,0t,0r"


def esri_chip_url(lat: float, lon: float, half_km: float = 1.5, size: int = 400) -> str:
    """Static satellite image (Esri World Imagery, no key needed) centred on the point."""
    dlat = half_km / 111.0
    dlon = half_km / (111.0 * math.cos(math.radians(lat)))
    bbox = f"{lon - dlon},{lat - dlat},{lon + dlon},{lat + dlat}"
    return (
        "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export"
        f"?bbox={bbox}&bboxSR=4326&imageSR=4326&size={size},{size}&format=png&f=image"
    )
