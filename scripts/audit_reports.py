"""Report / export audit: generate every report format for a set of realistic projects and check them.

For each case: Markdown + HTML + DOCX + PDF through the real CLI, structural lint (tests/report_lint.py), DOCX -> PDF with LibreOffice,
text extraction (Chinese present, no replacement characters), embedded CJK fonts, page counts, page PNGs for visual inspection, and the
reproduction command found in the Markdown is run again and its Markdown compared with the original.

    python scripts/audit_reports.py --out /tmp/cn_audit/run [--only NAME ...]
"""
from __future__ import annotations

import argparse
import json
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
PY = sys.executable

from report_lint import docx_summary, lint_html, lint_markdown  # noqa: E402


def _hybrid(path, **kw):
    from mixed_fixtures import build_hybrid
    build_hybrid(path, **kw)


def _mixed(kind):
    def f(path):
        from mixed_fixtures import build
        build(kind, path)
    return f


def _gnss_shift(path):
    from ctrlnet.fieldio import create_project
    from mixed_fixtures import gnss_files
    pts, obs = gnss_files()
    lines = obs.strip().split("\n")
    head = lines[0].split(",")
    ix = [head.index(k) for k in ("dx", "dy", "dz")]
    for n, ln in enumerate(lines):
        cells = ln.split(",")
        if cells[0] == "FE":
            for k, i in enumerate(ix):
                cells[i] = repr(float(cells[i]) + (0.20, -0.12, 0.15)[k])
            lines[n] = ",".join(cells)
    create_project(path, pts, observations_text="\n".join(lines) + "\n", name="GNSS 粗差（FE 偏移）", crs="LOCAL", overwrite=True)


def _gnss_cov(path):
    import numpy as np
    from ctrlnet.fieldio import import_session_covariance
    from ctrlnet.store import get_scenario
    from mixed_fixtures import build
    build("gnss", path)
    rows = {o["id"]: o for o in get_scenario(path, "base")["observations"]}

    def flat(c):
        a = np.asarray(c, dtype=float).reshape(-1)
        return np.array([[a[0], a[1], a[2]], [a[1], a[3], a[4]], [a[2], a[4], a[5]]]) if a.size == 6 else a.reshape(3, 3)
    out = []
    for a, b in (("AC", "AE"), ("BD", "BF")):
        ca, cb = flat(rows[a]["cov"]), flat(rows[b]["cov"])
        X = 0.3 * cb
        out.append({"id": f"S{a}{b}", "baselines": [a, b], "covariance": np.block([[ca, X], [X.T, cb]]).tolist()})
    import_session_covariance(path, "base", json.dumps({"sessions": out}))


def _repeats_proj(trig=False):
    def f(path):
        from ctrlnet.store import save_project
        pts = [{"name": "A", "E": 0, "N": 0, "fixed": True, "elevation_m": 100.0, "metadata": {"fixed_h": True}},
               {"name": "B", "E": 1000, "N": 0, "fixed": True, "elevation_m": 110.0, "metadata": {"fixed_h": True}},
               {"name": "C", "E": 500, "N": 800, "fixed": False, "elevation_m": 105.0, "metadata": {}}]
        obs = [
            {"id": "d1", "type": "distance", "from": "A", "to": "C", "value_m": 943.398, "a_m": 0.003, "b_ppm": 5},
            {"id": "d2", "type": "distance", "from": "C", "to": "A", "value_m": 943.402, "a_m": 0.003, "b_ppm": 5},
            {"id": "d3", "type": "distance", "from": "B", "to": "C", "value_m": 943.395, "a_m": 0.003, "b_ppm": 5},
            {"id": "l1", "type": "leveling", "from": "A", "to": "C", "value_m": 5.0021, "length_km": 1.0, "sigma_mm": 2.0},
            {"id": "l2", "type": "leveling", "from": "C", "to": "A", "value_m": -5.0030, "length_km": 1.0, "sigma_mm": 2.0},
            {"id": "l3", "type": "leveling", "from": "B", "to": "C", "value_m": -4.9988, "length_km": 1.0, "sigma_mm": 2.0}]
        if trig:
            from math import hypot
            from ctrlnet.reduction import slope_to_arc
            ph = {p["name"]: p for p in pts}
            obs = []
            for j, (a, b) in enumerate((("A", "C"), ("B", "C"))):
                D = hypot(ph[b]["E"] - ph[a]["E"], ph[b]["N"] - ph[a]["N"])
                dh = ph[b]["elevation_m"] - ph[a]["elevation_m"]
                for k, (fr, to, sg) in enumerate(((a, b, 1.0), (b, a, -1.0))):
                    S = hypot(D, dh)
                    lo, hi = 40.0, 140.0
                    fun = lambda z: slope_to_arc(S, radius_m=6371000.0, h_inst_m=ph[fr]["elevation_m"] + 1.5, zenith_deg=z, refraction_k=0.13)["dh_m"] - 1.6 + 1.5 - sg * dh
                    flo = fun(lo)
                    for _ in range(80):
                        mid = (lo + hi) / 2
                        fm = fun(mid)
                        if (fm > 0) == (flo > 0):
                            lo, flo = mid, fm
                        else:
                            hi = mid
                    z = (lo + hi) / 2 + (0.0004 if k else -0.0003)
                    obs.append({"id": f"t{j}_{k}", "type": "distance", "from": fr, "to": to, "value_m": D, "a_m": 0.003, "b_ppm": 2.0,
                                "zenith_deg": z, "hi_m": 1.5, "ht_m": 1.6, "metadata": {"reduction": {"raw_value_m": S}}})
        save_project(path, {"name": "往返 / 对向观测示例", "points": pts, "observations": obs})
    return f


