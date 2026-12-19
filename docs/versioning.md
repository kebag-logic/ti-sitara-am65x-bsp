# Versioning

The root [VERSION](../VERSION) file is the single source for the current release. The scheme is MAJOR.MINOR.PATCH.

Every modification producing a new build or a merge to main increments PATCH. The 3.x sequence began 3.96.0, 3.96.1, then 3.96.2.

The 4.x sequence begins 4.0.0, 4.0.1, then 4.0.2.

MINOR or MAJOR changes require an explicit owner decision recorded in [CHANGELOG.md](../CHANGELOG.md). 4.0.0 is such a decision: the validated 3.96.42 content, renamed.

VERSION follows [Semantic Versioning 2.0.0](https://semver.org/spec/v2.0.0.html) clause 2: three numbers without leading zeros.

A release candidate for testing appends `-rcN` (clause 9), for example `4.0.2-rc0`. It sorts after 4.0.1 and before 4.0.2, and hosts see the revision of its release (`0x4002`).

Release text may write 4.0.0 as "4.00.00", a display name only.

VERSION, tags, file names and `os-release` always hold `4.0.0`.

## USB device revision

The USB `bcdDevice` field carries the version as four BCD digits (USB 2.0, 9.6.1, the device descriptor).

| Releases | Packing | Examples | Refused at build time |
|---|---|---|---|
| MAJOR below 4 | MINOR and PATCH, two digits each: `0xMMPP` | 3.96.42 gives `0x9642` | MINOR or PATCH above 99 |
| MAJOR 4 to 9 | MAJOR, one-digit MINOR, two-digit PATCH: `0xAMPP` | 4.0.0 gives `0x4000`, 4.0.1 `0x4001`, 4.1.0 `0x4100` | MAJOR above 9, MINOR above 9, PATCH above 99 |

[`tools/version.py`](../tools/version.py#L25) refuses a 4.x VERSION that the rule cannot pack, so no such image is built. At boot, [`usb-bcd-device`](../br2-external/board/common/rootfs-overlay/usr/sbin/usb-bcd-device) packs `VERSION_ID`; anything it cannot pack gives `0x0000` and a diagnostic. [`test-bcd-device.sh`](../validation/usb-ncm/test-bcd-device.sh) covers both ranges.

The 4.x packing never reuses a 3.x value that shipped: every 3.x release had MINOR 96, so its revisions start with `0x96`.

Under the 3.x rule, 4.1.0 would have given `0x0100`, the fixed revision of the MYIR board's gadget ([`setup-uac2-gadget.sh`](../br2-external/board/myir-am62x/rootfs-overlay/usr/sbin/setup-uac2-gadget.sh#L38)).

Under the 3.x rule, 4.0.0 would have given `0x0000`, the value for "unrepresentable".

The 4.x range ends at 4.9.99. A release beyond it needs a new owner decision and a new packing.

One version identifies one image. Never rebuild different content under an existing version. Each bump adds a changelog entry.

The build identifier combines X.Y.Z and the commit's 12-digit SHA.

The release tag vX.Y.Z belongs on the release commit, the commit the images were built from, and receives a GitHub release.

Read the current version and build identity:

```sh
python3 tools/version.py version
python3 tools/version.py build-id
```

To bump the release, first synchronize main and create a branch. Increment PATCH in VERSION, then document the changes in CHANGELOG.md.

```sh
git fetch origin main
git switch -c next-release origin/main
python3 - <<'PY'
from pathlib import Path
p = Path('VERSION')
major, minor, patch = map(int, p.read_text().strip().split('.'))
p.write_text(f'{major}.{minor}.{patch + 1}\n')
PY
python3 tools/version.py version   # refuses a 4.x value bcdDevice cannot hold
```

Commit the completed changes, run the local checks, then build and validate the images. Publish the branch for review before merging.

No pull request is reviewed or merged without a [signed local CI run](developer/ci.md#local-ci-mandatory) at its current head.

Use an NCM/UAC2-patched kernel source and a new receipt directory. Root fixtures require root or noninteractive sudo; the checks retain their receipts.

```sh
PATCHED_KERNEL=/path/to/patched/linux \
FLEXPTP_TREE=/path/to/flexptp \
CI_OUTPUT_DIR=/path/to/new-ci-results \
  tools/local-ci.sh origin/main
./build-tdm8-uac2-pb2.sh bundle
```

Write the release body from the [release notes template](release-notes-template.md).

## Tagging and merging

Since 3.96.42 the images rebuild byte for byte from the commit they were built from ([Rebuilding a release](build/reproducible-build.md)).

Its committer date is every build date, and its SHA is in the build ID.

So the tag goes on that commit, and the branch reaches main without rewriting it.

| Step | Rule |
|---|---|
| Merge | a merge commit; never squash or rebase the release branch |
| Tag | `vX.Y.Z` on the release commit, the merge's second parent; never on the merge commit |
| Assets | the validated bundle and image built from that commit; never replace them with different contents |

```sh
git switch main
git pull --ff-only
version=$(cat VERSION)
git tag "v$version" HEAD^2    # HEAD is the merge commit of the release branch
git push origin "v$version"
```

Check before pushing: `git show -s --format=%h "v$version"` gives the SHA in the image's `BUILD_ID`.

The bundle manifest, filename, and installed os-release derive their versions through tools/version.py. Documentation reads VERSION instead of duplicating a current-version declaration.

The AEM ENTITY's firmware_version is VERSION too. `milan-bridge.sh` reads `/etc/bsp-version`, which tools/version.py stamps, and gives it to milan-ctrld.
