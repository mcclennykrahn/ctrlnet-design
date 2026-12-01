# Measured adjustment (field observations)

`ctrlnet` can now adjust the **observed values** stored in a project scenario, not only
compute design (a priori) precision.

Inputs per enabled observation: distance `value_m` (m); angle `value_deg` or `value_rad`
(azimuth to foresight minus azimuth to backsight, 0–360°); direction `value_deg`/`value_rad`
(an orientation unknown per station is solved). Point coordinates in the project are used
as fixed coordinates (role `fixed`) and as approximate coordinates for the unknown points.
Observation sigmas come from the project's stochastic model (distance a + b·ppm, angle/direction
arcsec). GNSS baselines and coordinate constraints are not yet supported in this mode and are
reported as errors, as are missing or invalid values (all problems are listed at once).

Pipeline (engine `ctrlnet.robust`): Gauss-Newton least squares from the stored coordinates
-> chi-square global test (alpha 0.05) -> iterative data snooping, Baarda w (default,
alpha 0.001, |w| > 3.29) or Pope tau -> final re-adjustment; optional robust IRLS
(IGG-III or Huber) reported alongside. Output: adjusted coordinates, shift from the input
coordinates, a priori and a posteriori standard deviations, residuals (mm / arcsec),
test statistics, redundancy numbers r_i, removed/flagged observations. Results are cached
in the project database by input hash, like design results.

```bash
ctrlnet adjust --project proj.sqlite --scenario base --measured            # JSON
ctrlnet adjust --project proj.sqlite --measured --format md --out r.md      # Markdown report
ctrlnet adjust --project proj.sqlite --measured --test tau --alpha 0.01 --robust igg3
```

Web: dashboard panel **实测平差 · 粗差探测**, API `GET /api/adjust/measured?scenario=&test=w|tau&robust=none|huber|igg3&alpha=&format=json|md`.

Validation so far is synthetic only (`tests/test_measured.py`: simulated noisy observations
with an 80 mm blunder, approximate coordinates 0.5 m off; the blunder is removed, the final
global test passes, coordinates recover within 10 mm). No published textbook dataset has
been reproduced yet. Note: the engine's tau critical value is a Student-t quantile, which
is more conservative than Pope's tau distribution.

The bundled demo project stores observation values computed from its coordinates, so it
adjusts with residuals ≈ 0; the UI and report say so.
