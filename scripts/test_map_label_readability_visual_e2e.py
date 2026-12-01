"""Map-label screenshot and residual/layer regression; isolated sample database."""
import os
import itertools
import subprocess
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright
from e2e_database import isolated_environment
from test_thesis_e2e import _free_port, _wait_server
from e2e_browser import chrome_executable

phase = os.environ.get("VISUAL_PHASE", "after")
out = Path(os.environ["VISUAL_ARTIFACTS"]) / phase
out.mkdir(exist_ok=True)
port = str(_free_port())
base = f"http://127.0.0.1:{port}"
server = subprocess.Popen(
    [sys.executable, "-m", "uvicorn", "ctrlnet.webmap.app:app", "--port", port, "--log-level", "error"],
    env=isolated_environment(),
)
try:
    _wait_server(base + "/api/health")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome_executable())
        for width, height in ((1440, 900), (820, 900), (390, 844), (320, 568), (740, 360)):
            page = browser.new_page(viewport={"width": width, "height": height})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(base)
            page.wait_for_function("window.ctrlnetReady === true")
            map_canvas = page.locator("#map")
            points = map_canvas.locator(".point-tooltip")
            registration = map_canvas.locator(".gcp-tooltip")
            points.first.wait_for()
            registration.first.wait_for(state="attached")
            map_canvas.screenshot(path=out / f"{width}-map.png")
            labels = map_canvas.locator(".point-tooltip:visible, .gcp-tooltip:visible").evaluate_all("""labels => labels.map(el => {
                const box = el.getBoundingClientRect();
                const map = el.closest('#map').getBoundingClientRect();
                const style = getComputedStyle(el);
                return {name: el.textContent, type: el.classList.contains('point-tooltip') ? 'point' : 'registration',
                    size: parseFloat(style.fontSize), color: style.color, background: style.backgroundColor,
                    left: box.left - map.left, right: box.right - map.left,
                    top: box.top - map.top, bottom: box.bottom - map.top,
                    width: map.width, height: map.height};
            })""")
            overlaps = [(first["name"], second["name"]) for first, second in itertools.combinations(labels, 2)
                        if min(first["right"], second["right"]) > max(first["left"], second["left"])
                        and min(first["bottom"], second["bottom"]) > max(first["top"], second["top"])]
            clipped = [label["name"] for label in labels if not (
                0 <= label["left"] < label["right"] <= label["width"]
                and 0 <= label["top"] < label["bottom"] <= label["height"])]
            print(f"{width}x{height} labels={[(label['name'], label['size']) for label in labels]} "
                  f"overlaps={overlaps} clipped={clipped}", flush=True)
            assert not errors, errors
            if phase == "after":
                assert not clipped, clipped
                # Visible default labels must neither collide nor clip.
                expected_overlaps = []
                assert overlaps == expected_overlaps, overlaps
                controls = page.request.get(base + '/api/registration/demo').json()['control_points']
                compact = width <= 350 or (width <= 1024 and height <= 650)
                expected_text = [point['label'] if compact else f"{point['label']}\nΔ {point['residual_m']:.2f} m" for point in controls]
                assert map_canvas.locator('.gcp-tooltip:visible').all_inner_texts() == ([] if compact else expected_text)
                assert registration.locator('.gcp-residual').all_text_contents() == [f"Δ {point['residual_m']:.2f} m" for point in controls]
                page.locator('#map .gcp-icon').first.focus()
                page.keyboard.press('Enter')
                popup = page.locator('.leaflet-popup-content')
                assert f"{controls[0]['residual_m']:.2f} m" in popup.inner_text()
                page.locator('.leaflet-popup-close-button').click()
                assert all(label["size"] == (12 if label["type"] == "point" else 11) for label in labels)
                assert len(points.all()) > 0 and len(registration.all()) > 0
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.locator("#lyr-points").uncheck()
                points.first.wait_for(state="detached")
                assert points.count() == 0
                page.locator("#lyr-points").check()
                assert points.count() > 0
                page.locator("#lyr-gcp").uncheck()
                registration.first.wait_for(state="detached")
                assert registration.count() == 0
                page.locator("#lyr-gcp").check()
                assert registration.count() > 0
                assert not errors, errors
            page.close()
        browser.close()
finally:
    server.terminate()
    server.wait(timeout=10)
