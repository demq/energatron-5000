"""Solar and battery what-if models (P12 spec §3, §4): the simulated system and the PV profile.

`System` is a candidate's hardware as the simulator sees it; `PvProfile` (kind `pv_profile` v1) is a PVGIS response
reduced to average watts per kWp for each `(MM-DD, UTC hour)` of a leap year. Pure: no I/O.
"""

from typing import Annotated, ClassVar, Final, Literal, Self

from pydantic import Field, model_validator

from energatron.core.errors import InvalidInputError
from energatron.core.models._common import FrozenModel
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
