"""`energatron whatif [--scenario ID]` (P12 spec §10): the solar and battery what-if, one line per candidate."""

from typing import Annotated, cast

import typer

from energatron.adapters import reads
from energatron.adapters.cli.common import DebugFlag, JsonFlag, VerboseFlag, WorkspaceOption, begin, open_workspace
from energatron.adapters.cli.output import CommandOutput
from energatron.services.whatif import WhatifResult

COMMAND = "whatif"


def whatif(
    ctx: typer.Context,
    scenario: Annotated[
        str | None,
        typer.Option("--scenario", metavar="ID", help="Only this scenario (default: all).", show_default=False),
    ] = None,
    json_output: JsonFlag = False,
    workspace: WorkspaceOption = None,
    verbose: VerboseFlag = False,
    debug: DebugFlag = False,
) -> CommandOutput:
    """Show the solar and battery what-if: each candidate's net cost, saving, IRR, NPV and payback."""
    invocation = begin(ctx, verbose=verbose, debug=debug)
    context = open_workspace(invocation, workspace)
    result = cast(WhatifResult, reads.WHATIF.run(context, reads.WhatifArgs(scenario=scenario)))
    return CommandOutput(COMMAND, result, text(result))


def _value(value: object, unit: str = "") -> str:
    return "-" if value is None else f"{value}{unit}"


def text(result: WhatifResult) -> str:
    if result.missing:
        return "No what-if report yet: write config/der_whatif.local/whatif.yaml, then run the pipeline.\n"
    if result.status == "no_config":
        return "No what-if is configured: write config/der_whatif.local/whatif.yaml, then run the pipeline.\n"
    lines = [f"Reference year {result.window_start} to {result.window_end}; base plan {result.tariff}"]
    for line in result.candidates:
        head = f"  [{line.scenario}] {line.candidate} ({line.pv_kwp:g} kW, {line.battery_kwh:g} kWh)"
        if line.status != "priced":
            lines.append(f"{head}: not priced ({line.reason})")
            continue
        irr = None if line.irr is None else f"{line.irr * 100:.1f}%"
        lines.append(
            f"{head}: net {_value(line.net_cost)}, saves {_value(line.saving_year1)}/year, IRR {_value(irr)}, "
            f"NPV {_value(line.npv)}, payback {_value(line.payback_years, ' yrs')}"
        )
    return "\n".join(lines) + "\n"