def _demo(path):
    shutil.copy(ROOT / "data" / "sample" / "demo_project.sqlite", path)


def _empty(path):
    from ctrlnet.library import Library
    lib = Library(Path(path).parent / "lib")
    entry = lib.create("空工程（审计）", crs="EPSG:4547")
    shutil.copy(entry["path"], path)


TRIG_JSON = json.dumps({"mode": "mean", "families": ["distance", "leveling", "trig"], "correlation": 0.2,
                        "tolerance": {"leveling": {"grade": "4"}, "trig": {"grade": "四等"}}, "trig": {"sigma_zenith_arcsec": 2.0}})

CASES = {
    "demo_default": (_demo, [], {}),
    "demo_options": (_demo, ["--confidence", "99", "--title", "审计：中文标题 / Title <&>", "--basename", "r1", "--measured", "off"], {}),
    "hybrid_separate": (_hybrid, [], {"seed": 7}),
    "hybrid_joint": (_hybrid, ["--measured-model", "hybrid", "--measured-zeta", "plane", "--vce", "helmert", "--vce-reference", "distance",
                               "--measured-tolerance", "12mm+2ppm", "--measured-reliability-alpha", "0.01", "--measured-reliability-power", "0.9",
                               "--confidence", "90"], {"seed": 7}),
    "hybrid_blunder": (_hybrid, ["--closure-grade", "2", "--terrain", "mountain", "--leveling-standard", "gb50026-2020", "--gnss-ring-sides", "gb50026-2020",
                                 "--gnss-grade", "E", "--edition", "2009"], {"seed": 7, "blunder": ("L34", 0.030)}),
    "gnss_joint_f": (_gnss_shift, ["--measured-joint-snooping", "f"], {}),
    "gnss_cov": (_gnss_cov, ["--measured-joint-snooping", "chi2"], {}),
    "leveling": (_mixed("leveling"), [], {}),
    "mixed": (_mixed("mixed"), [], {}),
    "repeats_mean": (_repeats_proj(False), ["--measured-repeats", "mean", "--measured-repeats-config",
                                            json.dumps({"correlation": 0.3, "tolerance": {"leveling": {"grade": "4"}, "distance": {"grade": "三等"}}})], {}),
    "repeats_trig": (_repeats_proj(True), ["--measured-repeats-config", TRIG_JSON, "--edm-check", "--auto-pair"], {}),
    "empty": (_empty, [], {}),
}


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, cwd=kw.pop("cwd", ROOT), **kw)


