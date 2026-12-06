"""`PvgisProvider` (P12 spec §8) with a fake opener: the query, the headers and the errors, which never hold the URL."""

import io
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

import pytest

from energatron.adapters.pv.pvgis import PvgisProvider
from energatron.core.errors import NetworkError

REQUEST: dict[str, Any] = {
    "latitude": -30.0,
    "longitude": 140.0,
    "tilt": 20.0,
    "azimuth": 180.0,
    "loss_pct": 14.0,
    "start_year": 2019,
    "end_year": 2020,
}


class Response:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self.status = status
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> Response:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def test_one_get_with_the_seriescalc_query() -> None:
    seen: list[urllib.request.Request] = []

    def opener(request: urllib.request.Request, timeout: float) -> Response:
        seen.append(request)
        return Response(b'{"outputs": {}}')

    provider = PvgisProvider(user_agent="energatron/test", root="https://pvgis.test/api/", opener=opener)
    assert provider.hourly(**REQUEST) == b'{"outputs": {}}'
    (request,) = seen
    parts = urllib.parse.urlsplit(request.full_url)
    assert parts.path == "/api/seriescalc"
    query = dict(urllib.parse.parse_qsl(parts.query))
    assert query == {
        "lat": "-30.0",
        "lon": "140.0",
        "peakpower": "1",
        "loss": "14",
        "angle": "20",
        "aspect": "180",
        "pvcalculation": "1",
        "startyear": "2019",
        "endyear": "2020",
        "outputformat": "json",
    }
    assert {name.lower() for name in request.headers} == {"accept", "user-agent"}


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        (urllib.error.HTTPError("https://x", 400, "bad", {}, io.BytesIO()), "http_status"),  # type: ignore[arg-type]
        (urllib.error.URLError("down"), "unreachable"),
        (TimeoutError(), "unreachable"),
    ],
)
def test_failures_are_network_errors_without_the_url(failure: Exception, reason: str) -> None:
    def opener(request: urllib.request.Request, timeout: float) -> Response:
        raise failure

    with pytest.raises(NetworkError) as raised:
        PvgisProvider(user_agent="t", opener=opener).hourly(**REQUEST)
    assert raised.value.details["reason"] == reason
    assert "url" not in raised.value.details


def test_a_body_that_is_not_json_is_refused() -> None:
    def opener(request: urllib.request.Request, timeout: float) -> Response:
        return Response(b"<html>")

    with pytest.raises(NetworkError, match="isn't JSON"):
        PvgisProvider(user_agent="t", opener=opener).hourly(**REQUEST)
