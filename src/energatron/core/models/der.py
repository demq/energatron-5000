"""Solar and battery what-if models (P12 spec §3, §4, §9): the simulated system, the PV profile, the config, the result.

`System` is a candidate's hardware as the simulator sees it; `PvProfile` (kind `pv_profile` v1) is a PVGIS response
reduced to average watts per kWp for each `(MM-DD, UTC hour)` of a leap year; `DerWhatifConfig` (`der_whatif_config`
v1) is the workspace's `whatif.yaml`; `DerWhatif` (`der_whatif` v1) is the stage's result. Pure: no I/O.
"""

import re
from datetime import date
from decimal import Decimal
from typing import Annotated, ClassVar, Final, Literal, Self

from pydantic import AfterValidator, Field, model_validator

from energatron.core.der.finance import Finance
from energatron.core.errors import InvalidInputError
from energatron.core.models._common import FrozenModel, window_minutes
from energatron.core.persisted import Persisted

PANEL_TO_INVERTER_MAX: Final = 1.33
"""The 133% rule: panel kW may be at most 1.33 x the inverter's AC kW (P12 spec §4.1; validated, not worked around)."""
HOURS_PER_LEAP_YEAR: Final = 366 * 24

NonNegative = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class System(FrozenModel):
    """A candidate as the dispatch simulator sees it (P12 spec §4.1). Powers in kW, energy in kWh (usable)."""

    pv_kwp: NonNegative
    battery_kwh: NonNegative
    inverter_kw: NonNegative
    solar_charge_kw: NonNegative
    grid_charge_kw: NonNegative
    discharge_kw: NonNegative
    round_trip_efficiency: Annotated[float, Field(gt=0, le=1, allow_inf_nan=False)]
    export_limit_kw: NonNegative
    reserve_pct: Annotated[float, Field(ge=0, lt=1, allow_inf_nan=False)] = 0.0

    @model_validator(mode="after")
    def _inverter_fits(self) -> Self:
        if (self.pv_kwp > 0 or self.battery_kwh > 0) and self.inverter_kw <= 0:
            raise InvalidInputError("A system with panels or a battery needs an inverter.", field="inverter_kw")
        if self.pv_kwp > PANEL_TO_INVERTER_MAX * self.inverter_kw + 1e-9:
            raise InvalidInputError(
                "Panel kW exceeds 133% of the inverter's kW.", field="pv_kwp", limit=PANEL_TO_INVERTER_MAX
            )
        return self

    def solar_only(self) -> System:
        """The same system without its battery (P12 spec §4.2: the split of the saving)."""
        return self.model_copy(update={"battery_kwh": 0.0})


class PvProfile(Persisted):
    """`pv_profile` v1 (P12 spec §3): average W per kWp for each `(MM-DD, UTC hour)` of a leap year, in calendar order.

    The location is the landed one, already rounded to 0.1° before it was requested (P12 spec §8).
    """

    KIND: ClassVar[str] = "pv_profile"
    SCHEMA_VERSION: ClassVar[int] = 1
    kind: Literal["pv_profile"] = "pv_profile"
    schema_version: Literal[1] = 1

    source: Literal["pvgis"]
    dataset_id: str | None
    latitude: Annotated[float, Field(ge=-90, le=90)]
    longitude: Annotated[float, Field(ge=-180, le=180)]
    tilt: Annotated[float, Field(ge=0, le=90)]
    azimuth: Annotated[float, Field(ge=-180, le=180)]
    loss_pct: Annotated[float, Field(ge=0, lt=100)]
    start_year: int
    end_year: int
    database: str | None
    hourly_w_per_kwp: Annotated[
        tuple[NonNegative, ...], Field(min_length=HOURS_PER_LEAP_YEAR, max_length=HOURS_PER_LEAP_YEAR)
    ]

    @model_validator(mode="after")
    def _years_ordered(self) -> Self:
        if self.end_year < self.start_year:
            raise InvalidInputError("The profile's end year is before its start year.", field="end_year")
        return self


