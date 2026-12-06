"""Web layer smoke tests: pages render for each role and access rules hold over HTTP."""

import pytest
from fastapi.testclient import TestClient

from fieldticket.web import create_app
from pipeline_helpers import make_service


@pytest.fixture
def app_client(tmp_path):
    svc = make_service(tmp_path)
    return TestClient(create_app(service=svc)), svc


def login(client, uid):
    client.cookies.clear()
    client.post("/login", data={"user_id": uid}, follow_redirects=False)


def test_login_required(app_client):
    client, _ = app_client
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_submit_sample_and_render_case_for_each_role(app_client):
    client, svc = app_client
    login(client, "tech-01")
    r = client.post("/submit", data={"sample": "T03"}, follow_redirects=False)
    assert r.status_code == 303
    case_url = r.headers["location"].split("?")[0]
    for uid in ("tech-01", "coord-01", "om-01"):
        login(client, uid)
        page = client.get(case_url)
        assert page.status_code == 200 and "Extracted fields" in page.text
    login(client, "coord-01")
    assert "Mark ticket reviewed" in client.get(case_url).text


def test_other_technician_cannot_see_case_or_its_images(app_client):
    client, svc = app_client
    login(client, "tech-01")
    case_url = client.post("/submit", data={"sample": "T01"}, follow_redirects=False).headers["location"].split("?")[0]
    doc_id = svc.docs.for_case(case_url.rsplit("/", 1)[1])[0].doc_id
    assert client.get(f"/docs/{doc_id}").status_code == 200
    login(client, "tech-02")
    assert "cannot view" in client.get(case_url).text
    assert client.get(f"/docs/{doc_id}").status_code == 404


def test_forbidden_post_is_rejected_and_reported(app_client):
    client, svc = app_client
    login(client, "tech-01")
    cid = client.post("/submit", data={"sample": "T01"}, follow_redirects=False).headers["location"].split("/cases/")[1].split("?")[0]
    r = client.post(f"/cases/{cid}/approve-invoice", follow_redirects=False)  # technician
    assert "err=" in r.headers["location"]
    assert svc.status(cid).value == "AWAITING_COORDINATOR_REVIEW"


def test_sample_parameter_cannot_read_other_files(app_client):
    client, _ = app_client
    login(client, "tech-01")
    r = client.post("/submit", data={"sample": "../../pyproject"}, follow_redirects=False)
    assert "unknown%20sample" in r.headers["location"]


def test_admin_is_om_only(app_client):
    client, _ = app_client
    login(client, "coord-01")
    assert "Operations%20Manager%20only" in client.get("/admin", follow_redirects=False).headers["location"]
    login(client, "om-01")
    assert "Hash chain verified" in client.get("/admin").text
