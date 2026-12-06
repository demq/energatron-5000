"""`pv_pvgis`: one PVGIS `seriescalc` response, as `fetch-pv` landed it (P12 spec §8), version 1.

Public data: hourly output for a location already rounded to 0.1°. Detected by the PVGIS section names in the head.
`source_ts` is the last hourly time (UTC); `extra` holds the request echo. Pure.
"""

import json
from datetime import UTC, datetime
from typing import Final

from energatron.core.canonical import JSONValue
from energatron.core.der.pv import profile_from_pvgis
from energatron.core.errors import InvalidInputError
from energatron.core.models.catalog import Detection, SourceInfo, SourceType
from energatron.core.text import BOM, fail

_SOURCE: Final = SourceType.PV_PVGIS
_MARKERS: Final = ('"mounting_system"', '"meteo_data"', '"inputs"')


class PvgisParser:
    """The `SourceParser` for `pv_pvgis` (D1 §4.3; P12 spec §8)."""

    source: SourceType = _SOURCE
    version: int = 1

    def detect(self, filename: str, head: bytes) -> Detection | None:
        text = head.decode("utf-8", errors="replace").removeprefix(BOM)
        if text.lstrip().startswith("{") and all(marker in text for marker in _MARKERS):
            return Detection(source=self.source, evidence=("content",))
        return None

    def inspect(self, filename: str, data: bytes) -> SourceInfo:
        try:
            document = json.loads(data.decode("utf-8").removeprefix(BOM))
        except UnicodeDecodeError, ValueError, RecursionError:
            raise fail(_SOURCE, "The file isn't valid JSON.", "bad_json") from None
        if not isinstance(document, dict):
            raise fail(_SOURCE, "The file isn't a PVGIS response.", "not_pvgis")
        try:
            profile = profile_from_pvgis(document, dataset_id=None)
        except InvalidInputError:
            raise fail(_SOURCE, "The file isn't a complete PVGIS hourly response.", "invalid_pvgis") from None
        last = max(str(row["time"]) for row in document["outputs"]["hourly"])
        extra: dict[str, JSONValue] = {
            "latitude": profile.latitude,
            "longitude": profile.longitude,
            "tilt": profile.tilt,
            "azimuth": profile.azimuth,
            "loss_pct": profile.loss_pct,
            "start_year": profile.start_year,
            "end_year": profile.end_year,
            "source_ts_from": "content",
        }
        source_ts = datetime.strptime(last[:11], "%Y%m%d:%H").replace(tzinfo=UTC)
        return SourceInfo(source_ts=source_ts, coverage=None, extra=extra, identifiers={}, extension=".json")


PV_PVGIS: Final = PvgisParser()
"""The registered instance (`registry.PARSERS`)."""
