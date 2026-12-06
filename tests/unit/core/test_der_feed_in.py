"""Feed-in credits (P12 spec §5) on generated exports."""

from datetime import date
from decimal import Decimal

import pandas as pd
import pytest

from energatron.core.der.feed_in import FeedIn, FeedInRate, credit, flat, window_of
from energatron.core.engine import prepare_usage
from energatron.core.errors import InvalidInputError
from energatron.core.tariff import DAYS, Window


def exports(days: int = 2) -> pd.DataFrame:
    utc = pd.date_range("2024-12-31 13:30", periods=24 * days, freq="60min", tz="UTC")  # local midnights, Adelaide
    local = utc.tz_convert("Australia/Adelaide").tz_localize(None)
    return pd.DataFrame(
        {
            "suffix": "E1",
            "utc_start": utc,
            "local_start": local,
            "local_date": local.normalize().date,
            "meter_date": local.normalize().date,
            "interval_minutes": 60,
            "kwh": 0.5,
        }
    )


PERIODS = [(date(2025, 1, 1), date(2025, 1, 1)), (date(2025, 1, 2), date(2025, 1, 2))]


def test_a_flat_rate_credits_every_export() -> None:
    lines = credit(flat(Decimal("0.05")), prepare_usage(exports()), PERIODS)
    assert [(line.line, line.quantity, line.amount) for line in lines] == [
        ("feed_in", Decimal("12.000000"), Decimal("-0.60")),
        ("feed_in", Decimal("12.000000"), Decimal("-0.60")),
    ]


def test_time_varying_rates_split_by_window() -> None:
    evening = window_of("16:00-21:00")
    rest = window_of("21:00-16:00")
    feed_in = FeedIn(
        rates=(
            FeedInRate(label="PEAK", windows=(evening,), unit_price=Decimal("0.10")),
            FeedInRate(label="OTHER", windows=(rest,), unit_price=Decimal("0.01")),
        )
    )
    lines = credit(feed_in, prepare_usage(exports(1)), PERIODS[:1])
    assert {line.label: (line.quantity, line.amount) for line in lines} == {
        "PEAK": (Decimal("2.500000"), Decimal("-0.25")),
        "OTHER": (Decimal("9.500000"), Decimal("-0.10")),  # 0.095 rounds half up
    }


def test_windows_must_partition_the_week() -> None:
    with pytest.raises(InvalidInputError):
        FeedIn(rates=(FeedInRate(label="X", windows=(window_of("10:00-15:00"),), unit_price=Decimal(0)),))


def test_window_of_wraps_midnight_and_covers_a_whole_day() -> None:
    assert window_of("21:00-16:00") == Window(days=DAYS, start_minute=1260, end_minute=960)
    assert window_of("00:00-00:00") == Window(days=DAYS, start_minute=0, end_minute=1440)
    with pytest.raises(InvalidInputError):
        window_of("4pm-9pm")
