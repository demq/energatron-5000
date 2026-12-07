"""`services.whatif_live` (P13 spec §4, §5) on the generated what-if workspace: usage, offers, a PVGIS response."""

import shutil
from pathlib import Path

import pytest

from energatron.adapters.cli.commands.whatif_live import charge_text, try_text
from energatron.core.errors import InvalidInputError
from energatron.core.models.der import CandidateResult, DerWhatif
from energatron.core.models.workspace import WorkspacePaths
from energatron.services import whatif_live as live
from tests.integration._stage_inputs import build_inputs, run_stage_named
from tests.unit.services.test_context import build


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("whatif_live")
    build_inputs("der_whatif", root)
    run_stage_named("der_whatif", root)
    return root


@pytest.fixture(scope="module")
def household(template: Path) -> live.Household:
    return live.Household.load(template)


@pytest.fixture
def root(template: Path, tmp_path: Path) -> Path:
    found = tmp_path / "workspace"
    shutil.copytree(template, found)
    return found


def stage_result(root: Path, candidate: str) -> CandidateResult:
    report = DerWhatif.model_validate_json((root / "data/reports/der_whatif/whatif.json").read_text())
    return next(item for item in report.results if item.scenario == "base" and item.candidate == candidate)


@pytest.mark.parametrize("candidate", ["solar", "both"])
def test_a_trial_of_a_stage_candidate_matches_the_stage(
    template: Path, household: live.Household, candidate: str
) -> None:
    config = live.base_config(household, candidate)
    found = live.trial(household, config, warranty_years=10)
    expected = stage_result(template, candidate)
    assert found.result.annual == expected.annual
    assert found.result.rebates == expected.rebates
    assert found.checks == {"energy_balanced": True, "soc_bounded": True}
    assert found.years[0].flow == found.years[0].cumulative < 0
    assert found.warranty is not None and found.warranty.years == 10
    assert found.energy is not None and found.energy.load_kwh > 0
    assert "Saving in year 1" in try_text(found)


def test_the_warranty_stretches_the_look_ahead_when_longer(household: live.Household) -> None:
    config = live.base_config(household, "both")
    found = live.trial(household, config, warranty_years=30)
    assert len(found.years) == 31 and found.warranty is not None and found.warranty.years == 30


def test_options_change_the_candidate_and_are_validated(household: live.Household) -> None:
    config = live.with_changes(live.base_config(household, "both"), battery_kwh=5.0, price=1000)
    assert (config.candidates[0].battery_kwh, config.candidates[0].price) == (5.0, 1000)
    with pytest.raises(InvalidInputError):
        live.trial(household, live.with_changes(config, pv_kwp=99.0))  # beyond 133% of the inverter
    with pytest.raises(InvalidInputError) as caught:
        live.trial(household, live.with_changes(config, tariff="nope"))
    assert caught.value.details["reason"] == "unknown_tariff"
    with pytest.raises(InvalidInputError):
        live.base_config(household, "missing")


def test_a_trial_takes_one_candidate_without_scenarios(household: live.Household) -> None:
    assert household.base is not None
    with pytest.raises(InvalidInputError):
        live.trial(household, household.base)


def test_the_sweep_skips_sizes_beyond_the_inverter_and_grows_with_panels(household: live.Household) -> None:
    config = live.base_config(household, "solar")
    found = live.sweep(household, config, batteries=(0, 5), panels=(2, 4, 6, 50))
    assert [point.size for point in found.panels] == [2.0, 4.0, 6.0]
    savings = [point.saving_total for point in found.panels]
    assert all(s is not None for s in savings) and savings == sorted(savings)  # pyright: ignore[reportArgumentType]
    assert [point.size for point in found.batteries] == [0.0, 5.0]
    assert live.default_panels(5) == [3.0, 4.0, 5.0, 6.0, 6.6]


def test_charge_per_size_and_month_and_the_solar_only_dispatch(household: live.Household) -> None:
    config = live.base_config(household, "both")
    found = live.charge(household, config, sizes=[2, 6])
    assert found.pv_available and found.room_kwh == 10.0
    small, large = found.sizes
    assert len(small.months) == len(household.months) and small.year.month == "year"
    for a, b in zip(small.months, large.months, strict=True):
        assert a.surplus <= b.surplus + 1e-9 and b.surplus <= found.room_kwh + 1e-9 and a.all >= a.surplus - 1e-9
    assert found.solo is not None and found.solo.year.charge >= 0
    assert "kW" in charge_text(found) and "full" in charge_text(found, "all")
    solar_only = live.charge(household, live.base_config(household, "solar"), sizes=[6])
    assert solar_only.room_kwh == 0 and solar_only.solo is None


@pytest.mark.parametrize(("text", "expected"), [(None, [5.0, 6.6, 10.0, 13.3]), ("6.6, 5,5", [5.0, 6.6])])
def test_sizes_parse(text: str | None, expected: list[float]) -> None:
    assert live.parse_sizes(text) == expected


@pytest.mark.parametrize("text", ["a", "0", "60", "1,2,3,4,5,6"])
def test_bad_sizes_name_the_field(text: str) -> None:
    with pytest.raises(InvalidInputError) as caught:
        live.parse_sizes(text)
    assert caught.value.details["field"] == "sizes"


def test_the_house_view_adds_up(household: live.Household) -> None:
    found = live.house(household)
    assert household.base is not None and found.tariff == household.base.tariff
    assert abs(sum(band.share for band in found.bands) - 1) < 1e-3
    assert abs(sum(charge.share for charge in found.charges) - 1) < 1e-3  # every season's charges, of the year
    for month in found.months:
        assert abs(sum(month.by_charge.values()) - month.kwh_per_day) < 0.05
    assert {profile.name for profile in found.profiles} == {"all", "summer", "winter"}
    assert found.base is not None and len(found.base.candidates) == 1
    assert [choice.id for choice in found.tariffs] and found.pv is not None


def test_without_the_pipeline_it_says_run_first(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError) as caught:
        live.Household.load(tmp_path)
    assert caught.value.details["reason"] == "not_run"


def test_without_whatif_yaml_the_read_commands_say_so(root: Path) -> None:
    (root / "config" / "der_whatif.local" / "whatif.yaml").unlink()
    with pytest.raises(InvalidInputError) as caught:
        live.try_system(build(paths=WorkspacePaths(root=root)))
    assert caught.value.details["reason"] == "no_config"
    assert live.house(live.Household.load(root)).base is None


def test_the_read_commands_answer(root: Path) -> None:
    ctx = build(paths=WorkspacePaths(root=root))
    tried = live.try_system(ctx, candidate="both", pv_kwp=5.0)
    assert tried.result.system.pv_kwp == 5.0
    charged = live.charge_of(ctx, sizes="4,8", battery_kwh=20)
    assert [size.size for size in charged.sizes] == [4.0, 8.0] and charged.battery_kwh == 20
