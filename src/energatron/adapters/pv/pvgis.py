"""`PvgisProvider`: the EU JRC PVGIS v5.3 `seriescalc` API over stdlib `urllib` (P12 spec §8).

One `GET <root>/seriescalc?lat=…&lon=…&peakpower=1&loss=…&angle=…&aspect=…&pvcalculation=1&startyear=…&endyear=…&
outputformat=json`, headers `accept` and `user-agent` only, 60-second timeout, no retries. A transport failure, a
timeout, HTTP 400 or more, or a body that isn't JSON → `E_NETWORK` with `status` and `reason`. Errors never carry the
URL: its query holds the (rounded) location.
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Final, Protocol

from energatron.core.errors import NetworkError

DEFAULT_ROOT: Final = "https://re.jrc.ec.europa.eu/api/v5_3"
TIMEOUT_SECONDS: Final = 60.0


class _Response(Protocol):
    status: int

    def read(self) -> bytes: ...
    def __enter__(self) -> _Response: ...
    def __exit__(self, *args: object) -> None: ...


type Opener = Callable[[urllib.request.Request, float], _Response]


def _urlopen(request: urllib.request.Request, timeout: float) -> _Response:
    return urllib.request.urlopen(request, timeout=timeout)


def query(
    *, latitude: float, longitude: float, tilt: float, azimuth: float, loss_pct: float, start_year: int, end_year: int
) -> str:
    """The `seriescalc` query string for a 1 kWp array."""
    return urllib.parse.urlencode(
        {
            "lat": f"{latitude:.1f}",
            "lon": f"{longitude:.1f}",
            "peakpower": "1",
            "loss": f"{loss_pct:g}",
            "angle": f"{tilt:g}",
            "aspect": f"{azimuth:g}",
            "pvcalculation": "1",
            "startyear": str(start_year),
            "endyear": str(end_year),
            "outputformat": "json",
        }
    )


class PvgisProvider:
    """The `PvProvider` for PVGIS. `root` may point at a local test server."""

    name: str = "pvgis"

    def __init__(self, *, user_agent: str, root: str = DEFAULT_ROOT, opener: Opener = _urlopen) -> None:
        self._user_agent = user_agent
        self._root = root.rstrip("/")
        self._opener = opener

    def hourly(
        self,
        *,
        latitude: float,
        longitude: float,
        tilt: float,
        azimuth: float,
        loss_pct: float,
        start_year: int,
        end_year: int,
    ) -> bytes:
        url = f"{self._root}/seriescalc?" + query(
            latitude=latitude,
            longitude=longitude,
            tilt=tilt,
            azimuth=azimuth,
            loss_pct=loss_pct,
            start_year=start_year,
            end_year=end_year,
        )
        headers = {"accept": "application/json", "user-agent": self._user_agent}
        request = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with self._opener(request, TIMEOUT_SECONDS) as response:
                body = response.read()
                status = response.status
        except urllib.error.HTTPError as error:
            raise NetworkError(f"PVGIS answered HTTP {error.code}.", status=error.code, reason="http_status") from None
        except urllib.error.URLError, TimeoutError, OSError:
            raise NetworkError("PVGIS couldn't be reached.", status=None, reason="unreachable") from None
        if status >= 400:
            raise NetworkError(f"PVGIS answered HTTP {status}.", status=status, reason="http_status")
        try:
            json.loads(body)
        except ValueError, RecursionError:
            raise NetworkError(
                "PVGIS answered with a body that isn't JSON.", status=status, reason="bad_json"
            ) from None
        return body
