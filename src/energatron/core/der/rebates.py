"""Small-scale technology certificates for a battery and for solar (P12 spec §6).

The rules are public data that change by regulation, so they live in `der_rules/au.yaml` (kind `stc_rules` v1) and are
read by the caller. Certificates are whole numbers, rounded down; arithmetic is `Decimal`, so a product that is a whole
number on paper isn't floored one short by binary floats. Pure: no I/O.
"""

import math
from datetime import date
from decimal import ROUND_FLOOR, Decimal
from typing import Annotated, ClassVar, Literal, Self

from pydantic import Field, model_validator

from energatron.core.errors import InvalidInputError
from energatron.core.models._common import FrozenModel
from energatron.core.persisted import Persisted

Amount = Annotated[Decimal, Field(ge=0, allow_inf_nan=False)]


class FactorStep(FrozenModel):
    """Battery STCs per usable kWh for installs on or after `from_` (until the next step)."""

    from_: date = Field(alias="from")
    factor: Amount
    tapered: bool


class TaperBand(FrozenModel):
    """The share of the factor each kWh up to `up_to_kwh` (above the band before) earns."""

    up_to_kwh: Amount
    share: Annotated[Decimal, Field(ge=0, le=1, allow_inf_nan=False)]


class BatteryRules(FrozenModel):
    min_kwh: Amount
    max_kwh: Amount
    factors: Annotated[tuple[FactorStep, ...], Field(min_length=1)]
    taper: Annotated[tuple[TaperBand, ...], Field(min_length=1)]
    untapered_cap_kwh: Amount
    requires_solar: bool

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        dates = [step.from_ for step in self.factors]
        bands = [band.up_to_kwh for band in self.taper]
        if dates != sorted(set(dates)) or bands != sorted(set(bands)):
            raise InvalidInputError("Factor steps and taper bands must be in increasing order.", field="battery")
        return self


class DeemingYear(FrozenModel):
    year: int
    years: Annotated[int, Field(ge=0)]


class SolarRules(FrozenModel):
    max_kw: Amount
    zone_ratings: dict[int, Amount]
    deeming_years: Annotated[tuple[DeemingYear, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def _zones(self) -> Self:
        if not set(self.zone_ratings) <= {1, 2, 3, 4}:
            raise InvalidInputError("STC zones are 1 to 4.", field="solar.zone_ratings")
        return self


class StcRules(Persisted):
    """`stc_rules` v1: `der_rules/au.yaml` (P12 spec §6.1)."""

    KIND: ClassVar[str] = "stc_rules"
    SCHEMA_VERSION: ClassVar[int] = 1
    kind: Literal["stc_rules"] = "stc_rules"
    schema_version: Literal[1] = 1

    sources: tuple[str, ...]
    checked: date
    battery: BatteryRules
    solar: SolarRules


def _decimal(value: float) -> Decimal:
    if not math.isfinite(value) or value < 0:
        raise InvalidInputError("A size must be a non-negative number.", field="size")
    return Decimal(str(value))


def battery_factor(rules: StcRules, install_date: date) -> FactorStep:
    """The factor step in force on `install_date`; a date before the first step → `E_INVALID_INPUT`."""
    found = [step for step in rules.battery.factors if step.from_ <= install_date]
    if not found:
        raise InvalidInputError("The install date is before the first battery factor.", field="install_date")
    return found[-1]


def battery_stcs(
    rules: StcRules, usable_kwh: float, install_date: date, *, has_solar: bool, factor: Decimal | None = None
) -> int:
    """STCs for a battery (P12 spec §6.2); `factor` overrides the dated one (the config's `battery_factor`)."""
    battery = rules.battery
    size = _decimal(usable_kwh)
    if size < battery.min_kwh or size > battery.max_kwh or (battery.requires_solar and not has_solar):
        return 0
    step = battery_factor(rules, install_date)
    rate = step.factor if factor is None else factor
    if not step.tapered:
        return int((min(size, battery.untapered_cap_kwh) * rate).to_integral_value(rounding=ROUND_FLOOR))
    total = Decimal(0)
    lower = Decimal(0)
    for band in battery.taper:
        total += max(Decimal(0), min(size, band.up_to_kwh) - lower) * band.share * rate
        lower = band.up_to_kwh
    return int(total.to_integral_value(rounding=ROUND_FLOOR))


def deeming_years(rules: StcRules, year: int) -> int:
    """The deeming years for an install in `year`: the row of the latest year not after it. A year before every row →
    `E_INVALID_INPUT`; the last row (0 years) covers every later year."""
    found = [row for row in rules.solar.deeming_years if row.year <= year]
    if not found:
        raise InvalidInputError("The install year is before the first deeming year.", field="install_date")
    return found[-1].years


def solar_stcs(rules: StcRules, kw: float, zone: int, install_date: date) -> int:
    """STCs for panels: kW (capped) x zone rating x deeming years, rounded down (P12 spec §6.2)."""
    size = min(_decimal(kw), rules.solar.max_kw)
    rating = rules.solar.zone_ratings.get(zone)
    if rating is None:
        raise InvalidInputError("The rules have no rating for this STC zone.", field="zone")
    years = deeming_years(rules, install_date.year)
    return int((size * rating * years).to_integral_value(rounding=ROUND_FLOOR))
