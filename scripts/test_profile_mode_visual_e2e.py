"""Capture dashboard profile status across viewports and real mode changes."""
import os
from pathlib import Path
import subprocess
import sys

from playwright.sync_api import sync_playwright

from e2e_database import isolated_environment
from test_thesis_e2e import _free_port, _wait_server
from e2e_browser import chrome_executable


def capture(page, output, width, state, expected, phase):
    status = page.locator("#profile-mode")
    assert status.inner_text() == expected
    header = page.locator(".profile-head")
    header.screenshot(path=output / f"{width}-{state}.png")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert header.evaluate("el => el.scrollWidth <= el.clientWidth")
    if phase == "after":
        assert status.evaluate("el => parseFloat(getComputedStyle(el).fontSize)") >= 12
        assert status.evaluate("el => el.scrollWidth <= el.clientWidth")


def main():
    phase = os.environ.get("VISUAL_PHASE", "after")
    output = Path(os.environ["VISUAL_ARTIFACTS"]) / phase
    output.mkdir(parents=True, exist_ok=True)
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "ctrlnet.webmap.app:app",
         "--port", str(port), "--log-level", "error"],
        env=isolated_environment(),
    )
    try:
        _wait_server(base + "/api/health")
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path=chrome_executable(), args=["--no-sandbox"]
            )
            for width in (1440, 1024, 390, 320):
                page = browser.new_page(viewport={"width": width, "height": 1000})
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(base, wait_until="networkidle")
                page.wait_for_function("window.ctrlnetReady === true")
                capture(page, output, width, "idle", "点击两点", phase)
                page.evaluate("window.ctrlnetApp.showProfile('P1','P6')")
                page.locator("#profile-chart > svg").wait_for()
                capture(page, output, width, "drawn", "已绘制", phase)
                basemap = page.locator("#dashboard-basemap")
                basemap.select_option("warped-dem")
                page.wait_for_function("window.ctrlnetXYZ && window.ctrlnetXYZ.data")
                capture(page, output, width, "reprojected", "XYZ 点击两点采样原 DEM", phase)
                basemap.select_option("offline")
                assert page.locator("#profile-mode").inner_text() == "点击两点"
                assert not errors, errors
                page.close()
            browser.close()
        print(f"PASS {phase}: four Chromium widths, profile calculation and basemap switch")
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    main()
