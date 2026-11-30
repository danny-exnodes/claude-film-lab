"""Projections for the geo-reference mode: local equirectangular (≤ 20 km) and UTM (WGS84, Krüger n-series).

Both map (lat, lon) to local metres about a centre: x east, y north, origin = the centre (the frame of terrain.npz and
of the flycam's route.json). UTM's y is grid north (it differs from true north by the meridian convergence, ~0.3° at
20.4°N 105.85°E); local equirectangular's y is true north.
"""
import math

import numpy as np

A_WGS84 = 6378137.0
F_WGS84 = 1 / 298.257223563
K0 = 0.9996


def m_per_deg(lat):
    """(metres per degree of latitude, of longitude) at latitude lat (WGS84 series)."""
    r = math.radians(lat)
    return (111132.92 - 559.82 * math.cos(2 * r) + 1.175 * math.cos(4 * r) - 0.0023 * math.cos(6 * r),
            111412.84 * math.cos(r) - 93.5 * math.cos(3 * r) + 0.118 * math.cos(5 * r))


class LocalEquirect:
    """Equirectangular about (lat0, lon0): metres per degree taken at lat0; fine for windows up to ~20 km."""

    kind = "local-equirect"

    def __init__(self, lat0, lon0):
        self.lat0, self.lon0 = float(lat0), float(lon0)
        self.mlat, self.mlon = m_per_deg(self.lat0)

    def to_xy(self, lat, lon):
        return (np.asarray(lon) - self.lon0) * self.mlon, (np.asarray(lat) - self.lat0) * self.mlat

    def to_latlon(self, x, y):
        return self.lat0 + np.asarray(y) / self.mlat, self.lon0 + np.asarray(x) / self.mlon

    def describe(self):
        return {"kind": self.kind, "lat0": self.lat0, "lon0": self.lon0, "m_per_deg_lat": round(self.mlat, 3),
                "m_per_deg_lon": round(self.mlon, 3)}


def utm_zone(lat, lon):
    """UTM zone number (1-60) of a point; the Norway/Svalbard exceptions are not applied."""
    return int(math.floor((float(lon) + 180.0) / 6.0)) % 60 + 1


def _series():
    n = F_WGS84 / (2 - F_WGS84)
    a_ = A_WGS84 / (1 + n) * (1 + n ** 2 / 4 + n ** 4 / 64)
    alpha = (n / 2 - 2 * n ** 2 / 3 + 5 * n ** 3 / 16 + 41 * n ** 4 / 180,
             13 * n ** 2 / 48 - 3 * n ** 3 / 5 + 557 * n ** 4 / 1440,
             61 * n ** 3 / 240 - 103 * n ** 4 / 140,
             49561 * n ** 4 / 161280)
    beta = (n / 2 - 2 * n ** 2 / 3 + 37 * n ** 3 / 96 - n ** 4 / 360,
            n ** 2 / 48 + n ** 3 / 15 - 437 * n ** 4 / 1440,
            17 * n ** 3 / 480 - 37 * n ** 4 / 840,
            4397 * n ** 4 / 161280)
    delta = (2 * n - 2 * n ** 2 / 3 - 2 * n ** 3 + 116 * n ** 4 / 45,
             7 * n ** 2 / 3 - 8 * n ** 3 / 5 - 227 * n ** 4 / 45,
             56 * n ** 3 / 15 - 136 * n ** 4 / 35,
             4279 * n ** 4 / 630)
    return n, a_, alpha, beta, delta


N_, A_, ALPHA, BETA, DELTA = _series()


class UTM:
    """Transverse Mercator of a UTM zone (WGS84). to_en/from_en: zone eastings/northings; to_xy/to_latlon: metres
    about the centre (lat0, lon0)."""

    kind = "utm"

    def __init__(self, zone, north=True, lat0=None, lon0=None):
        self.zone, self.north = int(zone), bool(north)
        self.lon_c = (self.zone - 1) * 6 - 180 + 3
        self.e_false, self.n_false = 500000.0, 0.0 if self.north else 10000000.0
        self.e0 = self.n0 = 0.0
        if lat0 is not None:
            self.e0, self.n0 = [float(v) for v in self.to_en(lat0, lon0)]
        self.lat0, self.lon0 = lat0, lon0

    @classmethod
    def for_point(cls, lat, lon):
        return cls(utm_zone(lat, lon), lat >= 0, lat, lon)

    @property
    def epsg(self):
        return (32600 if self.north else 32700) + self.zone

    def to_en(self, lat, lon):
        phi = np.radians(np.asarray(lat, dtype=np.float64))
        lam = np.radians(np.asarray(lon, dtype=np.float64) - self.lon_c)
        k = 2 * math.sqrt(N_) / (1 + N_)
        t = np.sinh(np.arctanh(np.sin(phi)) - k * np.arctanh(k * np.sin(phi)))
        xi_p = np.arctan2(t, np.cos(lam))
        eta_p = np.arctanh(np.sin(lam) / np.sqrt(1 + t * t))
        xi, eta = xi_p.copy(), eta_p.copy()
        for j, a in enumerate(ALPHA, 1):
            xi = xi + a * np.sin(2 * j * xi_p) * np.cosh(2 * j * eta_p)
            eta = eta + a * np.cos(2 * j * xi_p) * np.sinh(2 * j * eta_p)
        return self.e_false + K0 * A_ * eta, self.n_false + K0 * A_ * xi

    def from_en(self, e, n):
        xi = (np.asarray(n, dtype=np.float64) - self.n_false) / (K0 * A_)
        eta = (np.asarray(e, dtype=np.float64) - self.e_false) / (K0 * A_)
        xi_p, eta_p = xi.copy(), eta.copy()
        for j, b in enumerate(BETA, 1):
            xi_p = xi_p - b * np.sin(2 * j * xi) * np.cosh(2 * j * eta)
            eta_p = eta_p - b * np.cos(2 * j * xi) * np.sinh(2 * j * eta)
        chi = np.arcsin(np.sin(xi_p) / np.cosh(eta_p))
        phi = chi.copy()
        for j, d in enumerate(DELTA, 1):
            phi = phi + d * np.sin(2 * j * chi)
        lam = np.arctan2(np.sinh(eta_p), np.cos(xi_p))
        return np.degrees(phi), self.lon_c + np.degrees(lam)

    def to_xy(self, lat, lon):
        e, n = self.to_en(lat, lon)
        return e - self.e0, n - self.n0

    def to_latlon(self, x, y):
        return self.from_en(np.asarray(x) + self.e0, np.asarray(y) + self.n0)

    def describe(self):
        return {"kind": self.kind, "zone": self.zone, "north": self.north, "epsg": self.epsg,
                "e0": round(self.e0, 3), "n0": round(self.n0, 3), "lat0": self.lat0, "lon0": self.lon0}


def make(kind, lat0, lon0):
    if kind == "utm":
        return UTM.for_point(lat0, lon0)
    if kind in ("local", "local-equirect"):
        return LocalEquirect(lat0, lon0)
    raise ValueError(f"projection {kind!r}: local or utm")
