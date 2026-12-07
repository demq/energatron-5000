"""The what-if over candidates and scenarios (P12 spec §9.3 step 4): simulate, price, rebate, finance.

For each scenario (the base case first) and each candidate: simulate the full system and the same system without its
battery, price the baseline (no system), solar-only and full import series with the engine plus the feed-in credit,
then the STCs, the net cost and the cash flows. The split into a solar and a battery saving lets each degrade at its own
rate.
Pure and deterministic: the caller reads the inputs and writes the result.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from dataclasses import replace as _replace
from datetime import date
from decimal import Decimal
from typing import Final

import numpy as np
import numpy.typing as npt
import pandas as pd

from energatron.core.der import dispatch, feed_in, finance, rebates
from energatron.core.der.dispatch import Dispatch, Policy
from energatron.core.der.pv import pv_per_interval
from energatron.core.engine import Pricing, Usage, money, prepare_usage, price
from energatron.core.errors import InvalidInputError
from energatron.core.models.der import (
    BASE_SCENARIO,
    AnnualBills,
    BatteryStats,
    Candidate,
    CandidateResult,
    DerWhatifConfig,
    FeedInConfig,
    FinanceResult,
    MonthRow,
    PolicyConfig,
    PvProfile,
    RebateResult,
    ScenarioConfig,
    System,
)
from energatron.core.tariff import MINUTES_PER_DAY, Tariff

BALANCE_TOLERANCE_KWH: Final = 1e-6
_DAY_NS: Final = 1440 * 60 * 10**9
_EPOCH_ORDINAL: Final = date(1970, 1, 1).toordinal()


@dataclass(frozen=True)
class Inputs:
    """What the stage read, ready for the what-if."""

    config: DerWhatifConfig
    tariffs: Mapping[str, Tariff]
    rows: pd.DataFrame  # the one consumption register's placed rows over the reference window
    periods: Sequence[tuple[date, date]]
    profile: PvProfile | None
    rules: rebates.StcRules
    pricing: Pricing


@dataclass(frozen=True)
class Outcome:
    results: list[CandidateResult]
    balanced: bool
    soc_bounded: bool


def scenarios(config: DerWhatifConfig) -> list[ScenarioConfig]:
    """The base case, then the configured variations."""
    return [ScenarioConfig(id=BASE_SCENARIO), *config.scenarios]


def missing_tariffs(config: DerWhatifConfig, tariffs: Mapping[str, Tariff]) -> list[str]:
    """The snapshot IDs the config names that aren't priced tariffs."""
    named = {config.tariff, *(scenario.tariff for scenario in config.scenarios if scenario.tariff is not None)}
    return sorted(name for name in named if name not in tariffs)


def utc_ns(rows: pd.DataFrame) -> npt.NDArray[np.int64]:
    """The UTC starts of `rows` as naive nanoseconds, in the order `prepare_usage` puts them."""
    placed = rows[rows["local_start"].notna()].sort_values("utc_start", kind="stable")
    utc = placed["utc_start"]
    naive = utc.dt.tz_localize(None) if utc.dt.tz is not None else utc
    return naive.astype("datetime64[ns]").to_numpy().astype(np.int64)


def run(inputs: Inputs) -> Outcome:
    """Every scenario x candidate (P12 spec §9.3 step 4)."""
    usage = prepare_usage(inputs.rows)
    pv_per_kwp = (
        pv_per_interval(inputs.profile, utc_ns(inputs.rows), usage.minutes) if inputs.profile is not None else None
    )
    results: list[CandidateResult] = []
    balanced = bounded = True
    for scenario in scenarios(inputs.config):
        tariff = inputs.tariffs[scenario.tariff or inputs.config.tariff]
        credit_of = _feed_in(scenario.feed_in or inputs.config.feed_in)
        rules = policy_for(inputs.config.policy, tariff, usage)
        baseline = _bill(tariff, credit_of, usage, usage.kwh, np.zeros(len(usage.kwh)), inputs)
        for candidate in inputs.config.candidates:
            system = candidate.system(inputs.config.policy.reserve_pct)
            if candidate.pv_kwp > 0 and pv_per_kwp is None:
                results.append(
                    CandidateResult(
                        scenario=scenario.id, candidate=candidate.id, status="unpriced", reason="no_pv", system=system
                    )
                )
                continue
            pv = (pv_per_kwp if pv_per_kwp is not None else np.zeros(len(usage.kwh))) * candidate.pv_kwp
            full = dispatch.simulate(usage.kwh, pv, usage.minutes, system, rules)
            alone = (
                full
                if system.battery_kwh == 0
                else dispatch.simulate(usage.kwh, pv, usage.minutes, system.solar_only(), rules)
            )
            for found in (full, alone):
                balanced = balanced and _balanced(usage.kwh, pv, found)
                bounded = bounded and _bounded(found, system)
            full_bill = _bill(tariff, credit_of, usage, full.import_kwh, full.export_kwh, inputs)
            solar_bill = _bill(tariff, credit_of, usage, alone.import_kwh, alone.export_kwh, inputs)
            results.append(
                _priced(inputs, scenario, candidate, system, usage, pv, rules, full, baseline, solar_bill, full_bill)
            )
    return Outcome(results=results, balanced=balanced, soc_bounded=bounded)


