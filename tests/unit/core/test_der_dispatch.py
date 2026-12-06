"""The dispatch simulator (P12 spec §4) on generated series with hand-checked answers, and its invariants as properties.

Every number is made up. Intervals are an hour long unless a test says otherwise, so kW and kWh read the same.
"""

import math
from datetime import date
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from energatron.core.der.dispatch import (
    Dispatch,
    Policy,
    cheap_charge,
    default_policy,
    full_at_peak,
    no_policy,
    simulate,
    window_flags,
)
from energatron.core.engine import charge_index, prepare_usage
from energatron.core.errors import InvalidInputError
from energatron.core.models.der import System
from energatron.core.tariff import DAYS, Block, EnergyCharge, Season, Tariff, Window


def system(**changes: float) -> System:
    base: dict[str, float] = {
        "pv_kwp": 5.0,
        "battery_kwh": 10.0,
        "inverter_kw": 5.0,
        "solar_charge_kw": 5.0,
        "grid_charge_kw": 5.0,
        "discharge_kw": 5.0,
        "round_trip_efficiency": 1.0,
        "export_limit_kw": 5.0,
        "reserve_pct": 0.0,
    }
    return System(**(base | changes))


def arrays(*values: list[float]) -> list[np.ndarray]:
    return [np.array(found, dtype=np.float64) for found in values]


def policy(
    length: int,
    *,
    grid: list[bool] | None = None,
    hold: list[bool] | None = None,
    allowance: float = math.inf,
    pv_first: bool = False,
    day: list[int] | None = None,
) -> Policy:
    grid_flags = np.array(grid if grid is not None else [False] * length)
    return Policy(
        grid_charge=grid_flags,
        hold=np.array(hold if hold is not None else [False] * length),
        day=np.array(day if day is not None else [0] * length, dtype=np.int64),
        allowance_kwh=np.full(length, allowance),
        pv_first=grid_flags & pv_first,
    )


def hours(length: int) -> np.ndarray:
    return np.full(length, 60, dtype=np.int32)


def test_a_battery_exactly_covers_the_evening_load() -> None:
    load, pv = arrays([1, 1, 3, 3], [5, 5, 0, 0])
    found = simulate(load, pv, hours(4), system(battery_kwh=6.0, export_limit_kw=0.0), no_policy(4))
    assert found.pv_to_battery.tolist() == [4, 2, 0, 0]
    assert found.curtailed.tolist() == [0, 2, 0, 0]
    assert found.discharge.tolist() == [0, 0, 3, 3]
    assert found.import_kwh.tolist() == [0, 0, 0, 0]
    assert found.soc_kwh.tolist() == [4, 6, 3, 0]


def test_the_export_cap_binds_and_the_rest_is_curtailed() -> None:
    load, pv = arrays([1], [6])
    found = simulate(load, pv, hours(1), system(pv_kwp=6.0, battery_kwh=0.0, export_limit_kw=2.0), no_policy(1))
    assert (found.pv_to_house[0], found.export_kwh[0], found.curtailed[0]) == (1, 2, 3)


def test_export_shares_the_inverters_ac_output_with_the_house() -> None:
    load, pv = arrays([4], [6.5])
    found = simulate(load, pv, hours(1), system(pv_kwp=6.5, battery_kwh=0.0), no_policy(1))
    assert (found.pv_to_house[0], found.export_kwh[0], found.curtailed[0]) == (4, 1, 1.5)


def test_the_allowance_runs_out_mid_window() -> None:
    load, pv = arrays([1, 1, 1], [0, 0, 0])
    found = simulate(
        load, pv, hours(3), system(battery_kwh=20.0), policy(3, grid=[True] * 3, hold=[True] * 3, allowance=8.0)
    )
    # 1 kWh of house load, then up to 5 kWh to the battery, from 8 kWh a day: 1+5, 1+1, 1+0
    assert found.grid_to_battery.tolist() == [5, 1, 0]
    assert found.import_kwh.tolist() == [6, 2, 1]


def test_the_allowance_resets_each_day() -> None:
    load, pv = arrays([0, 0, 0], [0, 0, 0])
    grid = [True] * 3
    found = simulate(load, pv, hours(3), system(battery_kwh=20.0), policy(3, grid=grid, allowance=2.0, day=[0, 0, 1]))
    assert found.grid_to_battery.tolist() == [2, 0, 2]


