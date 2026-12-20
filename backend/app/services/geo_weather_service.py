"""25-Zone Open-Meteo Spatial Geo-Weather Service (Zero API Keys Required).

Maps any active train or station coordinate across India to the nearest
Open-Meteo weather zone (temperature, WMO weather code, visibility km) with a
20-minute DynamoDB + in-memory cache and safe deterministic seasonal fallback.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
import math
import os
import sys
import threading
import time
from typing import Any
from urllib.error import URLError
from urllib.request import Request, urlopen

from app.db import JourneyRepository
from app.schemas import AdminWeatherConfig, ScenarioPresetId

logger = logging.getLogger("raileta.geoweather")

_GRID_CACHE_TTL_SECONDS = 20 * 60.0
_GRID_LOCK = threading.Lock()
_GRID_CACHE: dict[str, tuple[float, "WeatherGridSnapshot"]] = {}


@dataclass(frozen=True)
class RailWeatherNodeSpec:
    zone_id: str
    zone_name: str
    region: str
    lat: float
    lng: float
    default_preset: ScenarioPresetId
    default_visibility_km: float
    default_temp_c: float


# 25 strategic Indian Railway corridor weather nodes covering every major zone
INDIA_RAIL_WEATHER_GRID: tuple[RailWeatherNodeSpec, ...] = (
    RailWeatherNodeSpec("NDLS", "New Delhi", "North", 28.6419, 77.2194, ScenarioPresetId.WINTER_FOG, 1.2, 13.0),
    RailWeatherNodeSpec("CNB", "Kanpur Central", "North", 26.4539, 80.3512, ScenarioPresetId.SEVERE_FOG, 0.6, 12.0),
    RailWeatherNodeSpec("PRYJ", "Prayagraj Jn", "North", 25.4461, 81.8256, ScenarioPresetId.SEVERE_FOG, 0.7, 13.0),
    RailWeatherNodeSpec("DDU", "Pt. DD Upadhyaya", "North-East", 25.2797, 83.1202, ScenarioPresetId.WINTER_FOG, 1.3, 14.0),
    RailWeatherNodeSpec("LKO", "Lucknow NR", "North", 26.8318, 80.9209, ScenarioPresetId.SEVERE_FOG, 0.8, 12.5),
    RailWeatherNodeSpec("PNBE", "Patna Jn", "East", 25.6029, 85.1376, ScenarioPresetId.WINTER_FOG, 1.5, 14.5),
    RailWeatherNodeSpec("HWH", "Howrah Jn", "East", 22.5839, 88.3426, ScenarioPresetId.MODERATE_DELAY, 4.5, 20.0),
    RailWeatherNodeSpec("GHY", "Guwahati", "North-East", 26.1825, 91.7495, ScenarioPresetId.WINTER_FOG, 1.6, 16.0),
    RailWeatherNodeSpec("JP", "Jaipur", "West", 26.9196, 75.7878, ScenarioPresetId.CLEAR, 8.5, 18.0),
    RailWeatherNodeSpec("ADI", "Ahmedabad", "West", 23.0268, 72.6009, ScenarioPresetId.CLEAR, 9.5, 24.0),
    RailWeatherNodeSpec("BPL", "Bhopal Jn", "Central", 23.2683, 77.4134, ScenarioPresetId.CLEAR, 7.5, 20.0),
    RailWeatherNodeSpec("NGP", "Nagpur", "Central", 21.1519, 79.0888, ScenarioPresetId.CLEAR, 9.5, 23.0),
    RailWeatherNodeSpec("CSMT", "Mumbai CSMT", "West", 18.9398, 72.8355, ScenarioPresetId.CLEAR, 9.2, 27.0),
    RailWeatherNodeSpec("PUNE", "Pune Jn", "West", 18.5289, 73.8744, ScenarioPresetId.CLEAR, 9.8, 25.0),
    RailWeatherNodeSpec("HYB", "Hyderabad", "South-Central", 17.3924, 78.4673, ScenarioPresetId.CLEAR, 10.0, 25.0),
    RailWeatherNodeSpec("BZA", "Vijayawada", "South-Central", 16.5186, 80.6199, ScenarioPresetId.CLEAR, 9.6, 26.5),
    RailWeatherNodeSpec("VSKP", "Visakhapatnam", "East Coast", 17.7219, 83.2896, ScenarioPresetId.CLEAR, 9.8, 27.0),
    RailWeatherNodeSpec("TPTY", "Tirupati", "South-Central", 13.6288, 79.4192, ScenarioPresetId.CLEAR, 10.0, 27.5),
    RailWeatherNodeSpec("MAS", "Chennai Central", "South", 13.0827, 80.2750, ScenarioPresetId.MODERATE_DELAY, 5.5, 28.0),
    RailWeatherNodeSpec("SBC", "KSR Bengaluru", "South", 12.9781, 77.5697, ScenarioPresetId.WINTER_FOG, 1.8, 15.0),
    RailWeatherNodeSpec("UBL", "Hubballi Jn", "South-West", 15.3458, 75.1494, ScenarioPresetId.CLEAR, 9.7, 25.0),
    RailWeatherNodeSpec("VSG", "Vasco Da Gama", "Konkan", 15.3989, 73.8117, ScenarioPresetId.CLEAR, 9.8, 28.0),
    RailWeatherNodeSpec("ERS", "Ernakulam Jn", "South", 9.9679, 76.2903, ScenarioPresetId.MODERATE_DELAY, 6.0, 27.5),
    RailWeatherNodeSpec("TVC", "Thiruvananthapuram", "South", 8.4875, 76.9525, ScenarioPresetId.CLEAR, 9.5, 28.0),
    RailWeatherNodeSpec("BBS", "Bhubaneswar", "East Coast", 20.2669, 85.8436, ScenarioPresetId.CLEAR, 8.8, 24.5),
)


@dataclass(frozen=True)
class ZoneWeatherState:
    zone_id: str
    zone_name: str
    region: str
    lat: float
    lng: float
    preset_id: ScenarioPresetId
    visibility_km: float
    temperature_c: float
    weather_code: int
    precipitation_mm: float
    disruption_factor: float
    delay_bias_minutes: int
    summary: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "zone_id": self.zone_id,
            "zone_name": self.zone_name,
            "region": self.region,
            "lat": self.lat,
            "lng": self.lng,
            "preset_id": self.preset_id.value,
            "visibility_km": self.visibility_km,
            "temperature_c": self.temperature_c,
            "weather_code": self.weather_code,
            "precipitation_mm": self.precipitation_mm,
            "disruption_factor": self.disruption_factor,
            "delay_bias_minutes": self.delay_bias_minutes,
            "summary": self.summary,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "ZoneWeatherState":
        return cls(
            zone_id=str(raw["zone_id"]),
            zone_name=str(raw["zone_name"]),
            region=str(raw["region"]),
            lat=float(raw["lat"]),
            lng=float(raw["lng"]),
            preset_id=ScenarioPresetId(str(raw["preset_id"])),
            visibility_km=float(raw["visibility_km"]),
            temperature_c=float(raw["temperature_c"]),
            weather_code=int(raw.get("weather_code", 0)),
            precipitation_mm=float(raw.get("precipitation_mm", 0.0)),
            disruption_factor=float(raw["disruption_factor"]),
            delay_bias_minutes=int(raw["delay_bias_minutes"]),
            summary=str(raw["summary"]),
        )


@dataclass(frozen=True)
class WeatherGridSnapshot:
    source: str  # "OPEN_METEO_LIVE" | "FALLBACK_SEASONAL"
    synced_at: datetime
    zones: tuple[ZoneWeatherState, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "synced_at": self.synced_at.isoformat(),
            "zones": [z.to_dict() for z in self.zones],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "WeatherGridSnapshot":
        return cls(
            source=str(raw.get("source", "FALLBACK_SEASONAL")),
            synced_at=datetime.fromisoformat(str(raw["synced_at"])),
            zones=tuple(ZoneWeatherState.from_dict(z) for z in (raw.get("zones") or [])),
        )


def invalidate_weather_grid_cache() -> None:
    with _GRID_LOCK:
        _GRID_CACHE.clear()


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _classify_open_meteo(
    visibility_m: float,
    weather_code: int,
    precipitation_mm: float,
    temp_c: float,
    region: str,
    humidity_pct: int = 75,
    dew_point_c: float | None = None,
) -> tuple[ScenarioPresetId, float, int, str]:
    vis_km = round(max(0.2, min(24.0, visibility_m / 1000.0)), 1)
    is_fog_code = weather_code in (45, 48)
    is_rain_code = weather_code >= 51 or precipitation_mm >= 0.4
    spread = abs(temp_c - dew_point_c) if dew_point_c is not None else 4.0

    if vis_km <= 0.9 or (is_fog_code and vis_km <= 1.2):
        return (
            ScenarioPresetId.SEVERE_FOG,
            1.5,
            32,
            f"{region} Dense Fog · {vis_km:.1f} km · {round(temp_c)}°C",
        )
    if vis_km <= 3.0 or is_fog_code or (humidity_pct >= 92 and spread <= 1.6):
        return (
            ScenarioPresetId.WINTER_FOG,
            1.25,
            18,
            f"{region} Winter Fog · {vis_km:.1f} km · {humidity_pct}% RH",
        )
    if is_rain_code or vis_km <= 5.5:
        return (
            ScenarioPresetId.MODERATE_DELAY,
            1.1,
            10,
            f"{region} Rain/Haze · {vis_km:.1f} km · {round(temp_c)}°C",
        )
    return (
        ScenarioPresetId.CLEAR,
        1.0,
        0,
        f"{region} Clear · {vis_km:.1f} km · {round(temp_c)}°C",
    )


def build_fallback_weather_grid() -> WeatherGridSnapshot:
    zones: list[ZoneWeatherState] = []
    for node in INDIA_RAIL_WEATHER_GRID:
        if node.default_preset == ScenarioPresetId.SEVERE_FOG:
            factor, delay, label = 1.5, 32, f"{node.region} Fog · {node.default_visibility_km:.1f} km"
            w_code = 45
        elif node.default_preset == ScenarioPresetId.WINTER_FOG:
            factor, delay, label = 1.25, 18, f"{node.region} Winter Fog · {node.default_visibility_km:.1f} km"
            w_code = 45
        elif node.default_preset == ScenarioPresetId.MODERATE_DELAY:
            factor, delay, label = 1.1, 10, f"{node.region} Haze · {node.default_visibility_km:.1f} km"
            w_code = 51
        else:
            factor, delay, label = 1.0, 0, f"{node.region} Clear · {node.default_visibility_km:.1f} km"
            w_code = 0

        zones.append(
            ZoneWeatherState(
                zone_id=node.zone_id,
                zone_name=node.zone_name,
                region=node.region,
                lat=node.lat,
                lng=node.lng,
                preset_id=node.default_preset,
                visibility_km=node.default_visibility_km,
                temperature_c=node.default_temp_c,
                weather_code=w_code,
                precipitation_mm=0.0,
                disruption_factor=factor,
                delay_bias_minutes=delay,
                summary=label,
            )
        )
    return WeatherGridSnapshot(
        source="FALLBACK_SEASONAL",
        synced_at=datetime.now(timezone.utc),
        zones=tuple(zones),
    )


def _fetch_open_meteo_batch(nodes: tuple[RailWeatherNodeSpec, ...]) -> list[dict[str, Any]]:
    lats = ",".join(str(n.lat) for n in nodes)
    lngs = ",".join(str(n.lng) for n in nodes)
    url = (
        f"https://api.open-meteo.com/v1/forecast"
        f"?latitude={lats}&longitude={lngs}"
        f"&current=temperature_2m,relative_humidity_2m,dew_point_2m,weather_code,visibility,precipitation"
        f"&hourly=temperature_2m,relative_humidity_2m,dew_point_2m,weather_code,visibility"
        f"&forecast_days=2&timezone=Asia%2FKolkata"
    )
    req = Request(url, headers={"User-Agent": "RailETA/1.0"})
    with urlopen(req, timeout=5.0) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict) and "current" in payload:
        return [payload]
    raise ValueError("Unexpected Open-Meteo batch payload format.")


def sync_weather_grid_live(repo: JourneyRepository) -> WeatherGridSnapshot:
    """Fetch live Open-Meteo readings for all 25 rail zones (0 API keys) and persist to DynamoDB."""
    try:
        items = _fetch_open_meteo_batch(INDIA_RAIL_WEATHER_GRID)
        if len(items) != len(INDIA_RAIL_WEATHER_GRID):
            raise ValueError(f"Expected {len(INDIA_RAIL_WEATHER_GRID)} Open-Meteo rows, got {len(items)}")
        zones: list[ZoneWeatherState] = []
        for node, item in zip(INDIA_RAIL_WEATHER_GRID, items):
            cur = item.get("current") or {}
            temp_c = float(cur.get("temperature_2m", node.default_temp_c))
            w_code = int(cur.get("weather_code", 0))
            vis_m = float(cur.get("visibility", node.default_visibility_km * 1000.0))
            precip = float(cur.get("precipitation", 0.0))
            rh_raw = cur.get("relative_humidity_2m")
            dp_raw = cur.get("dew_point_2m")
            humidity_pct = int(round(float(rh_raw))) if rh_raw is not None else 75
            dew_point_c = float(dp_raw) if dp_raw is not None else None
            preset, factor, delay_bias, summary = _classify_open_meteo(
                vis_m,
                w_code,
                precip,
                temp_c,
                node.region,
                humidity_pct=humidity_pct,
                dew_point_c=dew_point_c,
            )

            # Check next 36h hourly forecast for tonight/early-morning winter fog window
            hourly = item.get("hourly") or {}
            h_times = hourly.get("time") or []
            h_vis = hourly.get("visibility") or []
            h_codes = hourly.get("weather_code") or []
            h_temps = hourly.get("temperature_2m") or []
            h_rhs = hourly.get("relative_humidity_2m") or []
            h_dps = hourly.get("dew_point_2m") or []
            if h_times and h_vis and preset == ScenarioPresetId.CLEAR:
                best_hourly: tuple[float, ScenarioPresetId, float, int, str, float, int, float, int] | None = None
                for k in range(min(36, len(h_times))):
                    hv = float(h_vis[k]) if k < len(h_vis) and h_vis[k] is not None else vis_m
                    hc = int(h_codes[k]) if k < len(h_codes) and h_codes[k] is not None else 0
                    ht = float(h_temps[k]) if k < len(h_temps) and h_temps[k] is not None else temp_c
                    hrh = int(round(float(h_rhs[k]))) if k < len(h_rhs) and h_rhs[k] is not None else 75
                    hdp = float(h_dps[k]) if k < len(h_dps) and h_dps[k] is not None else None
                    hp, hf, hd, hs = _classify_open_meteo(
                        hv, hc, 0.0, ht, node.region, humidity_pct=hrh, dew_point_c=hdp
                    )
                    if hp in (ScenarioPresetId.SEVERE_FOG, ScenarioPresetId.WINTER_FOG):
                        t_hhmm = str(h_times[k]).split("T")[1][:5] if "T" in str(h_times[k]) else "05:00"
                        cand_score = hf * 100.0 - hv / 1000.0
                        if best_hourly is None or cand_score > best_hourly[0]:
                            best_hourly = (
                                cand_score,
                                hp,
                                hf,
                                hd,
                                f"{hs} (Peak {t_hhmm} IST)",
                                hv,
                                hc,
                                ht,
                                hrh,
                            )
                if best_hourly is not None:
                    _, preset, factor, delay_bias, summary, vis_m, w_code, temp_c, humidity_pct = best_hourly
            zones.append(
                ZoneWeatherState(
                    zone_id=node.zone_id,
                    zone_name=node.zone_name,
                    region=node.region,
                    lat=node.lat,
                    lng=node.lng,
                    preset_id=preset,
                    visibility_km=round(max(0.2, min(24.0, vis_m / 1000.0)), 1),
                    temperature_c=round(temp_c, 1),
                    weather_code=w_code,
                    precipitation_mm=round(precip, 2),
                    disruption_factor=factor,
                    delay_bias_minutes=delay_bias,
                    summary=summary,
                )
            )
        snapshot = WeatherGridSnapshot(
            source="OPEN_METEO_LIVE",
            synced_at=datetime.now(timezone.utc),
            zones=tuple(zones),
        )
    except (URLError, TimeoutError, ValueError, KeyError, TypeError) as exc:
        logger.warning("Open-Meteo batch sync failed; using seasonal baseline grid: %s", exc)
        snapshot = build_fallback_weather_grid()

    repo.save_weather_grid(snapshot.to_dict())
    table_key = getattr(repo, "table_name", None) or type(repo).__name__
    with _GRID_LOCK:
        _GRID_CACHE[table_key] = (time.monotonic(), snapshot)
    return snapshot


def get_weather_grid(repo: JourneyRepository, *, allow_network: bool = True) -> WeatherGridSnapshot:
    """Return cached 25-zone weather grid (memory -> DynamoDB -> Open-Meteo/fallback)."""
    table_key = getattr(repo, "table_name", None) or type(repo).__name__
    now_mono = time.monotonic()
    with _GRID_LOCK:
        cached = _GRID_CACHE.get(table_key)
        if cached is not None and (now_mono - cached[0]) < _GRID_CACHE_TTL_SECONDS:
            return cached[1]

    raw = repo.get_weather_grid()
    if isinstance(raw, dict) and raw.get("zones"):
        try:
            snap = WeatherGridSnapshot.from_dict(raw)
            age = (datetime.now(timezone.utc) - snap.synced_at.astimezone(timezone.utc)).total_seconds()
            if age < _GRID_CACHE_TTL_SECONDS:
                with _GRID_LOCK:
                    _GRID_CACHE[table_key] = (now_mono, snap)
                return snap
        except (KeyError, TypeError, ValueError):
            logger.warning("Invalid cached weather grid in repo; refreshing.")

    offline = (
        not allow_network
        or "pytest" in sys.modules
        or os.environ.get("RAILETA_OFFLINE_WEATHER", "").strip().lower() in {"1", "true", "yes"}
    )
    if offline:
        snap = build_fallback_weather_grid()
        with _GRID_LOCK:
            _GRID_CACHE[table_key] = (now_mono, snap)
        return snap

    return sync_weather_grid_live(repo)


def resolve_zone_for_coords(grid: WeatherGridSnapshot, lat: float, lng: float) -> ZoneWeatherState:
    """Return the nearest weather zone for a train's or station's coordinates."""
    best: ZoneWeatherState | None = None
    best_dist = float("inf")
    for z in grid.zones:
        d = _haversine_km(lat, lng, z.lat, z.lng)
        if d < best_dist:
            best_dist = d
            best = z
    if best is None:
        return build_fallback_weather_grid().zones[0]
    return best


def resolve_effective_train_weather(
    *,
    grid: WeatherGridSnapshot,
    lat: float,
    lng: float,
    admin_override: AdminWeatherConfig | None = None,
    use_admin_override: bool = False,
) -> tuple[ZoneWeatherState, ScenarioPresetId, float, int]:
    """Return (nearest_zone, effective_preset, disruption_factor, delay_bias_min)."""
    zone = resolve_zone_for_coords(grid, lat, lng)
    if use_admin_override and admin_override is not None:
        return (
            zone,
            admin_override.preset_id,
            admin_override.disruption_factor,
            admin_override.initial_delay_minutes,
        )
    return (zone, zone.preset_id, zone.disruption_factor, zone.delay_bias_minutes)


def resolve_route_geo_weather(
    repo: JourneyRepository,
    stops: list[dict[str, Any]],
) -> tuple[ZoneWeatherState | None, ScenarioPresetId, float, int]:
    """Evaluate worst-case Open-Meteo grid zone touched across a route's stop coordinates."""
    if not stops:
        return (None, ScenarioPresetId.CLEAR, 1.0, 0)
    grid = get_weather_grid(repo)
    sample_indices = sorted({0, len(stops) // 2, len(stops) - 1})
    worst_zone: ZoneWeatherState | None = None

    for i in sample_indices:
        st = stops[i]
        lat = st.get("lat")
        lng = st.get("lng")
        if lat is None or lng is None:
            continue
        zone = resolve_zone_for_coords(grid, float(lat), float(lng))
        if worst_zone is None or (zone.disruption_factor, zone.delay_bias_minutes) > (
            worst_zone.disruption_factor,
            worst_zone.delay_bias_minutes,
        ):
            worst_zone = zone

    if worst_zone is None:
        return (None, ScenarioPresetId.CLEAR, 1.0, 0)
    return (
        worst_zone,
        worst_zone.preset_id,
        worst_zone.disruption_factor,
        worst_zone.delay_bias_minutes,
    )
