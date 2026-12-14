# Offline tests

Every test here runs on a build host. None needs a board or a network.

## The suites

| Suite | Command | Covers | Source |
|---|---|---|---|
| Whole branch | `PATCHED_KERNEL=KERNEL_DIR FLEXPTP_TREE=FLEXPTP_DIR tools/local-ci.sh` | the BSP suites below, in order | [`local-ci.sh`](../../tools/local-ci.sh) |
| Board scripts | `sh validation/pb2-tsn/selftest.sh` | init, admission, shaper, link, trace, IRQ placement | [`selftest.sh`](../../validation/pb2-tsn/selftest.sh) |
| Quick board scripts | `sh validation/pb2-tsn/selftest.sh --skip-v13` | the same, without the 10-minute ramp check | [`selftest.sh`](../../validation/pb2-tsn/selftest.sh#L16) |
| Kernel policy | `python3 validation/pb2-tsn/test-cpsw-strict.py KERNEL_DIR` | the strict CPSW patches in a patched tree | [`local-ci.sh`](../../tools/local-ci.sh#L56) |
| Port admission | `python3 validation/pb2-tsn/test-avb-policy.py KERNEL_DIR NEWDIR` | the driver's open, replay, admission and link-up code | [validation README](../../validation/pb2-tsn/README.md#samples) |
| Control relay | `sudo unshare -nm python3 validation/control-relay/test_netns.py --output NEWDIR` | relay rules on veth pairs, including board frames | [`test_netns.py`](../../validation/control-relay/test_netns.py#L4) |
| Embedded bridge option | `python3 tools/test_embedded_bridge.py KERNEL_DIR NEWDIR` | off by default and a no-op when off; the SK's two-port tree, compiled, against its check and the end-station tree | [`test_embedded_bridge.py`](../../tools/test_embedded_bridge.py) |
| Embedded bridge MSRP skeleton | `make -C milan-linux check-bridge` | the propagation tables and rules against three modelled neighbours; the daemon on three veth ports, two of them in a Linux bridge | [`test_msrp_map.c`](../../milan-linux/tests/test_msrp_map.c), [`run-netns-bridge.sh`](../../milan-linux/tests/run-netns-bridge.sh) |
| Embedded bridge gPTP stub | `python3 tools/test_embedded_bridge_gptp.py FLEXPTP_DIR NEWDIR` | the relay interface stub applied on the release source: nothing else changes, no build takes it, its unit test passes and can fail | [`test_embedded_bridge_gptp.py`](../../tools/test_embedded_bridge_gptp.py) |
| flexptpd as built | `python3 tools/test_flexptp.py FLEXPTP_DIR NEWDIR` | the fork's unit tests on the patched source; the servo replayed through five recorded load onsets | [`test_flexptp.py`](../../tools/test_flexptp.py) |
| Documentation | `python3 tools/test_doc_checks.py` | the link, style and placeholder checks | [`test_doc_checks.py`](../../tools/test_doc_checks.py) |
| Privacy scan | `python3 tools/check_privacy.py --commits origin/main..HEAD` | the shapes and listed words in each commit, as [CI](ci.md) runs it | [`check_privacy.py`](../../tools/check_privacy.py) |
| Control and media | `make check` in `milan-linux` | `milan-ctrld`, `milan-mediad`, ADP at link return | [milan-linux: build and test](../../milan-linux/README.md#build-and-test-on-the-host) |
| gPTP | `make -C tests/linux unit` in flexPTP | timestamps, servo, lock across a grandmaster change | [flexPTP: tests](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/linux/README.md#tests) |
| gPTP conformance | `tests/conformance/run.sh --selftest-only` in flexPTP | the conformance harness itself | [flexPTP pin](../../br2-external/package/flexptp-gptp/flexptp.pin) |

`KERNEL_DIR`, `FLEXPTP_DIR` and `NEWDIR` are in the [placeholders table](../README.md#placeholders); `NEWDIR` must not exist yet, the test creates it.

## Preparing the two external trees

| Tree | Steps |
|---|---|
| milan-linux | `cd milan-linux && tools/fetch-milan-fpga.sh --with-submodules && make` |
| flexPTP | clone the fork and check out the pinned commit |

```sh
. br2-external/package/flexptp-gptp/flexptp.pin
git clone "$FLEXPTP_REPO" ../flexptp && cd ../flexptp && git checkout "$FLEXPTP_REV"
```

`make check` takes `../flexptp` unless `FLEXPTP_TREE` names another clone. The test applies this tree's patches to the pinned revision itself.

## Tests behind the classic issues

| Issue | Test | Command |
|---|---|---|
| Link restart not admitted | port admission | `python3 validation/pb2-tsn/test-avb-policy.py KERNEL_DIR NEWDIR` |
| No ADP at link return | ADP link return | `make check-adp-link-return` in `milan-linux` |
| Board frames relayed to Ethernet | board addressed | the relay `test_netns.py` above |
| Rapid reopen stops services | resume burst | `selftest.sh`, line "resume-port under a burst" |
| Lock kept across a grandmaster change | `test_lock_gm_change` | `make -C tests/linux unit` in flexPTP |

See [Reproducing the classic issues](classic-issues.md) for the board side.

## Adding a regression test

Pick the suite that owns the changed file. Then follow its row.

| Changed area | Add | Wire it in |
|---|---|---|
| A board script | a `test-*.sh` beside `selftest.sh`, faking tools | one `expect 0 "what it proves" ...` line |
| A kernel patch | a `test-*.py` reading the patched tree | one line in `tools/local-ci.sh` |
| The control relay | a `check_*` function | call it from `test_netns.py` |
| `milan-linux` | a `tests/test_*.c` program | a build rule and a `check-*` target added to `check` |
| flexPTP | a `tests/linux/test_*.c` program | add it to the `unit` target, in the same patch; `tools/test_flexptp.py` runs it on the patched source |

Each test must fail on the old code. Run it once before the fix to prove that.

Give the `expect` label a sentence a reader can act on.

```sh
expect 0 "resume-port under a burst of reopens: superseded events leave quietly, the stack is never stopped" $SHB "$HERE/test-avb-resume-burst.sh"
```

## References

| Source |
|---|
| [Local CI script](../../tools/local-ci.sh) |
| [Board script self-test: the expect helper](../../validation/pb2-tsn/selftest.sh#L36) |
| [Board script self-test: the resume burst line](../../validation/pb2-tsn/selftest.sh#L80) |
| [Relay test: the board-addressed check](../../validation/control-relay/test_netns.py#L307) |
| [milan-linux Makefile: ADP link return](../../milan-linux/Makefile#L594) |
| [Image build: the admission test runs here](../../build-tdm8-uac2-pb2.sh#L167) |
| [flexPTP: the unit target](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/tests/linux/Makefile#L33) |
| [flexPTP pin](../../br2-external/package/flexptp-gptp/flexptp.pin) |
| [Validation guide](../testing/tdm8-validation.md) |
