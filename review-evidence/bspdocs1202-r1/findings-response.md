# Response to the round 6 findings

The round 6 internal review raised one MINOR finding and two suggestions. One commit, `ed7e72b`, answers them. It changes only `tools/test_doc_checks.py`.

| Item | Response | Evidence |
|---|---|---|
| Internal F1, MINOR: the decomposed test input was an invisible raw U+0308 | Fixed. The input is now `"naïve"`, and its comment names the combining diaeresis (U+0308). | `checks.txt`: no raw U+0308 in `tools/*.py` (exit 0); the suite passes 59 tests; `probes.txt`: `combining-accent` KILLED. |
| Same cause, rest of the file | The other non-ASCII inputs are now named escapes too: the typographic apostrophe `’`, `é` and the Cyrillic word. | `checks.txt`: 0 non-ASCII lines in `tools/test_doc_checks.py`. |
| Internal S2: the two new comments did not state their arithmetic | Taken. Both comments now say "28 + 2 = 30 is within the limit; 29 + 2 = 31 is reported". | Diff of `ed7e72b`. |
| Internal S1: `analyze(...)[0][1]` errors rather than fails when no finding is produced | Left open: it matches the existing pattern in 18 tests, and a shared helper touches tests outside this finding. | None. |

No gate code and no rule text changed. The test inputs are the same strings as before, so test behaviour is unchanged.
