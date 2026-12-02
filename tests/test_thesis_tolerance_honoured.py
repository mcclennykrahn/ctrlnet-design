"""Thesis mode keeps the user-set point tolerance (regression: ae44972 made the legacy engine always use 20 mm)."""
import shutil

import pytest
from fastapi.testclient import TestClient

from ctrlnet.webmap.app import create_app


@pytest.fixture()
def client(tmp_path):
    shutil.copy("data/sample/demo_project.sqlite", tmp_path / "d.sqlite")
    with TestClient(create_app(tmp_path / "d.sqlite", thesis_db=tmp_path / "t.sqlite")) as c:
        yield c


def test_thesis_default_is_20mm_and_user_tolerance_is_used(client):
    client.post("/api/thesis/examples/1")
    assert client.post("/api/thesis/network", json={"grade": "三等"}).status_code == 200
    base = client.post("/api/thesis/calculate").json()
    assert base["tolerance_mm"] == 20.0 and base["satisfied"] is True
    assert client.post("/api/thesis/network", json={"grade": "三等", "tolerance_mm": 0.1}).status_code == 200
    tight = client.post("/api/thesis/calculate").json()
    assert tight["tolerance_mm"] == 0.1 and tight["satisfied"] is False
    assert "0.10 mm" in tight["tolerance_text"]
    assert client.post("/api/thesis/network", json={"grade": "三等", "tolerance_mm": 500}).status_code == 200
    loose = client.post("/api/thesis/calculate").json()
    assert loose["tolerance_mm"] == 500.0 and loose["satisfied"] is True
