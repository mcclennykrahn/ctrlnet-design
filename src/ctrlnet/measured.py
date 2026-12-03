"""Measured-observation adjustment for SQLite projects (planar networks).

Takes the field values stored on a project's observations (``value_m`` for distances,
``value_rad``/``value_deg`` for angles, directions and azimuths), runs a Gauss-Newton least-squares
adjustment from the stored (approximate) coordinates with the project's datum, then the
chi-square global model test and iterative data snooping (Baarda w or Pope tau), and
optionally a robust IRLS estimate (Huber / IGG-III).  Engine: :mod:`ctrlnet.robust`.

Conventions
-----------
* Angle value = azimuth(station->foresight) - azimuth(station->backsight), in [0, 2*pi).
* Direction value = azimuth from station to target plus an unknown per-station
  orientation (solved), so any zero reference is fine.
* Azimuth value = grid azimuth from -> to (clockwise from north), no orientation unknown.
* A priori sigma0 = 1 (observation sigmas from the project's stochastic model).
* Global test at ``global_alpha`` (default 0.05); data snooping at ``alpha``
  (default 0.001, i.e. Baarda's |w| > 3.29).
* Coordinate standard deviations are given a priori (sigma0=1) and a posteriori
  (scaled by the estimated sigma0).
"""
from __future__ import annotations

from math import isfinite, radians
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

import numpy as np

from .exceptions import CtrlnetError
from .model import Angle, Direction, Distance
from .robust import (
    DEFAULT_ALPHA,
    ObservationDataset,
    SimulatedObservation,
    _planar_truth,
    _wrap_positive,
    data_snooping,
    global_model_test,
    robust_estimate,
)

RHO_ARCSEC = 206264.80624709636
MODE = "measured"
SUPPORTED = ("distance", "angle", "direction", "azimuth")


class MeasuredDataError(CtrlnetError, ValueError):
    """Project observations cannot be adjusted as measured data (missing/unsupported values)."""


def _value_of(row: Mapping[str, Any]) -> Optional[float]:
    kind = str(row.get("type") or row.get("kind") or "").lower()
    if kind == "distance":
        raw = row.get("value_m", row.get("value"))
        return None if raw is None else float(raw)
    if kind in ("angle", "direction", "azimuth"):
        if row.get("value_rad") is not None:
            return float(row["value_rad"])
        if row.get("value_deg") is not None:
            return radians(float(row["value_deg"]))
        return None
    return None


def build_measured_dataset(payload: Mapping[str, Any]) -> ObservationDataset:
    """Turn a store snapshot payload into an ObservationDataset carrying the measured values."""
    from .store import _build_network

    points = [
        {"name": item["id"], "E": float(item["e"]), "N": float(item["n"]),
         "fixed": item.get("role") == "fixed", "sigma_E": item.get("sigma_e"), "sigma_N": item.get("sigma_n")}
        for item in payload["points"]
    ]
    rows = [row for row in payload["observations"] if bool(row.get("enabled", True))]
    problems: List[str] = []
    for row in rows:
        kind = str(row.get("type") or row.get("kind") or "").lower()
        ident = str(row.get("id") or "?")
        if kind not in SUPPORTED:
            problems.append(f"{ident}: 观测类型 {kind!r} 暂不支持实测平差（支持 {', '.join(SUPPORTED)}）")
            continue
        value = _value_of(row)
        if value is None:
            problems.append(f"{ident}: 缺少观测值（{'value_m' if kind == 'distance' else 'value_rad/value_deg'}）")
        elif not isfinite(value) or (kind == "distance" and value <= 0.0):
            problems.append(f"{ident}: 观测值无效 {value!r}")
    if not rows:
        problems.append("方案没有启用的观测")
    if problems:
        raise MeasuredDataError("实测平差输入不完整：\n" + "\n".join(problems))

    network, enabled = _build_network(points, rows)
    records: List[SimulatedObservation] = []
    row_no = 0
    for i, (obs, row) in enumerate(zip(network.observations, enabled)):
        approx, sigma, is_angle = _planar_truth(network, obs)  # sigma from the stochastic model
        value = np.array([_value_of(row)], dtype=float)
        if is_angle:
            value = _wrap_positive(value)
        records.append(SimulatedObservation(
            index=i, observation=obs, label=str(row.get("id") or obs.label), kind=obs.kind,
            values=value, truth=np.asarray(approx, dtype=float), sigma=np.asarray(sigma, dtype=float),
            blunder=np.zeros(1), rows=(row_no,)))
        row_no += 1
    coords = {p.name: (float(p.E), float(p.N)) for p in network.points}
    return ObservationDataset(network=network, records=records, kind="planar", true_coordinates=coords,
                              metadata={"source": "measured", "noise": False})


def _datum_of(payload: Mapping[str, Any]) -> str:
    options = dict(payload.get("engine", {}).get("options") or {})
    return str(options.get("datum") or payload.get("network", {}).get("datum", {}).get("kind") or "fixed")


def _unit(obs: Any) -> tuple:
    return ("mm", 1000.0) if isinstance(obs, Distance) else ("arcsec", RHO_ARCSEC)


