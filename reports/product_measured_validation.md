# Product slice: textbook validation of measured adjustment + Pope τ fix

Date: 2026-11-30 (UTC-8). Branch base: 3bbcac2.

## What changed
- New observation type `Azimuth(frm, to, sigma_arcsec)` (kind `azimuth`): model, design matrix
  (`_direction_gradient`, no orientation column), `robust._planar_truth`, store normalisation and
  `observation_to_model`, measured-adjustment values, reliability/report units and labels, export in
  `ctrlnet.__init__`.
- `robust.tau_critical(r, α)`: Pope τ critical value `t·√r/√(r−1+t²)`, t = t_{1−α/2, r−1};
  `data_snooping(test='tau')` uses it (previously the Student-t quantile t_{1−α/2, r}).
- `data/reference/ghilani_example_16_2.json`: input and published results of Ghilani & Wolf,
  *Adjustment Computations*, 4th ed. (2006), Example 16.2 (pp. 292–300, Fig. 25.2 p. 494) and
  Fig. 25.3 (p. 495), transcribed from the book.
- `tests/test_textbook_ghilani.py` (5 tests), 2 new tests in `tests/test_robust.py`, updated tau
  test in `tests/test_measured.py`; docs and README updated.

## Reproduced numbers (ctrlnet vs. published)
- Full adjustment: dof 13 vs 13; reference variance 2.1959 vs 2.20; QTR residual 18.52″ vs 18.52″;
  all 6 distance residuals within 0.00006 ft and 12 angle residuals within 0.006″ of the book.
- Data snooping (Baarda w, α 0.001): removes QTR only (initial |w| 5.20). Pope τ: removes QTR only
  (τ 3.51 > τc 2.81); the old critical value 4.22 would have missed it.
- After removal: dof 12 vs 12; reference variance 0.1243 vs 0.1243; R/S/T coordinates, a posteriori
  Sx/Sy, 17 residuals, 17 redundancy numbers and 17 standardised residuals all within the
  published rounding.
- `chi2_critical` reproduces the book's two-tailed χ² bounds (3.57/29.82 at 99 %, 13 dof;
  4.40/23.34 at 95 %, 12 dof).

## Honest differences / limits
- Iterations: ctrlnet 3, book 2 (different convergence criterion).
- Global test: ctrlnet uses a one-sided upper χ² test at α 0.05 (full adjustment rejected, readjustment
  passes); the book uses two-tailed bounds (full passes at 99 %, readjustment "fails" as too small).
- Residual sign: book adjusted − observed, ctrlnet observed − adjusted (tests flip the sign).
- One textbook example only; no levelling / GNSS measured validation yet. Tau α is per test, no
  Bonferroni correction.
- The tau change makes the test more sensitive: at α 0.01 the synthetic set now also flags a clean
  angle (a18) — the tau test now uses the default α 0.001.

## Self-review / re-review
- Azimuth gradient: dα/dE_to = dN/s², dα/dN_to = −dE/s² — same as a direction row without ω; verified
  by the textbook match (azimuth residual ≈ 0, redundancy 0 as in Fig. 25.3).
- Store: azimuth rows keep `value_deg`/`value_rad`; `from`/`to` with `station`/`target` aliases;
  design-mode result computes on a project containing an azimuth.
- Wrap: azimuth truth wrapped to [0, 2π) like angles; measured values wrapped the same way.
- Re-checked every number in the reference JSON against the extracted book text (pp. 293, 299–300,
  494–495), including the angle redundancy and standardised-residual columns.
- tau_critical returns inf for r < 2 (τ undefined), so no removals there; documented.
