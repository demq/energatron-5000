"""The `der_whatif` stage (P12 spec §9): candidate solar and battery systems over the reference year.

Inputs: the offers mart, `localise`'s intervals, the usage profile's summary (the reference window), the landed PVGIS
responses and the workspace's `config/der_whatif.local/whatif.yaml`. Package data: `der_rules/au.yaml`. Without a
`whatif.yaml` it writes an empty report and passes. Outputs: `whatif.json` (`der_whatif` v1), `pv_profile.json`
(`pv_profile` v1, when a response is landed) and `index.html`. Workspace data: it holds the household's bills.
"""

import json
from typing import Final, cast

import yaml

from energatron.core.canonical import JSONValue
from energatron.core.der import report, whatif
from energatron.core.der.pv import profile_from_pvgis
from energatron.core.der.rebates import StcRules
from energatron.core.errors import InvalidInputError, SchemaTooNewError, WarningCode
from energatron.core.models.catalog import SourceType
from energatron.core.models.der import CandidateResult, DerWhatif, DerWhatifConfig, PvProfile, PvUsed
from energatron.services.files import atomic_write_text, write_json
from energatron.services.stages import costing
from energatron.services.stages.raw_zone import read_raw_zone
from energatron.services.stages.runner import StageRun, StageSpec

CONFIG_FILENAME: Final = "whatif.yaml"
RESULT_FILENAME: Final = "whatif.json"
PROFILE_FILENAME: Final = "pv_profile.json"
REPORT_FILENAME: Final = "index.html"
RULES: Final = "der_rules/au.yaml"
PV_PARSER_VERSIONS: Final = frozenset({1})
CHECKS: Final = ("tariffs_resolve", "blobs_match_catalog", "energy_balanced", "soc_bounded")


def _yaml(text: str, *, input: str) -> dict[str, JSONValue]:
    try:
        document = yaml.safe_load(text)
    except yaml.YAMLError:
        raise InvalidInputError("The file isn't valid YAML.", input=input) from None
    if not isinstance(document, dict):
        raise InvalidInputError("The file isn't a YAML mapping.", input=input)
    return cast(dict[str, JSONValue], json.loads(json.dumps(document, default=str)))


def load_config(text: str) -> DerWhatifConfig:
    """`whatif.yaml` as `der_whatif_config` v1; YAML dates are read as their ISO text."""
    try:
        return DerWhatifConfig.from_document(_yaml(text, input="config"))
    except SchemaTooNewError:
        raise
    except InvalidInputError as error:
        raise InvalidInputError(str(error), input="config", file=CONFIG_FILENAME, **error.details) from None


def _rules(run: StageRun) -> StcRules:
    return StcRules.from_document(_yaml(run.package_data(RULES).read_text(encoding="utf-8"), input=RULES))


def _write(run: StageRun, document: DerWhatif, profile: PvProfile | None) -> None:
    output = run.output("whatif")
    write_json(output / RESULT_FILENAME, cast(JSONValue, document.model_dump(mode="json")))
    if profile is not None:
        write_json(output / PROFILE_FILENAME, cast(JSONValue, profile.model_dump(mode="json")))
    atomic_write_text(output / REPORT_FILENAME, report.render(document))


