"""`services.whatif` and `energatron whatif` (P12 spec §10) over a stage-built report."""

import shutil
from pathlib import Path

import pytest

from energatron.adapters.cli.commands.whatif import text
from energatron.core.models.workspace import WorkspacePaths
from energatron.services.whatif import MISSING, whatif
from tests.integration._stage_inputs import build_inputs, run_stage_named
from tests.unit.services.test_context import build


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("whatif_read")
    build_inputs("der_whatif", root)
    run_stage_named("der_whatif", root)
    return root


@pytest.fixture
def root(template: Path, tmp_path: Path) -> Path:
    found = tmp_path / "workspace"
    shutil.copytree(template, found)
    return found


def test_every_scenario_and_candidate_is_one_line(root: Path) -> None:
    found = whatif(build(paths=WorkspacePaths(root=root)))
    assert found.status == "ok" and found.missing == []
    assert found.scenarios == ["base", "dear", "flat-prices"]
    assert [(line.scenario, line.candidate) for line in found.candidates] == [
        (scenario, candidate) for scenario in found.scenarios for candidate in ("solar", "both")
    ]
    both = found.candidates[1]
    assert (both.pv_kwp, both.battery_kwh, both.status) == (6.0, 10.0, "priced")
    assert both.net_cost is not None and both.saving_year1 is not None
    printed = text(found)
    assert "[base] both (6 kW, 10 kWh): net" in printed and "IRR" in printed


def test_one_scenario_can_be_asked_for(root: Path) -> None:
    found = whatif(build(paths=WorkspacePaths(root=root)), scenario="dear")
    assert {line.scenario for line in found.candidates} == {"dear"}


def test_without_a_report_it_says_what_is_missing(tmp_path: Path) -> None:
    found = whatif(build(paths=WorkspacePaths(root=tmp_path)))
    assert (found.status, found.candidates, found.missing) == (None, [], [MISSING])
    assert "No what-if report yet" in text(found)
