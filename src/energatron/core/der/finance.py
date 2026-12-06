"""Cash flows and investment measures for a candidate system (P12 spec §7).

Year 0 is the net cost, negative. Each later year saves the solar part, degrading with the panels, plus the battery
part, fading until the battery's life ends; both escalate with energy prices. An inverter replacement is a cost in its
year. No residual value. Money here is float dollars (cash-flow arithmetic, not billing). Pure: no I/O.
"""

from collections.abc import Sequence
from typing import Annotated, Final

from pydantic import Field

from energatron.core.models._common import FrozenModel

IRR_LOW: Final = -0.99
IRR_HIGH: Final = 1.0
IRR_TOLERANCE: Final = 1e-7

Rate = Annotated[float, Field(ge=-0.5, le=1, allow_inf_nan=False)]
Share = Annotated[float, Field(ge=0, lt=1, allow_inf_nan=False)]


class InverterReplacement(FrozenModel):
    year: Annotated[int, Field(ge=1)]
    cost: Annotated[float, Field(ge=0, allow_inf_nan=False)]


class Finance(FrozenModel):
    """The finance assumptions (P12 spec §7; the config's `finance` block, §9.2). Rates are fractions per year."""

    horizon_years: Annotated[int, Field(ge=1, le=50)] = 25
    discount_rate: Rate = 0.06
    energy_inflation: Rate = 0.03
    pv_degradation: Share = 0.005
    battery_fade: Share = 0.02
    battery_life_years: Annotated[int, Field(ge=0, le=50)] = 12
    inverter_replacement: InverterReplacement | None = None


def cash_flows(net_cost: float, solar_saving: float, battery_saving: float, finance: Finance) -> list[float]:
    """Year 0 to `horizon_years` (P12 spec §7)."""
    flows = [-net_cost]
    for year in range(1, finance.horizon_years + 1):
        age = year - 1
        solar = solar_saving * (1 - finance.pv_degradation) ** age
        battery = battery_saving * (1 - finance.battery_fade) ** age if year <= finance.battery_life_years else 0.0
        flow = (solar + battery) * (1 + finance.energy_inflation) ** age
        replacement = finance.inverter_replacement
        if replacement is not None and replacement.year == year:
            flow -= replacement.cost
        flows.append(flow)
    return flows


def npv(flows: Sequence[float], rate: float) -> float:
    """The net present value of year-indexed flows at `rate`."""
    return sum(flow / (1 + rate) ** year for year, flow in enumerate(flows))


def irr(flows: Sequence[float]) -> float | None:
    """The rate in `[IRR_LOW, IRR_HIGH]` at which the NPV is zero, by bisection; `None` without a sign change."""
    low, high = IRR_LOW, IRR_HIGH
    at_low, at_high = npv(flows, low), npv(flows, high)
    if at_low == 0:
        return low
    if at_low * at_high > 0:
        return None
    while high - low > IRR_TOLERANCE:
        middle = (low + high) / 2
        at_middle = npv(flows, middle)
        if (at_middle > 0) == (at_low > 0):
            low, at_low = middle, at_middle
        else:
            high = middle
    return (low + high) / 2


def payback(flows: Sequence[float], rate: float = 0.0) -> float | None:
    """Years until the cumulative (discounted at `rate`) flows reach zero, interpolated within the year; `None` if
    never within the flows, `0` when year 0 isn't negative."""
    total = flows[0]
    if total >= 0:
        return 0.0
    for year in range(1, len(flows)):
        value = flows[year] / (1 + rate) ** year
        if value > 0 and total + value >= 0:
            return year - 1 + (-total / value)
        total += value
    return None
