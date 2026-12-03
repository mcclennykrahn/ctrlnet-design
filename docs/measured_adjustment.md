# Measured adjustment (field observations)

`ctrlnet` can now adjust the **observed values** stored in a project scenario, not only
compute design (a priori) precision.

Inputs per enabled observation: distance `value_m` (m); angle `value_deg` or `value_rad`
(azimuth to foresight minus azimuth to backsight, 0–360°); direction `value_deg`/`value_rad`
(an orientation unknown per station is solved). Point coordinates in the project are used
as fixed coordinates (role `fixed`) and as approximate coordinates for the unknown points.
Observation sigmas come from the project's stochastic model (distance a + b·ppm, angle/direction
arcsec, azimuth arcsec). Levelling and 3-D GNSS observations are adjusted per network type (`--model separate`) or
jointly with the planar network (`--model hybrid`, see [hybrid_adjustment.md](hybrid_adjustment.md)); coordinate constraints
are reported as errors, as are missing or invalid values (all problems are listed at once).

Pipeline (engine `ctrlnet.robust`): Gauss-Newton least squares from the stored coordinates
-> chi-square global test (alpha 0.05) -> iterative data snooping, Baarda w (default,
alpha 0.001, |w| > 3.29) or Pope tau -> final re-adjustment; optional robust IRLS
(IGG-III or Huber) reported alongside (planar, levelling, 3-D GNSS and the combined model; per-iteration
weight factors, down-weighted / rejected observations and a comparison with the Baarda removal, see
[Robust estimation](hybrid_adjustment.md#robust-estimation-igg-iii--huber)). Output: adjusted coordinates, shift from the input
coordinates, a priori and a posteriori standard deviations, residuals (mm / arcsec),
test statistics, redundancy numbers r_i, internal reliability (MDB) and external reliability
(the largest point displacement caused by an undetected MDB, and the corresponding λ0),
removed/flagged observations. Results are cached in the project database by input hash, like
design results. The cache key includes `reliability_v=1` (and `joint_v=2` for scenarios with 3-D GNSS baselines, which gained the whole-baseline q-dimensional test) so older cached JSON without these
fields is recomputed; least-squares / Baarda numbers themselves are unchanged.

```bash
ctrlnet adjust --project proj.sqlite --scenario base --measured            # JSON
ctrlnet adjust --project proj.sqlite --measured --format md --out r.md      # Markdown report
ctrlnet adjust --project proj.sqlite --measured --test tau --alpha 0.01 --robust igg3
ctrlnet adjust --project proj.sqlite --measured --robust igg3 --robust-k0 1.5 --robust-k1 3.0   # thresholds (user-set values allowed)
ctrlnet adjust --project proj.sqlite --measured --robust igg3 --robust-engine legacy            # old planar engine (a priori Qv + MAD)
ctrlnet network data/reference/ghilani_section_17_8_gps.json --robust huber --robust-c 1.345 --format md
ctrlnet network data/reference/ghilani_example_12_1.json --leveling-datum free --format md
ctrlnet adjust --project proj.sqlite --measured --leveling-datum quasi --quasi-stable A
```

Web: dashboard panel **实测平差 · 粗差探测**, API `GET /api/adjust/measured?scenario=&test=w|tau&robust=none|huber|igg3&robust_engine=irls|legacy&robust_k0=&robust_k1=&robust_c=&robust_scale=prior|mad&alpha=&leveling_datum=&quasi_stable=&format=json|md`.
The product path (CLI / API / panel) uses the shared IRLS engine for planar robust estimation (`engine=irls`, exact residual covariance, scale `prior` or `mad`). `robust_engine=legacy` keeps the older planar implementation (z from the a priori Qv, scale always MAD) so existing projects can be reproduced. The library function `robust_estimate` still defaults to `engine=legacy`. Cache keys of legacy runs are unchanged (`robust_v=2`); IRLS runs use `robust_v=3`.

### Set the global test significance

`ctrlnet adjust --project proj.sqlite --measured --global-alpha 0.01` uses a 1% significance
level for the initial and final upper-tail χ² tests. The default is 5%. This option
works in separate and hybrid mode. The local blunder-test significance is set
independently with `--alpha`. In hybrid mode with VCE enabled, the new level also
applies to the VCE tests and factor intervals. The selected level appears in JSON
and Markdown output. Nondefault levels are cached separately. Supply a value greater
than half of double-precision machine epsilon (about 1.11 × 10⁻¹⁶) and below 0.5, the same upper bound as the local blunder test.

Full reports accept the same setting through `ctrlnet report --project proj.sqlite
--measured on --measured-global-alpha 0.01`, or `global_alpha=0.01` in
`build_report`, `write_report` and `render_html_report`. Initial/final tests and hybrid
VCE use that level; nondefault levels are preserved in the report's reproduction
command. The default remains 0.05. Full-report HTTP downloads still use 0.05;
the dashboard's measured-panel JSON/Markdown downloads preserve its selected level.

### Inspect observations before automatic removal

`ctrlnet adjust --project proj.sqlite --measured --max-remove 0` keeps every observation
in the least-squares solution while still calculating residuals, global tests and flagged
observations. JSON `snooping.stopped_by_limit` and the Markdown removal-limit notice
identify a run that still has an above-threshold observation. This is not a passed quality check.
Use `--max-remove N` to cap automatic removals at a nonnegative integer. In separate mode
the cap applies independently to each network; in hybrid mode it applies to the combined
network (and each snooping pass when VCE is enabled). Omit the option for the existing
engine default. Robust IRLS, if explicitly requested, can still downweight/reject observations
independently of this snooping cap. The option requires `--measured`; project API
`run_measured_adjustment(..., max_remove=0)` provides the same behavior and caches each
explicit limit separately. The dashboard and measured HTTP API expose the same optional limit (see below).



## Levelling datums (fixed, weighted, free, quasi-stable)

Separate-network levelling (`adjust_leveling_measured`, `--model separate`) and the combined (hybrid) adjustment accept the same options and the same error messages:

* **auto** (default): weighted if any point has `sigma_H` / `sigma_h_mm`, otherwise fixed if any `fixed` / `fixed_h` is set. It never silently becomes a free net.
* **fixed**: hard-fixed heights; at least one fixed point with a known H.
* **weighted**: weighted-height pseudo-observations (σ_H). May be combined with hard-fixed points.
* **free** / **minimal**: inner constraint ΣδH = 0 (bordered normals `[N G; Gᵀ 0]`, G = 1, not a tiny-σ height observation, so the degrees of freedom stay m − (u−1)). Cannot be mixed with hard-fixed or weighted points. Relative heights match the same net held fixed at one point.
* **quasi** / **quasi:A,B** (`--quasi-stable A,B`): inner constraint on a named subset (拟稳). One-point quasi-stable on A with the book's H0(A) = 437.596 m reproduces Ghilani & Wolf Example 12.1.

CLI: `--leveling-datum auto|fixed|weighted|free|quasi` and `--quasi-stable A,B`.
Web: 实测面板「水准基准」「拟稳点」. API: `leveling_datum`, `quasi_stable`.
Robust IRLS (IGG-III / Huber) keeps the inner constraint and the weighted-height rows at unit weight (they are not reweighted).

Validation: `tests/test_leveling_datums.py` — Ghilani 12.1 fixed and quasi-stable A agree with the book to 0.05 mm; free-net relative heights match the fixed-A solution, `Cx 1 = 0` and Σ(H−H0) = 0; a three-point weighted net matches independently assembled normal equations.

The hybrid engine uses the same rules (`tests/test_hybrid_leveling_datums.py`). A levelling-only hybrid run of Example 12.1 (dummy E/N, `zeta=none`) reproduces the book and the stand-alone engine to 1e-10 m (fixed and quasi-stable A). The inner constraint is on δH = δh − ∂ζ (so it stays correct with a plane or grid-offset ζ model). Planar `fixed` (E/N only) is allowed with a free height datum; `fixed_h` and `fixed_3d` are hard height fixes and cannot be mixed with free / quasi. Auto never silently becomes a free net.


## Validation against a published example

`tests/test_textbook_ghilani.py` reproduces **Ghilani & Wolf, *Adjustment Computations:
Spatial Data Analysis*, 4th ed. (Wiley, 2006), Example 16.2** — a 4-station trilateration/
triangulation network (Q fixed, azimuth QR held with σ 0.001″, 6 distances, 12 angles;
Table 16.2 p. 293) — and its readjustment after removing the blundered angle QTR
(Figure 25.3, p. 495). Input and published numbers are transcribed in
`data/reference/ghilani_example_16_2.json` (X = E, Y = N, US survey feet).

| Quantity | Published | ctrlnet |
|---|---|---|
| Full adjustment: redundancy / reference variance | 13 / 2.20 | 13 / 2.1959 |
| Full adjustment: residual of angle QTR | 18.52″ | 18.52″ |
| Full adjustment: R, S, T coordinates | 1003.06, 2639.97 / 2323.07, 2638.45 / 2661.75, 1096.06 | 1003.057, 2639.975 / 2323.075, 2638.448 / 2661.754, 1096.056 |
| Data snooping | "data snooping confirms that angle QTR is a detectable blunder" (§25.2) | Baarda w removes QTR (initial w 5.20 > 3.29); Pope τ also removes it (τ 3.51 > 2.81) |
| After removal: redundancy / reference variance | 12 / 0.1243 | 12 / 0.1243 |
| After removal: R, S, T coordinates | 1003.06, 2640.01 / 2323.06, 2638.47 / 2661.74, 1096.09 | 1003.057, 2640.005 / 2323.063, 2638.474 / 2661.739, 1096.087 |
| After removal: Sx, Sy (a posteriori) | R 0.000, 0.006; S 0.005, 0.007; T 0.006, 0.007 | R 0.000, 0.006; S 0.005, 0.007; T 0.006, 0.007 |

All 18 published residuals of both adjustments, the 17 redundancy numbers and standardized
residuals of Figure 25.3 agree to the published rounding (tests assert half a unit of the
last printed digit).

Planar robust estimation on the same example (`tests/test_planar_robust_irls.py`; units are US survey feet, so “mm” in the comparison is milli-feet). Both the new IRLS engine (exact Qv, prior scale) and the legacy engine reject QTR. IRLS matches the Baarda readjustment to 4e-9 milli-feet and the published coordinates to 5.7 milli-feet (the book rounds to 0.01 ft). The legacy engine (a priori Qv + MAD) is 15.4 milli-feet from the book and 10.2 milli-feet from Baarda. Adding a further 0.5 ft blunder on distance QR, both engines flag QR (and still flag the book's QTR). Ghilani's residual is adjusted − observed; ctrlnet reports
observed − adjusted (sign flipped in the comparison). Differences that remain: ctrlnet
reports 3 Gauss-Newton iterations where the book reports 2 (different convergence
criterion). The book's χ² test is two-tailed (Example 16.2 at 99 %: bounds 3.57–29.82, χ² =
13 × 2.20 passes; Figure 25.3 at 95 %: bounds 4.40–23.34, χ² = 12 × 0.1243 = 1.49 "fails" as
too small). ctrlnet's `chi2_critical` reproduces those four bounds, but its global test is the
one-sided upper test at α = 0.05: the full adjustment is rejected (28.55 > 22.36) and the
readjustment passes (1.49 < 21.03). A too-small variance factor is not flagged by ctrlnet.

Supporting this example required a new observation type, **azimuth** (`Azimuth(frm, to,
sigma_arcsec)`, project kind `azimuth`, values `value_deg`/`value_rad`, no orientation
unknown), which is now accepted in projects, design results and measured adjustment.

## Pope τ critical value

`test='tau'` now uses the critical value of Pope's τ distribution,
`τc = t·√r / √(r − 1 + t²)` with `t = t_{1−α/2, r−1}` (Pope 1976, NOAA Technical Report
NOS 65 NGS 1), instead of the Student-t quantile `t_{1−α/2, r}` used before, which was too
conservative (r = 13, α = 0.001: 4.22 → 2.81; the old value missed QTR in the example above
and an 80 mm blunder in the synthetic test). For r < 2 the τ test is undefined and nothing is
rejected. α is applied per test as given (no Bonferroni correction).

Synthetic validation (`tests/test_measured.py`) remains: simulated noisy observations with an
80 mm blunder, approximate coordinates 0.5 m off; the blunder is removed, the final global
test passes, coordinates recover within 10 mm.

The bundled demo project stores observation values computed from its coordinates, so it
adjusts with residuals ≈ 0; the UI and report say so.


## Reliability (r_i, MDB, external)

After the final least-squares solution (the re-adjustment that follows data snooping; removed
observations are left out of the system), every kept observation gets:

- the redundancy number `r_i = (Qv P)_ii` (also written `R_ii`);
- the internal reliability, or Minimal Detectable Bias,

      MDB_i = δ0 / √(P Qv P)_ii    =    σ_i · δ0 / √r_i

  for uncorrelated observations. `δ0` is the non-centrality of the two-sided normal test
  at a given type-I probability α and power 1−β: `δ0 = z_{1−α/2} + z_{power}`, `λ0 = δ0²`.
- the external reliability: the coordinate displacement `dx = Qx Aᵀ P e_i · MDB_i` if that
  MDB were present and undetected, reported as the largest Euclidean displacement of any one
  point (mm) and the name of that point.

**Convention used on the measured path** (planar, levelling, 3-D GNSS, and the combined model):
Baarda (1968) data-snooping values α0 = 0.001 (two-sided) and power = 0.80 (type-II = 0.20).
The exact normal-deviate formula gives `δ0 ≈ 4.132147965`, `λ0 ≈ 17.074647`. The conventionally
rounded table values are `δ0 = 4.13`, `λ0 = 17.075`. ctrlnet stores the exact `δ0`/`λ0` and
cites the rounded pair in the report. These α / power values are the built-in measured default. They can be changed on the
measured path only: ``--reliability-alpha`` / ``--reliability-power`` (``ctrlnet adjust --measured``
and ``ctrlnet network``), ``--measured-reliability-alpha`` / ``--measured-reliability-power``
(``ctrlnet report``), API ``reliability_alpha`` / ``reliability_power``, and the measured panel
fields 「可靠性 α0」 / 「功效」. Bounds: ``0 < α0 < 0.5``, ``0.5 ≤ power < 1``. The report always
prints the values actually used and the resulting δ0 / λ0. The cache key stores only non-default
pairs, so historical default results stay valid. Design-stage defaults (α=0.05, λ0=7.849) are
not affected.


### Whole-baseline (q-dimensional) test for 3-D GNSS baselines

A 3-D GNSS baseline is three correlated observations (ΔX, ΔY, ΔZ). A gross error that affects the *whole*
baseline (wrong antenna height, wrong station, bad ambiguity fix) is a q = 3 alternative hypothesis
`E{y} = A x + C ∇`, `C` selecting the baseline's rows. Next to the component-wise w-tests, r_i and MDB (unchanged),
every GNSS baseline gets `joint` (API / JSON), the table 「整条基线联合检验（q 维）」 (Markdown / HTML / DOCX /
PDF report) and a summary line and row tooltip in the measured panel. Formulas — Teunissen, *Network quality
control*, 2nd ed., TU Delft OPEN 2024, doi:10.59490/tb.100, chap. 3 (equation numbers of that edition); the
equal-bound rule for the significance level of a q-dimensional test is Baarda (1968), *A testing procedure for use in
geodetic networks*, Publ. on Geodesy N.S. 2(5), summary item 3:

    T_q = êᵀ Qy⁻¹ C [Cᵀ Qy⁻¹ Qê Qy⁻¹ C]⁻¹ Cᵀ Qy⁻¹ ê          (3.51)   T_q ~ χ²(q,0) under H0, χ²(q,λ) under HA   (3.52)
    λ   = ∇ᵀ Cᵀ Qy⁻¹ Qê Qy⁻¹ C ∇                              (3.53)   H0 rejected if T_q > χ²_α(q,0)
    λ0  = λ(α, q, γ)   inverse of  γ = γ(α, q, λ)              (3.58, 3.59)
    |∇|(d) = √( λ0 / (dᵀ Cᵀ Qy⁻¹ Qê Qy⁻¹ C d) ),  |d| = 1     (3.65)   MDB along a direction (ellipsoid of MDBs)

with `Qê = Qv` and σ0 = 1 as everywhere on the measured path. `λ0(q, α, γ)` is **solved numerically** from the
non-central χ² distribution (`ctrlnet.joint_test.joint_noncentrality`), not looked up. α and the power are the
reliability settings of the measured path (default α = 0.001, power 0.80, changeable as above); `α` is the level of
the χ² test itself. Reported per baseline: `q` (reduced to `q_eff` when a direction has no redundancy — then the MDB
along it is infinite, `undetectable`), the critical value `χ²_α(q)`, `λ0`, `T_q` with p-value and flag, the MDB
along the strongest / weakest direction (the eigen-directions of `M = Cᵀ Qy⁻¹ Qê Qy⁻¹ C`, with the weakest unit
vector) and along each axis, and `alpha_q_equal_lambda`: Baarda's (1968) level at which the q-dimensional test has
the *same* bound λ0 as the one-dimensional α0 test (Baarda 1968; same rule as Teunissen 3.62 for the overall model test; for α0 = 0.001, γ = 0.8, q = 3 about 0.0055; 0.0057 for the nomogram's rounded
λ0 = 17.0). The status column (ok / removed / flagged) and data snooping still use the component w-tests; the joint
flag is reported separately (`joint_flagged`), it does not remove observations.

Checks (`scripts/validate_gnss_baseline_q.py`, `ctrlnet.joint_validation`, `tests/test_joint_baseline_test.py`):
numeric λ0 against Ferguson (1996, Table 3: 7.849 / 9.635 / 10.903 / 11.935 for q = 1…4 at α = 0.05, power 0.80),
Teunissen's 17.075 and Baarda's nomogram extracts (Ogundare 2019, App. A, Table A.2); Monte-Carlo on random synthetic
3-D networks (false-alarm rate = α, detection rate of an injected whole-baseline error of size k·MDB(d) = theoretical
power, 0.80 at k = 1).

#### σ0 unknown: Studentized F test

The χ² test above assumes the stochastic model (σ0 = 1) is right. With an unknown variance factor, the whole-baseline
test is replaced by the Studentized form (Kok, J. J., 1984, *On data snooping and multiple outlier testing*, NOAA Tech.
Rep. NOS NGS 30, eq. 24 / 34; Pope's τ-type form T2 = (T_q / v̂ᵀPv̂)(r / q) of eq. 25 / 35 is the same test, a monotone
function of F):

    F = [T_q / q] / [(v̂ᵀ P v̂ − T_q) / (r − q)]  ~  F(q, r − q)      (H0; r = redundancy of the adjustment)

`joint["f_test"]` (and `joint_f_statistic`, `joint_f_flagged`, the F columns of the table 「整条基线联合检验」, the
summary line and tooltip) gives F, `F_α(q, r−q)`, the p-value, T2 and the two variance estimates; it is present only for
adjustments that have residuals (not in the design stage) and when `r − q ≥ 1`. **There is no Studentized MDB:** Kok states
that reliability of the Studentized tests has no operational form, and Teunissen (2024) treats Qy as known, so the MDB
columns stay the σ0-known quantities. The validation (`ctrlnet.joint_validation.validate_unknown_sigma`) shows what that
means in practice (`scripts/validate_gnss_joint_extensions.py`, 20 random 6-point networks × 20 000 noise draws, seeds
7001–7020, α = 0.001, per-baseline false-alarm rates): with the true noise at 1σ both tests give 0.00099 / 0.00102; at 2σ the
χ² test false-alarms at 0.254 (254 × α) while F stays at 0.00102; at 0.5σ the χ² test never fires (0.0) while F stays at
0.00102. The price of not knowing σ0: an error of exactly the σ0-known MDB (weakest direction) is detected with probability
0.800 by χ² but only 0.321 by F (0.993 at twice the MDB) — the MDB of the σ0-known theory is not valid for F.

#### Design stage and combined (hybrid) adjustment

The q-dimensional test and MDB come from the same function (`reliability_of_system`) in every path: the stand-alone GNSS
adjustment, the **design stage** (`design_gnss3d`, `design_hybrid`: α = 0.05, power 0.80, so `λ0(3) = 10.903`, Ferguson 1996
Table 3; no observations → critical value, `λ0`, MDB strongest / weakest direction, no `T_q`/F) and the **combined
planar + levelling + GNSS adjustment** (`adjust_hybrid`, residuals, `v̂ᵀPv̂` and redundancy passed, so `T_q` and F appear;
the design MDB equals the adjustment MDB at the same levels — tested). The combined-design Markdown (「联合设计」) lists
the table too. Cache keys of GNSS scenarios carry `joint_v = 2` (separate, hybrid and hybrid-design); other scenario types
keep their keys. Known gap: the stand-alone *design* result cached before this version keeps its old content until its
inputs change (no cache-version bump, because that would also rewrite the committed demo sample).

#### Optional iterative whole-baseline snooping (off by default)

`joint_snooping = "chi2" | "f"` (API `joint_snooping=chi2|f`, CLI `--joint-snooping`, measured panel 「联合探测」) replaces the
component-wise w snooping of the **3-D GNSS baselines of the separate model** by an iteration over whole baselines: each
round computes `T_q` (σ0 known) or `F` (σ0 unknown) for every active baseline, the baseline with the smallest p-value is
removed if p < α (the snooping α, default 0.001, **per baseline test** — a different error-rate convention from the
per-component w test), and the adjustment is repeated until no baseline is flagged, the removal limit is reached or a point
would be disconnected. Rounds are in `snooping.history` (`joint_test`, `p_value`, `df`, `n_tested`, `n_flagged`;
`component` is null). Without the option nothing changes (results, cache keys). Not available for `model=hybrid` or for
projects without GNSS baselines (clear error). Validation on 10 new random networks × 200 draws (seeds 7001–7010,
one random whole-baseline error of k·MDB in a random direction, default removal limit; same script): without a blunder any
removal happens in 1.90 % of the runs for the default w snooping (three component tests per baseline) and 0.80 % / 0.85 %
for chi2 / f; with a blunder of 2·MDB the correct baseline is the only one removed in 85.7 % (w), 87.0 % (chi2), 86.4 % (f), and
85.1 % / 86.3 % / 86.6 % at 4·MDB — the remaining ≈ 14 % are mainly runs in which another baseline (a neighbour sharing the error
through low redundancy) is removed first; the joint modes do **not** fix that identification limit. If the true noise is 2σ
the σ0-known tests (w and chi2) remove something in 83 % of the clean runs, f in 0.85 %, but f then also misses most small
errors (2·MDB: 67.5 % missed; 4·MDB identified 86 %).

**Design-stage default is deliberately different.** Pre-analysis (including report §7 and the
combined design) keeps `α = 0.05`, `power = 0.80`, `λ0 = 7.849` (`δ0 = √7.849 ≈ 2.8016`), which
is the existing product convention and must not be changed (section-13 and e2e MDB figures
depend on it). The same geometry at the two conventions therefore differs only by the scale
`√(λ0_Baarda / 7.849) ≈ 1.475`.

For a 3-D GNSS baseline (three rows) the published `r_i` is the weakest component and the
published MDB is the largest of the three components; the per-axis values are kept as
`r_components` / `mdb_components`.

On Ghilani & Wolf ex. 16.2 (US survey feet) the display unit labelled “mm” is milli-feet, as
elsewhere in that example. After QTR is removed, the uncorrelated formula holds on the remaining
observations (e.g. distance QR). The scaling between the Baarda and the design-default
`λ0` is exact. Observations rejected by snooping have no final-system `r_i` / MDB.

The Markdown / HTML / DOCX / PDF report, the measured panel (columns r_i, MDB, 外部/mm) and
`/api/adjust/measured` all show the block. A levelling or GNSS-only project does too
(`tests/test_reliability_product.py`).

## Cross-baseline correlation (same-session GNSS baselines)

Baselines of one session that share a receiver are correlated. By default they are treated as independent; when the
full session covariance (`3n×3n`) is imported (`ctrlnet import … --session-covariance`, `/api/observations/session-covariance`,
or `cross_cov` on the rows) the adjustment (separate, hybrid, robust, design), `r_i` / MDB / external reliability, a
q = 3n session test and the closure-loop covariance check all use the full observation covariance. Formats, limits and the
synthetic validation (σ̂0², coverage, false-alarm and detection rates, ignoring vs modelling the correlation) are in
`docs/gnss_session_covariance.md`.

## Reports: whole-baseline snooping and design cache

`/api/report?joint_snooping=chi2|f` (CLI `--measured-joint-snooping chi2|f`, the dashboard's report links when the
measured panel's select is set) runs the §12 adjustment with the whole-baseline iterative snooping of
`--joint-snooping`; the reproduce command in §13 carries the flag. The report cache key only gains the option when set
(default keys do not move); the hybrid model rejects it (HTTP 400). The cached design result carries a revision per
scenario kind: GNSS scenarios (q-dimensional MDB in the design, session blocks) are revision 4, all other scenarios stay at
revision 3, so a result cached by an older version is recomputed while the committed demo sample (no GNSS observation)
stays fresh and is not rewritten.

## In the design report

`python -m ctrlnet.report` / `ctrlnet report` (Markdown, HTML, DOCX via python-docx, optional PDF) and the dashboard
report downloads include **§12 实测平差与粗差探测** when every enabled observation of the scenario has
a field value: statistics (σ̂0, variance factor, χ² before/after, snooping test, critical value,
removed observations), adjusted coordinates with shifts and a posteriori σ, the residual table
(observations removed/flagged and the largest statistics first when there are more than 40), and a
test-statistic bar chart. When values are missing the section says why and points to
`ctrlnet import`. Flags: `--measured auto|on|off` (default auto; `on` fails if the adjustment
cannot run) and `--measured-test w|tau`. The reproducibility section moved from §12 to §13.

`--measured-model separate|hybrid` and `--measured-zeta none|given|constant|plane` select the model of §12
(API `/api/report?measured_model=&measured_zeta=`; the dashboard's report links follow the measured
panel's 模型 / 高程异常 selects). With `hybrid`, §12 holds the combined solution (ζ parameters, points with
E/N/h/H, all observations in one table) and §13's reproduce command carries the same flags. When the
separate model cannot run (e.g. a planar part oriented only by GNSS), §12 says so and suggests `hybrid`.
Report titles follow the network kind (平面控制网设计报告, 水准网设计报告, GNSS 三维控制网设计报告,
控制网设计报告（平面 + …）).

### PDF

`ctrlnet report … --pdf`, `/api/report?format=pdf` and the dashboard's **PDF** button render a print layout
of the HTML report: cover page (project, scenario, CRS, network kind, counts, snapshot hash, software
version, time), contents, A4 pages with repeated table headers, footer with project · scenario and
page N / M. Renderer: Playwright (`pip install -e ".[pdf]"`) driving Chrome/Chromium (`CTRLNET_CHROME` or
the usual install paths) or Playwright's own browser; without Playwright the Chrome command line is
used (no page numbers). Without any browser the CLI prints how to enable it and the API returns 503.

### DOCX contents

The Word report (`ctrlnet report … --docx`, `/api/report?format=docx`) writes a Word TOC field
`TOC \o "2-2" \h \z \u` and sets `w:updateFields` so Word refreshes page numbers when the
file is opened. The field's cached result is the bookmark list with `PAGEREF` fields (a visible
fallback if the TOC is not updated). The heading “目录” is outline level 9 so it is not itself
a TOC entry. LibreOffice headless conversion to PDF resolves the `PAGEREF` page numbers
(`tests/test_docx_report.py`); Word may still prompt once to update fields. Page numbers were
previously only in the footer, not in the contents list.

### Dashboard snooping removal limit

The dashboard's **探测剔除上限** and `/api/adjust/measured?max_remove=N`
use the same nonnegative integer limit as `ctrlnet adjust --measured --max-remove N`.
Leave the field empty (omit the query parameter) for engine defaults. `0` retains
all observations during data snooping and flags suspect observations; it does not
make a failed global test pass. A warning appears when snooping stops at the limit or a solvability safeguard.
The limit applies per network in separate mode and to the combined network in hybrid
mode (per snooping pass when VCE is enabled). Optional robust estimation can still independently downweight/reject observations;
select **稳健：无** to inspect the ordinary least-squares solution without robust weighting.
The measured panel's Markdown, coordinate CSV, residual CSV, ellipse CSV, GeoJSON and
DXF links carry the selected limit. Full report downloads (HTML/Markdown/DOCX/PDF)
also carry it through `/api/report?max_remove=N`, with separate cached policies.
The report CLI accepts `--measured-max-remove N`; Python report functions accept
`max_remove=N`. Invalid negative or noninteger limits are rejected. Full reports
retain their own test and robust defaults; the cap alone does not synchronize all settings.

### Repeated / round-trip / reciprocal observations (off by default)

`repeats` (API `repeats=individual|mean|{JSON}`, CLI `--repeats` / `--repeats-config`, report `--measured-repeats`, measured panel
「往返/对向」) pairs observations on the same point pair (distance, levelling, optionally reciprocal trigonometric heights),
reports the differences and tolerance flags (**no preset tolerance** — only when a grade or manual value is given), and feeds
the adjustment either one by one (`individual`) or as one averaged observation per group (`mean`, variance
`[Σσ² + Σ_{i≠j}c_ij]/n²`). Without it nothing changes (results, cache keys, reports). See
[repeated_observations.md](repeated_observations.md) for the settings, the stochastic model and the simulation check.