# Pieces


def _feed_in(config: FeedInConfig) -> feed_in.FeedIn:
    if config.rate is not None:
        return feed_in.flat(config.rate)
    return feed_in.FeedIn(
        clock=config.clock,
        rates=tuple(
            feed_in.FeedInRate(
                label=rate.label,
                windows=tuple(feed_in.window_of(text) for text in rate.windows),
                unit_price=rate.unit_price,
            )
            for rate in config.rates
        ),
    )


def _local_windows(usage: Usage, ranges: Sequence[str]) -> npt.NDArray[np.bool_]:
    windows = [feed_in.window_of(text) for text in ranges]
    minute = (usage.clocks["LOCAL"].week_minute % MINUTES_PER_DAY).astype(np.int32)
    return dispatch.window_flags(minute, [(w.start_minute, w.end_minute % MINUTES_PER_DAY) for w in windows])


def policy_for(config: PolicyConfig, tariff: Tariff, usage: Usage) -> Policy:
    """The tariff's default policy (P12 spec §4.3), with the config's explicit windows or `none` in its place."""
    base = dispatch.default_policy(tariff, usage)
    length = len(usage.kwh)
    if config.grid_charge == "tariff":
        grid, allowance, pv_first = base.grid_charge, base.allowance_kwh, base.pv_first
    else:
        grid = (
            np.zeros(length, dtype=bool) if config.grid_charge == "none" else _local_windows(usage, config.grid_charge)
        )
        allowance, pv_first = np.full(length, np.inf), np.zeros(length, dtype=bool)
    if config.hold == "tariff":
        hold = base.hold
    else:
        hold = np.zeros(length, dtype=bool) if config.hold == "none" else _local_windows(usage, config.hold)
    return Policy(grid_charge=grid, hold=hold, day=base.day, allowance_kwh=allowance, pv_first=pv_first)


def _bill(
    tariff: Tariff,
    credit_of: feed_in.FeedIn,
    usage: Usage,
    imported: npt.NDArray[np.float64],
    exported: npt.NDArray[np.float64],
    inputs: Inputs,
) -> dict[tuple[date, date], Decimal]:
    """Each period's bill: the engine's import bill (conditions met) plus the feed-in credit."""
    bill = price(
        tariff,
        _with_kwh(usage, imported),
        inputs.periods,
        scenario="conditions_met",
        pricing=inputs.pricing,
    )
    totals = bill.period_totals()
    for line in feed_in.credit(credit_of, _with_kwh(usage, exported), inputs.periods):
        key = (line.period_start, line.period_end)
        totals[key] = totals.get(key, Decimal(0)) + line.amount
    return {period: totals.get(period, Decimal(0)) for period in inputs.periods}


def _with_kwh(usage: Usage, kwh: npt.NDArray[np.float64]) -> Usage:
    """`usage` with another series of the same intervals (the simulated import or export)."""
    return _replace(usage, kwh=kwh)


def _balanced(load: npt.NDArray[np.float64], pv: npt.NDArray[np.float64], found: Dispatch) -> bool:
    left = load + found.pv_to_battery + found.grid_to_battery + found.export_kwh + found.curtailed
    right = pv + found.import_kwh + found.discharge
    return bool(np.all(np.abs(left - right) <= BALANCE_TOLERANCE_KWH))


def _bounded(found: Dispatch, system: System) -> bool:
    return bool(np.all(found.soc_kwh >= -1e-9) and np.all(found.soc_kwh <= system.battery_kwh + 1e-9))


def _period_masks(usage: Usage, periods: Sequence[tuple[date, date]]) -> list[npt.NDArray[np.bool_]]:
    masks: list[npt.NDArray[np.bool_]] = []
    for first, last in periods:
        lo, hi = first.toordinal() - _EPOCH_ORDINAL, last.toordinal() - _EPOCH_ORDINAL
        masks.append((usage.local_date >= lo) & (usage.local_date <= hi))
    return masks


def _share(full: int, counted: int) -> float | None:
    return round(full / counted, 4) if counted else None


