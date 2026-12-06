"""STC rebates (P12 spec §6): the package rules file, the taper bands, rounding and the date steps."""

from datetime import date
from decimal import Decimal
from importlib import resources
from typing import Any

import pytest
import yaml

from energatron.core.der.rebates import StcRules, battery_factor, battery_stcs, deeming_years, solar_stcs
from energatron.core.errors import InvalidInputError


def rules_document() -> dict[str, Any]:
    text = resources.files("energatron").joinpath("der_rules/au.yaml").read_text(encoding="utf-8")
    return yaml.safe_load(text)


@pytest.fixture(scope="module")
def rules() -> StcRules:
    return StcRules.from_document(rules_document())


def test_the_package_rules_load(rules: StcRules) -> None:
    assert rules.battery.factors[0].from_ == date(2025, 7, 1)
    assert [band.up_to_kwh for band in rules.battery.taper] == [14, 28, 50]
    assert rules.solar.zone_ratings == {
        1: Decimal("1.622"),
        2: Decimal("1.536"),
        3: Decimal("1.382"),
        4: Decimal("1.185"),
    }


TAPERED = date(2026, 6, 1)  # factor 6.8


@pytest.mark.parametrize(
    ("kwh", "expected"),
    [
        (4.9, 0),  # below the minimum
        (5, 34),  # 5 x 6.8
        (14, 95),  # 95.2
        (14.1, 95),  # 95.2 + 0.1 x 0.6 x 6.8 = 95.608
        (28, 152),  # 95.2 + 14 x 4.08 = 152.32
        (28.1, 152),  # + 0.1 x 1.02
        (50, 174),  # 152.32 + 22 x 1.02 = 174.76
        (60, 174),  # nothing above 50
        (100, 174),
        (100.1, 0),  # not eligible
    ],
)
def test_the_taper_bands(rules: StcRules, kwh: float, expected: int) -> None:
    assert battery_stcs(rules, kwh, TAPERED, has_solar=True) == expected


def test_before_the_taper_only_the_first_50_kwh_count(rules: StcRules) -> None:
    assert battery_stcs(rules, 10, date(2026, 2, 1), has_solar=True) == 84  # 10 x 8.4, not floored to 83
    assert battery_stcs(rules, 60, date(2026, 2, 1), has_solar=True) == 420


@pytest.mark.parametrize(
    ("day", "factor"),
    [
        (date(2026, 4, 30), Decimal("8.4")),
        (date(2026, 5, 1), Decimal("6.8")),
        (date(2026, 12, 31), Decimal("6.8")),
        (date(2027, 1, 1), Decimal("5.7")),
        (date(2027, 6, 30), Decimal("5.7")),
        (date(2027, 7, 1), Decimal("5.2")),
        (date(2031, 1, 1), Decimal(0)),
    ],
)
def test_the_factor_steps_on_its_dates(rules: StcRules, day: date, factor: Decimal) -> None:
    assert battery_factor(rules, day).factor == factor


def test_a_battery_without_solar_earns_nothing(rules: StcRules) -> None:
    assert battery_stcs(rules, 10, TAPERED, has_solar=False) == 0


def test_the_factor_can_be_overridden(rules: StcRules) -> None:
    assert battery_stcs(rules, 10, TAPERED, has_solar=True, factor=Decimal(5)) == 50


def test_a_date_before_the_rules_is_refused(rules: StcRules) -> None:
    with pytest.raises(InvalidInputError):
        battery_stcs(rules, 10, date(2025, 6, 30), has_solar=True)
    with pytest.raises(InvalidInputError):
        solar_stcs(rules, 5, 3, date(2024, 12, 31))


def test_solar_stcs_by_zone_and_year(rules: StcRules) -> None:
    assert solar_stcs(rules, 6.6, 3, date(2027, 3, 1)) == 36  # 6.6 x 1.382 x 4 = 36.48
    assert solar_stcs(rules, 6.6, 1, date(2026, 3, 1)) == 53  # 6.6 x 1.622 x 5 = 53.526
    assert solar_stcs(rules, 6.6, 4, date(2031, 3, 1)) == 0
    assert solar_stcs(rules, 120, 4, date(2030, 1, 1)) == 118  # capped at 100 kW: 118.5
    assert deeming_years(rules, 2035) == 0


def test_an_unknown_zone_is_refused(rules: StcRules) -> None:
    with pytest.raises(InvalidInputError):
        solar_stcs(rules, 5, 5, date(2027, 1, 1))


def test_steps_out_of_order_are_refused() -> None:
    document = rules_document()
    document["battery"]["factors"].reverse()
    with pytest.raises(InvalidInputError):
        StcRules.from_document(document)