def _run(run: StageRun) -> None:
    path = run.input("config") / CONFIG_FILENAME
    if not path.is_file():
        empty = {name: True for name in CHECKS}
        _write(run, DerWhatif(status="no_config", window_start=None, window_end=None, tariff=None, scenarios=(),
                              pv=None, rules_checked=None, results=(), checks=empty), None)  # fmt: skip
        for name in CHECKS:
            run.check(name, True, configured=False)
        return
    config = load_config(path.read_text(encoding="utf-8"))
    rules = _rules(run)
    pricing = costing.pricing_of(run.params["pricing"])
    tariffs = {
        tariff.offer_snapshot_id: tariff for tariff in costing.load_tariffs(run.input("offers"), input="offers").tariffs
    }
    missing = whatif.missing_tariffs(config, tariffs)

    zone = read_raw_zone(run.input("pv"), SourceType.PV_PVGIS, PV_PARSER_VERSIONS)
    blobs_ok = not zone.mismatched and not zone.unknown_detector
    newest = max(zone.datasets, key=lambda item: (item[0].source_ts, item[0].landed_at), default=None)
    profile = profile_from_pvgis(json.loads(newest[1]), dataset_id=newest[0].dataset_id) if newest else None

    local = costing.load_local(run.input("local"), input="local")
    suffixes = costing.consumption_suffixes(local)
    if len(suffixes) != 1:
        raise InvalidInputError("The what-if needs exactly one consumption register.", input="local", suffixes=suffixes)
    window = costing.window(costing.usage_summary(run.input("profile")), suffixes[0])
    if window is None:
        raise InvalidInputError("The usage profile has no reference window.", input="profile")
    periods = costing.months(*window)
    rows = local[local["suffix"] == suffixes[0]]
    rows = rows[(rows["local_date"] >= periods[0][0]) & (rows["local_date"] <= periods[-1][1])]

    results: list[CandidateResult] = []
    balanced = bounded = True
    if not missing:
        inputs = whatif.Inputs(
            config=config, tariffs=tariffs, rows=rows, periods=periods, profile=profile, rules=rules, pricing=pricing
        )
        outcome = whatif.run(inputs)
        results, balanced, bounded = outcome.results, outcome.balanced, outcome.soc_bounded
    if profile is None and any(candidate.pv_kwp > 0 for candidate in config.candidates):
        run.warn(WarningCode.W_DER_NO_PV, "No PVGIS response is landed: candidates with panels aren't priced.")
    if profile is not None and _mismatch(config, profile):
        run.warn(
            WarningCode.W_DER_PV_MISMATCH,
            "The landed PVGIS response was asked for another array than whatif.yaml's pv block.",
            tilt=profile.tilt,
            azimuth=profile.azimuth,
            loss_pct=profile.loss_pct,
        )
    checks = {
        "tariffs_resolve": not missing,
        "blobs_match_catalog": blobs_ok,
        "energy_balanced": balanced,
        "soc_bounded": bounded,
    }
    document = DerWhatif(
        status="ok",
        window_start=periods[0][0],
        window_end=periods[-1][1],
        tariff=config.tariff,
        scenarios=tuple(scenario.id for scenario in whatif.scenarios(config)),
        pv=None
        if profile is None
        else PvUsed(
            dataset_id=profile.dataset_id,
            tilt=profile.tilt,
            azimuth=profile.azimuth,
            loss_pct=profile.loss_pct,
            start_year=profile.start_year,
            end_year=profile.end_year,
        ),
        rules_checked=rules.checked,
        results=tuple(results),
        checks=checks,
    )
    _write(run, document, profile)
    run.check("tariffs_resolve", not missing, missing=missing)
    run.check("blobs_match_catalog", blobs_ok, mismatched=zone.mismatched, unknown_detector=zone.unknown_detector)
    run.check("energy_balanced", balanced)
    run.check("soc_bounded", bounded)


def _mismatch(config: DerWhatifConfig, profile: PvProfile) -> bool:
    wanted = config.pv
    azimuth = wanted.azimuth if wanted.azimuth is not None else (180.0 if profile.latitude < 0 else 0.0)
    return (wanted.tilt, azimuth, wanted.loss_pct) != (profile.tilt, profile.azimuth, profile.loss_pct)


SPEC: Final = StageSpec(
    name="der_whatif",
    inputs={
        "offers": "data/marts/offers",
        "local": "data/interim/elec_interval_local",
        "profile": "data/marts/usage_profile",
        "pv": "data/raw/pv_pvgis",
        "config": "config/der_whatif.local",
    },
    params=("pricing",),
    outputs={"whatif": "data/reports/der_whatif"},
    impl=_run,
    package_data=(RULES,),
)
