# Reading a release page

Every release has one page on GitHub.

The [release notes template](../release-notes-template.md) fixes its order.

## The page, top to bottom

| Section | What it tells you | What good looks like |
|---|---|---|
| Title | board and version | `PocketBeagle 2 + Ethernet Cap rev B — 3.96.39 (Bosphorus bridge)` |
| Status | what was checked, and where | the exact binaries ran on a board |
| What's new | one line per visible change | matches the [changelog](../../CHANGELOG.md) |
| Boot and gPTP times | measured start-up times | entity seen in under 20 s |
| Latency, CPU | estimates and one measured load | CPU well below 100 % |
| In-house qualification | the in-house test campaign verdict | **PASS** |
| Known issues | what is still open | read every line; each names its effect |
| Checksums | file fingerprints | your download's `sha256sum` matches |

"In-house qualification" is the internal test campaign.

Its detailed results are not published.

## The version number

| Part | Example | Meaning | Source |
|---|---|---|---|
| Version | `3.96.39` | MAJOR.MINOR.PATCH | [Versioning](../versioning.md) |
| PATCH | `39` | goes up by one for every new build | [Versioning](../versioning.md) |
| MINOR, MAJOR | `96`, `3` | change only by owner decision | [Versioning](../versioning.md) |
| Tag | `v3.96.39` | marks the published source | [Versioning](../versioning.md) |
| `bcdDevice` | `0x9639` | MINOR and PATCH, as the computer sees it | [Image build](../integrator/image-build.md#version-to-usb-device-revision) |

## Where to read the version

| Where | Command or place | Shows |
|---|---|---|
| On the board | `grep VERSION_ID /etc/os-release` | `VERSION_ID="3.96.39"` |
| Linux computer | `lsusb -v -d 1d6b:0104` and find `bcdDevice` | `bcdDevice 96.39` |
| Windows computer | the device's hardware IDs | revision `9639` |
| Controller app | the entity's firmware version | `3.96.39` |

Sources: [version tool](../../tools/version.py), [Windows hosts](../windows-hosts.md), [Versioning](../versioning.md).

## Worked example

A computer shows `bcdDevice 96.38`.

The release page says `3.96.39`.

| Question | Answer |
|---|---|
| Which image runs? | 3.96.38, one build older |
| Is it a problem? | Check "What's new" in 3.96.39 |
| What to do? | Ask the integrator to install the 3.96.39 bundle |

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
| [Versioning](../versioning.md) |
| [Changelog](../../CHANGELOG.md) |
| [Windows hosts](../windows-hosts.md) |
