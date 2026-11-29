# Frontier versus established

**Date:** 2026-11-28

This boundary applies only to the archived synthetic washout analysis and its
software checks. It does not promote descriptive simulation output into
biological or clinical evidence.

## Established within that limited scope

- **Pre-merge checkpoint:** the full top-level analysis suite passed
  **124/124 tests** on 2026-11-27.
- **Final post-merge checkpoint:** at commit
  `c60aed3a17e70af7a080bf62b1dd0be07af02f7c`, the full top-level analysis
  suite passed **126/126 tests**. The incoming remote CLI archive and replay
  regressions, `test_cli_reproduces_archive_cutoff_example` and
  `test_cli_reproduces_archived_primary_decisions`, account for the expanded
  suite.
- The read-only paired archived verifier passed: it verified the receipted
  results and report, frozen assumptions, and four runtime sources before
  computing the nested-design comparison.
- The general read-only archived verifier passed for **120 selected artifacts**,
  with analysis scripts matching their receipts. These checks establish the
  tested software behavior and archived file identity, not scientific validity.
- The archived scenarios contain descriptive per-design counts of distinct
  synthetic system/replicate pairs. `observed_pairs`, `absent_pairs`, and
  `observed_outside_match` distinguish pairs present in a design, absent from
  it relative to the union, and present outside the shared three-design
  intersection. `unevaluable_in_one_or_more` separately counts shared pairs
  with an unevaluable fit.
- In each archived scenario, full/reduced/minimal observed 9/4/4 pairs; full
  had 0 absent and 5 outside the shared intersection, while reduced and minimal
  each had 5 absent and 0 outside. Four pairs were shared and evaluable in all
  three designs, and zero shared pairs were unevaluable. The focused synthetic
  fixture separately exercises an unevaluable fit within the shared
  intersection.

## Frontier and not established

- **Scientific interpretation:** the synthetic ratios, proposed cutoffs,
  recovery diagnostics, and design comparisons do not establish a biological
  mechanism, a preferred experimental design, or an iris-color effect.
- **Independence and generalization:** within-system replicates are correlated;
  nested designs reuse observations; and ratio scenarios reuse random streams.
  These records are not independent observations or independent confirmations.
  Counts remain descriptive within one scenario and design. No Wilson intervals,
  pooled-scenario significance tests, inflated sample sizes, donor-population
  inference, or generalization to other systems are supported.
- **Treatment and human outcomes:** treatment efficacy, safety, dosing, and real
  human outcomes—including iris-color change, recovery, and preserved visual
  function—remain unestablished. Nothing here is a treatment instruction or a
  clinical recommendation.

## Update when evidence changes

Revisit this document when new evidence, data, analysis, or independent review
changes these boundaries. Record the date and validation scope, preserve the
distinction between software/archive checks and scientific evidence, and move
an item only when the new evidence directly supports that change.

## Update — scenario summary (2026-11-27, agent-run)

`verify_artifacts.py` gained `scenario_summary` and a read-only
`--scenario-summary` flag (requires `--compare-nested`): per-scenario
observed-pair counts per design plus shared evaluable pairs, explicitly
descriptive and not independent observations. Empty or duplicate scenario
names fail closed in both reports. After receipt verification, the CLI checks
the archived result bytes and parses them once for both reports.

Each archived scenario reports full/reduced/minimal observed pairs of 9/4/4,
nine pairs in any design, four shared pairs evaluable in all three designs,
and zero shared unevaluable pairs:

| Scenario | Full | Reduced | Minimal | Any design | Shared evaluable | Shared unevaluable |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `ratio_1_00` | 9 | 4 | 4 | 9 | 4 | 0 |
| `ratio_1_25` | 9 | 4 | 4 | 9 | 4 | 0 |
| `ratio_1_50` | 9 | 4 | 4 | 9 | 4 | 0 |
| `ratio_2_00` | 9 | 4 | 4 | 9 | 4 | 0 |

Fresh validation passed **130/130** top-level analysis tests in 53.026 seconds
with no skips. The archived paired verifier with `--compare-nested`,
`--scenario-summary`, and `--ratio-cutoff 1.497` verified two outputs, four
sources, and the frozen assumptions. The full-to-minimal `ratio_1_50`
comparison had one strict-ratio disagreement at 1.497 and zero at each of
1.49, 1.50, and 1.51. The general verifier passed **120 selected artifacts**.
Archived artifact and receipt bytes are unchanged. Counts remain descriptive
per scenario; nested/reused/common-random-number records are not independent,
and no pooled fractions, Wilson intervals, or significance tests were added.
Isotope old/new readout remains mandatory in every candidate design.

## Update — system-stratified descriptive counts (2026-11-28, agent-run)

`scenario_summary` now adds `by_system`, and every nested-design comparison
adds per-system matched/baseline-only, evaluable-ratio, condition-transition,
and strict-cutoff counts. Both use the existing decision and cutoff logic.
Nonempty, unambiguous system identities are required, and all system counts
reconcile to the existing scenario/comparison totals without changing those
top-level values.

In each archived scenario, MNT-1 and synthetic_donor_1 each have three full
and two reduced/minimal observed pairs, two three-design matched pairs, and
two shared evaluable pairs. Synthetic_donor_2 has three full and zero
reduced/minimal observed pairs and zero matched/shared pairs. Zero shared
coverage is not an unevaluable result; shared unevaluable pairs remain a
separate count and are zero in this archive.

At the illustrative 1.497 cutoff, the ratio-1.50 full-to-minimal comparison's
single disagreement is MNT-1 replicate 0 (1.495056284293369 versus
1.4995133118240602). MNT-1 baseline/nested below counts are 1/0;
synthetic_donor_1 is 1/1 with no disagreement; synthetic_donor_2 has no
matched evaluable pairs and 0/0 below counts. Fresh validation passed
**132/132** analysis tests in 30.627 seconds and the general verifier again
passed **120 selected artifacts**. All counts stay within scenario and system;
no pooled-scenario aggregate, Wilson interval, significance test, probability,
independent-replication claim, or preferred design is added.
