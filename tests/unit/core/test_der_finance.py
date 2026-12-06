"""Finance (P12 spec §7): cash flows, NPV, IRR and paybacks against hand-computed answers."""

import pytest

from energatron.core.der.finance import Finance, InverterReplacement, cash_flows, irr, npv, payback

FLAT = Finance(horizon_years=3, energy_inflation=0, pv_degradation=0, battery_fade=0, battery_life_years=3)


def test_a_flat_saving_repeats() -> None:
    assert cash_flows(100, 30, 10, FLAT) == [-100, 40, 40, 40]


def test_degradation_fade_inflation_and_the_battery_life() -> None:
    finance = Finance(horizon_years=3, energy_inflation=0.1, pv_degradation=0.5, battery_fade=0.5, battery_life_years=2)
    flows = cash_flows(100, 40, 20, finance)
    assert flows == pytest.approx([-100, 60, (20 + 10) * 1.1, 10 * 1.21])


def test_the_inverter_replacement_lands_in_its_year() -> None:
    finance = FLAT.model_copy(update={"inverter_replacement": InverterReplacement(year=2, cost=15)})
    assert cash_flows(100, 30, 10, finance) == [-100, 40, 25, 40]


def test_npv_by_hand() -> None:
    assert npv([-100, 60, 60], 0.1) == pytest.approx(-100 + 60 / 1.1 + 60 / 1.21)


def test_irr_of_a_known_annuity() -> None:
    # 100 now for 3 years of 40.21148: the rate is 10%
    flows = [-100, 40.21148, 40.21148, 40.21148]
    assert irr(flows) == pytest.approx(0.10, abs=1e-5)
    assert npv(flows, irr(flows) or 0) == pytest.approx(0, abs=1e-4)


def test_irr_without_a_sign_change_is_none() -> None:
    assert irr([-100, -1, -1]) is None
    assert irr([100, 1]) is None


def test_payback_interpolates_within_the_year() -> None:
    assert payback([-100, 40, 40, 40]) == pytest.approx(2.5)
    assert payback([-100, 40, 40]) is None
    assert payback([0, 1]) == 0


def test_discounted_payback_is_later() -> None:
    flows = [-100, 40, 40, 40, 40]
    found = payback(flows, 0.1)
    assert found is not None and found > 2.5
    # the cumulative discounted sum reaches zero inside year 4: 100 - (36.36 + 33.06 + 30.05) = 0.53 of 27.32
    assert found == pytest.approx(3 + (100 - 40 / 1.1 - 40 / 1.21 - 40 / 1.331) / (40 / 1.4641))