def test_the_reserve_is_kept() -> None:
    load, pv = arrays([0, 5, 5], [0, 0, 0])
    found = simulate(
        load, pv, hours(3), system(reserve_pct=0.2, grid_charge_kw=10.0), policy(3, grid=[True, False, False])
    )
    assert found.soc_start == 2  # it starts at the reserve
    assert found.soc_kwh.tolist() == [10, 5, 2]
    assert found.discharge.tolist() == [0, 5, 3]
    assert found.import_kwh.tolist() == [8, 0, 2]


def test_dc_coupling_solar_charging_is_not_capped_by_the_grid_charge_limit() -> None:
    load, pv = arrays([0], [4])
    capped = system(battery_kwh=20.0, grid_charge_kw=3.0, solar_charge_kw=5.0)
    found = simulate(load, pv, hours(1), capped, policy(1, grid=[True], hold=[True], pv_first=True))
    assert found.pv_to_battery[0] == 4
    assert found.grid_to_battery[0] == 3  # 7 kWh charged in one hour, above the 3 kW grid limit
    assert found.soc_kwh[0] == 7


def test_pv_first_in_a_free_window_runs_the_house_on_grid_power() -> None:
    load, pv = arrays([2], [3])
    first = simulate(load, pv, hours(1), system(grid_charge_kw=0.0), policy(1, grid=[True], hold=[True], pv_first=True))
    assert (first.pv_to_battery[0], first.pv_to_house[0], first.import_kwh[0]) == (3, 0, 2)
    house = simulate(load, pv, hours(1), system(grid_charge_kw=0.0), policy(1, grid=[True], hold=[True]))
    assert (house.pv_to_battery[0], house.pv_to_house[0], house.import_kwh[0]) == (1, 2, 0)


def test_the_battery_holds_its_charge_in_the_hold_window() -> None:
    load, pv = arrays([0, 2, 2], [4, 0, 0])
    found = simulate(load, pv, hours(3), system(), policy(3, hold=[False, True, False]))
    assert found.discharge.tolist() == [0, 0, 2]
    assert found.import_kwh.tolist() == [0, 2, 0]


def test_round_trip_efficiency_is_split_evenly() -> None:
    load, pv = arrays([0, 10], [4, 0])
    found = simulate(load, pv, hours(2), system(round_trip_efficiency=0.81), no_policy(2))
    assert found.soc_kwh[0] == pytest.approx(3.6)  # 4 x 0.9
    assert found.discharge[1] == pytest.approx(3.24)  # 3.6 x 0.9


def test_a_short_interval_scales_the_power_limits() -> None:
    load, pv = arrays([0], [1])
    found = simulate(
        load, pv, np.array([5], dtype=np.int32), system(solar_charge_kw=6.0, export_limit_kw=0.0), no_policy(1)
    )
    assert found.pv_to_battery[0] == pytest.approx(0.5)  # 6 kW for 5 minutes


def test_without_a_battery_only_solar_runs() -> None:
    load, pv = arrays([1, 3], [3, 0])
    found = simulate(load, pv, hours(2), system(battery_kwh=0.0), no_policy(2))
    assert found.soc_kwh.tolist() == [0, 0]
    assert found.export_kwh.tolist() == [2, 0]
    assert found.import_kwh.tolist() == [0, 3]


def test_mismatched_lengths_are_refused() -> None:
    with pytest.raises(InvalidInputError):
        load, pv = arrays([1, 1], [1])
        simulate(load, pv, hours(2), system(), no_policy(2))


def test_the_133_percent_rule_is_validated() -> None:
    assert system(pv_kwp=6.65, inverter_kw=5.0).pv_kwp == 6.65
    with pytest.raises(InvalidInputError, match="133%"):
        system(pv_kwp=6.7, inverter_kw=5.0)
    with pytest.raises(InvalidInputError):
        system(inverter_kw=0.0)


