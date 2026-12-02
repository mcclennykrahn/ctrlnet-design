"""GNSS layout checks: independent baselines, redundancy, session counts (GB/T 18314 / GB 50026)."""
from __future__ import annotations

import pytest
from ctrlnet.closures import ClosureError, closures_markdown, gnss_closures, network_layout, normalize_closure_options


def _pts(*names):
    return [{"name": n} for n in names]


def _baselines(pairs, session=None, hours=None):
    rows = []
    for i, (a, b) in enumerate(pairs):
        row = {"id": f"B{i+1}", "from": a, "to": b, "dX": 1000.0, "dY": 0.0, "dZ": 0.0}
        if session is not None:
            row["session"] = session[i] if isinstance(session, (list, tuple)) else session
        if hours is not None:
            # start/end as hours from a common origin so duration is `hours[i]`
            h = hours[i] if isinstance(hours, (list, tuple)) else hours
            row["start"] = "2024-01-01T00:00:00"
            row["end"] = f"2024-01-01T{int(h):02d}:{int(round((h % 1)*60)):02d}:00"
        rows.append(row)
    return rows


def test_independent_counts_without_sessions_treat_every_baseline_as_independent():
    # 4 points, 5 baselines, no session: J独 = 5, J必 = 3, J多 = 2, ratio 5/3
    ly = network_layout(_baselines([("A", "B"), ("B", "C"), ("C", "D"), ("A", "C"), ("A", "D")]))
    assert (ly["n_points"], ly["n_baselines"], ly["n_independent"], ly["n_necessary"], ly["n_redundant"]) == (4, 5, 5, 3, 2)
    assert ly["ratio"] == pytest.approx(5 / 3)
    assert ly["labelled"] is False and ly["sessions_ok"] is None
    assert ly["ratio_ok"] is True  # 5/3 > 1.5
    assert {p["name"]: p["n_indep"] for p in ly["points"]} == {"A": 3, "B": 2, "C": 3, "D": 2}


def test_session_spanning_forest_counts_textbook_three_receivers():
    # 3 sessions × 3 receivers on 4 points: each session contributes 2 independent baselines
    # J独 = 6, J必 = 3, J多 = 3; A occupied 3 times, others twice (reoccupy 4/4)
    pairs = [("A", "B"), ("B", "C"), ("A", "C"),
             ("A", "B"), ("B", "D"), ("A", "D"),
             ("A", "C"), ("C", "D"), ("A", "D")]
    sess = ["T1", "T1", "T1", "T2", "T2", "T2", "T3", "T3", "T3"]
    ly = gnss_closures(_pts("A", "B", "C", "D"), _baselines(pairs, sess),
                       a_mm=5, b_ppm=0, gnss_grade="D", edition="2009")["layout"]
    assert (ly["n_independent"], ly["n_necessary"], ly["n_redundant"], ly["ratio"]) == (6, 3, 3, 2.0)
    assert ly["ratio_ok"] is True
    by = {p["name"]: p for p in ly["points"]}
    assert by["A"]["n_sessions"] == 3 and by["D"]["n_indep"] == 2
    assert ly["n_reoccupied"] == 4 and ly["sessions_ok"] is True  # D-grade 1.6 + 60% reoccupy


def test_gb50026_ratio_is_a_warning_not_a_hard_failure():
    # tree: 3 points, 2 independent baselines, ratio 1.0 < 1.5
    r = gnss_closures(_pts("A", "B", "C"), _baselines([("A", "B"), ("B", "C")]), a_mm=5, b_ppm=0)
    ly = r["layout"]
    assert ly["ratio"] == pytest.approx(1.0) and ly["ratio_ok"] is False
    assert ly["n_warnings"] >= 1 and r["n_failed"] == 0
    # 0 disables the check
    ly0 = network_layout(_baselines([("A", "B"), ("B", "C")]), min_indep_ratio=0)
    assert ly0["ratio_ok"] is None and ly0["n_warnings"] == 0


def test_min_indep_per_point_is_teaching_only_unless_set():
    pairs = [("A", "B"), ("B", "C"), ("A", "C"),
             ("A", "B"), ("B", "D"), ("A", "D"),
             ("A", "C"), ("C", "D"), ("A", "D")]
    sess = ["T1"] * 3 + ["T2"] * 3 + ["T3"] * 3
    rows = _baselines(pairs, sess)
    ly = gnss_closures(_pts("A", "B", "C", "D"), rows, a_mm=5, b_ppm=0)["layout"]
    assert ly["min_indep_per_point"] is None and ly["n_below_degree"] == 0
    ly3 = gnss_closures(_pts("A", "B", "C", "D"), rows, a_mm=5, b_ppm=0, min_indep_per_point=3)["layout"]
    assert ly3["n_below_degree"] == 1 and ly3["n_warnings"] >= 1
    md = closures_markdown(gnss_closures(_pts("A", "B", "C", "D"), rows, a_mm=5, b_ppm=0, min_indep_per_point=3))
    assert "布网" in md and "教材" in "".join(ly3["notes"])


def test_table5_2009_reoccupy_rule_and_2024_does_not_apply_defaults():
    # 5 points, 3 sessions of A+B+C, A+B+D, A+B+E: E occupied once; 3/5 = 60% occupied twice? 
    # A,B twice+, C,D,E once → reoccupy 2/5 = 0.4 < 0.6
    pairs = [("A", "B"), ("B", "C"), ("A", "C"),
             ("A", "B"), ("B", "D"), ("A", "D"),
             ("A", "B"), ("B", "E"), ("A", "E")]
    sess = ["T1"] * 3 + ["T2"] * 3 + ["T3"] * 3
    rows = _baselines(pairs, sess, hours=1.0)
    ly09 = gnss_closures(_pts("A", "B", "C", "D", "E"), rows, a_mm=5, b_ppm=0, gnss_grade="D", edition="2009")["layout"]
    assert ly09["min_sessions"] == 1.6
    assert ly09["sessions_ok"] is False  # every station ≥1, but reoccupy 2/5 < 60%
    ly24 = gnss_closures(_pts("A", "B", "C", "D", "E"), rows, a_mm=5, b_ppm=0, gnss_grade="D", edition="2024")["layout"]
    assert ly24["min_sessions"] is None and ly24["sessions_ok"] is None
    # custom override applies under 2024
    lyc = gnss_closures(_pts("A", "B", "C", "D", "E"), rows, a_mm=5, b_ppm=0,
                        gnss_grade="D", edition="2024", min_sessions=2)["layout"]
    assert lyc["sessions_ok"] is False and lyc["n_warnings"] >= 1
    notes = " ".join(ly09["notes"])
    assert "2009" in notes and "未打开" in notes or "转录" in notes or "公开" in notes


def test_normalize_layout_keys_and_custom_hours():
    opts = normalize_closure_options({"min_indep_per_point": 3, "min_indep_ratio": 1.5,
                                      "min_sessions": 2, "min_session_hours": 4})
    assert opts["min_indep_per_point"] == 3 and opts["min_session_hours"] == 4.0
    with pytest.raises(ClosureError):
        normalize_closure_options({"min_indep_ratio": -1})
