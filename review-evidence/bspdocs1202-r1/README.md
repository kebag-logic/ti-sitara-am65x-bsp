# Documentation reorganization validation

- PR: https://github.com/kebag-logic/ti-sitara-am65x-bsp/pull/32
- Base: `7791ccc923a98c70d86637df26a0a0ee7677bf16` (`main`).
- Source head: `06de6d6738c45329ac37208e006464b1df76a0ce` (round 5).
- Previous reviewed head: `04ae310052beccb8b4f01e763503a8ebf2f350a5` (round 4).
- [Command output](checks.txt)
- [Probe results at this head](probes.txt): the mutation probe, the external probe set, the before-and-after test run, and the link-site comparison
- [Test run of this head's tests against the round 4 gate code](tests-before-round4-tools.txt)
- [Response to each round 4 finding](findings-response.md)
- [Moved files](moved-files.json)
- Scripts: [mutation probe](scripts/mutate_r5.py), [link-site comparison](scripts/compare_sites_r5.py)

## Scope

All 22 documentation files and assets were moved in one dedicated rename commit, `a4866cc`. Rounds 2 to 5 add no moves.

Round 5 counts words as CommonMark renders them. An underscore ends a word, and a link label joins the text around it. Each stated gate behaviour has a test.

## Results

- Setup: `python3 -m pip install --require-hashes -r tools/requirements.txt` installs markdown-it-py 4.0.0 and mdurl 0.1.2.
- Links: PASS, 23 Markdown documents, zero findings.
- Style: PASS, 23 Markdown documents, zero findings; maximum paragraph length 30 words.
- Checker regression tests: PASS, 57 tests, on Python 3.14 and 3.11. On the round 4 gate code, the two word-rule tests fail.
- Mutation probe: 23 of 23 applicable mutants killed; the deleted alias reads NOT-APPLIED.
- External round 4 probes: 14 of 15 cases as expected. The rewrapped guide line no longer holds the 31-word paragraph that case reads.
- Link sites: 134 with the round 4 gate code and 134 at this head, with identical anchors.
- Without markdown-it-py, each gate prints the install command and exits 1.
- Required privacy check: PASS, zero private lines against the full base SHA; changed PDF bytes scanned.
- Banned-token grep: PASS, zero matches in added lines and commit messages.
- Reserved workflow files `AGENTS.md`, `CONTRIBUTING.md` and `docs/virtual-testing.md` are absent at base and head; the PR does not add them.

## Limits

The gates measure what CommonMark renders, as `docs/testing/documentation.md` states. External URLs, image builds, and hardware behavior were not validated.