def test_full_at_peak_counts_each_hold_run_once() -> None:
    load, pv = arrays([0, 0, 0, 5, 0, 0, 5], [0] * 7)
    hold = [True, True, False, False, True, True, False]
    flags = policy(7, grid=hold, hold=hold, allowance=math.inf)
    found = simulate(load, pv, hours(7), system(battery_kwh=8.0, grid_charge_kw=5.0), flags)
    # first run: 5 + 3 = 8 (full); second: from 3 back to 8 (full)
    assert full_at_peak(found, flags, 8.0) == (2, 2)
    small = simulate(load, pv, hours(7), system(battery_kwh=8.0, grid_charge_kw=1.0), flags)
    assert full_at_peak(small, flags, 8.0) == (0, 2)


def test_window_flags_wrap_midnight() -> None:
    minutes = np.array([0, 300, 600, 1380], dtype=np.int32)
    assert window_flags(minutes, [(1320, 360)]).tolist() == [True, True, False, True]
    assert window_flags(minutes, [(600, 900)]).tolist() == [False, False, True, False]


# The default policy from a tariff (P12 spec §4.3)


def _window(start: int, end: int) -> Window:
    return Window(days=DAYS, start_minute=start, end_minute=end)


def _free_midday_tariff() -> Tariff:
    free = EnergyCharge(
        label="OFF_PEAK",
        windows=(_window(660, 840),),
        block_period="P1D",
        blocks=(
            Block(volume_kwh=Decimal(20), unit_price=Decimal(0)),
            Block(volume_kwh=None, unit_price=Decimal("0.2")),
        ),
    )
    peak = EnergyCharge(
        label="PEAK",
        windows=(_window(840, 660),),
        block_period="P1D",
        blocks=(Block(volume_kwh=None, unit_price=Decimal("0.4")),),
    )
    season = Season(start="01-01", end="12-31", clock="LOCAL", daily_supply=Decimal(1), energy=(free, peak))
    return Tariff(
        offer_snapshot_id="x",
        plan_id="p",
        brand="b",
        retailer="manual",
        display_name="d",
        source="manual",
        customer_type="RESIDENTIAL",
        distributors=(),
        pricing_model="TIME_OF_USE",
        effective_from=None,
        effective_to=None,
        seasons=(season,),
        status="normalised",
    )


def _usage_frame() -> pd.DataFrame:
    utc = pd.date_range("2024-12-31 13:30", periods=48, freq="60min", tz="UTC")  # local midnight in Adelaide (+10:30)
    local = utc.tz_convert("Australia/Adelaide").tz_localize(None)
    return pd.DataFrame(
        {
            "suffix": "E1",
            "utc_start": utc,
            "local_start": local,
            "local_date": local.normalize().date,
            "meter_date": local.normalize().date,
            "interval_minutes": 60,
            "kwh": 1.0,
        }
    )


def test_cheap_charge_is_the_lowest_first_block_price() -> None:
    assert cheap_charge(_free_midday_tariff().seasons[0].energy) == 0


def test_charge_index_matches_the_windows() -> None:
    usage = prepare_usage(_usage_frame())
    seasons, charges = charge_index(_free_midday_tariff(), usage)
    assert set(seasons.tolist()) == {0}
    assert charges.tolist()[:24] == [1] * 11 + [0] * 3 + [1] * 10


def test_default_policy_charges_and_holds_in_the_free_window_with_its_allowance() -> None:
    usage = prepare_usage(_usage_frame())
    found = default_policy(_free_midday_tariff(), usage)
    assert found.grid_charge.tolist()[:24] == [False] * 11 + [True] * 3 + [False] * 10
    assert (found.hold == found.grid_charge).all()
    assert (found.pv_first == found.grid_charge).all()
    assert set(found.allowance_kwh.tolist()) == {20.0}
    assert found.day.tolist()[0] == (date(2025, 1, 1) - date(1970, 1, 1)).days
    assert found.day.tolist()[24] == found.day.tolist()[0] + 1


def _with_energy(*charges: EnergyCharge) -> Tariff:
    tariff = _free_midday_tariff()
    season = tariff.seasons[0].model_copy(update={"energy": charges})
    return tariff.model_copy(update={"seasons": (season,)})


