# Documentation reorganization validation

- PR: https://github.com/kebag-logic/ti-sitara-am65x-bsp/pull/32
- Base: `7791ccc923a98c70d86637df26a0a0ee7677bf16` (`main`).
- Source head: `04ae310052beccb8b4f01e763503a8ebf2f350a5` (round 4).
- Previous reviewed head: `d8037dd382acbc554f96a6c2a1b7899d93d9416f` (round 3).
- [Command output](checks.txt)
- [Probe results at this head](probes.txt): both round 3 review probe sets, the before-and-after test runs, and [the coverage comparison](scripts/compare_sites_r4.py)
- [Test run of this head's tests against the round 3 gate code](tests-before-round3-tools.txt)
- [Response to each round 3 finding](findings-response.md), which quotes the gate ruling
- [Moved files](moved-files.json)

## Scope

All 22 documentation files and assets were moved in one dedicated rename commit, `a4866cc`. Rounds 2 to 4 add no moves.

The public base has 15 topic Markdown READMEs, plus the root overview and `README.silcons`. The remaining five moves are the Buildroot README, the boot-flow page, and three assets.

Round 4 replaces the gates' hand-written Markdown scanning with the markdown-it-py CommonMark parser, pinned with hashes in `tools/requirements.txt`.

## Results

- Setup: `python3 -m pip install --require-hashes -r tools/requirements.txt` installs markdown-it-py 4.0.0 and mdurl 0.1.2.
- Links: PASS, 23 Markdown documents, zero findings.
- Style: PASS, 23 Markdown documents, zero findings; maximum paragraph length 30 words.
- Checker regression tests: PASS, 50 tests. On the round 3 gate code, 44 of their tests or subtests fail.
- Internal round 3 probes: 0 of 25 link forms silent, 0 of 12 paragraphs undercounted.
- External round 3 probes: all 12 new cases exit 1; the script exits 0, with two prior controls updated to the new contract.
- Link sites: 131 with the round 3 parser, 134 with this one, none lost.
- Without markdown-it-py, each gate prints the install command and exits 1.
- Required privacy check: PASS, zero private lines against the full base SHA; changed PDF bytes scanned.
- Banned-token grep: PASS, zero matches in added lines and commit messages.
- Reserved workflow files `AGENTS.md`, `CONTRIBUTING.md` and `docs/virtual-testing.md` are absent at base and head; the PR does not add them.

## Limits

The gates measure what CommonMark renders, as `docs/testing/documentation.md` states. External URLs, image builds, and hardware behavior were not validated.

The reference renderers of the probe sets were run offline: micromark 4.0.2 with GFM 3.0.0, and markdown-it-py 4.0.0.
