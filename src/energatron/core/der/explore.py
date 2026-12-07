"""On-demand views over the P12 core (P13 spec §3): solar-only battery charge, the warranty view, the household view.

`most_charge` is an upper bound by construction: the battery starts each day empty, takes no grid power and doesn't
discharge, so every kWh of solar it can take (at its solar charging power, losing half the round trip on the way in)
counts, up to its usable capacity. `solar_only` and `charge_days` give the realistic counterpart: the full dispatch with
grid charging switched off. Pure and deterministic: no I/O. Days and months are dense indexes the caller builds.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np
import numpy.typing as npt

from energatron.core.der.dispatch import FULL_SHARE, Dispatch, Policy, cheap_charge
from energatron.core.der.finance import npv
from energatron.core.engine import Usage, charge_index
from energatron.core.tariff import MINUTES_PER_DAY, Tariff, Window

type Floats = npt.NDArray[np.float64]
type Flags = npt.NDArray[np.bool_]
type Index = npt.NDArray[np.int64]

SOURCES: Final = ("surplus", "all")
"""What may charge the battery in `most_charge`: the solar left after the house's use at that moment, or all of it."""

BAND_TOP_QUANTILE: Final = 0.98
"""Daily-use bands stop at this quantile; the last band is open-ended (§3.4)."""


def sum_by(index: Index, values: Floats, count: int) -> Floats:
    """`values` summed into `count` bins by `index` (0..count-1)."""
    return np.bincount(index, weights=values, minlength=count).astype(np.float64)


def mean_by(index: Index, values: Floats, count: int) -> Floats:
    """The mean of `values` per bin; an empty bin is 0."""
    totals = sum_by(index, values, count)
    counts = np.bincount(index, minlength=count)
    return np.divide(totals, counts, out=np.zeros(count), where=counts > 0)


# §3.1 The most a battery could charge from solar alone


@dataclass(frozen=True)
class DayCharge:
    """One panel size's charge per day, in kWh at the cells, for each source (`SOURCES`)."""

    size: float
    pv: Floats
    uncapped: dict[str, Floats]
    capped: dict[str, Floats]
    full: dict[str, Flags]


def most_charge(
    load_kwh: Floats,
    pv_per_kwp: Floats,
    minutes: npt.NDArray[np.int32],
    day: Index,
    days: int,
    *,
    size: float,
    room_kwh: float,
    charge_kw: float,
    efficiency: float,
) -> DayCharge:
    """What `size` kW of panels could put into an empty battery each day, with no grid charging and no discharge.

    Per interval the source is the PV left after the load (`surplus`) or all of it (`all`), limited to
    `charge_kw * hours` and multiplied by the square root of `efficiency`; per day the sum is capped at `room_kwh`
    (the usable capacity above the reserve). A day is full when the uncapped sum reaches `FULL_SHARE` of `room_kwh`.
    """
    pv = pv_per_kwp * size
    cap = charge_kw * minutes.astype(np.float64) / 60
    one_way = math.sqrt(efficiency)
    sources = {"surplus": np.maximum(pv - load_kwh, 0.0), "all": pv}
    uncapped: dict[str, Floats] = {}
    capped: dict[str, Floats] = {}
    full: dict[str, Flags] = {}
    for name, source in sources.items():
        into = sum_by(day, np.minimum(source, cap) * one_way, days)
        uncapped[name] = into
        capped[name] = np.minimum(into, max(room_kwh, 0.0))
        full[name] = into >= FULL_SHARE * room_kwh if room_kwh > 0 else np.zeros(days, dtype=bool)
    return DayCharge(size=size, pv=sum_by(day, pv, days), uncapped=uncapped, capped=capped, full=full)


# §3.2 The dispatch with grid charging switched off


def solar_only(base: Policy) -> Policy:
    """`base` without grid charging: no grid window, no allowance, no solar-first; the hold stays, so the battery
    keeps its charge through a free window rather than serving the house from it."""
    length = len(base.grid_charge)
    return Policy(
        grid_charge=np.zeros(length, dtype=bool),
        hold=base.hold.copy(),
        day=base.day,
        allowance_kwh=np.full(length, math.inf),
        pv_first=np.zeros(length, dtype=bool),
    )


@dataclass(frozen=True)
class SoloDays:
    """The solar-only dispatch per day: solar into the battery (at the cells), the highest state of charge, whether it
    reached full, what it gave the house, and the solar left over (exported or curtailed)."""

    pv: Floats
    charge: Floats
    peak_soc: Floats
    full: Flags
    discharge: Floats
    spare: Floats


def charge_days(
    found: Dispatch, pv: Floats, day: Index, days: int, *, capacity: float, reserve_pct: float, efficiency: float
) -> SoloDays:
    """Per-day statistics of a dispatch (normally one run with `solar_only`)."""
    peak = np.full(days, -np.inf)
    np.maximum.at(peak, day, found.soc_kwh)
    peak = np.where(np.isfinite(peak), peak, 0.0)
    floor = reserve_pct * capacity
    full = peak >= floor + FULL_SHARE * (capacity - floor) - 1e-9 if capacity > 0 else np.zeros(days, dtype=bool)
    return SoloDays(
        pv=sum_by(day, pv, days),
        charge=sum_by(day, found.pv_to_battery, days) * math.sqrt(efficiency),
        peak_soc=peak,
        full=full,
        discharge=sum_by(day, found.discharge, days),
        spare=sum_by(day, found.export_kwh + found.curtailed, days),
    )


