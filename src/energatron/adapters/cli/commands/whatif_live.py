"""`energatron whatif-try` and `energatron whatif-charge` (P13 spec §5): the what-if on demand, read-only.

Both start from `whatif.yaml`'s candidate (the first, or `--candidate`) and apply their options; neither writes a file.
`whatif-serve` (the interactive page) lives in `whatif_serve.py`.
"""

from typing import Annotated, Literal, cast

import typer

from energatron.adapters import reads
from energatron.adapters.cli.common import DebugFlag, JsonFlag, VerboseFlag, WorkspaceOption, begin, open_workspace
from energatron.adapters.cli.output import CommandOutput
from energatron.services.whatif_live import WhatifCharge, WhatifTrial

CandidateOption = Annotated[
    str | None,
    typer.Option("--candidate", metavar="ID", help="whatif.yaml's candidate to start from (default: the first).",
                 show_default=False),
]  # fmt: skip


def whatif_try(
    ctx: typer.Context,
    candidate: CandidateOption = None,
    pv_kwp: Annotated[float | None, typer.Option("--pv-kwp", min=0, max=100, help="Panel kW.")] = None,
    battery_kwh: Annotated[float | None, typer.Option("--battery-kwh", min=0, max=500, help="Usable kWh.")] = None,
    inverter_kw: Annotated[float | None, typer.Option("--inverter-kw", min=0, max=100, help="Inverter kW.")] = None,
    price: Annotated[float | None, typer.Option("--price", min=0, help="The quoted price, dollars.")] = None,
    price_basis: Annotated[
        str | None,
        typer.Option("--price-basis", metavar="net|gross", help="net: STCs already off the price; gross: before them."),
    ] = None,
    tariff: Annotated[
        str | None, typer.Option("--tariff", metavar="ID", help="Another plan's snapshot ID.", show_default=False)
    ] = None,
    warranty_years: Annotated[int, typer.Option("--warranty-years", min=1, max=50, help="The warranty.")] = 10,
    json_output: JsonFlag = False,
    workspace: WorkspaceOption = None,
    verbose: VerboseFlag = False,
    debug: DebugFlag = False,
) -> CommandOutput:
    """Price one solar and battery system now, without writing it into whatif.yaml."""
    invocation = begin(ctx, verbose=verbose, debug=debug)
    context = open_workspace(invocation, workspace)
    args = reads.WHATIF_TRY.parse({
        "candidate": candidate, "pv_kwp": pv_kwp, "battery_kwh": battery_kwh, "inverter_kw": inverter_kw,
        "price": price, "price_basis": price_basis, "tariff": tariff, "warranty_years": warranty_years,
    })  # fmt: skip
    result = cast(WhatifTrial, reads.WHATIF_TRY.run(context, args))
    return CommandOutput(reads.WHATIF_TRY.command, result, try_text(result))


def try_text(result: WhatifTrial) -> str:
    found = result.result
    system = found.system
    head = f"{system.pv_kwp:g} kW panels, {system.battery_kwh:g} kWh battery, {system.inverter_kw:g} kW inverter"
    if found.status != "priced" or found.annual is None or found.rebates is None or found.finance is None:
        return f"{head}: not priced ({found.reason}).\n"
    payback = found.finance.payback_years
    lines = [
        f"{head}, reference year {result.window_start} to {result.window_end}",
        f"  Saving in year 1: {found.annual.saving_total} (bill {found.annual.baseline} -> {found.annual.full})",
        f"  Cost after rebates: {found.rebates.net} ({found.rebates.solar_stcs} solar + {found.rebates.battery_stcs}"
        f" battery STCs worth {found.rebates.value})",
        f"  Years to repay: {'not within the look-ahead' if payback is None else f'{payback:g}'}",
    ]
    if result.warranty is not None:
        w = result.warranty
        verdict = "pays back" if w.pays_back else "doesn't pay back"
        lines.append(f"  By the end of a {w.years}-year warranty: {w.position:+.2f} ({verdict})")
    irr = found.finance.irr
    lines.append(f"  NPV {found.finance.npv:.2f}, IRR {'-' if irr is None else f'{irr * 100:.1f}%'}")
    return "\n".join(lines) + "\n"


def whatif_charge(
    ctx: typer.Context,
    candidate: CandidateOption = None,
    sizes: Annotated[
        str | None,
        typer.Option(
            "--sizes", metavar="KW,KW", help="Up to five panel sizes (default: 5,6.6,10,13.3).", show_default=False
        ),
    ] = None,
    battery_kwh: Annotated[float | None, typer.Option("--battery-kwh", min=0, max=500, help="Usable kWh.")] = None,
    source: Annotated[
        str | None,
        typer.Option(
            "--source",
            metavar="surplus|all",
            help="surplus (default): solar left after the house; all: everything the panels make (text only).",
        ),
    ] = None,
    json_output: JsonFlag = False,
    workspace: WorkspaceOption = None,
    verbose: VerboseFlag = False,
    debug: DebugFlag = False,
) -> CommandOutput:
    """How full the battery could get from solar alone, by month, for several panel sizes."""
    invocation = begin(ctx, verbose=verbose, debug=debug)
    context = open_workspace(invocation, workspace)
    args = cast(
        reads.WhatifChargeArgs,
        reads.WHATIF_CHARGE.parse({"candidate": candidate, "sizes": sizes, "battery_kwh": battery_kwh,
                                   "source": source}),
    )  # fmt: skip
    result = cast(WhatifCharge, reads.WHATIF_CHARGE.run(context, args))
    return CommandOutput(
        reads.WHATIF_CHARGE.command, result, charge_text(result, cast(Source, args.source or "surplus"))
    )


type Source = Literal["surplus", "all"]


def charge_text(result: WhatifCharge, source: Source = "surplus") -> str:
    if not result.pv_available:
        return "No PVGIS response is landed: run `energatron fetch-pv` first.\n"
    what = "solar left after the house" if source == "surplus" else "all the panels' output"
    lines = [
        f"Most a {result.battery_kwh:g} kWh battery could take from {what}, kWh on an average day"
        f" (empty each morning, no grid charging):"
    ]
    months = [row.month for row in result.sizes[0].months] if result.sizes else []
    lines.append("  " + "month".ljust(8) + "".join(f"{size.size:>9g} kW" for size in result.sizes))
    for index, month in enumerate(months):
        values = "".join(f"{getattr(size.months[index], source):>12.1f}" for size in result.sizes)
        lines.append(f"  {month:<8}{values}")
    lines.append("  " + "year".ljust(8) + "".join(f"{getattr(size.year, source):>12.1f}" for size in result.sizes))
    if result.room_kwh > 0:
        share = "".join(f"{getattr(size.year, f'{source}_full_share') * 100:>11.0f}%" for size in result.sizes)
        lines.append("  " + "full".ljust(8) + share)
    return "\n".join(lines) + "\n"
