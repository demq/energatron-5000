"""The interactive what-if app (P13 spec §6, §7): access checks, the page's files, and the API's round trips."""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from energatron.adapters.http.security import Access
from energatron.adapters.http.whatif_app import POLICY, POST_PATHS, PREFIX, WhatifApi, create_whatif_app
from energatron.services import whatif_live
from tests.integration._stage_inputs import build_inputs
from tests.unit.adapters._cli import FakeVcsState, run_cli
from tests.unit.adapters.http._client import BASE, BEARER, PORT, TOKEN
from tests.unit.services._read_workspace import make_read_workspace

STATIC_DIR = Path(__file__).resolve().parents[4] / "src" / "energatron" / "adapters" / "http" / "static" / "whatif"


@pytest.fixture(scope="module")
def household(tmp_path_factory: pytest.TempPathFactory) -> whatif_live.Household:
    root = tmp_path_factory.mktemp("whatif_app")
    build_inputs("der_whatif", root)
    return whatif_live.Household.load(root)


def client(household: whatif_live.Household, *, signed_in: bool = True) -> TestClient:
    app = create_whatif_app(WhatifApi(household, ()), access=Access(host="127.0.0.1", port=PORT, token=TOKEN))
    return TestClient(app, base_url=BASE, headers=BEARER if signed_in else {}, follow_redirects=False)


def body(household: whatif_live.Household, **extra: object) -> dict[str, object]:
    config = whatif_live.base_config(household, "both")
    return {"config": config.model_dump(mode="json"), **extra}


def test_the_page_and_its_files_are_served_with_the_strict_policy(household: whatif_live.Household) -> None:
    api = client(household)
    page = api.get("/")
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert page.headers["content-security-policy"] == POLICY and "'unsafe-inline'" not in POLICY
    assert api.get("/static/whatif.js").headers["content-type"].startswith("text/javascript")
    assert api.get("/static/whatif.css").status_code == 200
    assert api.get("/static/index.html").status_code == 404
    assert api.get("/static/../whatif_app.py").status_code == 404


def test_the_pages_files_have_no_inline_script_or_style() -> None:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert re.search(r"<script(?![^>]*\bsrc=)", html) is None
    assert "style=" not in html and "<style" not in html
    script = (STATIC_DIR / "whatif.js").read_text(encoding="utf-8")
    assert (
        "style:" not in script
        and "innerHTML" not in script
        and "http://" not in script.replace("http://www.w3.org/2000/svg", "")
    )


def test_without_the_token_it_is_401_and_the_token_signs_the_browser_in(household: whatif_live.Household) -> None:
    anonymous = client(household, signed_in=False)
    assert anonymous.get("/").status_code == 401
    assert anonymous.post(f"{PREFIX}/trial", json=body(household)).status_code == 401
    redirect = anonymous.get(f"/?token={TOKEN}")
    assert redirect.status_code == 303 and redirect.headers["location"] == "/"
    assert f"energatron_session_{PORT}" in redirect.headers["set-cookie"]


def test_cross_site_posts_and_other_methods_are_refused(household: whatif_live.Household) -> None:
    api = client(household)
    assert (
        api.post(f"{PREFIX}/trial", json=body(household), headers={"Origin": "http://evil.example"}).status_code == 403
    )
    assert api.put(f"{PREFIX}/trial", json=body(household)).status_code == 405
    assert api.post(f"{PREFIX}/house").status_code == 405
    assert api.post("/api/v1/gas-bill/check").status_code == 405  # serve's POST routes aren't this app's
    assert {f"{PREFIX}/trial", f"{PREFIX}/sweep", f"{PREFIX}/charge"} == POST_PATHS


def test_a_trial_round_trip_answers_the_envelope(household: whatif_live.Household) -> None:
    response = client(household).post(f"{PREFIX}/trial", json=body(household, warranty_years=12))
    assert response.status_code == 200
    document = response.json()
    assert (document["kind"], document["command"], document["ok"]) == ("cli_result", "whatif-serve", True)
    assert document["data"]["kind"] == "whatif_trial" and document["data"]["warranty"]["years"] == 12


def test_house_sweep_and_charge_answer(household: whatif_live.Household) -> None:
    api = client(household)
    house = api.get(f"{PREFIX}/house").json()
    assert house["data"]["kind"] == "whatif_house" and house["data"]["base"]["candidates"]
    assert api.get(f"{PREFIX}/house", params={"tariff": "nope"}).status_code == 422
    sweep = api.post(f"{PREFIX}/sweep", json=body(household, batteries=[0, 5], panels=[3, 6])).json()
    assert [point["size"] for point in sweep["data"]["panels"]] == [3.0, 6.0]
    charge = api.post(f"{PREFIX}/charge", json=body(household, sizes=[4, 8])).json()
    assert [size["size"] for size in charge["data"]["sizes"]] == [4.0, 8.0]


@pytest.mark.parametrize(
    ("change", "status", "code"),
    [
        ({"config": {"kind": "der_whatif_config", "schema_version": 1}}, 422, "E_INVALID_INPUT"),
        ({"warranty_years": 0}, 400, "E_USAGE"),
        ({"surprise": 1}, 400, "E_USAGE"),
        ({"sizes": [1, 2, 3, 4, 5, 6]}, 400, "E_USAGE"),
    ],
)
def test_bad_bodies_are_errors_that_name_the_field(
    household: whatif_live.Household, change: dict[str, object], status: int, code: str
) -> None:
    response = client(household).post(f"{PREFIX}/trial", json={**body(household), **change})
    assert response.status_code == status and response.json()["error"]["code"] == code


def test_a_body_that_isnt_json_is_a_usage_error(household: whatif_live.Household) -> None:
    response = client(household).post(
        f"{PREFIX}/trial", content=b"not json", headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 400 and response.json()["error"]["details"]["parameter"] == "body"


def test_the_command_says_run_first_before_it_listens(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, fake_vcs: FakeVcsState
) -> None:
    paths, _ = make_read_workspace(tmp_path)
    ran = run_cli(capsys, "whatif-serve", "--port", "0", "--json", "--workspace", str(paths.root))
    document = ran.envelope()
    assert ran.code == 3 and document["error"]["code"] == "E_INVALID_INPUT"
    assert document["error"]["details"]["reason"] == "not_run"
