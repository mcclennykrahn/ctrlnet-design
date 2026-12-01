"""README quick start: examples/hybrid_utm50 builds a project and reproduces the numbers quoted in README."""
from pathlib import Path

from ctrlnet.cli import main
from ctrlnet.measured import run_measured_adjustment

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples" / "hybrid_utm50"


def test_quickstart_commands_and_readme_numbers(tmp_path, capsys):
    db = tmp_path / "demo.sqlite"
    assert main(["new", str(db), "--points", str(EX / "points.csv"), "--observations", str(EX / "observations.json"),
                 "--crs", "EPSG:32650"]) in (0, None)
    r = run_measured_adjustment(db, "base", model="hybrid", zeta="plane")
    assert r["snooping"]["removed"] == ["L34"]
    assert round(r["global_test_initial"]["statistic"], 2) == 61.23 and round(r["global_test"]["statistic"], 2) == 11.71
    assert round(r["sigma0_hat"], 3) == 0.807
    z0 = next(z for z in r["zeta"] if z["name"] == "zeta0_m")
    assert round(z0["value"], 4) == -7.9981 and round(z0["sigma"], 4) == 0.0023
    out = tmp_path / "h.dxf"
    assert main(["adjust", "--project", str(db), "--measured", "--model", "hybrid", "--zeta", "plane",
                 "--format", "dxf", "--out", str(out)]) in (0, None)
    assert out.read_text().startswith("0\nSECTION") or "SECTION" in out.read_text()[:200]
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for quoted in ("61.23", "11.71", "0.807", "−7.9981 ± 0.0023"):
        assert quoted in readme
