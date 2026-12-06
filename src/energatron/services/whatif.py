"""`energatron whatif` (P12 spec §10): the latest `der_whatif` report, one line per scenario and candidate.

Read-only, no lock. No report yet → every field null or empty and `missing: ["der_whatif"]`, as `compare` does for a
missing recommendation. No monthly rows: those stay in the report.
"""

import json
from datetime import date
from decimal import Decimal
from typing import ClassVar, Final, Literal

from energatron.core.errors import InvalidInputError, SchemaTooNewError
from energatron.core.models._common import FrozenModel
from energatron.core.models.der import DerWhatif
from energatron.services.context import ServiceContext, ServiceResult

REPORT: Final = "data/reports/der_whatif/whatif.json"
MISSING: Final = "der_whatif"


class WhatifLine(FrozenModel):
    scenario: str
    candidate: str
    status: Literal["priced", "unpriced"]
    reason: str | None
    pv_kwp: float
    battery_kwh: float
    net_cost: Decimal | None
    saving_year1: Decimal | None
    irr: float | None
    npv: float | None
    payback_years: float | None
    full_at_peak_share: float | None


class WhatifResult(ServiceResult):
    """`whatif_result` v1 (P12 spec §10)."""

    KIND: ClassVar[str] = "whatif_result"
    SCHEMA_VERSION: ClassVar[int] = 1
    kind: Literal["whatif_result"] = "whatif_result"
    schema_version: Literal[1] = 1

    status: Literal["ok", "no_config"] | None
    window_start: date | None
    window_end: date | None
    tariff: str | None
    scenarios: list[str]
    candidates: list[WhatifLine]
    missing: list[str]


def whatif(ctx: ServiceContext, *, scenario: str | None = None) -> WhatifResult:
    """The report's lines, all scenarios or only `scenario`."""
    path = ctx.paths.root / REPORT
    if not path.exists():
        return WhatifResult(
            status=None, window_start=None, window_end=None, tariff=None, scenarios=[], candidates=[], missing=[MISSING]
        )
    try:
        report = DerWhatif.from_document(json.loads(path.read_bytes()))
    except OSError, ValueError, InvalidInputError, SchemaTooNewError:
        raise InvalidInputError("A workspace document isn't valid.", file=REPORT) from None
    lines = [
        WhatifLine(
            scenario=item.scenario,
            candidate=item.candidate,
            status=item.status,
            reason=item.reason,
            pv_kwp=item.system.pv_kwp,
            battery_kwh=item.system.battery_kwh,
            net_cost=item.rebates.net if item.rebates else None,
            saving_year1=item.annual.saving_total if item.annual else None,
            irr=item.finance.irr if item.finance else None,
            npv=item.finance.npv if item.finance else None,
            payback_years=item.finance.payback_years if item.finance else None,
            full_at_peak_share=item.battery.full_at_peak_share if item.battery else None,
        )
        for item in report.results
        if scenario is None or item.scenario == scenario
    ]
    return WhatifResult(
        status=report.status,
        window_start=report.window_start,
        window_end=report.window_end,
        tariff=report.tariff,
        scenarios=list(report.scenarios),
        candidates=lines,
        missing=[],
    )
