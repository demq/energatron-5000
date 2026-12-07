"""The P13 explore views (P13 spec §3) on generated series with hand-checked answers, and §3.1's properties.

Every number is made up. Intervals are an hour long unless a test says otherwise, so kW and kWh read the same.
"""

import math

import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st

from energatron.core.der.dispatch import default_policy, simulate
from energatron.core.der.explore import (
    Band,
    DayCharge,
    charge_days,
    charge_split,
    cheap_window,
    cumulative,
    daily_bands,
    hourly,
    most_charge,
    solar_only,
    warranty,
    window_hours,
)
from energatron.core.der.finance import payback
from energatron.core.engine import prepare_usage
from tests.unit.core.test_der_dispatch import _free_midday_tariff, _usage_frame, _window, system


def hours(length: int) -> np.ndarray:
    return np.full(length, 60, dtype=np.int32)


def floats(*values: float) -> np.ndarray:
    return np.array(values, dtype=np.float64)


def test_surplus_is_what_the_house_leaves_and_all_ignores_the_house() -> None:
    load = floats(1, 1, 1, 1)
    pv = floats(0, 3, 4, 0)  # per kWp; size 1
    found = most_charge(load, pv, hours(4), np.zeros(4, dtype=np.int64), 1, size=1.0, room_kwh=100,
                        charge_kw=10, efficiency=1.0)  # fmt: skip
    assert found.uncapped["surplus"].tolist() == [5.0]
    assert found.uncapped["all"].tolist() == [7.0]
    assert found.pv.tolist() == [7.0]


def test_the_charging_power_and_the_capacity_cap_the_charge() -> None:
    load = floats(0, 0, 0)
    pv = floats(6, 6, 6)
    found = most_charge(load, pv, hours(3), np.zeros(3, dtype=np.int64), 1, size=1.0, room_kwh=10,
                        charge_kw=4, efficiency=1.0)  # fmt: skip
    assert found.uncapped["all"].tolist() == [12.0]  # 4 kW for three hours
    assert found.capped["all"].tolist() == [10.0]
    assert found.full["all"].tolist() == [True]


def test_half_the_round_trip_is_lost_on_the_way_in_and_short_intervals_scale_the_power() -> None:
    found = most_charge(floats(0, 0), floats(4, 4), np.full(2, 30, dtype=np.int32), np.zeros(2, dtype=np.int64), 1,
                        size=1.0, room_kwh=100, charge_kw=4, efficiency=0.81)  # fmt: skip
    assert math.isclose(float(found.uncapped["all"][0]), 2 * 2 * 0.9)  # 2 kWh per half hour, x √0.81


def test_days_are_kept_apart_and_a_reserve_shrinks_the_room() -> None:
    day = np.array([0, 0, 1, 1], dtype=np.int64)
    found = most_charge(floats(0, 0, 0, 0), floats(3, 3, 1, 0), hours(4), day, 2, size=2.0, room_kwh=8,
                        charge_kw=10, efficiency=1.0)  # fmt: skip
    assert found.uncapped["all"].tolist() == [12.0, 2.0]
    assert found.capped["all"].tolist() == [8.0, 2.0]
    assert found.full["all"].tolist() == [True, False]


def test_no_battery_room_means_nothing_is_capped_in_and_no_day_is_full() -> None:
    found = most_charge(floats(0), floats(5), hours(1), np.zeros(1, dtype=np.int64), 1, size=1.0, room_kwh=0,
                        charge_kw=10, efficiency=1.0)  # fmt: skip
    assert found.capped["all"].tolist() == [0.0]
    assert found.full["all"].tolist() == [False]


@st.composite
def _series(draw: st.DrawFn) -> tuple[np.ndarray, np.ndarray, np.ndarray, int]:
    length = draw(st.integers(1, 30))
    values = st.floats(0, 5, allow_nan=False)
    load = np.array(draw(st.lists(values, min_size=length, max_size=length)))
    pv = np.array(draw(st.lists(st.floats(0, 1.5, allow_nan=False), min_size=length, max_size=length)))
    days = draw(st.integers(1, 3))
    day = np.sort(np.array(draw(st.lists(st.integers(0, days - 1), min_size=length, max_size=length)), dtype=np.int64))
    return load, pv, day, days


