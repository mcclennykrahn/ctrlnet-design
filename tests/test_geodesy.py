"""Neutral geodesy module: compatibility re-exports and no thesis imports in core modules."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

import ctrlnet.geodesy as geodesy
import ctrlnet.thesis as thesis

SRC = Path(__file__).resolve().parents[1] / "src" / "ctrlnet"
CORE = ["geodesy.py", "projection.py", "model.py", "design.py", "precision.py", "reliability.py", "robust.py",
        "measured.py", "fieldio.py", "store.py", "datum.py", "leveling.py", "gnss.py", "adjustment.py"]


def test_thesis_reexports_are_the_same_objects():
    for name in geodesy.__all__:
        assert getattr(thesis, name) is getattr(geodesy, name), name


@pytest.mark.parametrize("module", CORE)
def test_core_module_does_not_import_thesis(module):
    tree = ast.parse((SRC / module).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            target = (node.module or "")
            assert "thesis" not in target, f"{module} imports {target}"
        elif isinstance(node, ast.Import):
            assert not any("thesis" in a.name for a in node.names), module


def test_gauss_roundtrip_any_zone():
    for ell in ("CGCS2000", "WGS84"):
        for lat, lon, cm, width in ((34.2, 117.3, 117.0, 3), (-33.9, 151.2, 153.0, 6), (60.1, 24.9, 27.0, 6)):
            x, y = geodesy.gauss_forward(lat, lon, central_meridian=cm, ellipsoid=ell, zone_width=width)
            lat2, lon2 = geodesy.gauss_inverse(x, y, central_meridian=cm, ellipsoid=ell, zone_width=width)
            assert lat2 == pytest.approx(lat, abs=1e-9) and lon2 == pytest.approx(lon, abs=1e-9)


def test_cli_version(capsys):
    from ctrlnet import __version__
    from ctrlnet.cli import main
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0 and capsys.readouterr().out.strip() == f"ctrlnet {__version__}"


def test_version_matches_pyproject():
    import re
    from ctrlnet import __version__
    text = (SRC.parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(r'^version = "([^"]+)"', text, re.M).group(1) == __version__
