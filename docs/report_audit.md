# Report / export audit

`scripts/audit_reports.py` generates the report for 12 realistic projects (demo, options, hybrid separate / joint / blunder,
GNSS with and without session covariance and joint snooping, levelling, mixed planar + levelling, repeats, empty) in every format and checks:

* Markdown / HTML structure (`tests/report_lint.py`): tables have the same number of cells in every row, a blank line before and after, no
  empty tables, no `None` / `nan` / `{}` / `-0.00` tokens, blank lines around headings, image files exist;
* all sections 1–13 present, DOCX table / heading / image counts equal the Markdown ones, PDF and DOCX→PDF (LibreOffice) have embedded CJK
  fonts, extractable Chinese text and no replacement characters; page images are written for a visual check;
* the reproduction command printed in §13 is run again and the regenerated Markdown must be identical (apart from the time stamp).

`python scripts/audit_reports.py --out /tmp/cn_audit/run [--only NAME ...]` (about 2 minutes). `tests/test_report_audit.py` runs the same cases
without PDF.

Report options that change the content are printed in §13: `--title`, `--measured on|off`, `--measured-test`, `--measured-model hybrid
--measured-zeta`, `--leveling-datum`, `--quasi-stable`, `--vce*`, `--measured-reliability-*`, `--measured-tolerance`, `--measured-repeats*`,
`--measured-joint-snooping`, `--closure-*` / GNSS / EDM options and `--confidence`. Output file names (`--basename`) and formats (`--pdf`,
`--no-docx`) do not change the content and are not printed. `--measured-test tau` together with `--measured-model hybrid` is an error
(the combined adjustment offers Baarda w only) instead of silently skipping §12.

Projects without a stand-alone planar design (levelling / GNSS / hybrid) list their points and observations from the scenario itself in
§1, §2 and the cover page; §4–§7 say that there is no planar design instead of printing empty tables.