@settings(max_examples=150, deadline=None)
@given(
    case=_series(),
    sizes=st.tuples(st.floats(0, 10, allow_nan=False), st.floats(0, 10, allow_nan=False)),
    room=st.floats(0, 30, allow_nan=False),
)
def test_charge_grows_with_the_panels_and_never_passes_the_room(
    case: tuple[np.ndarray, np.ndarray, np.ndarray, int], sizes: tuple[float, float], room: float
) -> None:
    load, pv, day, days = case
    small, large = sorted(sizes)

    def run(size: float) -> DayCharge:
        return most_charge(load, pv, hours(len(load)), day, days, size=size, room_kwh=room, charge_kw=5,
                           efficiency=0.9)  # fmt: skip

    low, high = run(small), run(large)
    for source in ("surplus", "all"):
        assert (low.uncapped[source] <= high.uncapped[source] + 1e-9).all()
        assert (high.capped[source] <= room + 1e-9).all()
        assert (high.capped[source] <= high.uncapped[source] + 1e-9).all()
    assert (high.uncapped["surplus"] <= high.uncapped["all"] + 1e-9).all()
    assert (run(0.0).uncapped["all"] == 0).all()


def test_solar_only_switches_grid_charging_off_and_keeps_the_hold() -> None:
    usage = prepare_usage(_usage_frame())
    base = default_policy(_free_midday_tariff(), usage)
    found = solar_only(base)
    assert not found.grid_charge.any() and not found.pv_first.any()
    assert (found.hold == base.hold).all() and found.hold.any()
    assert set(found.allowance_kwh.tolist()) == {math.inf}
    pv = np.where(np.arange(48) % 24 == 12, 8.0, 0.0)
    flows = simulate(usage.kwh, pv, usage.minutes, system(battery_kwh=10.0), found)
    assert flows.grid_to_battery.sum() == 0
    day = (usage.local_date - usage.local_date[0]).astype(np.int64)
    days = charge_days(flows, pv, day, 2, capacity=10.0, reserve_pct=0.0, efficiency=1.0)
    assert days.pv.tolist() == [8.0, 8.0]
    assert days.charge.tolist() == [5.0, 5.0]  # the house first (1), then the battery at its 5 kW solar charging
    assert days.spare.tolist() == [2.0, 2.0]
    assert days.peak_soc.tolist() == [5.0, 5.0] and not days.full.any()  # the hold keeps it from discharging


def test_the_warranty_view_adds_the_years_it_covers() -> None:
    flows = [-1000.0, 300.0, 300.0, 300.0, 300.0]
    found = warranty(flows, 3, discount_rate=0.0, cycles_per_year=100)
    assert (found.years, found.savings, found.position, found.pays_back) == (3, 900.0, -100.0, False)
    assert found.recovered_share == 0.9 and found.cycles == 300
    longer = warranty(flows, 10, discount_rate=0.0, cycles_per_year=1)
    assert (longer.years, longer.position, longer.pays_back) == (4, 200.0, True)
    discounted = warranty(flows, 4, discount_rate=0.1, cycles_per_year=1)
    assert discounted.discounted_position < discounted.position
    assert cumulative(flows)[-1] == 200.0
    crossing = next(year for year, total in enumerate(cumulative(flows)) if total >= 0)
    years = payback(flows)
    assert years is not None and crossing - 1 <= years <= crossing


def test_daily_bands_cover_every_day_once() -> None:
    daily = floats(1, 5, 9, 11, 15, 22, 35)
    bands = daily_bands(daily, 10)
    assert sum(band.days for band in bands) == len(daily)
    assert math.isclose(sum(band.share for band in bands), 1.0)
    assert bands[0] == Band(low=0.0, high=10.0, days=3, share=3 / 7)
    assert bands[-1].high is None and bands[-1].days >= 1
    assert daily_bands(floats(), 10) == []


def test_the_charge_split_and_the_cheap_window_follow_the_tariff() -> None:
    usage = prepare_usage(_usage_frame())
    tariff = _free_midday_tariff()
    split = charge_split(tariff, usage)
    assert split.labels == ("OFF_PEAK", "PEAK")
    assert split.index.tolist()[:24] == [1] * 11 + [0] * 3 + [1] * 10
    day = (usage.local_date - usage.local_date[0]).astype(np.int64)
    window = cheap_window(tariff, split, usage, day, 2)
    assert window is not None
    assert (window.label, window.hours, window.allowance_kwh) == ("OFF_PEAK", (11, 12, 13), 20.0)
    assert (window.kwh_per_day, window.days_over_allowance) == (3.0, 0)
    assert math.isclose(window.share, 3 / 24)
    hour = (np.arange(48) % 24).astype(np.int64)
    assert hourly(usage.kwh, hour, np.ones(48, dtype=bool), 2) == [1.0] * 24


def test_window_hours_wrap_midnight() -> None:
    assert window_hours((_window(1380, 120),)) == (0, 1, 23)
