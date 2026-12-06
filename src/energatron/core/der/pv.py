"""The PV profile (P12 spec §3): a PVGIS `seriescalc` response → W per kWp per `(MM-DD, UTC hour)` → kWh per interval.

PVGIS gives one row per UTC hour, `time` `YYYYMMDD:HHMM`; the minute marks a sample inside the hour, so the row is the
hour `[HH:00, HH+1:00)`. The profile averages the years fetched per slot; `02-29` with no leap year fetched uses
`02-28`. Intervals are joined on `utc_start`, never local time, and take their hour's watts spread evenly. Pure.
"""

import math
from collections.abc import Mapping, Sequence
from typing import Final, cast

import numpy as np
import numpy.typing as npt

from energatron.core.canonical import JSONValue
from energatron.core.errors import InvalidInputError
from energatron.core.models.der import HOURS_PER_LEAP_YEAR, PvProfile
from energatron.core.tariff import month_days

_MD_INDEX: Final[dict[str, int]] = {text: index for index, text in enumerate(month_days())}
_LEAP_DAY: Final = _MD_INDEX["02-29"]
_DAY_BEFORE_LEAP: Final = _MD_INDEX["02-28"]
_HOUR_NS: Final = 3600 * 10**9


def _number(value: JSONValue, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise InvalidInputError("The PVGIS response has a malformed number.", field=field)
    return float(value)


def _section(document: Mapping[str, JSONValue], *path: str) -> Mapping[str, JSONValue]:
    found: JSONValue = cast(JSONValue, document)
    for key in path:
        if not isinstance(found, dict) or key not in found:
            raise InvalidInputError("The PVGIS response is missing a section.", field=".".join(path))
        found = found[key]
    if not isinstance(found, dict):
        raise InvalidInputError("The PVGIS response is missing a section.", field=".".join(path))
    return found


def _value(section: Mapping[str, JSONValue], key: str, field: str) -> float:
    found = section.get(key)
    if isinstance(found, dict):  # PVGIS writes {"value": …, "optimal": …} for the mounting angles
        found = found.get("value")
    return _number(cast(JSONValue, found), field)


def hourly_rows(document: Mapping[str, JSONValue]) -> list[tuple[int, int, int, float]]:
    """`(year, MM-DD index, UTC hour, W)` for each hourly row; a malformed row → `E_INVALID_INPUT`."""
    outputs = _section(document, "outputs")
    rows = outputs.get("hourly")
    if not isinstance(rows, list) or not rows:
        raise InvalidInputError("The PVGIS response has no hourly rows.", field="outputs.hourly")
    found: list[tuple[int, int, int, float]] = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("time"), str):
            raise InvalidInputError("A PVGIS hourly row is malformed.", field="outputs.hourly")
        stamp = cast(str, row["time"])
        if len(stamp) != 13 or stamp[8] != ":" or not (stamp[:8] + stamp[9:]).isdigit():
            raise InvalidInputError("A PVGIS hourly time is malformed.", field="outputs.hourly.time")
        md = _MD_INDEX.get(f"{stamp[4:6]}-{stamp[6:8]}")
        hour = int(stamp[9:11])
        if md is None or hour > 23:
            raise InvalidInputError("A PVGIS hourly time is malformed.", field="outputs.hourly.time")
        found.append((int(stamp[:4]), md, hour, max(0.0, _number(row.get("P"), "outputs.hourly.P"))))
    return found


def profile_from_pvgis(document: Mapping[str, JSONValue], *, dataset_id: str | None) -> PvProfile:
    """The `pv_profile` of one PVGIS response fetched with `peakpower=1` (P12 spec §3)."""
    inputs = _section(document, "inputs")
    location = _section(inputs, "location")
    fixed = _section(inputs, "mounting_system", "fixed")
    module = _section(inputs, "pv_module")
    meteo = inputs.get("meteo_data")
    database = meteo.get("radiation_db") if isinstance(meteo, dict) else None
    rows = hourly_rows(document)
    sums = np.zeros(HOURS_PER_LEAP_YEAR)
    counts = np.zeros(HOURS_PER_LEAP_YEAR)
    for _year, md, hour, watts in rows:
        sums[md * 24 + hour] += watts
        counts[md * 24 + hour] += 1
    leap = slice(_LEAP_DAY * 24, _LEAP_DAY * 24 + 24)
    if not counts[leap].any():
        before = slice(_DAY_BEFORE_LEAP * 24, _DAY_BEFORE_LEAP * 24 + 24)
        sums[leap], counts[leap] = sums[before], counts[before]
    if (counts == 0).any():
        raise InvalidInputError("The PVGIS response doesn't cover every hour of the year.", field="outputs.hourly")
    years = [year for year, _md, _hour, _watts in rows]
    return PvProfile(
        source="pvgis",
        dataset_id=dataset_id,
        latitude=_value(location, "latitude", "inputs.location.latitude"),
        longitude=_value(location, "longitude", "inputs.location.longitude"),
        tilt=_value(fixed, "slope", "inputs.mounting_system.fixed.slope"),
        azimuth=_value(fixed, "azimuth", "inputs.mounting_system.fixed.azimuth"),
        loss_pct=_value(module, "system_loss", "inputs.pv_module.system_loss"),
        start_year=min(years),
        end_year=max(years),
        database=database if isinstance(database, str) else None,
        hourly_w_per_kwp=tuple((sums / counts).tolist()),
    )


def slots(utc_start_ns: npt.NDArray[np.int64]) -> npt.NDArray[np.int64]:
    """The profile slot `MM-DD index x 24 + UTC hour` of each UTC start (naive UTC nanoseconds)."""
    stamps = utc_start_ns.astype("datetime64[ns]")
    months = stamps.astype("datetime64[M]")
    month = months.astype(np.int64) % 12 + 1
    day = (stamps.astype("datetime64[D]") - months.astype("datetime64[D]")).astype(np.int64) + 1
    lookup = np.full(1232, -1, dtype=np.int64)
    for text, index in _MD_INDEX.items():
        lookup[int(text[:2]) * 100 + int(text[3:])] = index
    hour = (utc_start_ns // _HOUR_NS) % 24
    return lookup[month * 100 + day] * 24 + hour


def pv_per_interval(
    profile: PvProfile, utc_start_ns: npt.NDArray[np.int64], minutes: Sequence[int] | npt.NDArray[np.int32]
) -> npt.NDArray[np.float64]:
    """kWh per kWp in each interval: its UTC hour's W / 1000 x minutes / 60 (P12 spec §3)."""
    watts = np.asarray(profile.hourly_w_per_kwp, dtype=np.float64)[slots(utc_start_ns)]
    return watts / 1000.0 * np.asarray(minutes, dtype=np.float64) / 60.0
