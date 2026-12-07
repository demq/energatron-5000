"""`energatron whatif-serve [--host H] [--port N] [--open]` (P13 spec §6): the interactive what-if page.

It reads the workspace once (an error such as a pipeline that hasn't run is printed as for any command), listens on a
loopback address, prints its one `serve_result` (D1 §8.4: nothing more on stdout while it serves), then serves until
Ctrl-C or SIGTERM and exits 0. Read-only: no lock, nothing written. A changed workspace needs a restart.

The web stack is imported only when it runs, as for `serve`.
"""

import os
import webbrowser
from pathlib import Path
from typing import Annotated

import typer

from energatron.adapters import reads
from energatron.adapters.cli.common import DebugFlag, JsonFlag, VerboseFlag, WorkspaceOption, begin
from energatron.adapters.cli.output import CommandOutput, write_success
from energatron.adapters.workspace import find_workspace
from energatron.core.errors import UsageError
from energatron.services import whatif_live

COMMAND = "whatif-serve"
DEFAULT_PORT = 8766  # next to serve's 8765, so both can run at once (P13 spec §10 Q6)


def whatif_serve(
    ctx: typer.Context,
    host: Annotated[
        str, typer.Option("--host", metavar="HOST", help="127.0.0.1, localhost or ::1: never beyond this machine.")
    ] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", min=0, max=65535, help="The port; 0 picks a free one.")] = DEFAULT_PORT,
    open_browser: Annotated[bool, typer.Option("--open", help="Open the page in the default browser.")] = False,
    json_output: JsonFlag = False,
    workspace: WorkspaceOption = None,
    verbose: VerboseFlag = False,
    debug: DebugFlag = False,
) -> int:
    """Try solar and battery systems in a browser: an interactive what-if page on this machine, until Ctrl-C."""
    invocation = begin(ctx, verbose=verbose, debug=debug)
    paths = find_workspace(workspace, cwd=Path.cwd(), env=os.environ)
    try:
        from energatron.adapters.http import server
        from energatron.adapters.http.whatif_app import WhatifApi, create_whatif_app
    except ImportError:
        raise UsageError(
            "whatif-serve needs fastapi and uvicorn, which this environment doesn't have.",
            reason="web_dependencies_missing",
            hint="In the workspace, run `uv lock` and `uv sync`, then commit uv.lock (this tool version added them).",
        ) from None
    _, denylist = reads.open_context(paths)
    household = whatif_live.Household.load(paths.root)
    sock = server.bind(host, port)
    access, result = server.prepare(host, sock, allow_documents=False)
    app = create_whatif_app(WhatifApi(household, denylist), access=access)
    text = f"What-if page for {paths.root.name} at {result.url} (Ctrl-C to stop).\n"
    with server.stop_signals() as stop:
        write_success(invocation, CommandOutput(COMMAND, result, text))
        if open_browser:
            webbrowser.open(result.url)
        server.run_app(app, sock, verbose=verbose or debug, stop=stop)
    return 0
