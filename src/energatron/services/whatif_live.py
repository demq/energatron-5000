"""The interactive what-if (P13 spec §4): the P12 what-if on demand, for a system that isn't in `whatif.yaml` yet.

`Household.load` reads what the `der_whatif` stage reads (the offers mart, the local intervals over the reference
window, the newest landed PVGIS response, the STC rules, `params.yaml`'s pricing) plus `whatif.yaml` when it exists,
once. `trial`, `sweep`, `charge` and `house` then answer from memory. Read-only, no lock; nothing is written.

The input is a `der_whatif_config` v1 document with exactly one candidate and no scenarios: the same model, the same
validation and the same core as the stage, so a system tried here prices as it would in the recorded report.
"""

import importlib.resources
import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import ClassVar, Final, Literal, cast

import numpy as np
import numpy.typing as npt
import pandas as pd
import yaml

from energatron.core.canonical import JSONValue
from energatron.core.der import dispatch, explore, whatif
from energatron.core.der.pv import profile_from_pvgis, pv_per_interval
from energatron.core.der.rebates import StcRules
from energatron.core.engine import Pricing, Usage, charge_index, prepare_usage
from energatron.core.errors import InvalidInputError
from energatron.core.models._common import FrozenModel
from energatron.core.models.catalog import SourceType
from energatron.core.models.der import (
    PANEL_TO_INVERTER_MAX,
    CandidateResult,
    DerWhatifConfig,
    PvProfile,
    PvUsed,
)
from energatron.core.tariff import DAYS, MINUTES_PER_DAY, Tariff, Window
from energatron.services.context import ServiceContext, ServiceResult
from energatron.services.stages import costing
from energatron.services.stages.costing import INTERVALS_FILENAME
from energatron.services.stages.raw_zone import read_raw_zone

OFFERS: Final = "data/marts/offers"
LOCAL: Final = "data/interim/elec_interval_local"
PROFILE: Final = "data/marts/usage_profile"
PV: Final = "data/raw/pv_pvgis"
CONFIG: Final = "config/der_whatif.local/whatif.yaml"
PARAMS: Final = "params.yaml"
RULES: Final = ("der_rules", "au.yaml")
PV_PARSER_VERSIONS: Final = frozenset({1})

MAX_SIZES: Final = 5
DEFAULT_SIZES: Final = (5.0, 6.6, 10.0, 13.3)
DEFAULT_BATTERIES: Final = (0.0, 5.0, 10.0, 13.5, 16.0, 20.0, 24.0, 27.0, 32.0, 40.0)
BAND_WIDTH: Final = 10.0
SEASONS: Final = {"all": tuple(range(1, 13)), "summer": (12, 1, 2), "winter": (6, 7, 8)}
"""Average-day profiles: the whole year, and the southern summer and winter months (the PV source is southern)."""


def _r(value: float, places: int = 3) -> float:
    return round(float(value), places)


# --------------------------------------------------------------------------------------------------------------------
# Loading


