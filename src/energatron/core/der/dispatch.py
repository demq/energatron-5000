"""The rule-based battery dispatch simulator (P12 spec §4).

Per interval, in order: solar (house first, or the battery first inside a free window), grid charging inside the
grid-charge window (limited by the day's allowance), discharge outside the hold window, then the state of charge.
**DC coupling:** solar charging is limited by `solar_charge_kw` alone, never by the grid charge limit or the inverter's
AC output. Round-trip efficiency is split as √η on the way in and √η on the way out. The battery never exports.

`default_policy` derives the windows from a tariff: its cheapest charge per season is where the battery charges from the
grid and holds its charge. Pure and deterministic: no I/O; the loop runs in plain floats in interval order.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np
import numpy.typing as npt

from energatron.core.engine import Usage, charge_index
from energatron.core.errors import InvalidInputError
from energatron.core.models.der import System
from energatron.core.tariff import EnergyCharge, Tariff

FULL_SHARE: Final = 0.99
"""A battery at or above this share of its usable capacity counts as full (P12 spec §4.4)."""

type Floats = npt.NDArray[np.float64]
type Flags = npt.NDArray[np.bool_]


@dataclass(frozen=True)
class Policy:
    """When the battery may charge from the grid and when it holds its charge, per interval (P12 spec §4.1, §4.3).

    `day` numbers the allowance days (the tariff clock's dates); `allowance_kwh` is the grid import allowed per day
    inside `grid_charge` for every use, read at the first interval of each day (`inf` = no allowance). `pv_first` sends
    solar to the battery before the house inside `grid_charge` (a free window).
    """

    grid_charge: Flags
    hold: Flags
    day: npt.NDArray[np.int64]
    allowance_kwh: Floats
    pv_first: Flags


@dataclass(frozen=True)
class Dispatch:
    """The simulated flows per interval, in kWh; `soc_kwh` at the end of each interval."""

    import_kwh: Floats
    export_kwh: Floats
    soc_kwh: Floats
    pv_to_house: Floats
    pv_to_battery: Floats
    grid_to_battery: Floats
    discharge: Floats
    curtailed: Floats
    soc_start: float


def no_policy(length: int) -> Policy:
    """No grid charging and no hold: the battery charges from solar and discharges whenever the house needs it."""
    return Policy(
        grid_charge=np.zeros(length, dtype=bool),
        hold=np.zeros(length, dtype=bool),
        day=np.zeros(length, dtype=np.int64),
        allowance_kwh=np.full(length, math.inf),
        pv_first=np.zeros(length, dtype=bool),
    )


def simulate(
    load_kwh: Floats,
    pv_kwh: Floats,
    minutes: Sequence[int] | npt.NDArray[np.int32],
    system: System,
    policy: Policy,
) -> Dispatch:
    """Simulate `system` over the intervals (P12 spec §4.2). `pv_kwh` is the array's own output (already x kWp)."""
    length = len(load_kwh)
    arrays = (pv_kwh, minutes, policy.grid_charge, policy.hold, policy.day, policy.allowance_kwh, policy.pv_first)
    if any(len(array) != length for array in arrays):
        raise InvalidInputError("The dispatch inputs differ in length.", field="intervals")
    capacity = system.battery_kwh
    eta = math.sqrt(system.round_trip_efficiency)
    floor = system.reserve_pct * capacity
    out = {name: [0.0] * length for name in Dispatch.__dataclass_fields__ if name != "soc_start"}
    soc = floor
    current_day: int | None = None
    left = math.inf
    loads, pvs = load_kwh.tolist(), pv_kwh.tolist()
    spans = [int(value) for value in minutes]
    grid, hold, pv_first = policy.grid_charge.tolist(), policy.hold.tolist(), policy.pv_first.tolist()
    days, allowances = policy.day.tolist(), policy.allowance_kwh.tolist()
    for i in range(length):
        hours = spans[i] / 60.0
        load, pv = loads[i], pvs[i]
        room = (capacity - soc) / eta if capacity > 0 else 0.0
        headroom = system.inverter_kw * hours
        solar_cap = system.solar_charge_kw * hours
        if days[i] != current_day:
            current_day, left = days[i], allowances[i]
        # 1. Solar
        if grid[i] and pv_first[i]:
            to_battery = min(pv, solar_cap, room)
            to_house = min(pv - to_battery, load, headroom)
        else:
            to_house = min(pv, load, headroom)
            to_battery = min(pv - to_house, solar_cap, room)
        surplus = pv - to_house - to_battery
        exported = max(0.0, min(surplus, system.export_limit_kw * hours, headroom - to_house))
        need = load - to_house
        # 2. Grid, inside the grid-charge window
        from_grid = discharged = 0.0
        if grid[i]:
            imported = need
            left = max(0.0, left - need)
            from_grid = max(0.0, min(system.grid_charge_kw * hours, room - to_battery, left))
            left -= from_grid
            imported += from_grid
        # 3. Discharge, outside the hold window
        elif not hold[i]:
            available = (soc - floor) * eta
            discharged = max(0.0, min(need, system.discharge_kw * hours, headroom - to_house - exported, available))
            imported = need - discharged
        else:
            imported = need
        # 4. State of charge
        soc = min(capacity, max(0.0, soc + (to_battery + from_grid) * eta - (discharged / eta if discharged else 0.0)))
        out["import_kwh"][i] = imported
        out["export_kwh"][i] = exported
        out["soc_kwh"][i] = soc
        out["pv_to_house"][i] = to_house
        out["pv_to_battery"][i] = to_battery
        out["grid_to_battery"][i] = from_grid
        out["discharge"][i] = discharged
        out["curtailed"][i] = surplus - exported
    return Dispatch(**{name: np.array(values, dtype=np.float64) for name, values in out.items()}, soc_start=floor)


# The default policy (P12 spec §4.3)


def _charge_minutes(charge: EnergyCharge) -> int:
    total = 0
    for window in charge.windows:
        ranges = window.minutes()
        total += len(window.days) * sum(len(found) for found in (ranges if isinstance(ranges, tuple) else (ranges,)))
    return total


def cheap_charge(charges: Sequence[EnergyCharge]) -> int:
    """The index of the charge with the lowest first-block price; ties go to the one covering the most minutes."""
    return min(
        range(len(charges)),
        key=lambda index: (charges[index].blocks[0].unit_price, -_charge_minutes(charges[index]), index),
    )


def default_policy(tariff: Tariff, usage: Usage) -> Policy:
    """Grid charging and hold in each season's cheapest charge; its free first block (`P1D`, priced 0) is the daily
    allowance and sends solar to the battery first. A season where no charge is dearer than the cheapest (a single
    rate) has neither: the battery stores solar and serves the house from it."""
    seasons, charges = charge_index(tariff, usage)
    length = len(usage.kwh)
    grid = np.zeros(length, dtype=bool)
    allowance = np.full(length, math.inf)
    pv_first = np.zeros(length, dtype=bool)
    for index, season in enumerate(tariff.seasons):
        cheap = cheap_charge(season.energy)
        charge = season.energy[cheap]
        if all(other.blocks[0].unit_price <= charge.blocks[0].unit_price for other in season.energy):
            continue  # nothing dearer to shift to: no grid charging, no hold, solar self-consumption only
        in_season = seasons == index
        grid |= in_season & (charges == cheap)
        first = charge.blocks[0]
        free = first.unit_price == 0
        if free and first.volume_kwh is not None and charge.block_period == "P1D":
            allowance[in_season] = float(first.volume_kwh)
        if free:
            pv_first |= in_season & (charges == cheap)
    day = usage.clocks[tariff.seasons[0].clock].day
    return Policy(
        grid_charge=grid, hold=grid.copy(), day=day.astype(np.int64), allowance_kwh=allowance, pv_first=pv_first
    )


def window_flags(minute_of_day: npt.NDArray[np.int32], ranges: Sequence[tuple[int, int]]) -> Flags:
    """Intervals whose start minute lies in any `[start, end)` range (an end not after its start wraps midnight)."""
    flags = np.zeros(len(minute_of_day), dtype=bool)
    for start, end in ranges:
        if end > start:
            flags |= (minute_of_day >= start) & (minute_of_day < end)
        else:
            flags |= (minute_of_day >= start) | (minute_of_day < end)
    return flags


# Statistics (P12 spec §4.4)


def full_at_peak(dispatch: Dispatch, policy: Policy, capacity: float) -> tuple[int, int]:
    """`(runs full, runs counted)` over the hold runs (each stretch of consecutive hold intervals, so an overnight
    window crossing midnight is one run): a run is full when the SoC at its end, the start of the peak, is at least
    `FULL_SHARE` of capacity. A run still open at the last interval isn't counted."""
    if capacity <= 0:
        return 0, 0
    hold = policy.hold.astype(bool)
    ends = np.flatnonzero(hold[:-1] & ~hold[1:])
    if not len(ends):
        return 0, 0
    full = int(np.count_nonzero(dispatch.soc_kwh[ends] >= FULL_SHARE * capacity - 1e-9))
    return full, len(ends)
