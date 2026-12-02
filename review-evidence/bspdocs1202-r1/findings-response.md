# Response to the round 5 findings

Round 5 reviews: the external review is POSITIVE; the internal review raised one MINOR finding and three suggestions. One commit, `21f788b`, answers them. It changes only `tools/test_doc_checks.py`.

| Item | Response | Evidence |
|---|---|---|
| Internal F1, MINOR: "a combining accent ends a run" had no test | Fixed. `test_combining_accents_end_a_run` builds a decomposed "naïve" (`nai` + U+0308 + `ve`) and asserts 28 words + it = no finding, 29 words + it = a finding counting 31. | `probes.txt`: the `combining-accent` mutant SURVIVED against the round 5 tests and is KILLED at this head. |
| Internal S2: "single contraction" had no test | Taken. `test_only_a_single_contraction_counts_once` asserts that `rock'n'roll` is two words: 28 + it = no finding, 29 + it = 31. | `probes.txt`: the `single-contraction` mutant SURVIVED before and is KILLED now. |
| Internal S1: the name `LETTERS` also covers digits | Left open: the comment above it states this, and a rename touches code outside this finding. | None. |
| Internal S3: printed paragraph whitespace | Left open: not a stated behaviour. | None. |

The rule text in `docs/testing/documentation.md`, `tools/doc_common.py` and `tools/check_doc_style.py` is unchanged; its coverage claim is now true for both clauses.
