"""Free Google Maps integration via Maps URLs - no API key, no billing.

https://developers.google.com/maps/documentation/urls/get-started

REQ-31: a link that opens the device's map app with the stop as the
destination. SAF-1: navigation is handed to the map app; this system never
shows turn-by-turn directions itself.

Google Maps in a mobile browser accepts at most 3 waypoints per directions
URL (9 elsewhere), so a whole-route link is split into chained legs.

Keywords and short forms used in this file
------------------------------------------
Maps URLs : Google's free deep links that open Google Maps directions without an API key
lat / lng : latitude / longitude in decimal degrees (WGS 84)
depot     : node 0; every route starts and ends there
(Full list: GLOSSARY.md at the repository root.)
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlencode

BASE = "https://www.google.com/maps/dir/?"
MOBILE_MAX_WAYPOINTS = 3


def _pt(lat: float, lng: float) -> str:
    """Format a coordinate pair as 'lat,lng' with 6 decimals (about 0.1 m)."""
    return f"{lat:.6f},{lng:.6f}"


def navigate_to(lat: float, lng: float) -> str:
    """Google Maps URL that starts turn-by-turn navigation to one stop (REQ-31)."""
    return BASE + urlencode({"api": "1", "destination": _pt(lat, lng), "travelmode": "driving", "dir_action": "navigate"})


@dataclass
class Leg:
    label: str
    url: str


def route_legs(
    depot: tuple[float, float], stops: list[tuple[float, float]], max_waypoints: int = MOBILE_MAX_WAYPOINTS
) -> list[Leg]:
    """Split depot -> stops -> depot into chained Google Maps links of at most N waypoints."""
    points = [depot] + list(stops) + [depot]
    if len(stops) == 0:
        return []
    legs: list[Leg] = []
    step = max_waypoints + 1
    i, n = 0, len(stops)

    def name(k: int) -> str:
        """Human label for a point index: 'Depot' or 'Stop k'."""
        return "Depot" if k in (0, n + 1) else f"Stop {k}"

    while i < len(points) - 1:
        chunk = points[i : i + step + 1]
        params = {"api": "1", "origin": _pt(*chunk[0]), "destination": _pt(*chunk[-1]), "travelmode": "driving"}
        if len(chunk) > 2:
            params["waypoints"] = "|".join(_pt(*p) for p in chunk[1:-1])
        legs.append(Leg(label=f"{name(i)} to {name(i + len(chunk) - 1)}", url=BASE + urlencode(params)))
        i += step
    return legs
