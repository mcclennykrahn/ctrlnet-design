"""Chromium executable for the Playwright scripts.

Order: ``CTRLNET_CHROME``; legacy ``CHROMIUM_EXECUTABLE``; the first existing of
``/opt/ungoogled-chromium/chrome``, ``/usr/bin/google-chrome``, ``/usr/bin/chromium``,
``/usr/bin/chromium-browser``; otherwise ``None`` so Playwright uses its own bundled browser
(``python -m playwright install chromium``).
"""
import os
from pathlib import Path

CANDIDATES = ("/opt/ungoogled-chromium/chrome", "/usr/bin/google-chrome", "/usr/bin/chromium",
              "/usr/bin/chromium-browser")


def chrome_executable():
    for name in ("CTRLNET_CHROME", "CHROMIUM_EXECUTABLE"):
        value = os.environ.get(name)
        if value:
            if not Path(value).exists():
                raise FileNotFoundError(f"{name}={value} does not exist")
            return value
    return next((c for c in CANDIDATES if Path(c).exists()), None)


if __name__ == "__main__":
    print(chrome_executable() or "playwright-bundled")
