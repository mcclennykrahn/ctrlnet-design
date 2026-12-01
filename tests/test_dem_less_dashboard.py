"""Dashboard on a project without DEM metadata: no sample-DEM fallback, clear 409/404, network layers only."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ctrlnet.fieldio import create_project
from ctrlnet.webmap.app import create_app

PTS = "name,E,N,fixed\nA,1000,1000,1\nB,1600,1000,1\nC,1300,1500,0\n"
OBS = "type,from,to,backsight,value,unit,sigma,a_mm,b_ppm\ndistance,A,C,,583.095,m,,3,2\ndistance,B,C,,583.095,m,,3,2\nangle,A,C,B,61 55 39,dms,2,,\n"


@pytest.fixture()
def client(tmp_path):
    db = tmp_path / "p.sqlite"
    create_project(db, PTS, observations_text=OBS, crs="LOCAL")
    return TestClient(create_app(db, thesis_db=tmp_path / "e.sqlite"), raise_server_exceptions=False)


def test_project_and_layers_without_dem(client):
    project = client.get("/api/project").json()
    assert project["summary"]["dem"]["available"] is False
    layers = client.get("/api/layers").json()
    assert layers["dem"] is False and [l["id"] for l in layers["layers"]] == ["observations", "ellipses", "points"]
    w, s, e, n = layers["bounds_native"]
    assert w < 1000 < 1600 < e and s < 1000 < 1500 < n and e - w < 1000


@pytest.mark.parametrize("url", ["/api/profile?from=A&to=B", "/api/overlay/hillshade.png", "/api/warp/hillshade.png",
                                 "/api/terrain/contours?bbox=900,900,1700,1600&zoom=0",
                                 "/api/terrain/hillshade?bbox=900,900,1700,1600&zoom=0"])
def test_terrain_endpoints_answer_409(client, url):
    response = client.get(url)
    assert response.status_code == 409 and "DEM" in response.json()["detail"]


def test_registration_demo_absent_is_404(client):
    response = client.get("/api/registration/demo")
    assert response.status_code == 404 and "配准" in response.json()["detail"]


def test_measured_and_tiles_still_work(client):
    assert client.get("/api/adjust/measured").status_code == 200
    tiles = client.get("/api/tiles").json()
    assert tiles["bounds"][0][1] < 1000 and tiles["bounds"][1][1] > 1600


def test_demo_project_keeps_its_dem():
    from ctrlnet.webmap.state import ProjectStore, default_project_path
    store = ProjectStore(default_project_path())
    assert store.has_dem and store.native_bounds() == tuple(store.dem.bounds)
