"""Refresh data/sample/demo_project.sqlite so serving it writes nothing (see ctrlnet.webmap.sample_cache)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ctrlnet.webmap.sample_cache import refresh_sample  # noqa: E402

if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "sample" / "demo_project.sqlite"
    print(json.dumps(refresh_sample(target), ensure_ascii=False, indent=2))