def test_a_single_rate_season_neither_grid_charges_nor_holds() -> None:
    """With nothing dearer to shift to, the battery only stores solar and serves the house from it."""
    flat = EnergyCharge(
        label="ALL",
        windows=(_window(0, 1440),),
        block_period="P1D",
        blocks=(Block(volume_kwh=None, unit_price=Decimal("0.3")),),
    )
    found = default_policy(_with_energy(flat), prepare_usage(_usage_frame()))
    assert not found.grid_charge.any()
    assert not found.hold.any()
    assert not found.pv_first.any()
    assert set(found.allowance_kwh.tolist()) == {math.inf}


def test_charges_at_one_price_neither_grid_charge_nor_hold() -> None:
    def charge(label: str, start: int, end: int) -> EnergyCharge:
        return EnergyCharge(
            label=label,
            windows=(_window(start, end),),
            block_period="P1D",
            blocks=(Block(volume_kwh=None, unit_price=Decimal("0.3")),),
        )

    found = default_policy(_with_energy(charge("A", 0, 720), charge("B", 720, 1440)), prepare_usage(_usage_frame()))
    assert not found.grid_charge.any()
    assert not found.hold.any()


# Properties (P12 spec §4.5)

_values = st.floats(min_value=0, max_value=5, allow_nan=False)


@st.composite
def _cases(draw: st.DrawFn) -> tuple[np.ndarray, np.ndarray, System, Policy]:
    length = draw(st.integers(min_value=1, max_value=48))
    load = np.array(draw(st.lists(_values, min_size=length, max_size=length)))
    pv = np.array(draw(st.lists(_values, min_size=length, max_size=length)))
    inverter = draw(st.floats(min_value=0.5, max_value=10))
    found = System(
        pv_kwp=draw(st.floats(min_value=0, max_value=1.33 * inverter)),
        battery_kwh=draw(st.floats(min_value=0, max_value=30)),
        inverter_kw=inverter,
        solar_charge_kw=draw(st.floats(min_value=0, max_value=10)),
        grid_charge_kw=draw(st.floats(min_value=0, max_value=10)),
        discharge_kw=draw(st.floats(min_value=0, max_value=10)),
        round_trip_efficiency=draw(st.floats(min_value=0.5, max_value=1)),
        export_limit_kw=draw(st.floats(min_value=0, max_value=10)),
        reserve_pct=draw(st.floats(min_value=0, max_value=0.5)),
    )
    flags = st.lists(st.booleans(), min_size=length, max_size=length)
    grid = np.array(draw(flags))
    rules = Policy(
        grid_charge=grid,
        hold=np.array(draw(flags)),
        day=np.cumsum(np.array(draw(flags), dtype=np.int64)),
        allowance_kwh=np.full(length, draw(st.sampled_from([math.inf, 0.0, 3.0, 10.0]))),
        pv_first=grid & np.array(draw(flags)),
    )
    return load, pv, found, rules


def _check(load: np.ndarray, pv: np.ndarray, found: System, flows: Dispatch) -> None:
    capacity = found.battery_kwh
    assert (flows.soc_kwh >= -1e-12).all() and (flows.soc_kwh <= capacity + 1e-12).all()
    for name in (
        "import_kwh",
        "export_kwh",
        "pv_to_house",
        "pv_to_battery",
        "grid_to_battery",
        "discharge",
        "curtailed",
    ):
        assert (getattr(flows, name) >= -1e-12).all(), name
    charged = flows.pv_to_battery + flows.grid_to_battery
    left = load + charged + flows.export_kwh + flows.curtailed
    right = pv + flows.import_kwh + flows.discharge
    assert np.allclose(left, right, atol=1e-9)
    eta = math.sqrt(found.round_trip_efficiency)
    books = charged.sum() * eta - flows.discharge.sum() / eta
    assert books == pytest.approx(flows.soc_kwh[-1] - flows.soc_start, abs=1e-6)
    assert (flows.soc_kwh >= found.reserve_pct * capacity - 1e-9).all()


@settings(max_examples=300, deadline=None)
@given(_cases())
def test_soc_stays_in_bounds_and_energy_balances(case: tuple[np.ndarray, np.ndarray, System, Policy]) -> None:
    load, pv, found, rules = case
    _check(load, pv, found, simulate(load, pv, hours(len(load)), found, rules))
