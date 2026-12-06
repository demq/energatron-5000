"""`services.fetch_pv` (P12 spec §8) with a fake provider and a scratch workspace whose `land` is real.

The site in these tests is made up. The checks that matter: the request gets the location rounded to 0.1°, and no
result, error or log holds the precise coordinates.
"""

import json
import logging
from dataclasses import dataclass, field
from typing import Any

import pytest

from energatron.adapters.sources.pv_pvgis import PV_PVGIS
from energatron.adapters.storage.jsonl_catalog import JsonlCatalog
from energatron.core.errors import NetworkError, PrivateConfigMissingError, UsageError
from energatron.core.models.catalog import SourceType
from energatron.core.models.private import PrivateConfig
from energatron.core.models.workspace import WorkspacePaths
from energatron.services.context import ServiceContext
from energatron.services.fetch_pv import fetch_pv
from tests.fixtures.make_pvgis import pvgis_document
from tests.fixtures.synthetic import synthetic_private_document
from tests.unit.services.test_context import FixedClock, build
from tests.unit.services.test_land import LandVcs, SpyBlobs
from tests.unit.services.test_land import paths as paths

LATITUDE = -31.23456  # made up
LONGITUDE = 141.98765


@dataclass
class FakePv:
    error: Exception | None = None
    calls: list[dict[str, Any]] = field(default_factory=list)
    name: str = "pvgis"

    def hourly(self, **request: Any) -> bytes:
        self.calls.append(request)
        if self.error is not None:
            raise self.error
        document = pvgis_document(
            start_year=request["start_year"],
            end_year=request["end_year"],
            latitude=request["latitude"],
            longitude=request["longitude"],
            tilt=request["tilt"],
            azimuth=request["azimuth"],
            loss=request["loss_pct"],
        )
        return json.dumps(document).encode()


def private(*, site: bool = True) -> PrivateConfig:
    document: dict[str, Any] = synthetic_private_document()
    if site:
        document = {**document, "schema_version": 2, "site": {"latitude": LATITUDE, "longitude": LONGITUDE}}
    return PrivateConfig.from_document(document)


def context(paths: WorkspacePaths, provider: FakePv, *, config: PrivateConfig | None) -> ServiceContext:
    return build(
        paths=paths,
        private=config,
        catalog=JsonlCatalog(paths),
        blobs=SpyBlobs(paths),
        parsers=(PV_PVGIS,),
        vcs=LandVcs(paths),
        clock=FixedClock(),
        pv=provider,
    )


def test_the_response_lands_with_the_location_rounded(paths: WorkspacePaths, caplog: pytest.LogCaptureFixture) -> None:
    provider = FakePv()
    ctx = context(paths, provider, config=private())
    with caplog.at_level(logging.DEBUG):
        result = fetch_pv(ctx, start_year=2019, end_year=2020)
    (call,) = provider.calls
    assert (call["latitude"], call["longitude"]) == (-31.2, 142.0)
    assert (call["tilt"], call["azimuth"], call["loss_pct"]) == (20.0, 180.0, 14.0)
    assert result.dataset_id is not None and result.commit is not None
    assert result.rows == (365 + 366) * 24
    (record,) = list(ctx.catalog.records(SourceType.PV_PVGIS))
    assert record.extra["latitude"] == -31.2
    assert not any((paths.root / "data" / "landing").glob(".fetch-pv-*"))
    shown = result.model_dump_json() + caplog.text
    for precise in ("31.23", "141.98", "141.99"):
        assert precise not in shown


def test_the_defaults_are_ten_years_to_2023(paths: WorkspacePaths) -> None:
    provider = FakePv()
    fetch_pv(context(paths, provider, config=private()), tilt=30, azimuth=170, loss_pct=10)
    (call,) = provider.calls
    assert (call["start_year"], call["end_year"], call["tilt"], call["azimuth"]) == (2014, 2023, 30, 170)


def test_the_whatif_pv_block_gives_the_defaults(paths: WorkspacePaths) -> None:
    from tests.integration._stage_inputs import whatif_yaml

    config = paths.root / "config" / "der_whatif.local" / "whatif.yaml"
    text = whatif_yaml("SYN~20260101T000000Z~0123abcd").replace("feed_in:", "pv: {tilt: 30, azimuth: 10}\nfeed_in:")
    config.write_text(text, encoding="utf-8")
    result = fetch_pv(context(paths, FakePv(), config=private()), dry_run=True, loss_pct=9)
    assert (result.tilt, result.azimuth, result.loss_pct) == (30, 10, 9)


def test_a_dry_run_makes_no_request(paths: WorkspacePaths) -> None:
    provider = FakePv()
    result = fetch_pv(context(paths, provider, config=private()), dry_run=True)
    assert provider.calls == []
    assert (result.dry_run, result.dataset_id, result.rows) == (True, None, 0)


def test_without_a_site_it_says_which_field(paths: WorkspacePaths) -> None:
    for config in (None, private(site=False)):
        with pytest.raises(PrivateConfigMissingError) as raised:
            fetch_pv(context(paths, FakePv(), config=config))
        assert raised.value.details["field"] == "site"


def test_years_outside_pvgis_are_refused(paths: WorkspacePaths) -> None:
    with pytest.raises(UsageError):
        fetch_pv(context(paths, FakePv(), config=private()), start_year=2000, end_year=2005)


def test_a_network_error_lands_nothing(paths: WorkspacePaths) -> None:
    ctx = context(paths, FakePv(error=NetworkError("down", status=None, reason="unreachable")), config=private())
    with pytest.raises(NetworkError):
        fetch_pv(ctx, start_year=2019, end_year=2019)
    assert list(ctx.catalog.records(SourceType.PV_PVGIS)) == []
