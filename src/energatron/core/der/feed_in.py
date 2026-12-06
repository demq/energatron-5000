"""Export credits (P12 spec §5): a feed-in tariff priced on its own, so `Tariff` v1 stays as it is.

A `FeedIn` has time-varying rates whose windows partition the week, on one clock. `credit` returns one `feed_in` line
per billing period and rate: the exported kWh times the rate, negative. Feed-in credits are paid as published with no
GST (households are not GST-registered), so they are added after the bill's GST and fees. Pure: no I/O.
"""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Annotated, Final, Self

import numpy as np
import numpy.typing as npt
from pydantic import Field, model_validator

from energatron.core.engine import WEEK_MINUTES, LineItem, PeriodBy, Usage, money, quantity
from energatron.core.errors import InvalidInputError
from energatron.core.models._common import FrozenModel, window_minutes
from energatron.core.tariff import (
    ALL_WEEK,
    DAYS,
    MINUTES_PER_DAY,
    Clock,
    NonNegative,
    Window,
    windows_partition_the_week,
)

_EPOCH_ORDINAL: Final = date(1970, 1, 1).toordinal()


class FeedInRate(FrozenModel):
    """`unit_price` $/kWh for exports in `windows`."""

    label: str
    windows: Annotated[tuple[Window, ...], Field(min_length=1)]
    unit_price: NonNegative


class FeedIn(FrozenModel):
    """A feed-in tariff (P12 spec §5). Its rates' windows cover each `(weekday, minute)` exactly once."""

    clock: Clock = "LOCAL"
    rates: Annotated[tuple[FeedInRate, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def _windows_partition_the_week(self) -> Self:
        if not windows_partition_the_week(rate.windows for rate in self.rates):
            raise InvalidInputError(
                "The feed-in windows don't cover each minute of the week exactly once.", field="rates"
            )
        return self


def flat(unit_price: Decimal) -> FeedIn:
    """One rate all week."""
    return FeedIn(rates=(FeedInRate(label="ALL", windows=(ALL_WEEK,), unit_price=unit_price),))


def window_of(text: str) -> Window:
    """A `HH:MM-HH:MM` window (end exclusive, wrapping past midnight) on every day of the week."""
    try:
        minutes = window_minutes(text)
    except ValueError:
        raise InvalidInputError("A window is HH:MM-HH:MM.", field="windows") from None
    start = minutes[0]
    end = (minutes[-1] + 1) % MINUTES_PER_DAY or MINUTES_PER_DAY
    return Window(days=DAYS, start_minute=start, end_minute=end)


def _lookup(feed_in: FeedIn) -> npt.NDArray[np.int16]:
    table = np.full(WEEK_MINUTES, -1, dtype=np.int16)
    for index, rate in enumerate(feed_in.rates):
        for window in rate.windows:
            ranges = window.minutes()
            for found in ranges if isinstance(ranges, tuple) else (ranges,):
                for day in window.days:
                    start = DAYS.index(day) * MINUTES_PER_DAY
                    table[start + found.start : start + found.stop] = index
    return table


def credit(
    feed_in: FeedIn, exports: Usage, periods: Sequence[tuple[date, date]], *, by: PeriodBy = "local_date"
) -> list[LineItem]:
    """One `feed_in` line per period and rate; `exports.kwh` holds the exported kWh of each interval."""
    rate_of = _lookup(feed_in)[exports.clocks[feed_in.clock].week_minute]
    dates = exports.local_date if by == "local_date" else exports.meter_date
    lines: list[LineItem] = []
    for first, last in periods:
        lo, hi = first.toordinal() - _EPOCH_ORDINAL, last.toordinal() - _EPOCH_ORDINAL
        in_period = (dates >= lo) & (dates <= hi)
        for index, rate in enumerate(feed_in.rates):
            qty = quantity(float(exports.kwh[in_period & (rate_of == index)].sum()))
            amount = -money(qty * rate.unit_price)
            lines.append(LineItem(first, last, "feed_in", rate.label, None, None, qty, "kWh", rate.unit_price, amount))
    return lines