# §3.3 The warranty view


@dataclass(frozen=True)
class WarrantyView:
    years: int
    savings: float
    position: float
    discounted_position: float
    recovered_share: float | None
    pays_back: bool
    cycles: float


def cumulative(flows: Sequence[float], rate: float = 0.0) -> list[float]:
    """The running total of year-indexed flows, each discounted at `rate`."""
    total = 0.0
    found: list[float] = []
    for year, flow in enumerate(flows):
        total += flow / (1 + rate) ** year
        found.append(total)
    return found


def warranty(flows: Sequence[float], years: int, *, discount_rate: float, cycles_per_year: float) -> WarrantyView:
    """Where the system stands after `years` (capped at the flows' horizon): savings in years 1..`years`, the
    position (savings less the year-0 cost), discounted too, the share of the cost recovered and the cycles by then."""
    span = max(0, min(years, len(flows) - 1))
    cost = -flows[0]
    savings = float(sum(flows[1 : span + 1]))
    position = float(flows[0]) + savings
    return WarrantyView(
        years=span,
        savings=savings,
        position=position,
        discounted_position=npv(flows[: span + 1], discount_rate),
        recovered_share=savings / cost if cost > 0 else None,
        pays_back=position >= 0,
        cycles=cycles_per_year * span,
    )


# §3.4 The household view


@dataclass(frozen=True)
class Band:
    low: float
    high: float | None  # None: the open-ended last band
    days: int
    share: float


def daily_bands(daily_kwh: Floats, width: float) -> list[Band]:
    """Days counted in bands of `width` kWh from 0; the last band starts at the band edge at or below the
    `BAND_TOP_QUANTILE` quantile and is open-ended, so it always holds a day."""
    if not len(daily_kwh) or width <= 0:
        return []
    top = max(width, math.floor(float(np.quantile(daily_kwh, BAND_TOP_QUANTILE)) / width) * width)
    edges = np.arange(0.0, top + width / 2, width)
    bands: list[Band] = []
    total = len(daily_kwh)
    for low in edges:
        last = low >= top - 1e-9
        mask = daily_kwh >= low if last else (daily_kwh >= low) & (daily_kwh < low + width)
        count = int(np.count_nonzero(mask))
        bands.append(Band(low=float(low), high=None if last else float(low + width), days=count, share=count / total))
    return bands


@dataclass(frozen=True)
class ChargeSplit:
    """Each interval's energy-charge label (an index into `labels`, in the order the tariff first lists them)."""

    labels: tuple[str, ...]
    index: Index


def charge_split(tariff: Tariff, usage: Usage) -> ChargeSplit:
    """The label of the energy charge `price` puts each interval in."""
    seasons, charges = charge_index(tariff, usage)
    labels: list[str] = []
    for season in tariff.seasons:
        for charge in season.energy:
            if charge.label not in labels:
                labels.append(charge.label)
    lookup = np.full(len(usage.kwh), -1, dtype=np.int64)
    for s_index, season in enumerate(tariff.seasons):
        for c_index, charge in enumerate(season.energy):
            lookup[(seasons == s_index) & (charges == c_index)] = labels.index(charge.label)
    return ChargeSplit(labels=tuple(labels), index=lookup)


def hourly(values: Floats, hour: Index, mask: Flags, days: int) -> list[float]:
    """The average day's total per hour (0..23) of `values` over the intervals in `mask` spread over `days` days."""
    if days <= 0:
        return [0.0] * 24
    return [float(v) / days for v in sum_by(hour[mask], values[mask], 24)]


@dataclass(frozen=True)
class CheapWindow:
    """The first season's cheapest charge: its hours, its free daily allowance if any, the household's use in it."""

    label: str
    hours: tuple[int, ...]
    allowance_kwh: float | None
    kwh_per_day: float
    days_over_allowance: int
    share: float


def cheap_window(tariff: Tariff, split: ChargeSplit, usage: Usage, day: Index, days: int) -> CheapWindow | None:
    """The cheapest charge of the first season, when some charge is dearer; else None (a single rate)."""
    season = tariff.seasons[0]
    charge = season.energy[cheap_charge(season.energy)]
    if all(other.blocks[0].unit_price <= charge.blocks[0].unit_price for other in season.energy):
        return None
    first = charge.blocks[0]
    allowance = (
        float(first.volume_kwh)
        if first.unit_price == 0 and first.volume_kwh is not None and charge.block_period == "P1D"
        else None
    )
    mask = split.index == split.labels.index(charge.label)
    per_day = sum_by(day[mask], usage.kwh[mask], days)
    total = float(usage.kwh.sum())
    return CheapWindow(
        label=charge.label,
        hours=window_hours(charge.windows),
        allowance_kwh=allowance,
        kwh_per_day=float(per_day.mean()) if days else 0.0,
        days_over_allowance=int(np.count_nonzero(per_day > allowance)) if allowance is not None else 0,
        share=float(usage.kwh[mask].sum()) / total if total > 0 else 0.0,
    )


def window_hours(windows: Sequence[Window]) -> tuple[int, ...]:
    """The whole hours of the day the windows cover on any day they apply."""
    covered: set[int] = set()
    for window in windows:
        ranges = window.minutes()
        for found in ranges if isinstance(ranges, tuple) else (ranges,):
            covered.update(minute // 60 for minute in found if minute % 60 == 0)
    return tuple(sorted(hour for hour in covered if 0 <= hour < MINUTES_PER_DAY // 60))
