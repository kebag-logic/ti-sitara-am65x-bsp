# Versioning

The root [VERSION](../VERSION) file is the single source for the current release. The scheme is MAJOR.MINOR.PATCH.

Every modification producing a new build or a merge to main increments PATCH. The sequence begins 3.96.0, 3.96.1, then 3.96.2.

MINOR or MAJOR changes require an explicit owner decision recorded in [CHANGELOG.md](../CHANGELOG.md).

One version identifies one image. Never rebuild different content under an existing version. Each bump adds a changelog entry.

The build identifier combines X.Y.Z and the short git SHA. The release tag vX.Y.Z belongs on the merge commit and receives a GitHub release.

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
```

Commit the completed changes, run the local checks, then build and validate the images. Publish the branch for review before merging.

Use an NCM/UAC2-patched kernel source and a new receipt directory. Root fixtures require root or noninteractive sudo; the checks retain their receipts.

```sh
PATCHED_KERNEL=/path/to/patched/linux \
CI_OUTPUT_DIR=/path/to/new-ci-results \
  tools/local-ci.sh origin/main
./build-tdm8-uac2-pb2.sh bundle
```

Write the release body from the [release notes template](release-notes-template.md). After merging, tag the merge commit using VERSION. Publish its matching validated bundle and image; never replace assets with different contents.

```sh
git switch main
git pull --ff-only
version=$(cat VERSION)
git tag "v$version"
git push origin "v$version"
```

The bundle manifest, filename, and installed os-release derive their versions through tools/version.py. Documentation reads VERSION instead of duplicating a current-version declaration.

The AEM ENTITY's firmware_version is VERSION too. `milan-bridge.sh` reads `/etc/bsp-version`, which tools/version.py stamps, and gives it to milan-ctrld.
