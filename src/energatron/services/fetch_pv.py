"""`fetch-pv`: ask PVGIS for a 1 kWp array's hourly output at the site and land the response (P12 spec §8).

The caller holds the workspace lock. The site comes from `private/config.toml`'s `[site]` and is **rounded to 0.1°
before the request**; the precise values are never written, logged or returned, and the result holds no coordinates at
all. The body is written verbatim to a staging directory under `data/landing/`, which `land` reads with detection, then
removed. A dry run makes no request and writes nothing.
"""

import json
import logging
import shutil
from typing import Annotated, ClassVar, Final, Literal, cast

import yaml
from pydantic import Field

from energatron.core.canonical import JSONValue
from energatron.core.errors import InternalError, InvalidInputError, PrivateConfigMissingError, UsageError
from energatron.core.models._common import CommitSha, DatasetId
from energatron.core.models.der import DerWhatifConfig, PvConfig
from energatron.services import land as land_service
from energatron.services import pipeline_sync
from energatron.services.context import ServiceContext, ServiceResult
from energatron.services.files import atomic_write_bytes, make_dirs

_log = logging.getLogger(__name__)

RESPONSE_NAME: Final = "pvgis.json"
WHATIF_CONFIG: Final = "config/der_whatif.local/whatif.yaml"
FIRST_YEAR: Final = 2005  # PVGIS v5.3 (SARAH3) covers 2005-2023
LAST_YEAR: Final = 2023
DEFAULT_YEARS: Final = 10
DEFAULT_TILT: Final = 20.0
DEFAULT_LOSS: Final = 14.0


class FetchPvResult(ServiceResult):
    """`fetch_pv_result` v1 (P12 spec §8): what was asked for and landed; never a coordinate."""

    KIND: ClassVar[str] = "fetch_pv_result"
    SCHEMA_VERSION: ClassVar[int] = 1
    kind: Literal["fetch_pv_result"] = "fetch_pv_result"
    schema_version: Literal[1] = 1

    dry_run: bool
    rounded: bool  # the location was rounded to 0.1° before the request (always true)
    tilt: float
    azimuth: float
    loss_pct: float
    start_year: int
    end_year: int
    rows: Annotated[int, Field(ge=0)]
    dataset_id: DatasetId | None
    commit: CommitSha | None


def rounded(value: float) -> float:
    """A coordinate rounded to 0.1° (about 10 km), as it leaves the machine."""
    return round(value, 1)


def default_azimuth(latitude: float) -> float:
    """Facing the equator: PVGIS `aspect` 180 (north) south of it, 0 (south) north of it."""
    return 180.0 if latitude < 0 else 0.0


def fetch_pv(
    ctx: ServiceContext,
    *,
    tilt: float | None = None,
    azimuth: float | None = None,
    loss_pct: float | None = None,
    start_year: int | None = None,
    end_year: int | None = None,
    dry_run: bool = False,
) -> FetchPvResult:
    """Fetch and land one PVGIS response for the site (P12 spec §8)."""
    if ctx.private is None or ctx.private.site is None:
        raise PrivateConfigMissingError(
            "fetch-pv needs [site] latitude and longitude in private/config.toml.", field="site"
        )
    provider = ctx.pv
    if provider is None:
        raise InternalError("No PV provider is configured.")
    last = end_year if end_year is not None else LAST_YEAR
    first = start_year if start_year is not None else last - DEFAULT_YEARS + 1
    if not FIRST_YEAR <= first <= last <= LAST_YEAR:
        raise UsageError(f"Years must lie in {FIRST_YEAR}-{LAST_YEAR}, start before end.", field="start_year")
    site = ctx.private.site
    latitude, longitude = rounded(site.latitude), rounded(site.longitude)
    configured = _configured(ctx)
    tilt = (configured.tilt if configured else DEFAULT_TILT) if tilt is None else tilt
    if azimuth is None:
        azimuth = configured.azimuth if configured and configured.azimuth is not None else default_azimuth(latitude)
    loss_pct = (configured.loss_pct if configured else DEFAULT_LOSS) if loss_pct is None else loss_pct
    if not 0 <= tilt <= 90 or not -180 <= azimuth <= 180 or not 0 <= loss_pct < 100:
        raise UsageError("Tilt is 0-90, azimuth -180-180 and loss 0-99 percent.", field="tilt")
    if dry_run:
        return FetchPvResult(
            dry_run=True,
            rounded=True,
            tilt=tilt,
            azimuth=azimuth,
            loss_pct=loss_pct,
            start_year=first,
            end_year=last,
            rows=0,
            dataset_id=None,
            commit=None,
        )
    pipeline_sync.check(ctx)
    body = provider.hourly(
        latitude=latitude,
        longitude=longitude,
        tilt=tilt,
        azimuth=azimuth,
        loss_pct=loss_pct,
        start_year=first,
        end_year=last,
    )
    now = ctx.clock.now()
    staging = ctx.paths.root / "data" / "landing" / f".fetch-pv-{now:%Y%m%dT%H%M%SZ}"
    make_dirs(staging)
    atomic_write_bytes(staging / RESPONSE_NAME, body)
    _log.info("fetch-pv: %d bytes written to staging", len(body))
    landed = land_service.land(ctx, [staging])  # a whole-command error leaves the staging directory for inspection
    shutil.rmtree(staging)
    item = landed.items[0] if landed.items else None
    if item is None or item.status == "rejected":
        message = item.error.message if item is not None and item.error is not None else "nothing was landed"
        raise InvalidInputError(f"The PVGIS response wasn't landed: {message}", source="pv_pvgis")
    return FetchPvResult(
        dry_run=False,
        rounded=True,
        tilt=tilt,
        azimuth=azimuth,
        loss_pct=loss_pct,
        start_year=first,
        end_year=last,
        rows=_rows(body),
        dataset_id=item.dataset_id,
        commit=landed.commit,
        warnings=landed.warnings,
    )


def _configured(ctx: ServiceContext) -> PvConfig | None:
    """`whatif.yaml`'s `pv` block, when the file exists (P12 spec §8); an invalid file → `E_INVALID_INPUT`."""
    path = ctx.paths.root / WHATIF_CONFIG
    if not path.is_file():
        return None
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError, UnicodeDecodeError, yaml.YAMLError:
        raise InvalidInputError("whatif.yaml can't be read as YAML.", file=WHATIF_CONFIG) from None
    if not isinstance(document, dict):
        raise InvalidInputError("whatif.yaml isn't a mapping.", file=WHATIF_CONFIG)
    found = cast(dict[str, JSONValue], json.loads(json.dumps(document, default=str)))
    return DerWhatifConfig.from_document(found).pv


def _rows(body: bytes) -> int:
    """The hourly rows in the response (the parser has already accepted it)."""
    document = json.loads(body)
    return len(document["outputs"]["hourly"])
