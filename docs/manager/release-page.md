# Reading a release page

Every release has one page on GitHub.

The [release notes template](../release-notes-template.md) fixes its order.

## The page, top to bottom

| Section | What it tells you | What good looks like |
|---|---|---|
| Title | board and version | `PocketBeagle 2 + Ethernet Cap rev B — 4.00.00 (Bosphorus bridge)` |
| Status | what was checked, and where | the exact binaries ran on a board |
| What's new | one line per visible change | matches the [changelog](../../CHANGELOG.md) |
| Boot and gPTP times | measured start-up times | entity seen in under 20 s |
| Latency, CPU | estimates and one measured load | CPU well below 100 % |
| In-house qualification | the in-house test campaign verdict | **PASS** |
| Known issues | what is still open | read every line; each names its effect |
| Checksums | file fingerprints, and the bundle payload's | your download's `sha256sum` matches; a rebuild from the tag matches too |

"In-house qualification" is the internal test campaign.

Its detailed results are not published.

## The version number

| Part | Example | Meaning | Source |
|---|---|---|---|
| Version | `4.0.0` | MAJOR.MINOR.PATCH | [Versioning](../versioning.md) |
| Display name | `4.00.00` | the same version with two-digit MINOR and PATCH; page text only | [Versioning](../versioning.md) |
| PATCH | `0` | goes up by one for every new build | [Versioning](../versioning.md) |
| MINOR, MAJOR | `0`, `4` | change only by owner decision | [Versioning](../versioning.md) |
| Tag | `v4.0.0` | marks the published source, the exact commit the files were built from | [Versioning](../versioning.md#tagging-and-merging) |
| `bcdDevice` | `0x4000` | MAJOR, MINOR and PATCH, as the computer sees it | [Versioning](../versioning.md#usb-device-revision) |

## Where to read the version

| Where | Command or place | Shows |
|---|---|---|
| On the board | `grep VERSION_ID /etc/os-release` | `VERSION_ID="4.0.0"` |
| Linux computer | `lsusb -v -d 1d6b:0104` and find `bcdDevice` | `bcdDevice 40.00` |
| Windows computer | the device's hardware IDs | revision `4000` |
| Controller app | the entity's firmware version | `4.0.0` |

Sources: [version tool](../../tools/version.py), [Windows hosts](../windows-hosts.md), [Versioning](../versioning.md).

## Worked example

A computer shows `bcdDevice 96.42`.

The release page says `4.00.00`.

| Question | Answer |
|---|---|
| Which image runs? | 3.96.42, the last 3.x build |
| Is it a problem? | Check "What's new" in 4.0.0: it is 3.96.42's content, renamed, so nothing functional is missing |
| What to do? | Ask the integrator to install the 4.0.0 bundle, so the board reports the released version |

## Reading a known issue

Take this line from the 3.96.39 page:

> First advertisement after power-on.
>
> Over ten timed resets the first Ethernet entity advertisement arrived after a median of 10.6 s. All ten were within 20 s; two met the 10 s target.

| Question | Answer |
|---|---|
| Effect | the board appears on the network about 11 s after power-on |
| Limit | under 20 s: met in ten of ten |
| Stretch goal | under 10 s: met in two of ten |
| Action | none for users; tracked for a later release |

## References

| Source |
|---|
| [Release v3.96.39 page](https://github.com/kebag-logic/ti-sitara-am65x-bsp/releases/tag/v3.96.39) |
| [Release notes template](../release-notes-template.md) |
| [Rebuilding a release from its tag](../build/reproducible-build.md) |
| [Versioning](../versioning.md) |
| [Changelog](../../CHANGELOG.md) |
| [Windows hosts](../windows-hosts.md) |