# The workspace config (P12 spec §9.2): `config/der_whatif.local/whatif.yaml`, kind `der_whatif_config` v1

_SLUG = re.compile(r"[a-z0-9][a-z0-9-]*")
Fraction = Annotated[float, Field(ge=0, lt=1, allow_inf_nan=False)]
Money = Annotated[Decimal, Field(ge=0, allow_inf_nan=False)]
type WindowChoice = Literal["tariff", "none"] | tuple[str, ...]


def _slug(value: str) -> str:
    if _SLUG.fullmatch(value) is None:
        raise ValueError("an id is lowercase letters, digits and hyphens")
    return value


Slug = Annotated[str, AfterValidator(_slug)]


def _windows(value: WindowChoice) -> WindowChoice:
    if isinstance(value, tuple):
        if not value:
            raise ValueError("list at least one HH:MM-HH:MM window, or use none")
        for text in value:
            window_minutes(text)  # ValueError names the form, never the value
    return value


Windows = Annotated[WindowChoice, AfterValidator(_windows)]


class FeedInRateConfig(FrozenModel):
    label: str
    windows: Annotated[tuple[str, ...], Field(min_length=1)]
    unit_price: Money


class FeedInConfig(FrozenModel):
    """A flat `rate` ($/kWh), or time-varying `rates` whose windows partition the week on `clock`."""

    rate: Money | None = None
    clock: Literal["LOCAL", "AEST"] = "LOCAL"
    rates: tuple[FeedInRateConfig, ...] = ()

    @model_validator(mode="after")
    def _one_form(self) -> Self:
        if (self.rate is None) == (not self.rates):
            raise InvalidInputError("A feed-in has either a rate or rates.", field="feed_in")
        return self


class PvConfig(FrozenModel):
    """The array `fetch-pv` asks PVGIS for; the stage checks the landed response matches it."""

    tilt: Annotated[float, Field(ge=0, le=90)] = 20.0
    azimuth: Annotated[float, Field(ge=-180, le=180)] | None = None  # None: facing the equator
    loss_pct: Annotated[float, Field(ge=0, lt=100)] = 14.0


class PolicyConfig(FrozenModel):
    grid_charge: Windows = "tariff"
    hold: Windows = "tariff"
    reserve_pct: Fraction = 0.0


class RebatesConfig(FrozenModel):
    stc_price: Money
    zone: Annotated[int, Field(ge=1, le=4)]
    battery_factor: Money | None = None


class Candidate(FrozenModel):
    """One quoted system (P12 spec §9.2). Charge, discharge and export limits default to the inverter's kW."""

    id: Slug
    pv_kwp: NonNegative
    battery_kwh: NonNegative
    inverter_kw: NonNegative
    solar_charge_kw: NonNegative | None = None
    grid_charge_kw: NonNegative | None = None
    discharge_kw: NonNegative | None = None
    round_trip_efficiency: Annotated[float, Field(gt=0, le=1, allow_inf_nan=False)] = 0.9
    export_limit_kw: NonNegative | None = None
    price: Money
    price_basis: Literal["net", "gross"]
    install_date: date
    existing_solar: bool = False

    def system(self, reserve_pct: float) -> System:
        def default(value: float | None) -> float:
            return self.inverter_kw if value is None else value

        return System(
            pv_kwp=self.pv_kwp,
            battery_kwh=self.battery_kwh,
            inverter_kw=self.inverter_kw,
            solar_charge_kw=default(self.solar_charge_kw),
            grid_charge_kw=default(self.grid_charge_kw),
            discharge_kw=default(self.discharge_kw),
            round_trip_efficiency=self.round_trip_efficiency,
            export_limit_kw=default(self.export_limit_kw),
            reserve_pct=reserve_pct,
        )