@dataclass(frozen=True)
class Household:
    """Everything the what-if reads from the workspace, in memory, plus the arrays the views share."""

    tariffs: dict[str, Tariff]
    rows: pd.DataFrame
    periods: list[tuple[date, date]]
    usage: Usage
    profile: PvProfile | None
    pv_per_kwp: npt.NDArray[np.float64]
    rules: StcRules
    pricing: Pricing
    base: DerWhatifConfig | None
    day: npt.NDArray[np.int64]  # dense day index per interval
    days: int
    day_month: npt.NDArray[np.int64]  # month index per day
    months: list[str]  # YYYY-MM per month index
    hour: npt.NDArray[np.int64]
    month_number: npt.NDArray[np.int64]  # 1..12 per interval

    @classmethod
    def load(cls, root: Path) -> Household:
        """Read the workspace once. Missing pipeline outputs → `E_INVALID_INPUT` (`reason: "not_run"`)."""
        for name, relative in (("offers", OFFERS), ("local", LOCAL), ("profile", PROFILE)):
            if not (root / relative).is_dir():
                raise InvalidInputError(
                    "The what-if needs the pipeline's outputs: run `energatron run` first.",
                    reason="not_run",
                    input=name,
                )
        if not (root / LOCAL / INTERVALS_FILENAME).is_file():
            raise InvalidInputError(
                "The what-if needs the pipeline's outputs: run `energatron run` first.", reason="not_run", input="local"
            )
        tariffs = {t.offer_snapshot_id: t for t in costing.load_tariffs(root / OFFERS, input="offers").tariffs}
        local = costing.load_local(root / LOCAL, input="local")
        suffixes = costing.consumption_suffixes(local)
        if len(suffixes) != 1:
            raise InvalidInputError(
                "The what-if needs exactly one consumption register.", input="local", suffixes=suffixes
            )
        window = costing.window(costing.usage_summary(root / PROFILE), suffixes[0])
        if window is None:
            raise InvalidInputError("The usage profile has no reference window.", input="profile", reason="not_run")
        periods = costing.months(*window)
        whatif.check_window(periods)
        rows = local[local["suffix"] == suffixes[0]]
        rows = rows[(rows["local_date"] >= periods[0][0]) & (rows["local_date"] <= periods[-1][1])]
        usage = prepare_usage(rows)
        profile = _profile(root)
        pv_per_kwp = (
            pv_per_interval(profile, whatif.utc_ns(rows), usage.minutes)
            if profile is not None
            else np.zeros(len(usage.kwh))
        )
        days_unique, day = np.unique(usage.local_date, return_inverse=True)
        day_dates = [date(1970, 1, 1) + timedelta(days=int(n)) for n in days_unique]
        months = [f"{start:%Y-%m}" for start, _ in periods]
        day_month = np.array([months.index(f"{d:%Y-%m}") for d in day_dates], dtype=np.int64)
        local_minute = usage.clocks["LOCAL"].week_minute % MINUTES_PER_DAY
        return cls(
            tariffs=tariffs,
            rows=rows,
            periods=periods,
            usage=usage,
            profile=profile,
            pv_per_kwp=pv_per_kwp,
            rules=_rules(),
            pricing=_pricing(root),
            base=_base(root),
            day=day.astype(np.int64),
            days=len(days_unique),
            day_month=day_month,
            months=months,
            hour=(local_minute // 60).astype(np.int64),
            month_number=np.array([d.month for d in day_dates], dtype=np.int64)[day],
        )

    def inputs(self, config: DerWhatifConfig) -> whatif.Inputs:
        return whatif.Inputs(
            config=config,
            tariffs=self.tariffs,
            rows=self.rows,
            periods=self.periods,
            profile=self.profile,
            rules=self.rules,
            pricing=self.pricing,
        )

    def pv_used(self) -> PvUsed | None:
        found = self.profile
        if found is None:
            return None
        return PvUsed(
            dataset_id=found.dataset_id,
            tilt=found.tilt,
            azimuth=found.azimuth,
            loss_pct=found.loss_pct,
            start_year=found.start_year,
            end_year=found.end_year,
        )

    def tariff(self, snapshot: str) -> Tariff:
        found = self.tariffs.get(snapshot)
        if found is None:
            raise InvalidInputError(
                "The offers mart has no plan with that ID.", field="tariff", reason="unknown_tariff"
            )
        return found


def _profile(root: Path) -> PvProfile | None:
    raw = root / PV
    if not raw.is_dir():
        return None
    zone = read_raw_zone(raw, SourceType.PV_PVGIS, PV_PARSER_VERSIONS)
    newest = max(zone.datasets, key=lambda item: (item[0].source_ts, item[0].landed_at), default=None)
    if newest is None:
        return None
    return profile_from_pvgis(json.loads(newest[1]), dataset_id=newest[0].dataset_id)


def _yaml(text: str, *, input: str) -> dict[str, JSONValue]:
    try:
        document = yaml.safe_load(text)
    except yaml.YAMLError:
        raise InvalidInputError("The file isn't valid YAML.", input=input) from None
    if not isinstance(document, dict):
        raise InvalidInputError("The file isn't a YAML mapping.", input=input)
    return cast(dict[str, JSONValue], json.loads(json.dumps(document, default=str)))


def _rules() -> StcRules:
    text = importlib.resources.files("energatron").joinpath(*RULES).read_text(encoding="utf-8")
    return StcRules.from_document(_yaml(text, input="der_rules"))


def _pricing(root: Path) -> Pricing:
    try:
        document = _yaml((root / PARAMS).read_text(encoding="utf-8"), input="params")
    except OSError:
        raise InvalidInputError("params.yaml can't be read.", file=PARAMS) from None
    return costing.pricing_of(document.get("pricing"))


def _base(root: Path) -> DerWhatifConfig | None:
    path = root / CONFIG
    if not path.is_file():
        return None
    return DerWhatifConfig.from_document(_yaml(path.read_text(encoding="utf-8"), input="config"))


def base_config(household: Household, candidate: str | None) -> DerWhatifConfig:
    """`whatif.yaml` with only its first candidate (or `candidate`) and no scenarios; none → `no_config`."""
    base = household.base
    if base is None:
        raise InvalidInputError(
            "No config/der_whatif.local/whatif.yaml: write one (or use whatif-serve).", reason="no_config"
        )
    chosen = base.candidates[0] if candidate is None else next((c for c in base.candidates if c.id == candidate), None)
    if chosen is None:
        raise InvalidInputError("whatif.yaml has no candidate with that ID.", field="candidate")
    return base.model_copy(update={"candidates": (chosen,), "scenarios": ()})


def _one(config: DerWhatifConfig) -> None:
    if len(config.candidates) != 1 or config.scenarios:
        raise InvalidInputError("Try one candidate at a time, without scenarios.", field="candidates")


# --------------------------------------------------------------------------------------------------------------------
# trial


class YearRow(FrozenModel):
    year: int
    flow: float
    cumulative: float
    discounted: float


class WarrantyResult(FrozenModel):
    years: int
    savings: float
    position: float
    discounted_position: float
    recovered_share: float | None
    pays_back: bool
    cycles: float


class EnergyTotals(FrozenModel):
    """The reference year's energy with the system, kWh; shares are fractions."""

    load_kwh: float
    pv_kwh: float
    pv_to_house_kwh: float
    pv_to_battery_kwh: float
    export_kwh: float
    curtailed_kwh: float
    discharge_kwh: float
    import_kwh: float
    grid_to_battery_kwh: float
    self_sufficiency: float | None
    self_consumption: float | None


class WhatifTrial(ServiceResult):
    """`whatif_trial` v1 (P13 spec §4): one system priced as the stage would, plus the warranty view."""

    KIND: ClassVar[str] = "whatif_trial"
    SCHEMA_VERSION: ClassVar[int] = 1
    kind: Literal["whatif_trial"] = "whatif_trial"
    schema_version: Literal[1] = 1

    window_start: date
    window_end: date
    tariff: str
    pv: PvUsed | None
    result: CandidateResult
    years: list[YearRow]
    warranty: WarrantyResult | None
    energy: EnergyTotals | None
    checks: dict[str, bool]


def trial(household: Household, config: DerWhatifConfig, *, warranty_years: int = 10) -> WhatifTrial:
    """Price one system on the reference year (P13 spec §4)."""
    _one(config)
    if warranty_years < 1 or warranty_years > 50:
        raise InvalidInputError("The warranty is 1 to 50 years.", field="warranty_years")
    if whatif.missing_tariffs(config, household.tariffs):
        raise InvalidInputError("The offers mart has no plan with that ID.", field="tariff", reason="unknown_tariff")
    horizon = max(config.finance.horizon_years, warranty_years)
    config = config.model_copy(update={"finance": config.finance.model_copy(update={"horizon_years": horizon})})
    outcome = whatif.run(household.inputs(config))
    found = outcome.results[0]
    years: list[YearRow] = []
    view: WarrantyResult | None = None
    if found.finance is not None:
        flows = list(found.finance.flows)
        plain = explore.cumulative(flows)
        discounted = explore.cumulative(flows, found.finance.discount_rate)
        years = [
            YearRow(year=year, flow=_r(flow, 2), cumulative=_r(plain[year], 2), discounted=_r(discounted[year], 2))
            for year, flow in enumerate(flows)
        ]
        cycles = found.battery.cycles if found.battery is not None else 0.0
        seen = explore.warranty(
            flows, warranty_years, discount_rate=found.finance.discount_rate, cycles_per_year=cycles
        )
        view = WarrantyResult(
            years=seen.years,
            savings=_r(seen.savings, 2),
            position=_r(seen.position, 2),
            discounted_position=_r(seen.discounted_position, 2),
            recovered_share=None if seen.recovered_share is None else _r(seen.recovered_share, 4),
            pays_back=seen.pays_back,
            cycles=_r(seen.cycles, 1),
        )
    return WhatifTrial(
        window_start=household.periods[0][0],
        window_end=household.periods[-1][1],
        tariff=config.tariff,
        pv=household.pv_used(),
        result=found,
        years=years,
        warranty=view,
        energy=_energy(found, float(household.usage.kwh.sum())),
        checks={"energy_balanced": outcome.balanced, "soc_bounded": outcome.soc_bounded},
    )


def _energy(found: CandidateResult, load: float) -> EnergyTotals | None:
    if not found.monthly:
        return None

    def total(name: str) -> float:
        return float(sum(getattr(month, name) for month in found.monthly))

    pv, imported, exported = total("pv_kwh"), total("import_kwh"), total("export_kwh")
    to_battery, from_grid, discharge = total("pv_to_battery_kwh"), total("grid_to_battery_kwh"), total("discharge_kwh")
    to_house = max(0.0, load - (imported - from_grid) - discharge)
    curtailed = max(0.0, pv - to_house - to_battery - exported)
    return EnergyTotals(
        load_kwh=_r(load, 1),
        pv_kwh=_r(pv, 1),
        pv_to_house_kwh=_r(to_house, 1),
        pv_to_battery_kwh=_r(to_battery, 1),
        export_kwh=_r(exported, 1),
        curtailed_kwh=_r(curtailed, 1),
        discharge_kwh=_r(discharge, 1),
        import_kwh=_r(imported, 1),
        grid_to_battery_kwh=_r(from_grid, 1),
        self_sufficiency=_r(1 - (imported - from_grid) / load, 4) if load > 0 else None,
        self_consumption=_r(1 - (exported + curtailed) / pv, 4) if pv > 0 else None,
    )


# --------------------------------------------------------------------------------------------------------------------
# sweep


class SweepPoint(FrozenModel):
    size: float
    saving_total: Decimal | None
    saving_battery: Decimal | None
    full_at_peak_share: float | None


class WhatifSweep(ServiceResult):
    """`whatif_sweep` v1 (P13 spec §4): the year-1 saving as one size changes and the rest stays."""

    KIND: ClassVar[str] = "whatif_sweep"
    SCHEMA_VERSION: ClassVar[int] = 1
    kind: Literal["whatif_sweep"] = "whatif_sweep"
    schema_version: Literal[1] = 1

    pv_kwp: float
    battery_kwh: float
    inverter_kw: float
    batteries: list[SweepPoint]
    panels: list[SweepPoint]


def default_panels(inverter_kw: float) -> list[float]:
    """Panel sizes from 3 kW to 133% of the inverter, about ten of them."""
    top = math.floor(PANEL_TO_INVERTER_MAX * inverter_kw * 10) / 10
    if top <= 0:
        return []
    step = max(1.0, round(top / 10))
    found = [float(size) for size in np.arange(3.0, top + 1e-9, step)]
    return sorted({*found, top})


def sweep(
    household: Household,
    config: DerWhatifConfig,
    *,
    batteries: Sequence[float] = DEFAULT_BATTERIES,
    panels: Sequence[float] | None = None,
) -> WhatifSweep:
    """The year-1 saving across battery sizes (panels as given) and panel sizes (battery as given)."""
    _one(config)
    base = config.candidates[0]
    limit = PANEL_TO_INVERTER_MAX * base.inverter_kw + 1e-9
    panel_sizes = [s for s in (panels if panels is not None else default_panels(base.inverter_kw)) if 0 < s <= limit]

    def points(field: str, sizes: Sequence[float]) -> list[SweepPoint]:
        if not sizes:
            return []
        candidates = tuple(
            base.model_copy(update={"id": f"size-{index}", field: float(size)}) for index, size in enumerate(sizes)
        )
        found = whatif.run(household.inputs(config.model_copy(update={"candidates": candidates}))).results
        return [
            SweepPoint(
                size=float(size),
                saving_total=item.annual.saving_total if item.annual else None,
                saving_battery=item.annual.saving_battery if item.annual else None,
                full_at_peak_share=item.battery.full_at_peak_share if item.battery else None,
            )
            for size, item in zip(sizes, found, strict=True)
        ]

    battery_sizes = sorted({float(s) for s in batteries if s >= 0}) if base.pv_kwp > 0 else []
    return WhatifSweep(
        pv_kwp=base.pv_kwp,
        battery_kwh=base.battery_kwh,
        inverter_kw=base.inverter_kw,
        batteries=points("battery_kwh", battery_sizes),
        panels=points("pv_kwp", sorted(set(panel_sizes))),
    )


# --------------------------------------------------------------------------------------------------------------------
# charge


class ChargeMonth(FrozenModel):
    """One month (or `year`) of `most_charge`, averaged per day: kWh at the cells, shares of days."""

    month: str
    days: int
    pv: float
    surplus: float
    surplus_uncapped: float
    surplus_full_share: float
    all: float
    all_uncapped: float
    all_full_share: float


class ChargeSize(FrozenModel):
    size: float
    months: list[ChargeMonth]
    year: ChargeMonth


class SoloMonth(FrozenModel):
    """One month (or `year`) of the solar-only dispatch, averaged per day."""

    month: str
    days: int
    pv: float
    charge: float
    peak_soc: float
    full_share: float
    discharge: float
    spare: float


class Solo(FrozenModel):
    pv_kwp: float
    battery_kwh: float
    reserve_kwh: float
    solar_charge_kw: float
    hold: str
    months: list[SoloMonth]
    year: SoloMonth


class WhatifCharge(ServiceResult):
    """`whatif_charge` v1 (P13 spec §4): how full the battery could get from solar alone."""

    KIND: ClassVar[str] = "whatif_charge"
    SCHEMA_VERSION: ClassVar[int] = 1
    kind: Literal["whatif_charge"] = "whatif_charge"
    schema_version: Literal[1] = 1

    battery_kwh: float
    room_kwh: float
    reserve_kwh: float
    solar_charge_kw: float
    round_trip_efficiency: float
    pv_available: bool
    sizes: list[ChargeSize]
    solo: Solo | None


def parse_sizes(text: str | Sequence[float] | None) -> list[float]:
    """Panel sizes from `5,6.6,10` (or a list): positive, at most 50 kW, at most `MAX_SIZES`, sorted, unique."""
    if text is None or (isinstance(text, str) and not text.strip()):
        return list(DEFAULT_SIZES)
    items = text.replace(";", ",").split(",") if isinstance(text, str) else list(text)
    sizes: set[float] = set()
    for item in items:
        if isinstance(item, str) and not item.strip():
            continue
        try:
            size = float(item)
        except ValueError:
            raise InvalidInputError("Panel sizes are numbers in kW, comma-separated.", field="sizes") from None
        if not 0 < size <= 50 or not math.isfinite(size):
            raise InvalidInputError("Panel sizes are above 0 and at most 50 kW.", field="sizes")
        sizes.add(round(size, 3))
    if len(sizes) > MAX_SIZES:
        raise InvalidInputError(f"Compare at most {MAX_SIZES} panel sizes.", field="sizes")
    return sorted(sizes) or list(DEFAULT_SIZES)


def charge(household: Household, config: DerWhatifConfig, *, sizes: Sequence[float] = DEFAULT_SIZES) -> WhatifCharge:
    """`most_charge` per size and month for the config's battery, and the solar-only dispatch of its system."""
    _one(config)
    candidate = config.candidates[0]
    system = candidate.system(config.policy.reserve_pct)
    reserve = system.reserve_pct * system.battery_kwh
    room = system.battery_kwh - reserve
    usage, months = household.usage, len(household.months)
    available = household.profile is not None
    found: list[ChargeSize] = []
    if available:
        for size in sizes:
            days = explore.most_charge(
                usage.kwh,
                household.pv_per_kwp,
                usage.minutes,
                household.day,
                household.days,
                size=size,
                room_kwh=room,
                charge_kw=system.solar_charge_kw,
                efficiency=system.round_trip_efficiency,
            )
            found.append(_charge_size(household, days, months))
    return WhatifCharge(
        battery_kwh=system.battery_kwh,
        room_kwh=_r(room),
        reserve_kwh=_r(reserve),
        solar_charge_kw=system.solar_charge_kw,
        round_trip_efficiency=system.round_trip_efficiency,
        pv_available=available,
        sizes=found,
        solo=_solo(household, config) if available and system.battery_kwh > 0 and candidate.pv_kwp > 0 else None,
    )


def _charge_size(household: Household, days: explore.DayCharge, months: int) -> ChargeSize:
    index = household.day_month

    def row(month: str, mask: npt.NDArray[np.bool_]) -> ChargeMonth:
        count = int(mask.sum())

        def mean(values: npt.NDArray[np.float64]) -> float:
            return _r(values[mask].mean()) if count else 0.0

        return ChargeMonth(
            month=month,
            days=count,
            pv=mean(days.pv),
            surplus=mean(days.capped["surplus"]),
            surplus_uncapped=mean(days.uncapped["surplus"]),
            surplus_full_share=mean(days.full["surplus"].astype(np.float64)),
            all=mean(days.capped["all"]),
            all_uncapped=mean(days.uncapped["all"]),
            all_full_share=mean(days.full["all"].astype(np.float64)),
        )

    return ChargeSize(
        size=days.size,
        months=[row(household.months[m], index == m) for m in range(months)],
        year=row("year", np.ones(len(index), dtype=bool)),
    )


def _solo(household: Household, config: DerWhatifConfig) -> Solo:
    candidate = config.candidates[0]
    system = candidate.system(config.policy.reserve_pct)
    usage = household.usage
    tariff = household.tariff(config.tariff)
    policy = explore.solar_only(whatif.policy_for(config.policy, tariff, usage))
    pv = household.pv_per_kwp * candidate.pv_kwp
    flows = dispatch.simulate(usage.kwh, pv, usage.minutes, system, policy)
    days = explore.charge_days(
        flows,
        pv,
        household.day,
        household.days,
        capacity=system.battery_kwh,
        reserve_pct=system.reserve_pct,
        efficiency=system.round_trip_efficiency,
    )
    index = household.day_month

    def row(month: str, mask: npt.NDArray[np.bool_]) -> SoloMonth:
        count = int(mask.sum())

        def mean(values: npt.NDArray[np.float64]) -> float:
            return _r(values[mask].mean()) if count else 0.0

        return SoloMonth(
            month=month,
            days=count,
            pv=mean(days.pv),
            charge=mean(days.charge),
            peak_soc=mean(days.peak_soc),
            full_share=mean(days.full.astype(np.float64)),
            discharge=mean(days.discharge),
            spare=mean(days.spare),
        )

    hold = config.policy.hold
    return Solo(
        pv_kwp=candidate.pv_kwp,
        battery_kwh=system.battery_kwh,
        reserve_kwh=_r(system.reserve_pct * system.battery_kwh),
        solar_charge_kw=system.solar_charge_kw,
        hold=hold if isinstance(hold, str) else ",".join(hold),
        months=[row(household.months[m], index == m) for m in range(len(household.months))],
        year=row("year", np.ones(len(index), dtype=bool)),
    )


# --------------------------------------------------------------------------------------------------------------------
# house


class HouseMonth(FrozenModel):
    month: str
    days: int
    kwh_per_day: float
    by_charge: dict[str, float]
    pv_per_kwp_day: float


class DayProfile(FrozenModel):
    name: str
    days: int
    load: list[float]
    pv_per_kwp: list[float]


class BandRow(FrozenModel):
    low: float
    high: float | None
    days: int
    share: float


class PlanCharge(FrozenModel):
    season: str
    label: str
    windows: str
    blocks: list[str]  # each block's price incl. GST in c/kWh, with its volume when it has one
    share: float


class CheapWindowView(FrozenModel):
    label: str
    hours: list[int]
    allowance_kwh: float | None
    kwh_per_day: float
    days_over_allowance: int
    share: float


class TariffChoice(FrozenModel):
    id: str
    brand: str
    name: str


class WhatifHouse(ServiceResult):
    """`whatif_house` v1 (P13 spec §4): the household's use against a plan, and the PV yield."""

    KIND: ClassVar[str] = "whatif_house"
    SCHEMA_VERSION: ClassVar[int] = 1
    kind: Literal["whatif_house"] = "whatif_house"
    schema_version: Literal[1] = 1

    window_start: date
    window_end: date
    days: int
    interval_minutes: int
    annual_kwh: float
    per_day_kwh: float
    weekday_per_day_kwh: float
    weekend_per_day_kwh: float
    median_day_kwh: float
    p90_day_kwh: float
    max_day_kwh: float
    months: list[HouseMonth]
    labels: list[str]
    profiles: list[DayProfile]
    bands: list[BandRow]
    tariff: str
    tariff_name: str
    supply_per_day: str
    charges: list[PlanCharge]
    discounts_counted: list[str]
    discounts_not_counted: list[str]
    cheap_window: CheapWindowView | None
    gst_rate: Decimal
    pv: PvUsed | None
    pv_kwh_per_kwp_year: float | None
    tariffs: list[TariffChoice]
    base: DerWhatifConfig | None


def _cents(value: Decimal, gst: Decimal) -> str:
    return f"{(value * (1 + gst) * 100).quantize(Decimal('0.1'))}c"


def _window_text(windows: Sequence[Window]) -> str:
    parts: list[str] = []
    for window in windows:
        start, end = window.start_minute, window.end_minute
        span = f"{start // 60:02d}:{start % 60:02d}-{end // 60:02d}:{end % 60:02d}"
        ordered = [day.title() for day in DAYS if day in window.days]
        parts.append(f"{'every day' if len(ordered) == len(DAYS) else ','.join(ordered)} {span}")
    return "; ".join(parts)


def house(household: Household, tariff_id: str | None = None, *, candidate: str | None = None) -> WhatifHouse:
    """The household view (P13 spec §3.4) for `tariff_id` (default: `whatif.yaml`'s plan, else the first plan)."""
    base = household.base
    chosen = tariff_id or (base.tariff if base is not None else None) or next(iter(sorted(household.tariffs)), None)
    if chosen is None:
        raise InvalidInputError("The offers mart has no plans.", input="offers", reason="not_run")
    tariff = household.tariff(chosen)
    usage, gst = household.usage, household.pricing.gst_rate
    kwh, day, days = usage.kwh, household.day, household.days
    daily = explore.sum_by(day, kwh, days)
    split = explore.charge_split(tariff, usage)
    month_of_interval = household.day_month[day]
    month_rows: list[HouseMonth] = []
    for index, month in enumerate(household.months):
        in_month = month_of_interval == index
        count = int((household.day_month == index).sum())
        if not count:
            continue
        by_label = {
            label: _r(kwh[in_month & (split.index == li)].sum() / count, 2) for li, label in enumerate(split.labels)
        }
        month_rows.append(
            HouseMonth(
                month=month,
                days=count,
                kwh_per_day=_r(kwh[in_month].sum() / count, 2),
                by_charge=by_label,
                pv_per_kwp_day=_r(household.pv_per_kwp[in_month].sum() / count, 3),
            )
        )
    profiles: list[DayProfile] = []
    day_month_number = np.zeros(days, dtype=np.int64)
    day_month_number[day] = household.month_number
    for name, wanted in SEASONS.items():
        mask = np.isin(household.month_number, wanted)
        count = int(np.isin(day_month_number, wanted).sum())
        profiles.append(
            DayProfile(
                name=name,
                days=count,
                load=[_r(v) for v in explore.hourly(kwh, household.hour, mask, count)],
                pv_per_kwp=[_r(v) for v in explore.hourly(household.pv_per_kwp, household.hour, mask, count)],
            )
        )
    weekday_flags = (usage.clocks["LOCAL"].week_minute // MINUTES_PER_DAY) < 5
    day_weekday = np.zeros(days, dtype=bool)
    day_weekday[day] = weekday_flags
    total = float(kwh.sum())
    charges: list[PlanCharge] = []
    season_of, _ = charge_index(tariff, usage)
    for s_index, season in enumerate(tariff.seasons):
        for charge in season.energy:
            mask = (season_of == s_index) & (split.index == split.labels.index(charge.label))
            share = float(kwh[mask].sum()) / total if total else 0.0  # of the year's use: all charges sum to one
            blocks = [
                ("free" if block.unit_price == 0 else _cents(block.unit_price, gst))
                + (f" for the first {block.volume_kwh} kWh" if block.volume_kwh is not None else "")
                for block in charge.blocks
            ]
            charges.append(
                PlanCharge(
                    season=f"{season.start} to {season.end}" if len(tariff.seasons) > 1 else "all year",
                    label=charge.label,
                    windows=_window_text(charge.windows),
                    blocks=blocks,
                    share=_r(share, 4),
                )
            )
    assumed = household.pricing.assume_conditions_met
    counted = [d.name for d in tariff.discounts if d.category is None or d.category in assumed]
    window = explore.cheap_window(tariff, split, usage, day, days)
    profile = household.profile
    return WhatifHouse(
        window_start=household.periods[0][0],
        window_end=household.periods[-1][1],
        days=days,
        interval_minutes=int(np.median(usage.minutes)) if len(usage.minutes) else 0,
        annual_kwh=_r(total, 1),
        per_day_kwh=_r(daily.mean(), 2) if days else 0.0,
        weekday_per_day_kwh=_r(daily[day_weekday].mean(), 2) if day_weekday.any() else 0.0,
        weekend_per_day_kwh=_r(daily[~day_weekday].mean(), 2) if (~day_weekday).any() else 0.0,
        median_day_kwh=_r(np.median(daily), 2) if days else 0.0,
        p90_day_kwh=_r(np.quantile(daily, 0.9), 2) if days else 0.0,
        max_day_kwh=_r(daily.max(), 2) if days else 0.0,
        months=month_rows,
        labels=list(split.labels),
        profiles=profiles,
        bands=[
            BandRow(low=b.low, high=b.high, days=b.days, share=_r(b.share, 4))
            for b in explore.daily_bands(daily, BAND_WIDTH)
        ],
        tariff=chosen,
        tariff_name=tariff.display_name,
        supply_per_day=_cents(next(iter(tariff.seasons)).daily_supply, gst),
        charges=charges,
        discounts_counted=counted,
        discounts_not_counted=[d.name for d in tariff.discounts if d.name not in counted],
        cheap_window=None
        if window is None
        else CheapWindowView(
            label=window.label,
            hours=list(window.hours),
            allowance_kwh=window.allowance_kwh,
            kwh_per_day=_r(window.kwh_per_day, 2),
            days_over_allowance=window.days_over_allowance,
            share=_r(window.share, 4),
        ),
        gst_rate=gst,
        pv=household.pv_used(),
        pv_kwh_per_kwp_year=None if profile is None else _r(household.pv_per_kwp.sum() * 365 / max(days, 1), 1),
        tariffs=[
            TariffChoice(id=t.offer_snapshot_id, brand=t.brand, name=t.display_name)
            for t in sorted(household.tariffs.values(), key=lambda t: (t.brand, t.display_name, t.offer_snapshot_id))
        ],
        base=None if base is None else base_config(household, candidate),
    )


# --------------------------------------------------------------------------------------------------------------------
# The read commands (P13 spec §5): `whatif.yaml`'s candidate with the options applied


def with_changes(config: DerWhatifConfig, *, tariff: str | None = None, **candidate: object) -> DerWhatifConfig:
    """`config` with the plan and the first candidate's fields changed, validated again as a whole document."""
    document = config.model_dump(mode="json")
    changes = {name: value for name, value in candidate.items() if value is not None}
    document["candidates"] = [{**document["candidates"][0], **changes}]
    if tariff is not None:
        document["tariff"] = tariff
    return DerWhatifConfig.from_document(cast(dict[str, JSONValue], json.loads(json.dumps(document, default=str))))


def try_system(
    ctx: ServiceContext,
    *,
    candidate: str | None = None,
    tariff: str | None = None,
    warranty_years: int = 10,
    **changes: object,
) -> WhatifTrial:
    """`energatron whatif-try`: `whatif.yaml`'s candidate (the first, or `candidate`) with `changes`, priced."""
    household = Household.load(ctx.paths.root)
    config = with_changes(base_config(household, candidate), tariff=tariff, **changes)
    return trial(household, config, warranty_years=warranty_years)


def charge_of(
    ctx: ServiceContext, *, candidate: str | None = None, sizes: str | None = None, battery_kwh: float | None = None
) -> WhatifCharge:
    """`energatron whatif-charge`: `most_charge` for `sizes` with `whatif.yaml`'s candidate's battery (or
    `battery_kwh`), and its solar-only dispatch."""
    household = Household.load(ctx.paths.root)
    config = with_changes(base_config(household, candidate), battery_kwh=battery_kwh)
    return charge(household, config, sizes=parse_sizes(sizes))
