"""A project with points but no (or too few) observations must still serve the dashboard API."""
from fastapi.testclient import TestClient

from ctrlnet.fieldio import create_project, import_observations
from ctrlnet.webmap.app import create_app

PTS = "name,E,N,H,fixed\nA,500000,2500000,10,1\nB,501000,2500300,12,1\nC,500400,2501000,15,0\n"


def _client(tmp_path, obs=None):
    db = tmp_path / "p.sqlite"
    create_project(db, PTS, observations_text=obs, crs="EPSG:4547", name="零观测")
    return db, TestClient(create_app(db))


def test_zero_observations_dashboard_loads(tmp_path):
    db, c = _client(tmp_path)
    r = c.get("/api/project")
    assert r.status_code == 200
    s = r.json()["summary"]
    assert s["n_points"] == 3 and s["n_fixed"] == 2 and s["n_observations"] == 0
    assert "方案还没有观测" in s["analysis_error"] and "planar" in s["component_errors"]
    assert c.get("/api/layers").status_code == 200
    assert c.get("/api/scenario/base").status_code == 200
    for url in ("/api/report?format=md", "/api/report.md"):
        r = c.get(url)
        assert r.status_code == 409 and "无法生成报告" in r.json()["detail"]
    # after observations arrive (import + reload) the design is solved and the notice is gone
    import_observations(db, None, "type,id,from,to,value\n"
                        "distance,d1,A,B,1044.03\ndistance,d2,A,C,1077.03\ndistance,d3,B,C,860.23\n"
                        "direction,r1,A,B,0\ndirection,r2,A,C,46.0\n", "csv")
    c2 = TestClient(create_app(db))
    s2 = c2.get("/api/project").json()["summary"]
    assert "analysis_error" not in s2 and s2["n_observations"] == 5 and s2["max_mp_mm"] > 0
    assert c2.get("/api/report.md").status_code == 200


def test_rank_deficient_network_explains_missing_datum(tmp_path):
    # one distance only: C is not determined
    _, c = _client(tmp_path, "type,from,to\ndistance,A,C\n")
    s = c.get("/api/project").json()["summary"]
    assert s["n_observations"] == 1
    assert "秩亏" in s["analysis_error"] and "方案还没有观测" not in s["analysis_error"]
