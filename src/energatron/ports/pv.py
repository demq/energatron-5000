"""The `PvProvider` port: hourly PV output for a location and array (P12 spec §8)."""

from typing import Protocol


class PvProvider(Protocol):
    """One request, the response body as received. Network failures and HTTP 400+ raise `E_NETWORK`."""

    name: str  # "pvgis"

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
        """Hourly output in W for a 1 kWp array; the caller has already rounded the location."""
        ...