def _kwh(values: npt.NDArray[np.float64]) -> float:
    return round(float(values.sum()), 3)


def _priced(
    inputs: Inputs,
    scenario: ScenarioConfig,
    candidate: Candidate,
    system: System,
    usage: Usage,
    pv: npt.NDArray[np.float64],
    rules: Policy,
    full: Dispatch,
    baseline: Mapping[tuple[date, date], Decimal],
    solar_bill: Mapping[tuple[date, date], Decimal],
    full_bill: Mapping[tuple[date, date], Decimal],
) -> CandidateResult:
    config = inputs.config
    year = [sum(bills.values(), Decimal(0)) for bills in (baseline, solar_bill, full_bill)]
    annual = AnnualBills(
        baseline=year[0],
        solar_only=year[1],
        full=year[2],
        saving_solar=year[0] - year[1],
        saving_battery=year[1] - year[2],
        saving_total=year[0] - year[2],
    )
    months: list[MonthRow] = []
    for period, mask in zip(inputs.periods, _period_masks(usage, inputs.periods), strict=True):
        part = Dispatch(**{
            name: getattr(full, name)[mask]
            for name in Dispatch.__dataclass_fields__
            if name != "soc_start"
        }, soc_start=0.0)  # fmt: skip
        hold = Policy(
            grid_charge=rules.grid_charge[mask],
            hold=rules.hold[mask],
            day=rules.day[mask],
            allowance_kwh=rules.allowance_kwh[mask],
            pv_first=rules.pv_first[mask],
        )
        months.append(
            MonthRow(
                month=f"{period[0]:%Y-%m}",
                baseline=baseline[period],
                full=full_bill[period],
                import_kwh=_kwh(part.import_kwh),
                export_kwh=_kwh(part.export_kwh),
                pv_kwh=_kwh(pv[mask]),
                pv_to_battery_kwh=_kwh(part.pv_to_battery),
                grid_to_battery_kwh=_kwh(part.grid_to_battery),
                discharge_kwh=_kwh(part.discharge),
                full_at_peak_share=_share(*dispatch.full_at_peak(part, hold, system.battery_kwh)),
            )
        )
    battery = BatteryStats(
        cycles=round(float(full.discharge.sum()) / system.battery_kwh, 2) if system.battery_kwh > 0 else 0.0,
        full_at_peak_share=_share(*dispatch.full_at_peak(full, rules, system.battery_kwh)),
    )
    install = scenario.install_date or candidate.install_date
    has_solar = candidate.pv_kwp > 0 or candidate.existing_solar
    battery_stcs = rebates.battery_stcs(
        inputs.rules, candidate.battery_kwh, install, has_solar=has_solar, factor=config.rebates.battery_factor
    )
    solar_stcs = (
        rebates.solar_stcs(inputs.rules, candidate.pv_kwp, config.rebates.zone, install) if candidate.pv_kwp else 0
    )
    value = money((battery_stcs + solar_stcs) * config.rebates.stc_price)
    quoted = money(candidate.price * Decimal(str(scenario.price_multiplier)))
    gross, net = (quoted + value, quoted) if candidate.price_basis == "net" else (quoted, quoted - value)
    assumptions = config.finance
    if scenario.energy_inflation is not None:
        assumptions = assumptions.model_copy(update={"energy_inflation": scenario.energy_inflation})
    flows = finance.cash_flows(float(net), float(annual.saving_solar), float(annual.saving_battery), assumptions)
    found_irr = finance.irr(flows)
    paid = finance.payback(flows)
    discounted = finance.payback(flows, assumptions.discount_rate)
    return CandidateResult(
        scenario=scenario.id,
        candidate=candidate.id,
        status="priced",
        system=system,
        annual=annual,
        monthly=tuple(months),
        battery=battery,
        rebates=RebateResult(
            battery_stcs=battery_stcs,
            solar_stcs=solar_stcs,
            stc_price=config.rebates.stc_price,
            value=value,
            price_basis=candidate.price_basis,
            gross=gross,
            net=net,
        ),
        finance=FinanceResult(
            irr=None if found_irr is None else round(found_irr, 6),
            npv=round(finance.npv(flows, assumptions.discount_rate), 2),
            payback_years=None if paid is None else round(paid, 2),
            discounted_payback_years=None if discounted is None else round(discounted, 2),
            discount_rate=assumptions.discount_rate,
            energy_inflation=assumptions.energy_inflation,
            flows=tuple(round(flow, 2) for flow in flows),
        ),
    )


def check_window(periods: Sequence[tuple[date, date]]) -> None:
    """A what-if needs billing periods to price."""
    if not periods:
        raise InvalidInputError("The usage profile has no reference window to price.", input="profile")
