"""`energatron fetch-pv [--tilt] [--azimuth] [--loss] [--start-year] [--end-year] [--dry-run]` (P12 spec §8).

Takes the workspace lock for the whole call, dry runs included (D1 §8.8). The site comes from `private/config.toml`
and is rounded to 0.1° before the request; nothing printed holds a coordinate.
"""

from typing import Annotated

import typer

from energatron.adapters.cli.common import (
    DebugFlag,
    DryRunFlag,
    JsonFlag,
    VerboseFlag,
    WorkspaceOption,
    begin,
    open_workspace,
)
from energatron.adapters.cli.output import CommandOutput
from energatron.adapters.workspace import workspace_lock
from energatron.services import fetch_pv as fetch_service
from energatron.services.fetch_pv import FetchPvResult

COMMAND = "fetch-pv"

TiltOption = Annotated[float | None, typer.Option("--tilt", help="Panel tilt in degrees from flat; default 20.")]
AzimuthOption = Annotated[
    float | None,
    typer.Option("--azimuth", help="PVGIS aspect: 0 south, 90 west, -90 east, 180 north; default facing the equator."),
]
LossOption = Annotated[float | None, typer.Option("--loss", help="System losses in percent; default 14.")]
StartYearOption = Annotated[int | None, typer.Option("--start-year", help="First year of weather data to average.")]
EndYearOption = Annotated[int | None, typer.Option("--end-year", help="Last year of weather data; default 2023.")]


def fetch_pv(
    ctx: typer.Context,
    tilt: TiltOption = None,
    azimuth: AzimuthOption = None,
    loss: LossOption = None,
    start_year: StartYearOption = None,
    end_year: EndYearOption = None,
    dry_run: DryRunFlag = False,
    json_output: JsonFlag = False,
    workspace: WorkspaceOption = None,
    verbose: VerboseFlag = False,
    debug: DebugFlag = False,
) -> CommandOutput:
    """Fetch a 1 kWp array's hourly solar output for the site from PVGIS and land it."""
    invocation = begin(ctx, verbose=verbose, debug=debug)
    context = open_workspace(invocation, workspace)
    with workspace_lock(context.paths):
        result = fetch_service.fetch_pv(
            context,
            tilt=tilt,
            azimuth=azimuth,
            loss_pct=loss,
            start_year=start_year,
            end_year=end_year,
            dry_run=dry_run,
        )
    return CommandOutput(COMMAND, result, _text(result))


def _text(result: FetchPvResult) -> str:
    array = f"tilt {result.tilt:g}, azimuth {result.azimuth:g}, loss {result.loss_pct:g}%"
    years = f"{result.start_year}-{result.end_year}"
    if result.dry_run:
        return f"dry run: would ask PVGIS for {array}, {years}, at the site rounded to 0.1°; nothing was fetched\n"
    commit = result.commit[:7] if result.commit else "none"
    return f"landed {result.dataset_id} ({result.rows} hours; {array}; {years}); commit {commit}\n"
