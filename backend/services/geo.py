from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Tuple

EARTH_RADIUS = 6378137.0


@dataclass
class LocalProjection:
    """
    Local tangent-plane projection centered at (0, 0, 0) in meters.
    Follows Rhino / CAD right-handed Z-Up convention:
      X: East (+m)
      Y: North (+m)
      Z: Elevation (+m)
    """

    center_lat: float
    center_lng: float
    meters_per_deg_lat: float
    meters_per_deg_lng: float
    width_meters: float
    depth_meters: float

    @classmethod
    def from_bbox(
        cls, south: float, west: float, north: float, east: float
    ) -> "LocalProjection":
        center_lat = (north + south) / 2.0
        center_lng = (east + west) / 2.0
        lat_rad = math.radians(center_lat)
        m_lat = math.radians(1.0) * EARTH_RADIUS
        m_lng = m_lat * math.cos(lat_rad)
        width_m = abs(east - west) * m_lng
        depth_m = abs(north - south) * m_lat
        return cls(
            center_lat=center_lat,
            center_lng=center_lng,
            meters_per_deg_lat=m_lat,
            meters_per_deg_lng=m_lng,
            width_meters=width_m,
            depth_meters=depth_m,
        )

    def project(self, lat: float, lng: float) -> Tuple[float, float]:
        x = (lng - self.center_lng) * self.meters_per_deg_lng
        y = (lat - self.center_lat) * self.meters_per_deg_lat
        return (x, y)
