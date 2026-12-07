"""The interactive what-if app for `energatron whatif-serve` (P13 spec §6).

One page (`static/whatif/`: an HTML shell, a script and a stylesheet, package files with fixed names) and a JSON API
over `services.whatif_live`: `GET /api/v1/whatif/house` and compute-only `POST`s for a trial, a size sweep and the
solar-only charge. The workspace is read once, when the app is made (`Household.load`); requests run one at a time
from memory and write nothing. The same access checks as `serve` (P10 spec §5.4), with this app's `POST` routes and a
Content-Security-Policy that allows its own script and nothing from elsewhere. Every answer is the CLI's envelope,
redacted with the workspace's denylist.
"""

import importlib.resources
import json
import logging
import threading
from collections.abc import Callable, Mapping
from typing import Any, Final

from fastapi import FastAPI, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from energatron.adapters import envelope
from energatron.adapters.http import security
from energatron.adapters.http.api import read_body
from energatron.adapters.http.reader import STATUS_BY_EXIT
from energatron.core.errors import EnergatronError, InternalError, UsageError
from energatron.core.models.der import DerWhatifConfig
from energatron.core.privacy import DenyEntry
from energatron.services import whatif_live
from energatron.services.context import ServiceResult

COMMAND: Final = "whatif-serve"
PREFIX: Final = "/api/v1/whatif"
POST_PATHS: Final = frozenset({f"{PREFIX}/trial", f"{PREFIX}/sweep", f"{PREFIX}/charge"})
POLICY: Final = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; "
    "form-action 'none'; frame-ancestors 'none'; base-uri 'none'"
)
STATIC: Final = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/static/whatif.js": ("whatif.js", "text/javascript; charset=utf-8"),
    "/static/whatif.css": ("whatif.css", "text/css; charset=utf-8"),
}
"""The page's files: fixed names, nothing from the request."""

_log = logging.getLogger(__name__)


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    config: dict[str, Any]
    warranty_years: int = Field(10, ge=1, le=50)
    sizes: list[float] | None = Field(None, max_length=whatif_live.MAX_SIZES)
    batteries: list[float] | None = Field(None, max_length=20)
    panels: list[float] | None = Field(None, max_length=20)


def static_file(name: str) -> bytes:
    return importlib.resources.files("energatron").joinpath("adapters", "http", "static", "whatif", name).read_bytes()


class WhatifApi:
    """The household, read once, and the denylist; one request at a time."""

    def __init__(self, household: whatif_live.Household, denylist: tuple[DenyEntry, ...]) -> None:
        self.household = household
        self.denylist = denylist
        self._lock = threading.Lock()

    def answer(self, work: Callable[[], ServiceResult]) -> Response:
        with self._lock:
            try:
                result = work()
                document = envelope.success(COMMAND, result, result.warnings)
            except EnergatronError as exc:
                document = envelope.failure(COMMAND, exc)
            except Exception as exc:
                _log.debug("internal error", exc_info=True)
                error = InternalError(
                    "An internal error occurred; rerun whatif-serve with --debug for the traceback.",
                    exception=type(exc).__name__,
                )
                document = envelope.failure(COMMAND, error)
        body = envelope.dumps(envelope.redacted(document, self.denylist))
        return Response(body, status_code=STATUS_BY_EXIT[document.exit_code], media_type="application/json")

    def failed(self, error: EnergatronError) -> Response:
        document = envelope.failure(COMMAND, error)
        body = envelope.dumps(envelope.redacted(document, ()))
        return Response(body, status_code=STATUS_BY_EXIT[document.exit_code], media_type="application/json")


def _config(body: _Body) -> DerWhatifConfig:
    document = json.loads(json.dumps(body.config))
    return DerWhatifConfig.from_document(document)


async def _parse(request: Request) -> _Body:
    raw = await read_body(request)
    try:
        values = json.loads(raw or b"{}")
    except ValueError:
        raise UsageError("The request body isn't JSON.", parameter="body") from None
    if not isinstance(values, Mapping):
        raise UsageError("The request body isn't a JSON object.", parameter="body")
    try:
        return _Body.model_validate(values)
    except ValidationError as exc:
        errors = exc.errors(include_input=False, include_url=False)
        name = str(errors[0]["loc"][0]) if errors and errors[0]["loc"] else "body"
        raise UsageError(f"Invalid value for {name}.", parameter=name) from None


def create_whatif_app(api: WhatifApi, *, access: security.Access) -> FastAPI:
    """The app; generated docs and the OpenAPI document are off (it has only these routes)."""
    app = FastAPI(title="energatron what-if", docs_url=None, redoc_url=None, openapi_url=None)

    for path, (name, media) in STATIC.items():

        def page(name: str = name, media: str = media) -> Response:
            return Response(static_file(name), media_type=media)

        app.add_api_route(path, page, methods=["GET"], include_in_schema=False)

    @app.get(f"{PREFIX}/house")
    def house(request: Request) -> Response:  # pyright: ignore[reportUnusedFunction]
        tariff = request.query_params.get("tariff") or None
        return api.answer(lambda: whatif_live.house(api.household, tariff))

    def compute(run: Callable[[_Body], ServiceResult]) -> Callable[[Request], Any]:
        async def route(request: Request) -> Response:
            try:
                body = await _parse(request)
            except UsageError as exc:
                return api.failed(exc)
            return await run_in_threadpool(api.answer, lambda: run(body))

        return route

    app.add_api_route(
        f"{PREFIX}/trial",
        compute(lambda b: whatif_live.trial(api.household, _config(b), warranty_years=b.warranty_years)),
        methods=["POST"],
    )
    app.add_api_route(
        f"{PREFIX}/sweep",
        compute(
            lambda b: whatif_live.sweep(
                api.household,
                _config(b),
                batteries=b.batteries if b.batteries is not None else whatif_live.DEFAULT_BATTERIES,
                panels=b.panels,
            )
        ),
        methods=["POST"],
    )
    app.add_api_route(
        f"{PREFIX}/charge",
        compute(
            lambda b: whatif_live.charge(api.household, _config(b), sizes=whatif_live.parse_sizes(b.sizes or None))
        ),
        methods=["POST"],
    )
    app.middleware("http")(security.middleware(access, post_paths=POST_PATHS, policy=POLICY))
    return app
