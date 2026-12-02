# Cross-baseline covariance of same-session GNSS baselines

Baselines observed in the same session that share a receiver are statistically correlated: for a hub A observing with
rovers B and C, `Cov(Δ_AB, Δ_AC) = Σ_A` (the hub's own error enters both). Most receiver software exports only the 3×3
covariance of each baseline. CtrlNet treats baselines as independent (block-diagonal observation covariance) **unless**
the full covariance of a session is imported. Without an import nothing changes (identical results, identical cache
keys, no new keys in the result).

## What changes when it is imported

With cross blocks, the observation covariance `Qy` is a block matrix (3×3 own blocks on the diagonal, `Cov(Δ_i, Δ_j)`
off the diagonal). `P = Qy⁻¹`, `Qv = Qy − A·Qx·Aᵀ`; everything is the general-covariance form:

* separate and hybrid adjustment, robust estimators (`igg3`, `huber`: the equivalent covariance is built from the full
  `Qy`), the removal re-solve (the remaining baselines use their marginal covariance, i.e. the sub-matrix of `Qy`);
* `r_i = diag(Qv·P)` (Σ r_i = dof still holds), MDB_i = δ0 / √diag(P·Qv·P), external reliability through
  `Qx·Aᵀ·P`; design (a-priori) uses the same `Qy`;
* a **session block test**: the q-dimensional test of the whole session (`q = 3 × number of baselines`, rows of all its
  baselines) with `T_q = (Pv)ᵀ_g (P Qv P)_gg⁻¹ (Pv)_g ~ χ²(q)`, λ0(q, α, β) and the weakest-direction MDB, in
  `reliability.group_joint` and a Markdown table 「同一时段相关基线的联合检验（q = 3×基线数）」;
* **closure loops**: the misclosure `w = Σ s_i Δ_i` has covariance `C_w = Σ_i Σ_j s_i s_j Cov(Δ_i, Δ_j)` (the cross
  terms of baselines in the same session). A software statistical check `wᵀ C_w⁺ w ~ χ²(rank)`, α = 0.001, is added to
  the loop (`cov_check`, with the statistic that would be obtained when the correlation is ignored). The GB/T 18314
  nominal-σ limits themselves are unchanged and are not statistical tests.

An explicit all-zero cross block keeps the numbers of the independent model (r_i, σ̂0 …) but still declares the pair a
session (it gets a session block test).

## Formats (this software's own, generic)

No vendor format is implemented. A search for a documented vendor export of *cross-baseline* covariance found only:
Leica Geo Office's SKI ASCII baseline export, which carries a cofactor matrix **per baseline** (to be scaled by m0²;
SNAP's baseline input also takes one covariance per vector), and Trimble Business Center, which shows the
variance-covariance matrices in the Baseline Processing Report without a documented ASCII export. Neither gives
the baseline-to-baseline blocks, so no import of them is claimed. If your processing software can produce full
session covariances, convert them to one of the formats below.

* **JSON** `{"sessions": [{"id": "S1", "baselines": ["B1", "B2"], "covariance": [[…6×6…]]}]}` — the full covariance of
  the listed baselines in that order (ΔX ΔY ΔZ of each, m²); rows of the matrix may also be flat (36 numbers).
* **CSV**, one entry per line, columns `session,baseline_a,comp_a,baseline_b,comp_b,value` (`comp` X/Y/Z, m²). One
  triangle is enough (symmetry fills the rest); missing off-block entries are zero; `baseline_a == baseline_b` lines are
  the baseline's own block.
* **Observation rows** (JSON observations / API) may carry `cross_cov = {other_baseline_id: [9 numbers, row-major 3×3]}`,
  the matrix `Cov(Δ_this, Δ_other)`; a pair may be given once, a pair given on both rows must agree.

Import attaches the covariance to baselines that are already in the scenario (import the baselines first):

```
ctrlnet import sessions.json --project p.sqlite --scenario base --session-covariance
POST /api/observations/session-covariance   {"scenario": "base", "text": "...", "format": "json|csv|auto"}
```

(UI: measured panel → import → format 「同一时段基线协方差」.) The baseline's own 3×3 block in the file must agree with the
project's `cov` (a disagreement is an error; nothing is overwritten silently); a baseline without `cov` takes it from the
file; each baseline is tagged with the session id. Errors are refused before anything is written: unknown baseline,
asymmetric matrix, a joint covariance that is not positive definite (a session must contain only *independent*
baselines — for m receivers use m−1 baselines; a redundant baseline makes it singular).

## Limits and cautions

* Only the covariance you import is used. Importing a correlation that is not there is as wrong as ignoring one that is
  (see the control rows below): use the covariance from the processing software or from your receiver error model.
* Hybrid VCE scales the covariance of a variance-component group by its factor. Cross blocks only connect GNSS
  baselines, which form one group, so the whole GNSS covariance (own and cross blocks) is multiplied by that group's
  factor and the correlation coefficients are preserved (the code applies `√(f_a f_b)` to each block, which is the same
  factor here).
* Iterative snooping with correlation removes one baseline at a time; the rest use the marginal covariance (the
  sub-matrix of the original `Qy`), which is the correct marginal of a Gaussian model. The session test is *not*
  re-derived for the reduced set beyond that.
* Leveling and planar observations carry no cross-correlation model.
* The closure `cov_check` is a software statistical check at α = 0.001, not a standard limit.

## Validation (synthetic, new seeds)

`ctrlnet.corr_validation.validate_correlation` / `scripts/validate_gnss_correlation.py`, networks of 8 points (two fixed),
9 sessions of a hub and 2 rovers with receiver errors ENU (3, 3, 6) mm: own baseline covariance 2Σ, cross block Σ
(correlation 0.5 per component), 2000 noise draws per network, 24 random networks (seeds 8101–8124; fixed before the run,
not used for any earlier validation), 95 % intervals clustered over networks. dof 36 for the networks.
`ignore` = block-diagonal Qy; `model` = full session covariance. α of the per-baseline (q = 3) and per-session
(q = 6) tests: 0.01; power 0.80.

| truth: correlated receiver errors | σ̂0² = vᵀPv/dof | χ² global reject (5 %) | 95 % ellipsoid coverage of all coordinates | RMS coord. error | FA rate baseline T_3 | FA rate session T_6 |
|---|---|---|---|---|---|---|
| ignore | 0.914 [0.905, 0.923] | 0.031 | 0.863 [0.855, 0.872] | 4.03 mm | 0.0065 | 0.0128 |
| model | 0.996 [0.994, 0.999] | 0.048 | 0.950 [0.948, 0.953] | 3.71 mm | 0.0097 | 0.0097 |

Detection of a blunder of 1 × MDB (weakest direction of the modelled group): model 0.800 (baseline) / 0.799 (session) =
the design power; with the correlation ignored the same blunder is found at 0.620 (baseline test) and 0.862 (session test)
with false-alarm rates that are not the nominal 0.01.

Control (truth: independent baselines): `ignore` is calibrated (σ̂0² 0.999, coverage 0.949); `model` (a correlation that
is not there) is not: σ̂0² 1.334, global reject 0.370, coverage 0.756. Importing correlation is a statement about the data.

The modelled σ̂0² has mean 0.9963 [0.9936, 0.9989] over networks; a separate 60000-draw check on three of the networks gave
1.0015 / 1.0011 / 0.9996 (Monte-Carlo SE 0.001), so the small deviation is treated as simulation noise. Full numbers:
`validation_seeds8101-8124.json` in the delivery folder (`cn_product_gnss_corr`). `tests/test_corr_validation.py` repeats
a smaller run (seeds 8201–8204, 300 draws) with loose tolerances.

## Hand checks in the tests

`tests/test_gnss_correlation.py`: adjustment = independent numpy GLS with the full covariance (coordinates 1e-7 m, vᵀPv);
r_i, MDB components, Σ r = dof, session T_6 / critical value / p / MDB against hand formulas; loop `C_w` by hand;
default result byte-identical without `cross_cov`; zero cross block = old numbers; removal re-solve = GLS on the
remaining rows; import JSON/CSV/rows give the same blocks; error cases.
`tests/test_gnss_correlation_project.py`: store / CLI / API import, hybrid (Σ r = dof, zero block, design = adjustment
r_i, PSD error), cached design, `/api/report` + `joint_snooping`.
