"""中性编辑器的重复 / 往返观测（设计阶段）；论文模式不受影响。"""
from __future__ import annotations

from math import sqrt

import pytest

from test_netgrades_verified import build_square, product  # noqa: F401  (fixture)


def _lines(client, prefix="/api/editor"):
    return [line["id"] for line in client.get(f"{prefix}/state").json()["lines"]]


def test_neutral_repeats_scale_edge_sigma_and_improve_precision(product):
    build_square(product, grade="二级")
    base = product.post("/api/editor/calculate").json()
    assert "repeats" not in base and "repeats" not in product.get("/api/editor/state").json()["network"]
    ids = _lines(product)
    state = product.post("/api/editor/network", json={"repeats": {ids[0]: {"n": 2, "correlation": 0.0}}}).json()
    assert state["network"]["repeats"] == {ids[0]: {"n": 2, "correlation": 0.0}}
    r0 = product.post("/api/editor/calculate").json()
    assert r0["repeats"]["lines"][0]["line"] == ids[0]
    assert r0["repeats"]["lines"][0]["sigma_factor"] == pytest.approx(sqrt(0.5), abs=1e-6)  # n=2, ρ=0: σ/√2
    assert r0["n_observations"] == base["n_observations"]  # an averaged observation is still one observation
    all_two = {i: {"n": 2, "correlation": 0.0} for i in ids}
    product.post("/api/editor/network", json={"repeats": all_two})
    r_all = product.post("/api/editor/calculate").json()
    assert r_all["mp_mm"] < r0["mp_mm"] <= base["mp_mm"]  # the distance part improves, the angle part is unchanged
    product.post("/api/editor/network", json={"repeats": {i: {"n": 2, "correlation": 0.9} for i in ids}})
    r_rho = product.post("/api/editor/calculate").json()
    assert r_all["mp_mm"] < r_rho["mp_mm"] < base["mp_mm"]  # correlated repeats average away less
    product.post("/api/editor/network", json={"repeats": {i: {"n": 1} for i in ids}})  # n = 1 clears
    assert "repeats" not in product.get("/api/editor/state").json()["network"]
    again = product.post("/api/editor/calculate").json()
    assert again["mp_mm"] == base["mp_mm"] and "repeats" not in again


@pytest.mark.parametrize("bad", [{"nope": {"n": 2}}, "x", {"L": {"n": 0}}, {"L": {"n": 2, "correlation": 1.0}}, {"L": {"n": 2, "correlation": -0.1}}])
def test_neutral_repeats_validation(product, bad):
    build_square(product, grade="二级")
    first = _lines(product)[0]
    if isinstance(bad, dict) and "L" in bad:
        bad = {first: bad["L"]}
    before = product.get("/api/editor/state").json()
    resp = product.post("/api/editor/network", json={"repeats": bad})
    assert resp.status_code == 400
    assert product.get("/api/editor/state").json()["network"].get("repeats") == before["network"].get("repeats")


def test_neutral_repeats_dropped_with_the_line(product):
    build_square(product, grade="二级")
    last = _lines(product)[-1]
    product.post("/api/editor/network", json={"repeats": {last: {"n": 3, "correlation": 0.2}}})
    assert product.get("/api/editor/state").json()["network"]["repeats"] == {last: {"n": 3, "correlation": 0.2}}
    assert product.delete(f"/api/editor/lines/{last}").status_code == 200
    assert "repeats" not in product.get("/api/editor/state").json()["network"]


def test_thesis_mode_is_unchanged(product):
    build_square(product, prefix="/api/thesis", grade="二级")
    before = product.post("/api/thesis/calculate").json()
    ids = _lines(product, "/api/thesis")
    resp = product.post("/api/thesis/network", json={"repeats": {ids[0]: {"n": 2, "correlation": 0.0}}})
    assert resp.status_code == 404
    assert "repeats" not in product.get("/api/thesis/state").json()["network"]
    after = product.post("/api/thesis/calculate").json()
    assert after == before and "repeats" not in after