def robust_kwargs(params: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Validated robust tuning (k0, k1, c, scale, engine) with the literature defaults for missing entries.

    engine: irls (default of the product path — exact residual covariance, same as combined / levelling /
    3-D GNSS) or legacy (original planar implementation: prior-weight Qv, MAD scale only).
    """
    from .robust_irls import HUBER_C, IGG3_K0, IGG3_K1, SCALES

    params = dict(params or {})
    unknown = sorted(set(params) - {"k0", "k1", "c", "scale", "engine"})
    if unknown:
        raise MeasuredDataError("未知稳健参数：" + ", ".join(unknown))
    try:
        out = {"k0": float(params.get("k0") if params.get("k0") is not None else IGG3_K0),
               "k1": float(params.get("k1") if params.get("k1") is not None else IGG3_K1),
               "c": float(params.get("c") if params.get("c") is not None else HUBER_C),
               "scale": str(params.get("scale") or "prior")}
    except (TypeError, ValueError) as exc:
        raise MeasuredDataError("稳健参数 k0 / k1 / c 须为数值") from exc
    eng = str(params.get("engine") or "irls").strip().lower()
    if eng in ("old", "original"):
        eng = "legacy"
    if eng in ("new", "exact"):
        eng = "irls"
    if eng not in ("irls", "legacy"):
        raise MeasuredDataError("稳健引擎 engine 只能是 irls 或 legacy")
    out["engine"] = eng
    if not (0.0 < out["k0"] < out["k1"]):
        raise MeasuredDataError("IGG-III 要求 0 < k0 < k1（文献常用 k0 1.0–1.5，k1 2.5–8.0；默认 1.5 / 3.0）")
    if out["c"] <= 0.0:
        raise MeasuredDataError("Huber 常数 c 必须为正（默认 1.345）")
    if out["scale"] not in SCALES:
        raise MeasuredDataError("稳健尺度 scale 只能是 prior 或 mad")
    return out


def adjust_measured_payload(
    payload: Mapping[str, Any],
    *,
    test: str = "w",
    alpha: float = DEFAULT_ALPHA,
    global_alpha: float = 0.05,
    robust: Optional[str] = None,
    max_remove: Optional[int] = None,
    robust_params: Optional[Mapping[str, Any]] = None,
    leveling_datum: Any = None,
    quasi_stable: Optional[Sequence[str]] = None,
    reliability_alpha: Optional[float] = None,
    reliability_power: Optional[float] = None,
    joint_snooping: Optional[str] = None,
) -> Dict[str, Any]:
    """Run LS + global test + data snooping (+ optional robust) on a snapshot payload; JSON result.

    ``joint_snooping`` (``chi2`` | ``f``; default off) makes the 3-D GNSS component use whole-baseline snooping
    (:func:`ctrlnet.measured_networks.adjust_gnss3d_measured`); it needs 3-D GNSS baselines.

    ``robust_params``: optional ``k0``, ``k1`` (IGG-III), ``c`` (Huber), ``scale`` (``prior`` | ``mad``),
    ``engine`` (``irls`` default, exact residual covariance; ``legacy`` keeps the original planar MAD / prior-Qv
    implementation so earlier projects can be reproduced)."""
    test = str(test).lower()
    if test not in ("w", "tau"):
        raise ValueError("test 只能是 'w' 或 'tau'")
    if robust not in (None, "none", "huber", "igg3"):
        raise ValueError("robust 只能是 none/huber/igg3")
    from .store import NON_PLANAR_KINDS, _observation_kind

    enabled_rows = [r for r in payload["observations"] if bool(r.get("enabled", True))]
    extra = [k for k in NON_PLANAR_KINDS if any(_observation_kind(r) == k for r in enabled_rows)]
    if joint_snooping is not None and "gnss3d" not in extra:
        raise ValueError("整条基线联合探测（joint_snooping）只用于三维 GNSS 基线；该方案没有启用的 gnss3d 观测")
    if extra:
        return _adjust_mixed_payload(payload, extra, test=test, alpha=alpha, global_alpha=global_alpha,
                                     robust=robust, max_remove=max_remove, robust_params=robust_params,
                                     leveling_datum=leveling_datum, quasi_stable=quasi_stable,
                                     reliability_alpha=reliability_alpha, reliability_power=reliability_power,
                                     joint_snooping=joint_snooping)
    dataset = build_measured_dataset(payload)
    datum = _datum_of(payload)
    approx = dict(dataset.true_coordinates)
    snoop = data_snooping(dataset, test=test, alpha=alpha, datum=datum, approximate=approx, max_remove=max_remove)
    initial, final = snoop.initial_estimate, snoop.final_estimate
    g_initial = global_model_test(initial, alpha=global_alpha)
    g_final = global_model_test(final, alpha=global_alpha)

    first_round = snoop.rounds[0] if snoop.rounds else None
    first_stats = first_round.by_label if first_round else {}
    removed_round = {rnd.removed_label: rnd for rnd in snoop.rounds if rnd.removed_label}
    final_residual = {label: final.residuals[[j for j, l in enumerate(final.row_labels) if l == label]]
                      for label in final.active_labels}
    redundancy = np.clip(np.diag(final.Qv @ final.P), 0.0, 1.0) if final.n_rows else np.zeros(0)
    r_by_label = {label: float(redundancy[j]) for j, label in enumerate(final.row_labels)}
    w_final = final.w_by_label if test == "w" else {
        k: (v / final.sigma0_hat if final.sigma0_hat > 0 else float("inf")) for k, v in final.w_by_label.items()}
    critical = float(snoop.rounds[-1].critical_value) if snoop.rounds else float("nan")

    observations = []
    for rec in dataset.records:
        unit, scale = _unit(rec.observation)
        removed = rec.label in removed_round
        item: Dict[str, Any] = {
            "id": rec.label, "kind": rec.kind, "label": rec.observation.label,
            "value": float(rec.values[0]), "sigma": float(rec.sigma[0] * scale), "unit": unit,
            "status": "removed" if removed else "ok",
            "initial_statistic": float(first_stats.get(rec.label, float("nan"))),
        }
        if removed:
            rnd = removed_round[rec.label]
            item["removed_in_round"] = int(rnd.iteration)
            item["statistic_at_removal"] = float(rnd.max_abs_statistic)
        else:
            item["residual"] = float(final_residual[rec.label][0] * scale)
            item["statistic"] = float(w_final.get(rec.label, float("nan")))
            item["redundancy"] = r_by_label.get(rec.label)
            if isfinite(item["statistic"]) and isfinite(critical) and abs(item["statistic"]) > critical:
                item["status"] = "flagged"  # still above critical (removal limit reached)
        observations.append(item)

    from .reliability import measured_reliability_levels, merge_reliability, reliability_of_system
    try:
        ra, rp = measured_reliability_levels(reliability_alpha, reliability_power)
    except ValueError as exc:
        raise MeasuredDataError(str(exc)) from exc
    rel = reliability_of_system(
        final.A, final.Ql, final.Cx,
        labels=list(final.row_labels),
        kinds=[dataset.records[int(final.row_record_indices[i])].kind if final.row_record_indices[i] >= 0
               else "constraint" for i in range(final.n_rows)] if final.n_rows else [],
        param_names=list(final.parameter_names),
        alpha=ra, power=rp,
    )
    merge_reliability(observations, rel)

    names = list(final.parameter_names)
    sig_post = final.sigma0_hat if final.dof > 0 else 1.0
    points = []
    for p in dataset.network.points:
        E, N = final.coordinates.get(p.name, (p.E, p.N))
        row = {"name": p.name, "fixed": bool(p.fixed), "E": float(E), "N": float(N),
               "dE_mm": float((E - p.E) * 1000.0), "dN_mm": float((N - p.N) * 1000.0)}
        if f"E_{p.name}" in names and f"N_{p.name}" in names:
            ie, in_ = names.index(f"E_{p.name}"), names.index(f"N_{p.name}")
            row["sigma_E_mm_prior"] = float(np.sqrt(max(final.Cx[ie, ie], 0.0)) * 1000.0)
            row["sigma_N_mm_prior"] = float(np.sqrt(max(final.Cx[in_, in_], 0.0)) * 1000.0)
            row["sigma_E_mm"] = row["sigma_E_mm_prior"] * sig_post
            row["sigma_N_mm"] = row["sigma_N_mm_prior"] * sig_post
        points.append(row)

    # absolute and relative error ellipses (standard and 95 %); relative for every pair joined by an active observation
    from .ellipses import planar_ellipses
    from .robust import _point_ref_name
    index = {p.name: (names.index(f"E_{p.name}"), names.index(f"N_{p.name}")) for p in dataset.network.points
             if f"E_{p.name}" in names and f"N_{p.name}" in names}
    pairs = []
    for rec in dataset.records:
        if rec.label in removed_round:
            continue
        ob = rec.observation
        refs = [getattr(ob, k, None) for k in ("frm", "to", "station", "target", "backsight", "foresight")]
        if getattr(ob, "backsight", None) is not None:
            st = _point_ref_name(ob.station)
            pairs += [(st, _point_ref_name(ob.backsight)), (st, _point_ref_name(ob.foresight))]
        else:
            ends = [_point_ref_name(r) for r in refs if r is not None]
            if len(ends) == 2:
                pairs.append((ends[0], ends[1]))
    posterior = final.dof > 0
    cov = np.asarray(final.Cx, dtype=float) * (sig_post ** 2 if posterior else 1.0)
    ell = planar_ellipses([p.name for p in dataset.network.points], index, cov,
                          {p["name"]: (p["E"], p["N"]) for p in points}, pairs, dof=int(final.dof),
                          posterior=posterior, confidence=0.95)
    by_name = {e["name"]: e for e in ell["points"]}
    for row in points:
        e = by_name.get(row["name"])
        if e:
            row.update(ellipse_a_mm=e["a_mm"], ellipse_b_mm=e["b_mm"], ellipse_t_deg=e["t_deg"],
                       ellipse95_a_mm=e["a_conf_mm"], ellipse95_b_mm=e["b_conf_mm"], cov_EN_mm2=e["cov_EN_mm2"])

    def _gt(g: Any) -> Dict[str, Any]:
        return {"statistic": None if not isfinite(g.statistic) else float(g.statistic), "dof": int(g.dof),
                "critical_value": None if not isfinite(g.critical_value) else float(g.critical_value),
                "p_value": float(g.p_value), "alpha": float(g.alpha), "passed": bool(g.passed),
                "sigma0_hat": float(g.sigma0_hat)}

    result: Dict[str, Any] = {
        "mode": MODE, "engine": "ctrlnet.robust gauss-newton LS", "datum": datum,
        "n_observations": dataset.n_observations, "n_active": final.n_observations,
        "n_unknowns": int(final.rank), "dof": int(final.dof),
        "converged": bool(final.converged and initial.converged), "iterations": int(final.iterations),
        "sigma0_prior": 1.0, "sigma0_hat": float(final.sigma0_hat),
        "global_test_initial": _gt(g_initial), "global_test": _gt(g_final),
        "snooping": {"test": test, "alpha": float(alpha), "critical_value": critical,
                     "removed": list(snoop.removed_labels), "rounds": len(snoop.rounds),
                     "stopped_by_limit": bool(snoop.rounds and snoop.rounds[-1].stopped_by_limit)},
        "points": points, "observations": observations, "ellipses": ell,
        "reliability": rel,
    }
    if robust and robust != "none":
        rp = robust_kwargs(robust_params)
        rob = robust_estimate(dataset, method=robust, datum=datum, approximate=approx,
                              k0=rp["k0"], k1=rp["k1"], c=rp["c"], scale=rp["scale"], engine=rp["engine"])
        result["robust"] = _planar_robust_block(rob, snoop, rp)
    return _finite_or_none(result)


def _coord_mm(a: Mapping[str, Any], b: Mapping[str, Any]) -> Dict[str, Any]:
    """Largest planar difference (mm) between two {name: (E, N)} or {name: {E, N}} maps."""
    names = set(a) & set(b)
    mx = 0.0
    for n in names:
        va, vb = a[n], b[n]
        ea, na = (va[0], va[1]) if not isinstance(va, Mapping) else (va["E"], va["N"])
        eb, nb = (vb[0], vb[1]) if not isinstance(vb, Mapping) else (vb["E"], vb["N"])
        mx = max(mx, ((ea - eb) ** 2 + (na - nb) ** 2) ** 0.5 * 1000.0)
    return {"max_mm": mx, "n_points": len(names)}


def _planar_robust_block(rob: Any, snoop: Any, rp: Mapping[str, Any]) -> Dict[str, Any]:
    """JSON block of a planar robust result (legacy or irls), same shape as the hybrid / levelling block."""
    hist = []
    for h in (rob.robust_history or []):
        factors = h.get("factors") or {}
        item = {"iteration": int(h.get("iteration") or h.get("iteration", 0)),
                "phase": h.get("phase"), "scale": h.get("scale"),
                "max_weight_change": h.get("max_weight_change"), "max_abs_z": h.get("max_abs_z"),
                "factors": factors, "n_downweighted": h.get("n_downweighted", len(factors)),
                "n_rejected": h.get("n_rejected")}
        hist.append(item)
    engine = (rob.metadata or {}).get("engine") or rp.get("engine") or "legacy"
    scale_mode = (rob.metadata or {}).get("scale_mode") or ("mad" if engine == "legacy" else rp.get("scale") or "mad")
    ls_pts = {p: snoop.initial_estimate.coordinates[p] for p in snoop.initial_estimate.coordinates}
    baarda_pts = {p: snoop.final_estimate.coordinates[p] for p in snoop.final_estimate.coordinates}
    rob_pts = dict(rob.coordinates)
    baarda_removed = list(snoop.removed_labels)
    rejected = list(rob.outlier_labels)
    block = {
        "method": rob.method, "engine": engine, "k0": rp["k0"] if rob.method == "igg3" else None,
        "k1": rp["k1"] if rob.method == "igg3" else None,
        "c": rp["c"] if rob.method == "huber" else None, "scale_mode": scale_mode,
        "converged": bool(rob.converged), "sigma0_hat": float(rob.sigma0_hat),
        "n_iterations": len(hist), "iterations": hist,
        "outliers": rejected, "suspected": list(rob.suspected_labels),
        "rejected": rejected, "downweighted": list(rob.suspected_labels),
        "weights": {label: float(w) for label, w in zip(rob.active_labels, [] if rob.observation_weight_factors is None else rob.observation_weight_factors)},
        "points": [{"name": n, "E": float(v[0]), "N": float(v[1])} for n, v in rob.coordinates.items()],
        "fallback": (rob.metadata or {}).get("fallback"),
        "rank_protected": (rob.metadata or {}).get("rank_protected") or [],
        "comparison": {"baarda_removed": baarda_removed, "robust_rejected": rejected,
                       "only_baarda": sorted(set(baarda_removed) - set(rejected)),
                       "only_robust": sorted(set(rejected) - set(baarda_removed)),
                       "agree": set(baarda_removed) == set(rejected),
                       "robust_vs_ls": _coord_mm(rob_pts, ls_pts),
                       "robust_vs_baarda": _coord_mm(rob_pts, baarda_pts),
                       "baarda_vs_ls": _coord_mm(baarda_pts, ls_pts)},
    }
    return block


def _component_inputs(payload: Mapping[str, Any], kind: str) -> tuple:
    from .store import _observation_kind

    rows = [r for r in payload["observations"] if bool(r.get("enabled", True)) and _observation_kind(r) == kind]
    if kind == "leveling":
        points = [{"name": h["id"], "H": h.get("H"), "fixed": h.get("fixed", False),
                   "sigma_H": h.get("sigma_H")}
                  for h in payload.get("heights") or []]
        missing = [str(r.get("id")) for r in rows if r.get("value_m") is None]
        if missing:
            raise MeasuredDataError("实测平差输入不完整：\n" + "\n".join(f"{i}: 缺少高差观测值 value_m" for i in missing))
        obs = [dict(r, dh=r["value_m"]) for r in rows]
        return points, obs
    points = [dict(p, name=p["id"]) for p in payload.get("ecef") or []]
    missing = [str(r.get("id")) for r in rows if any(r.get(k) is None for k in ("dX", "dY", "dZ"))]
    if missing:
        raise MeasuredDataError("实测平差输入不完整：\n" + "\n".join(f"{i}: 缺少基线分量 dX/dY/dZ" for i in missing))
    return points, rows


def _adjust_mixed_payload(payload: Mapping[str, Any], extra: Sequence[str], *, test: str, alpha: float,
                          global_alpha: float, robust: Optional[str], max_remove: Optional[int],
                          robust_params: Optional[Mapping[str, Any]] = None,
                          leveling_datum: Any = None, quasi_stable: Optional[Sequence[str]] = None,
                          reliability_alpha: Optional[float] = None,
                          reliability_power: Optional[float] = None,
                          joint_snooping: Optional[str] = None) -> Dict[str, Any]:
    """Scenario with levelling and/or 3-D GNSS observations: each network type adjusted separately.

    Planar observations (if any) keep the planar result at the top level; the levelling / GNSS
    results are listed in ``components``. Without planar observations the top level mirrors the
    first component. The components are independent adjustments (no shared unknowns between
    network types).
    """
    from .measured_networks import MeasuredNetworkError, adjust_gnss3d_measured, adjust_leveling_measured
    from .store import NON_PLANAR_KINDS, _observation_kind

    components: List[Dict[str, Any]] = []
    rk: Dict[str, Any] = {}
    if robust and robust != "none":
        rp = robust_kwargs(robust_params)
        rk = {"robust": robust, "robust_k0": rp["k0"], "robust_k1": rp["k1"], "robust_c": rp["c"],
              "robust_scale": rp["scale"]}
    for kind in extra:
        points, rows = _component_inputs(payload, kind)
        try:
            if kind == "leveling":
                comp = adjust_leveling_measured(points, rows, test=test, alpha=alpha, global_alpha=global_alpha,
                                                max_remove=max_remove, datum=leveling_datum,
                                                quasi_stable=quasi_stable,
                                                reliability_alpha=reliability_alpha,
                                                reliability_power=reliability_power, **rk)
            else:
                comp = adjust_gnss3d_measured(points, rows, test=test, alpha=alpha, global_alpha=global_alpha,
                                              max_remove=max_remove,
                                              reliability_alpha=reliability_alpha,
                                              reliability_power=reliability_power,
                                              joint_snooping=joint_snooping, **rk)
        except MeasuredNetworkError as exc:
            raise MeasuredDataError(str(exc)) from exc
        components.append(comp)
    planar_rows = [r for r in payload["observations"] if _observation_kind(r) not in NON_PLANAR_KINDS]
    if any(bool(r.get("enabled", True)) for r in planar_rows):
        planar_payload = dict(payload, observations=planar_rows)
        for key in ("heights", "ecef"):
            planar_payload.pop(key, None)
        result = adjust_measured_payload(planar_payload, test=test, alpha=alpha, global_alpha=global_alpha,
                                         robust=robust, max_remove=max_remove, robust_params=robust_params,
                                         reliability_alpha=reliability_alpha, reliability_power=reliability_power)
        result["network_type"] = "planar"
        types = ["planar"] + list(extra)
    else:
        result = {k: v for k, v in components[0].items()}
        types = list(extra)
    result["network_types"] = types
    result["components"] = components
    return _finite_or_none(result)


def _finite_or_none(value: Any) -> Any:
    """JSON-safe: NaN/inf (e.g. undefined statistics) become null; the store rejects NaN."""
    if isinstance(value, float):
        return value if isfinite(value) else None
    if isinstance(value, dict):
        return {k: _finite_or_none(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite_or_none(v) for v in value]
    return value


# 2: whole-baseline q-dimensional test (1) plus the Studentized F test and the hybrid / design coverage (2)
JOINT_RESULT_VERSION = 2


def run_measured_adjustment(
    path: Path | str,
    scenario_id: Optional[str] = None,
    *,
    test: str = "w",
    alpha: float = DEFAULT_ALPHA,
    global_alpha: float = 0.05,
    robust: Optional[str] = None,
    force: bool = False,
    max_remove: Optional[int] = None,
    model: str = "separate",
    zeta: str = "none",
    robust_params: Optional[Mapping[str, Any]] = None,
    leveling_datum: Any = None,
    quasi_stable: Optional[Sequence[str]] = None,
    vce: Optional[str] = None,
    vce_params: Optional[Mapping[str, Any]] = None,
    reliability_alpha: Optional[float] = None,
    reliability_power: Optional[float] = None,
    joint_snooping: Optional[str] = None,
    repeats: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Adjust a project scenario's measured values; cached by input hash like design results.

    ``repeats`` (default off; the default result and cache key do not change) handles 往返 / 对向 / 重复观测
    (:mod:`ctrlnet.repeats`): ``{"mode": "individual" | "mean", "families": [...], "correlation": ρ, "tolerance": {...}, ...}``.
    The result gets a ``repeats`` block with the pairing, the difference statistics and the flags.

    ``joint_snooping`` = ``chi2`` | ``f`` (default off; the default result and cache key do not change) replaces the
    component-wise snooping of the 3-D GNSS baselines by an iterative whole-baseline test (T_q ~ χ²(q), σ0 known /
    Studentized F, σ0 unknown).  Separate model only.

    ``global_alpha`` sets the upper-tail χ² significance independently of snooping ``alpha``.

    ``max_remove`` caps automatic snooping removals per network; 0 retains all observations.
    Optional robust reweighting is independent of this cap.

    ``vce`` = ``helmert`` | ``forstner`` (hybrid model only) adds variance component estimation per observation
    group (:mod:`ctrlnet.varcomp`); ``vce_params``: ``reference`` group, ``min_redundancy``, ``tol``, ``max_iter``.

    ``model="separate"`` (default) adjusts each network type on its own; ``model="hybrid"`` runs the
    combined planar + levelling + 3-D GNSS adjustment of :mod:`ctrlnet.hybrid` with height-anomaly model
    ``zeta`` (none | given | constant | plane | grid | grid_offset; the grid ones use the grid imported
    into the project, see :func:`ctrlnet.geoidgrid.import_project_geoid`).
    """
    from .store import get_or_compute_result

    if not (np.finfo(float).eps / 2 < global_alpha < 0.5):
        raise MeasuredDataError("global_alpha 必须大于 1.11e-16 且小于 0.5")
    global_alpha = float(global_alpha)
    if max_remove is not None and (isinstance(max_remove, bool) or not isinstance(max_remove, int) or max_remove < 0):
        raise MeasuredDataError("max_remove 必须是非负整数或 None")
    if model not in ("separate", "hybrid"):
        raise MeasuredDataError("model 只能是 separate 或 hybrid")
    if joint_snooping in ("", "none", "off"):
        joint_snooping = None
    if joint_snooping is not None:
        if joint_snooping not in ("chi2", "f"):
            raise MeasuredDataError("joint_snooping 只能是 chi2 / f，或不设（关）")
        if model == "hybrid":
            raise MeasuredDataError("整条基线联合探测目前只用于分网平差（model = separate）；联合平差仍按分量 w 探测，"
                                    "q 维检验结果在其可靠性里照常给出")
        from .store import scenario_has_kind as _gnss_check
        if not _gnss_check(path, scenario_id, "gnss3d"):
            raise MeasuredDataError("整条基线联合探测只用于三维 GNSS 基线；该方案没有 gnss3d 观测")
    if robust not in (None, "none", "huber", "igg3"):
        raise MeasuredDataError("robust 只能是 none / huber / igg3")
    from .reliability import reliability_cache_fields
    try:
        rel_opts = reliability_cache_fields(reliability_alpha, reliability_power)
    except ValueError as exc:
        raise MeasuredDataError(str(exc)) from exc
    options = {"mode": MODE, "test": test, "alpha": float(alpha), "robust": robust or "none", "reliability_v": 1}
    options.update(rel_opts)
    if global_alpha != 0.05:
        options["global_alpha"] = global_alpha
    rs = _repeats_settings(repeats)
    rctx = None
    if rs is not None:  # runs without it keep their keys
        options["repeats"] = rs
        if "trig" in rs["families"]:  # raw rows are read before the cache transaction opens (and are part of its key)
            from .repeats import load_context, trig_fingerprint
            rctx = load_context(path, scenario_id)
            options["repeats_trig"] = trig_fingerprint(rctx)
    if max_remove is not None:
        options["max_remove"] = max_remove

    rp: Dict[str, Any] = {}
    if robust not in (None, "none"):  # keys of runs without robust estimation do not move
        rp = robust_kwargs(robust_params)
        if rp["engine"] == "legacy":
            # identical to the pre-irls cache key (scale was stored, engine was not)
            options.update(robust_params={k: rp[k] for k in ("k0", "k1", "c", "scale")}, robust_v=2)
        else:
            options.update(robust_params=rp, robust_v=3, robust_engine="irls")
    from .varcomp import VarCompError, vce_kwargs

    try:
        vk = vce_kwargs(vce, vce_params)
    except VarCompError as exc:
        raise MeasuredDataError(str(exc)) from exc
    if vk["method"] is not None and model != "hybrid":
        raise MeasuredDataError("方差分量估计只用于联合平差（model = hybrid）；分网平差各网独立，没有跨观测类型的随机模型")
    if model == "hybrid":
        options.update(model="hybrid", zeta=zeta, ellipses=2)
        from .store import scenario_has_kind as _has_kind
        if _has_kind(path, scenario_id, "gnss3d"):
            options["joint_v"] = JOINT_RESULT_VERSION
        # only non-default levelling datums enter the cache key (same rule as the separate model)
        if leveling_datum not in (None, "", "auto", "fixed"):
            options["leveling_datum"] = str(leveling_datum)
        if quasi_stable:
            options["quasi_stable"] = [str(n) for n in quasi_stable]
        if vk["method"] is not None:  # keys of runs without VCE do not move
            options.update(vce={k: v for k, v in vk.items()}, vce_v=1)
        return get_or_compute_result(path, scenario_id, options=options, force=force,
                                     compute=_wrap_repeats(lambda payload: adjust_hybrid_payload(payload, zeta=zeta, test=test,
                                                                                   alpha=alpha, global_alpha=global_alpha,
                                                                                   robust=robust, max_remove=max_remove,
                                                                                   robust_params=rp or None,
                                                                                   vce=vce, vce_params=vce_params,
                                                                                   leveling_datum=leveling_datum,
                                                                                   quasi_stable=quasi_stable,
                                                                                   reliability_alpha=reliability_alpha,
                                                                                   reliability_power=reliability_power), rs, rctx))
    options["ellipses"] = 2  # results without (GNSS) error ellipses (older cache entries) are recomputed
    from .store import scenario_has_kind
    if scenario_has_kind(path, scenario_id, "gnss3d"):
        options["joint_v"] = JOINT_RESULT_VERSION  # GNSS results gained the q-dimensional test; other keys do not move
    if joint_snooping is not None:  # runs without it keep their keys
        options["joint_snooping"] = joint_snooping
    # Only non-default levelling datums enter the cache key, so historical fixed-datum results stay valid.
    if leveling_datum not in (None, "", "auto", "fixed"):
        options["leveling_datum"] = str(leveling_datum)
    if quasi_stable:
        options["quasi_stable"] = [str(n) for n in quasi_stable]
    return get_or_compute_result(
        path, scenario_id, options=options, force=force,
        compute=_wrap_repeats(lambda payload: adjust_measured_payload(payload, test=test, alpha=alpha,
                                                        global_alpha=global_alpha, robust=robust, max_remove=max_remove,
                                                        robust_params=rp or None,
                                                        leveling_datum=leveling_datum, quasi_stable=quasi_stable,
                                                        reliability_alpha=reliability_alpha,
                                                        reliability_power=reliability_power,
                                                        joint_snooping=joint_snooping), rs, rctx),
    )


def _repeats_settings(repeats: Optional[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    from .repeats import RepeatsError, normalize_settings
    try:
        return normalize_settings(repeats)
    except RepeatsError as exc:
        raise MeasuredDataError(str(exc)) from exc


def _wrap_repeats(compute, rs: Optional[Mapping[str, Any]], context: Any):
    """``compute(payload)`` with the repeated observations handled first (identity without settings)."""
    if rs is None:
        return compute

    def run(payload: Mapping[str, Any]) -> Dict[str, Any]:
        from .repeats import RepeatsError, apply
        try:
            payload2, report = apply(payload, rs, context=context)
        except RepeatsError as exc:
            raise MeasuredDataError(str(exc)) from exc
        result = compute(payload2)
        result["repeats"] = report
        return result
    return run


def run_hybrid_design(path, scenario_id: Optional[str] = None, *, zeta: str = "none", confidence: float = 0.95,
                      force: bool = False, leveling_datum: Any = None,
                      quasi_stable: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """A-priori precision / reliability of the combined system (:func:`ctrlnet.hybrid.design_hybrid`), cached
    by input hash like the other results. Observed values are not needed."""
    from .store import get_or_compute_result

    options = {"mode": "design-hybrid", "zeta": zeta, "confidence": float(confidence), "ellipses": 1,
               "reliability_v": 1}
    from .store import scenario_has_kind
    if scenario_has_kind(path, scenario_id, "gnss3d"):
        options["joint_v"] = JOINT_RESULT_VERSION
    if leveling_datum not in (None, "", "auto", "fixed"):
        options["leveling_datum"] = str(leveling_datum)
    if quasi_stable:
        options["quasi_stable"] = [str(n) for n in quasi_stable]

    def compute(payload):
        from .hybrid import HybridError, design_hybrid, hybrid_inputs_from_payload

        points, rows, crs = hybrid_inputs_from_payload(payload)
        try:
            return _finite_or_none(design_hybrid(points, rows, crs=crs, zeta=zeta, confidence=confidence,
                                                 geoid=_payload_geoid(payload, zeta),
                                                 leveling_datum=leveling_datum, quasi_stable=quasi_stable))
        except HybridError as exc:
            raise MeasuredDataError(str(exc)) from exc

    return get_or_compute_result(path, scenario_id, options=options, force=force, compute=compute)


def adjust_hybrid_payload(payload: Mapping[str, Any], *, zeta: str = "none", test: str = "w",
                          alpha: float = DEFAULT_ALPHA, global_alpha: float = 0.05,
                          robust: Optional[str] = None,
                          robust_params: Optional[Mapping[str, Any]] = None, vce: Optional[str] = None,
                          vce_params: Optional[Mapping[str, Any]] = None, max_remove: Optional[int] = None,
                          leveling_datum: Any = None,
                          quasi_stable: Optional[Sequence[str]] = None,
                          reliability_alpha: Optional[float] = None,
                          reliability_power: Optional[float] = None) -> Dict[str, Any]:
    """Combined adjustment of a snapshot payload (:func:`ctrlnet.hybrid.adjust_hybrid`)."""
    from .hybrid import HybridError, adjust_hybrid, hybrid_inputs_from_payload

    points, rows, crs = hybrid_inputs_from_payload(payload)
    rk: Dict[str, Any] = {}
    if robust not in (None, "none"):
        rp = robust_kwargs(robust_params)
        rk = {"robust": robust, "robust_k0": rp["k0"], "robust_k1": rp["k1"], "robust_c": rp["c"],
              "robust_scale": rp["scale"]}
    try:
        result = adjust_hybrid(points, rows, crs=crs, zeta=zeta, test=test, alpha=alpha,
                               global_alpha=global_alpha, max_remove=max_remove,
                               geoid=_payload_geoid(payload, zeta), vce=vce, vce_params=vce_params,
                               leveling_datum=leveling_datum, quasi_stable=quasi_stable,
                               reliability_alpha=reliability_alpha, reliability_power=reliability_power, **rk)
    except HybridError as exc:
        raise MeasuredDataError(str(exc)) from exc
    return _finite_or_none(result)


def _payload_geoid(payload: Mapping[str, Any], zeta: str):
    """The snapshot's imported zeta grid, decoded only for the grid models."""
    if zeta not in ("grid", "grid_offset"):
        return None
    from .geoidgrid import GeoidGridError, geoid_from_payload

    try:
        return geoid_from_payload(payload)
    except (GeoidGridError, KeyError, ValueError) as exc:
        raise MeasuredDataError(f"工程中保存的高程异常格网无法读取：{exc}") from exc


def _fmt(value: Any, digits: int = 2) -> str:
    if value is None:
        return "—"
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value)
    return "—" if not isfinite(v) else f"{v:.{digits}f}"


def measured_report_markdown(result: Mapping[str, Any], title: str = "实测平差报告") -> str:
    """Markdown report; appends the relative-ellipse tolerance verdict when one was applied
    (:func:`ctrlnet.ellipses.apply_result_tolerance`)."""
    text = _measured_report_markdown(result, title)
    sets = [("", result.get("ellipses"))] + [(str(c.get("network_type")), c.get("ellipses"))
                                             for c in result.get("components") or []]
    lines, seen = [], set()
    for net, ell in sets:
        tol = (ell or {}).get("tolerance")
        if not tol or id(ell) in seen:
            continue
        seen.add(id(ell))
        n = int(tol.get("n_checked", len(ell.get("relative") or [])))
        failed = tol.get("failed") or []
        lines.append(f"- {net + '：' if net else ''}{tol['c_mm']:g} mm + {tol['ppm']:g} ppm，"
                     f"{int(round(ell['confidence'] * 100))}% 相对椭圆长半轴检核 {n} 条，"
                     + ("全部通过" if not failed else f"超限 {len(failed)} 条：{'、'.join(failed)}"))
    if lines:
        text = text.rstrip() + "\n\n## 相对精度限差检核\n\n" + "\n".join(lines) + "\n"
    if result.get("repeats"):
        from .repeats import repeats_markdown
        text = text.rstrip() + "\n\n" + "\n".join(repeats_markdown(result["repeats"], "##")) + "\n"
    return text


def _measured_report_markdown(result: Mapping[str, Any], title: str = "实测平差报告") -> str:
    """Plain Markdown report of a measured adjustment result (inputs, statistics, blunders, coordinates).

    Results with levelling / 3-D GNSS ``components`` get the planar part (if any) under its own heading
    followed by one section per component.
    """
    if result.get("network_type") == "hybrid":
        from .hybrid import hybrid_report_markdown
        return hybrid_report_markdown(result)
    components = list(result.get("components") or [])
    if not components:
        return _planar_report_markdown(result, title)
    from .measured_networks import component_markdown
    labels = {"leveling": "水准网（高程）", "gnss3d": "GNSS 三维网"}
    types = list(result.get("network_types") or [])
    lines = [f"# {title}", "", "- 网型：" + " + ".join({"planar": "平面网", **labels}.get(t, t) for t in types)]
    for note in result.get("notes") or []:
        lines.append(f"- {note}")
    lines.append("")
    if "planar" in types:
        planar = _planar_report_markdown(result, title).splitlines()
        lines += ["## 平面网", ""] + [("#" + ln if ln.startswith("## ") else ln) for ln in planar[2:]]
    for comp in components:
        lines += ["", f"## {labels.get(comp.get('network_type'), comp.get('network_type'))}", ""]
        lines += component_markdown(comp, "###")
    return "\n".join(lines).rstrip() + "\n"


def _planar_report_markdown(result: Mapping[str, Any], title: str) -> str:
    g0, g = result["global_test_initial"], result["global_test"]
    sn = result["snooping"]
    lines = [f"# {title}", "",
             f"- 引擎：{result['engine']}；基准：{result['datum']}；收敛：{'是' if result['converged'] else '否'}（{result['iterations']} 次迭代）",
             f"- 观测 {result['n_observations']}（参与 {result['n_active']}），未知数 {result['n_unknowns']}，多余观测 {result['dof']}",
             f"- 先验 σ0 = 1，验后 σ̂0 = {_fmt(result['sigma0_hat'], 3)}", "",
             "## 整体检验（χ²）", "", f"- α = {g['alpha']}", "",
             "| 阶段 | 统计量 | 自由度 | 临界值 | p | 结论 |", "|---|---|---|---|---|---|",
             f"| 剔除前 | {_fmt(g0['statistic'])} | {g0['dof']} | {_fmt(g0['critical_value'])} | {_fmt(g0['p_value'], 4)} | {'通过' if g0['passed'] else '拒绝'} |",
             f"| 最终 | {_fmt(g['statistic'])} | {g['dof']} | {_fmt(g['critical_value'])} | {_fmt(g['p_value'], 4)} | {'通过' if g['passed'] else '拒绝'} |",
             "", f"## 粗差探测（{'Baarda w' if sn['test'] == 'w' else 'Pope τ'}，α={sn['alpha']}，临界值 {_fmt(sn['critical_value'])}）", ""]
    lines.append("剔除：" + (", ".join(sn["removed"]) if sn["removed"] else "无") + ("（达到剔除上限）" if sn["stopped_by_limit"] else ""))
    lines += ["", "## 观测残差", "", "| 观测 | 类型 | 观测值 | σ | 残差 | 统计量 | r | 状态 |", "|---|---|---|---|---|---|---|---|"]
    for o in result["observations"]:
        value = _fmt(o["value"], 4) if o["unit"] == "mm" else _fmt(o["value"] * 180 / 3.141592653589793, 6) + "°"
        stat = o.get("statistic", o.get("statistic_at_removal"))
        lines.append(f"| {o['id']} | {o['kind']} | {value} | {_fmt(o['sigma'])} {o['unit']} | {_fmt(o.get('residual'))} | "
                     f"{_fmt(stat)} | {_fmt(o.get('redundancy'), 3)} | {o['status']} |")
    if result.get("reliability"):
        from .reliability import reliability_markdown
        lines += [""] + reliability_markdown(result["reliability"], "##")
    lines += ["", "## 平差坐标", "", "| 点 | 固定 | E (m) | N (m) | ΔE (mm) | ΔN (mm) | σE (mm) | σN (mm) |", "|---|---|---|---|---|---|---|---|"]
    for p in result["points"]:
        lines.append(f"| {p['name']} | {'是' if p['fixed'] else ''} | {p['E']:.4f} | {p['N']:.4f} | {_fmt(p['dE_mm'])} | {_fmt(p['dN_mm'])} | "
                     f"{_fmt(p.get('sigma_E_mm'))} | {_fmt(p.get('sigma_N_mm'))} |")
    if result.get("robust"):
        from .robust_irls import robust_markdown
        rb = result["robust"]
        lines += [""] + robust_markdown(rb, "##")
        lines += [f"淘汰：{', '.join(rb['outliers']) or '无'}；可疑：{', '.join(rb['suspected']) or '无'}；σ̂0 = {_fmt(rb['sigma0_hat'], 3)}"]
    if result["dof"] > 0 and result["sigma0_hat"] < 1e-6:
        lines += ["", "> 注意：残差≈0，观测值与工程坐标完全一致，可能是由坐标反算的设计值而非外业实测值。"]
    lines += ["", "ΔE/ΔN = 平差坐标 − 工程中存储的近似坐标；σ 为验后（乘 σ̂0）。"]
    return "\n".join(lines) + "\n"