class ScenarioConfig(FrozenModel):
    """A variation of the base case; whatever it leaves out comes from the base."""

    id: Slug
    tariff: str | None = None
    feed_in: FeedInConfig | None = None
    price_multiplier: Annotated[float, Field(gt=0, allow_inf_nan=False)] = 1.0
    energy_inflation: Annotated[float, Field(ge=-0.5, le=1, allow_inf_nan=False)] | None = None
    install_date: date | None = None


class DerWhatifConfig(Persisted):
    """`der_whatif_config` v1 (P12 spec §9.2)."""

    KIND: ClassVar[str] = "der_whatif_config"
    SCHEMA_VERSION: ClassVar[int] = 1
    kind: Literal["der_whatif_config"] = "der_whatif_config"
    schema_version: Literal[1] = 1

    tariff: str
    feed_in: FeedInConfig
    pv: PvConfig = PvConfig()
    policy: PolicyConfig = PolicyConfig()
    rebates: RebatesConfig
    finance: Finance = Finance()
    candidates: Annotated[tuple[Candidate, ...], Field(min_length=1)]
    scenarios: tuple[ScenarioConfig, ...] = ()

    @model_validator(mode="after")
    def _ids_unique(self) -> Self:
        for name, ids in (
            ("candidates", [c.id for c in self.candidates]),
            ("scenarios", [s.id for s in self.scenarios]),
        ):
            if len(set(ids)) != len(ids) or (BASE_SCENARIO in ids and name == "scenarios"):
                raise InvalidInputError(f"The {name} need unique ids (and no scenario named base).", field=name)
        return self


BASE_SCENARIO: Final = "base"


# The stage's result (P12 spec §9.4): `data/reports/der_whatif/whatif.json`, kind `der_whatif` v1

Dollars = Decimal  # GST-inclusive dollars to the cent, as the engine's bills


class AnnualBills(FrozenModel):
    baseline: Dollars
    solar_only: Dollars
    full: Dollars
    saving_solar: Dollars
    saving_battery: Dollars
    saving_total: Dollars


class MonthRow(FrozenModel):
    month: str  # YYYY-MM, the billing period's first date
    baseline: Dollars
    full: Dollars
    import_kwh: float
    export_kwh: float
    pv_kwh: float
    pv_to_battery_kwh: float
    grid_to_battery_kwh: float
    discharge_kwh: float
    full_at_peak_share: float | None


class BatteryStats(FrozenModel):
    cycles: float
    full_at_peak_share: float | None


class RebateResult(FrozenModel):
    battery_stcs: int
    solar_stcs: int
    stc_price: Dollars
    value: Dollars
    price_basis: Literal["net", "gross"]
    gross: Dollars
    net: Dollars


class FinanceResult(FrozenModel):
    irr: float | None
    npv: float
    payback_years: float | None
    discounted_payback_years: float | None
    discount_rate: float
    energy_inflation: float
    flows: tuple[float, ...]


class CandidateResult(FrozenModel):
    scenario: Slug
    candidate: Slug
    status: Literal["priced", "unpriced"]
    reason: str | None = None
    system: System
    annual: AnnualBills | None = None
    monthly: tuple[MonthRow, ...] = ()
    battery: BatteryStats | None = None
    rebates: RebateResult | None = None
    finance: FinanceResult | None = None


class PvUsed(FrozenModel):
    dataset_id: str | None
    tilt: float
    azimuth: float
    loss_pct: float
    start_year: int
    end_year: int


class DerWhatif(Persisted):
    """`der_whatif` v1 (P12 spec §9.4). Workspace data: it holds the household's bills."""

    KIND: ClassVar[str] = "der_whatif"
    SCHEMA_VERSION: ClassVar[int] = 1
    kind: Literal["der_whatif"] = "der_whatif"
    schema_version: Literal[1] = 1

    status: Literal["ok", "no_config"]
    window_start: date | None
    window_end: date | None
    tariff: str | None
    scenarios: tuple[str, ...]
    pv: PvUsed | None
    rules_checked: date | None
    results: tuple[CandidateResult, ...]
    checks: dict[str, bool]
