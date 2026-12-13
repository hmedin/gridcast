"""Plain-English names for ERCOT price locations (display only; the DB keeps ERCOT codes).

Hubs are wholesale trading points (averages of many power-plant nodes in a region);
load zones are what utilities and retail customers in an area pay.
"""

from __future__ import annotations

# Ordered as shown in the picker: statewide first, then regions, then the
# individual utility zones.
LABELS: dict[str, str] = {
    "HB_HUBAVG": "Texas average (hubs)",
    "HB_BUSAVG": "Texas average (all nodes)",
    "HB_HOUSTON": "Houston (hub)",
    "LZ_HOUSTON": "Houston area (load zone)",
    "HB_NORTH": "Dallas–Fort Worth / North (hub)",
    "LZ_NORTH": "Dallas–Fort Worth / North (load zone)",
    "HB_SOUTH": "South Texas (hub)",
    "LZ_SOUTH": "South Texas (load zone)",
    "HB_WEST": "West Texas (hub)",
    "LZ_WEST": "West Texas (load zone)",
    "HB_PAN": "Panhandle (hub)",
    "LZ_AEN": "Austin (Austin Energy)",
    "LZ_CPS": "San Antonio (CPS Energy)",
    "LZ_LCRA": "Central Texas (LCRA)",
    "LZ_RAYBN": "Northeast Texas (Rayburn co-op)",
}

DEFAULT = "HB_HUBAVG"


def label(code: str) -> str:
    """Friendly name with the ERCOT code kept for people who know it."""
    name = LABELS.get(code)
    return f"{name} · {code}" if name else code


def ordered(codes: list[str]) -> list[str]:
    """Known locations in picker order, then any new ones ERCOT adds, alphabetically."""
    known = [c for c in LABELS if c in codes]
    return known + sorted(c for c in codes if c not in LABELS)
