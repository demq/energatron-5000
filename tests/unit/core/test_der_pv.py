"""The PV profile (P12 spec §3) on generated PVGIS responses (`tests/fixtures/make_pvgis.py`)."""

from datetime import date
from typing import Any

import numpy as np
import pandas as pd
import pytest

from energatron.core.der.pv import profile_from_pvgis, pv_per_interval, slots
from energatron.core.errors import InvalidInputError
from energatron.core.models.der import HOURS_PER_LEAP_YEAR, PvProfile
from energatron.core.tariff import month_days
from tests.fixtures.make_pvgis import pvgis_document, watts

MD = {text: index for index, text in enumerate(month_days())}


def slot(month_day: str, hour: int) -> int:
    return MD[month_day] * 24 + hour


def test_the_profile_echoes_the_request_and_spans_a_leap_year() -> None:
    found = profile_from_pvgis(pvgis_document(tilt=25.0, azimuth=170.0, loss=12.0), dataset_id=None)
    assert (found.tilt, found.azimuth, found.loss_pct) == (25.0, 170.0, 12.0)
    assert (found.latitude, found.longitude) == (-30.0, 140.0)
    assert (found.start_year, found.end_year, found.database) == (2019, 2020, "PVGIS-SARAH3")
    assert len(found.hourly_w_per_kwp) == HOURS_PER_LEAP_YEAR
    assert PvProfile.from_document(found.model_dump(mode="json")) == found


def test_years_are_averaged_per_slot() -> None:
    found = profile_from_pvgis(pvgis_document(start_year=2018, end_year=2019, year_step=10.0), dataset_id=None)
    expected = (watts(date(2018, 3, 1), 22) + watts(date(2019, 3, 1), 22) + 10.0) / 2
    assert found.hourly_w_per_kwp[slot("03-01", 22)] == pytest.approx(expected)


def test_the_leap_day_falls_back_to_the_28th_without_a_leap_year() -> None:
    found = profile_from_pvgis(pvgis_document(start_year=2018, end_year=2019), dataset_id=None)
    for hour in range(24):
        assert found.hourly_w_per_kwp[slot("02-29", hour)] == found.hourly_w_per_kwp[slot("02-28", hour)]


def test_a_leap_year_supplies_its_own_leap_day() -> None:
    found = profile_from_pvgis(pvgis_document(start_year=2020, end_year=2020), dataset_id=None)
    assert found.hourly_w_per_kwp[slot("02-29", 22)] == pytest.approx(watts(date(2020, 2, 29), 22))


def test_the_minute_of_the_time_is_ignored() -> None:
    ten = profile_from_pvgis(pvgis_document(minute=10), dataset_id=None)
    thirty = profile_from_pvgis(pvgis_document(minute=30), dataset_id=None)
    assert ten.hourly_w_per_kwp == thirty.hourly_w_per_kwp


def test_a_missing_hour_is_refused() -> None:
    document: dict[str, Any] = pvgis_document(start_year=2019, end_year=2019)
    del document["outputs"]["hourly"][100]
    with pytest.raises(InvalidInputError, match="every hour"):
        profile_from_pvgis(document, dataset_id=None)


@pytest.mark.parametrize(
    ("path", "value"),
    [(("outputs",), None), (("inputs", "location"), None), (("outputs", "hourly"), [{"time": "2019010100", "P": 1}])],
)
def test_malformed_responses_are_refused(path: tuple[str, ...], value: object) -> None:
    document: dict[str, Any] = pvgis_document(start_year=2019, end_year=2019)
    target = document
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(InvalidInputError):
        profile_from_pvgis(document, dataset_id=None)


def test_intervals_join_on_utc_across_a_dst_change() -> None:
    profile = profile_from_pvgis(pvgis_document(), dataset_id=None)
    # Adelaide's clocks go forward on 2025-10-05 at 02:00 local (16:30 UTC on the 4th): local time jumps, UTC doesn't
    utc = pd.date_range("2025-10-04 12:00", periods=24 * 12, freq="5min")
    found = pv_per_interval(profile, utc.to_numpy().astype("datetime64[ns]").astype(np.int64), np.full(len(utc), 5))
    expected = [profile.hourly_w_per_kwp[slot(f"{t:%m-%d}", t.hour)] / 1000 * 5 / 60 for t in utc]
    assert found.tolist() == pytest.approx(expected)


def test_a_day_of_five_minute_values_adds_up_to_the_hourly_energy() -> None:
    profile = profile_from_pvgis(pvgis_document(), dataset_id=None)
    utc = pd.date_range("2025-01-15", periods=288, freq="5min")
    found = pv_per_interval(profile, utc.to_numpy().astype("datetime64[ns]").astype(np.int64), np.full(288, 5))
    hourly = sum(profile.hourly_w_per_kwp[slot("01-15", hour)] for hour in range(24)) / 1000
    assert found.sum() == pytest.approx(hourly)


def test_slots_of_a_leap_day_and_the_year_end() -> None:
    utc = pd.to_datetime(["2024-02-29 05:00", "2025-12-31 23:55"]).to_numpy().astype("datetime64[ns]").astype(np.int64)
    assert slots(utc).tolist() == [slot("02-29", 5), slot("12-31", 23)]