def audit_case(name, out_root, light=False):
    """``light``: no PDF / LibreOffice / page images (used by tests/test_report_audit.py)."""
    builder, args, bkw = CASES[name]
    d = out_root / name
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    proj = d / "p.sqlite"
    builder(proj, **bkw) if bkw else builder(proj)
    basename = args[args.index("--basename") + 1] if "--basename" in args else "design_report"
    res = {"case": name, "problems": []}
    P = res["problems"]
    cp = run([PY, "-m", "ctrlnet.report", "--project", str(proj), "--out", str(d / "out"), *([] if light else ["--pdf"]), *args])
    res["rc"] = cp.returncode
    if cp.returncode != 0:
        P.append("report CLI failed: " + (cp.stderr or cp.stdout)[-400:])
        return res
    out = d / "out"
    md = (out / f"{basename}.md").read_text(encoding="utf-8")
    html = (out / f"{basename}.html").read_text(encoding="utf-8")
    P += [f"md: {p}" for p in lint_markdown(md, out)]
    P += [f"html: {p}" for p in lint_html(html, out)]
    for ext in ("docx",) if light else ("docx", "pdf"):
        if not (out / f"{basename}.{ext}").exists():
            P.append(f"missing {ext}")
    heads = re.findall(r"^## (\d+)\. ", md, flags=re.M)
    res["sections"] = heads
    if "docx" in {e for e in ("docx",) if (out / f"{basename}.docx").exists()}:
        s = docx_summary(out / f"{basename}.docx")
        n_tables_md = len(re.findall(r"^\|[-:| ]+\|$", md, flags=re.M))
        res["docx"] = {k: s[k] for k in ("tables", "images", "paragraphs")}
        if s["tables"] != n_tables_md + 1:  # + the cover / metadata table
            P.append(f"docx tables {s['tables']} != md tables {n_tables_md}")
        import importlib.util
        n_img_md = len(re.findall(r"^!\[", md, flags=re.M))
        if importlib.util.find_spec("playwright") and s["images"] != n_img_md:  # SVG figures are rasterised for Word
            P.append(f"docx images {s['images']} != md images {n_img_md}")
        md_h = len(re.findall(r"^#{1,4} ", md, flags=re.M))
        if len(s["headings"]) < md_h - 1:
            P.append(f"docx headings {len(s['headings'])} < md headings {md_h}")
        dp = None
        if not light:
            run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(out / "docx_pdf"), str(out / f"{basename}.docx")], timeout=240)
            dp = out / "docx_pdf" / f"{basename}.pdf"
            if not dp.exists():
                P.append("docx -> pdf conversion failed")
    else:
        dp = None
    for label, pdf in (("pdf", out / f"{basename}.pdf"), ("docx_pdf", dp)):
        if not pdf or not pdf.exists():
            continue
        txt = run(["pdftotext", "-layout", str(pdf), "-"]).stdout
        info = run(["pdfinfo", str(pdf)]).stdout
        pages = int(re.search(r"Pages:\s+(\d+)", info).group(1))
        fonts = run(["pdffonts", str(pdf)]).stdout
        res[label] = {"pages": pages, "cjk_font": "CJK" in fonts or "Noto" in fonts}
        if "\ufffd" in txt:
            P.append(f"{label}: replacement characters in text")
        if not re.search(r"[\u4e00-\u9fff]", txt):
            P.append(f"{label}: no Chinese text extracted")
        if not res[label]["cjk_font"]:
            P.append(f"{label}: no CJK font embedded")
        png = out / f"png_{label}"
        png.mkdir(exist_ok=True)
        run(["pdftoppm", "-r", "60", "-png", str(pdf), str(png / "p")])
    # reproduction
    m = re.search(r"```bash\n(.*?)\n```", md, flags=re.S)
    if not m:
        P.append("no reproduction command")
    else:
        cmd = m.group(1).strip()
        cmd = cmd.replace(".venv/bin/python", PY, 1).replace("--out outputs/report", f"--out {d / 'repro'}")
        if "--basename" in args:
            cmd += f" --basename {basename}"
        cmd += " --no-docx"
        rp = run(["bash", "-c", cmd])
        if rp.returncode != 0:
            P.append("reproduction command failed: " + (rp.stderr or rp.stdout)[-300:])
        else:
            md2 = (d / "repro" / f"{basename}.md").read_text(encoding="utf-8")
            norm = lambda t: re.sub(r"生成时间：[^\n]*", "", re.sub(r"\(.*?repro.*?\)", "", t)).replace(str(d / "repro"), "OUT")
            a, b = norm(md).splitlines(), norm(md2).splitlines()
            diffs = [(x, y) for x, y in zip(a, b) if x != y]
            if len(a) != len(b) or diffs:
                P.append(f"reproduction differs: {len(diffs)} differing lines, lengths {len(a)} vs {len(b)}; first: {diffs[:1]}")
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("/tmp/cn_audit/run"))
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    results = []
    for name in (a.only or list(CASES)):
        try:
            r = audit_case(name, a.out)
        except Exception as exc:  # noqa: BLE001
            import traceback
            r = {"case": name, "problems": ["audit crashed: " + traceback.format_exc()[-600:]]}
        results.append(r)
        print(f"== {name}: {len(r['problems'])} problems")
        for p in r["problems"]:
            print("   -", p[:300])
    (a.out / "summary.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    return 1 if any(r["problems"] for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
