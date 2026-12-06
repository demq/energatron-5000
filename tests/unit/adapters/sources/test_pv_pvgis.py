"""The `pv_pvgis` parser (P12 spec §8) on generated responses."""

import json
from datetime import UTC, datetime

import pytest

from energatron.adapters.sources.pv_pvgis import PV_PVGIS
from energatron.core.errors import InvalidInputError
from energatron.core.models.catalog import PUBLIC_SOURCES, SourceType
from tests.fixtures.make_pvgis import pvgis_document


def body(**changes: object) -> bytes:
    return json.dumps(pvgis_document(start_year=2019, end_year=2019, **changes)).encode()  # type: ignore[arg-type]


def test_a_response_is_detected_by_content() -> None:
    found = PV_PVGIS.detect("anything.json", body()[:65536])
    assert found is not None and found.source == SourceType.PV_PVGIS
    assert PV_PVGIS.detect("a.json", b'{"kind": "offer_fetch_log"}') is None


def test_inspect_echoes_the_request_and_dates_it_by_the_last_hour() -> None:
    info = PV_PVGIS.inspect("pvgis.json", body(tilt=25.0))
    assert info.source_ts == datetime(2019, 12, 31, 23, tzinfo=UTC)
    assert info.extra["tilt"] == 25.0
    assert (info.extra["start_year"], info.extra["end_year"]) == (2019, 2019)
    assert info.identifiers == {} and info.extension == ".json"


def test_it_is_a_public_source() -> None:
    assert SourceType.PV_PVGIS in PUBLIC_SOURCES


@pytest.mark.parametrize("data", [b"not json", b"[]", b'{"inputs": {}}'])
def test_broken_files_are_refused(data: bytes) -> None:
    with pytest.raises(InvalidInputError):
        PV_PVGIS.inspect("pvgis.json", data)
