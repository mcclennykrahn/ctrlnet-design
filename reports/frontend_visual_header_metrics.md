# Dashboard header measurements

Candidate `header_metrics` improves the four desktop header measurements: 11px labels (previously 9.5px), 16px tabular values, and individually bordered groups. Compact desktop spacing and non-shrinking metric groups keep cards clear of report downloads. The existing <=1120px metric visibility rule is retained.

Chromium before/after evidence covers 1440, 1280, 1200, 1121, 1024, 390 and 320px for initial and dem-opt scenarios. Checks cover card/header containment, group overlap, metric text parity, page width and page errors. The baseline CSS is preserved and served by the capture script in before mode. Visual inspection found and resolved a compact-header overlap before final capture.

Artifacts: `/workspace/ctrlnet-v08/cn_frontend_visual_header_metrics/`. Includes screenshots, capture script, baseline CSS, source patch and validation logs. Chromium is the only browser checked; small-screen metrics retain their existing hidden state. This change makes no product maturity or acceptance claims and closes no existing functional gaps.

Validation: full pytest **1274 passed, 1 skipped, 2 xfailed**, 8 warnings in 398.51s; focused Chromium check **PASS**; dashboard, thesis and robust/GNSS browser regressions **PASS** (exit 0); independent source/screenshot review **PASS**. The sample database checksum matches the start of this run. No unrelated files are included in the commit.
