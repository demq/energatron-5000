"""The `der_whatif` stage (P12 spec §9) on the fixture workspace: generated usage, offers and a PVGIS response."""

import json
import shutil
from pathlib import Path

import pytest

from energatron.core.errors import CheckFailedError, InvalidInputError, WarningCode
from energatron.core.models.der import DerWhatif, PvProfile
from tests.integration._stage_inputs import build_inputs, run_stage_named, whatif_yaml

CHECKS = ["tariffs_resolve", "blobs_match_catalog", "energy_balanced", "soc_bounded"]


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("whatif")
    build_inputs("der_whatif", root)
    return root


@pytest.fixture
def root(template: Path, tmp_path: Path) -> Path:
    found = tmp_path / "workspace"
    shutil.copytree(template, found)
    return found


def out(root: Path) -> Path:
    return root / "data" / "reports" / "der_whatif"


def result(root: Path) -> DerWhatif:
    return DerWhatif.from_document(json.loads((out(root) / "whatif.json").read_text()))


def config_path(root: Path) -> Path:
    return root / "config" / "der_whatif.local" / "whatif.yaml"


def test_every_candidate_is_priced_in_every_scenario(root: Path) -> None:
    run = run_stage_named("der_whatif", root)
    assert [check.name for check in run.checks] == CHECKS
    assert all(check.status == "pass" for check in run.checks)
    found = result(root)
    assert found.status == "ok"
    assert found.scenarios == ("base", "dear", "flat-prices")
    assert [(item.scenario, item.candidate, item.status) for item in found.results] == [
        (scenario, candidate, "priced") for scenario in found.scenarios for candidate in ("solar", "both")
    ]
    PvProfile.from_document(json.loads((out(root) / "pv_profile.json").read_text()))
    page = (out(root) / "index.html").read_text()
    assert "<script" not in page and "Scenario: dear" in page


def test_the_savings_split_and_the_rebates_add_up(root: Path) -> None:
    run_stage_named("der_whatif", root)
    base = {item.candidate: item for item in result(root).results if item.scenario == "base"}
    solar, both = base["solar"], base["both"]
    assert solar.annual is not None and both.annual is not None
    assert solar.annual.saving_battery == 0 and solar.annual.saving_solar > 0
    assert both.annual.saving_total == both.annual.saving_solar + both.annual.saving_battery
    assert both.annual.solar_only == solar.annual.full  # the same panels without the battery
    assert both.annual.baseline == sum((month.baseline for month in both.monthly), start=both.annual.baseline * 0)
    assert both.rebates is not None and solar.rebates is not None
    assert both.rebates.battery_stcs == 57  # 10 kWh x 5.7 (2027-03-01), solar required and present
    assert both.rebates.solar_stcs == solar.rebates.solar_stcs == 33  # 6 x 1.382 x 4 = 33.17
    assert both.rebates.net == both.rebates.gross - both.rebates.value
    assert solar.rebates.gross == solar.rebates.net + solar.rebates.value
    assert both.battery is not None and both.battery.cycles > 0
    assert both.finance is not None and both.finance.flows[0] == -float(both.rebates.net)


def test_a_scenario_changes_only_what_it_names(root: Path) -> None:
    run_stage_named("der_whatif", root)
    found = {(item.scenario, item.candidate): item for item in result(root).results}
    base, dear = found[("base", "solar")], found[("dear", "solar")]
    assert base.annual == dear.annual
    assert dear.rebates is not None and base.rebates is not None
    assert dear.rebates.net == base.rebates.net * 3 / 2
    flat = found[("flat-prices", "solar")]
    assert flat.finance is not None and flat.finance.energy_inflation == 0


def test_without_a_config_the_report_is_empty_and_passes(root: Path) -> None:
    config_path(root).unlink()
    run = run_stage_named("der_whatif", root)
    assert all(check.status == "pass" for check in run.checks)
    assert result(root).status == "no_config"
    assert "No what-if is configured" in (out(root) / "index.html").read_text()


def test_without_a_pv_response_panels_are_unpriced_and_warned(root: Path) -> None:
    (root / "data" / "raw" / "pv_pvgis" / "_catalog.jsonl").write_bytes(b"")
    run = run_stage_named("der_whatif", root)
    assert WarningCode.W_DER_NO_PV in [warning.code for warning in run.warnings]
    assert {item.status for item in result(root).results} == {"unpriced"}


def test_a_pv_block_unlike_the_response_is_warned(root: Path) -> None:
    text = config_path(root).read_text().replace("feed_in:", "pv: {tilt: 35}\nfeed_in:")
    config_path(root).write_text(text)
    run = run_stage_named("der_whatif", root)
    assert WarningCode.W_DER_PV_MISMATCH in [warning.code for warning in run.warnings]


def test_an_unknown_tariff_fails_its_check(root: Path) -> None:
    config_path(root).write_text(whatif_yaml("NOPE~20260101T000000Z~0123abcd"))
    with pytest.raises(CheckFailedError):
        run_stage_named("der_whatif", root)


def test_a_malformed_config_names_the_input(root: Path) -> None:
    config_path(root).write_text("kind: der_whatif_config\nschema_version: 1\ntariff: x\n")
    with pytest.raises(InvalidInputError) as raised:
        run_stage_named("der_whatif", root)
    assert raised.value.details["input"] == "config"
