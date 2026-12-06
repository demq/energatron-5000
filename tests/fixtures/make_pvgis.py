"""Generated PVGIS `seriescalc` responses (P12 spec §3, §8): the shape PVGIS v5.3 returns, with made-up output.

Output is a half-sine over the UTC hours `[sunrise, sunset)` of each day, scaled by `peak_w` and by a season factor, so
a test can work out any hour's watts by hand. Nothing here is derived from a real response.
"""

import calendar
import math
from datetime import date, timedelta
from typing import Any

SUNRISE_UTC = 20  # a southern-hemisphere site east of Greenwich: local morning is the previous UTC evening
DAYLIGHT_HOURS = 12


def watts(day: date, hour: int, *, peak_w: float = 800.0, year_offset: float = 0.0) -> float:
    """The generated W per kWp for one UTC hour: a half-sine over the daylight hours, more in the southern summer."""
    position = (hour - SUNRISE_UTC) % 24
    if position >= DAYLIGHT_HOURS:
        return 0.0
    season = 0.75 + 0.25 * math.cos(2 * math.pi * (day.timetuple().tm_yday - 1) / 365)
    return round(peak_w * season * math.sin(math.pi * (position + 0.5) / DAYLIGHT_HOURS) + year_offset, 3)


def pvgis_document(
    *,
    start_year: int = 2019,
    end_year: int = 2020,
    latitude: float = -30.0,
    longitude: float = 140.0,
    tilt: float = 20.0,
    azimuth: float = 180.0,
    loss: float = 14.0,
    minute: int = 10,
    year_step: float = 0.0,
) -> dict[str, Any]:
    """A response for `peakpower=1`; year `y` adds `(y - start_year) x year_step` W to every daylight hour."""
    rows: list[dict[str, Any]] = []
    for year in range(start_year, end_year + 1):
        day = date(year, 1, 1)
        for _ in range(366 if calendar.isleap(year) else 365):
            for hour in range(24):
                offset = (year - start_year) * year_step
                value = watts(day, hour, year_offset=offset) if watts(day, hour) > 0 else 0.0
                rows.append(
                    {
                        "time": f"{day:%Y%m%d}:{hour:02d}{minute:02d}",
                        "P": value,
                        "G(i)": 0.0,
                        "H_sun": 0.0,
                        "T2m": 20.0,
                        "WS10m": 1.0,
                        "Int": 0.0,
                    }
                )
            day += timedelta(days=1)
    return {
        "inputs": {
            "location": {"latitude": latitude, "longitude": longitude, "elevation": 50.0},
            "meteo_data": {
                "radiation_db": "PVGIS-SARAH3",
                "meteo_db": "ERA5",
                "year_min": start_year,
                "year_max": end_year,
            },
            "mounting_system": {
                "fixed": {
                    "slope": {"value": tilt, "optimal": False},
                    "azimuth": {"value": azimuth, "optimal": False},
                    "type": "building-integrated",
                }
            },
            "pv_module": {"technology": "c-Si", "peak_power": 1.0, "system_loss": loss},
        },
        "outputs": {"hourly": rows},
        "meta": {"inputs": {}, "outputs": {}},
    }
