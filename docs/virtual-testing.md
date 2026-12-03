# Virtual testing under QEMU

`tests/virtual/` boots a built image under QEMU and runs a control-plane smoke set. It needs no board, no root and no network.

It answers one question before a board is touched: does this image boot, run its init scripts, and answer the smoke set's AVDECC commands as it should?

Timing and hardware stay board-only. The section [What it cannot prove](#what-it-cannot-prove) lists exactly what a PASS here does not cover.

## Requirements

The scripts' comments cite these by ID.

| ID | requirement |
|---|---|
| VT-1 | One command turns a built bundle or image into a guest and boots it, with the image only read. |
| VT-2 | The smoke set reports PASS, FAIL or SKIP per check, with one line saying why. |
| VT-3 | An AVDECC answer counts only if it is the entity's well-formed reply to the command sent. |
| VT-4 | No root, tap, bridge or host network; no build user or host in a report. |
| VT-5 | The guest differs from the image only in the profile changes listed below. |
| VT-6 | Each check has a self-test that fails it for its stated reason. |
| VT-7 | CI runs the self-tests and the smoke set on every pull request, and `act` reproduces it. |

## One command

```sh
tests/virtual/host-deps.sh            # lists missing host tools; --install adds them on Debian or Ubuntu
tests/virtual/run.py smoke INPUT      # boots INPUT and runs every check
tests/virtual/run.py smoke INPUT --require all   # a SKIP counts as a FAIL
tests/virtual/run.py boot INPUT       # an interactive root console; Ctrl-A X quits
python3 -I tests/virtual/selftest.py  # the host-side self-tests, no QEMU
```

INPUT is a RAUC bundle, a root file system tarball or an SD card image. Compressed images work too. The content decides, never the file name.

A RAUC bundle needs `unsquashfs`. Set `UNSQUASHFS` to Buildroot's `output/host/bin/unsquashfs` when the host has none.

`smoke` exits 0 when no check fails, 1 when one does, and 2 when the input or QEMU gives no guest. `prepare` exits 2 the same way.

`boot` exits 0 when QEMU ends normally: Ctrl-A X, or the guest powers off.

It exits 2 when QEMU cannot start, ends with an error status, or is killed by a signal.

Exit 2 always comes with a one-line reason. A failed staging tool, a profile refusal included, passes on the end of its own error output.

Damaged compressed input, such as a truncated download, is exit 2 too. A usage error, such as an unknown `--require` name, exits 2 before anything is prepared.

The report lands beside the prepared guest, or in `--report DIR`.

The report holds `smoke.md`, `smoke.json`, the console log and QEMU's log. The prepared guest is cached in `tests/virtual/work/`, keyed by the input's sha256.

A cache record that does not read back whole counts as stale, so the guest is prepared again.

The console log, the report and error messages replace the kernel banner's build user and host with placeholders. No check needs them, and a report can become public.

A banner cut off before its closing parenthesis, by a timeout or by QEMU's exit, loses everything after the parenthesis.

## The virtual machine

| part | what QEMU gives |
|---|---|
| CPU | `virt` machine, GICv3, four Cortex-A53, 1 GiB, multi-threaded TCG |
| kernel | the image's own: `/boot/Image*` in the root, else the extlinux default |
| root | a copy of the image's root on a snapshot drive; the input is never written |
| eth0 | a virtio NIC whose frames reach a host socket |
| usb0 | a second virtio NIC standing in for the USB gadget's network function |
| console | the PL011 serial port, reached through a private socket |

Each NIC is a Unix datagram socket carrying whole Ethernet frames. There is no tap, no bridge and no privilege. No frame reaches a host network.

The kernel command line keeps the board's CPU isolation. Without it, a real-time kernel under TCG starved RCU.

The kernel's embedded configuration must enable every option in `tests/virtual/kernel/virt.config`. Both the public release kernel and the Milan bridge's real-time kernel already do.

### What the profile changes

`guest-profile.sh` adapts the copied root before boot. Every change is printed on the console and recorded in the report.

- The board's serial getty is off; a root shell runs on the PL011.
- Kernel messages are kept off the console (`dmesg -n 1`), because the host types commands into it.
- The two virtio NICs are named eth0 and usb0 before rcS, then raised with no address.
- `/etc/network/interfaces` is replaced: loopback only, no address and no DHCP client.
- SD card mounts are removed from `/etc/fstab`.
- The watchdog, root resizing, the PHC timestamp worker (`S41ptp0prio`) and RAUC's mark-good are skipped.

With the Milan bridge's AVB services present, three scripts change. Each change replaces the lines of one function, `start()`:

- `avb-shaper.sh`: `start()` keeps the board's `vlan_up` and its qdisc and class A file cleanup. It drops the TX channel, PHY, mqprio and CBS setup virtio lacks.
- `avb-gptp.sh`: flexptpd takes software timestamps (`-s`), as virtio has no PHC.
- `milan-bridge.sh`: the media daemon simulates the USB host (`-S 0`), as QEMU has no USB device controller. Without `-x`, it uses packet sockets, as virtio has one queue pair.

`avb.env` is never edited, so every setting in it stays as the image has it.

An image without these scripts keeps its services unchanged. Another AVB stack, such as the myir board's, boots as built.

### How the profile checks a script

The profile never parses or runs an image's scripts. It edits a script only in a version that `tests/virtual/profile-pins.txt` lists by sha256.

Each pin names the script, the sha256 of the whole file, and the first and last line of its `start()`.

A maintainer adds a pin after reading that exact file. Those lines are its one top-level `start()`, and its dispatch runs `start()` alone for `start`.

Nothing at the top level of that file redefines, unsets, aliases or bypasses `start()`.

The profile replaces exactly those lines with its own `start()`. Every other byte and the file's mode stay as the image has them. The report records the version's sha256.

Any other version is refused, with one line naming the script and its sha256. So a changed script is read again before the profile edits it.

Before any change, the profile checks the pin itself. It must have four fields, and its two line numbers must be decimal, at least 1, with no leading zero.

The first line must be `start() {`. The second must be the first line after it that is exactly `}`.

That check refuses a pin ending on another function's closing brace. It is not a parser, so a `start()` holding a line that is exactly `}` cannot be pinned.

Every path the profile reads or writes, and every directory on its way, is checked first. A symbolic link there is refused: the host would resolve it outside the image.

A FIFO or device where the profile reads or writes a file, or a file where it needs a directory, is refused. Each refusal is one line naming the path.

The profile writes below the root only through that check. It builds new files in a private directory of its own, then writes them in place.

Names an input chooses for the host to open are checked the same way, for example a bundle's rootfs file or `/boot/Image`.

Such a name is refused if it holds a NUL or `..`, is absolute, or leads out of the input through a link.

To add a pin for a new version:

1. Take the script out of the input, for example with `unsquashfs -cat`, `tar -xOf` or `debugfs -R "cat <path>"`.
2. Read all of it, and note its `sha256sum`.
3. Take the line numbers from `grep -n '^start() {$'` and the first `grep -n '^}$'` line after it.

## The checks

| check | PASS means | SKIP when |
|---|---|---|
| `guest` | aarch64, 4 CPUs, eth0 and usb0 present; the report says whether the kernel is PREEMPT_RT | never |
| `configfs-gadget` | the gadget script builds its UAC2 and network functions and links them; the kernel refuses the absent UDC; it tears down | no `tdm8-uac2.sh` |
| `adp-discovery` | ENTITY_DISCOVER on eth0 gets ENTITY_AVAILABLE from the entity | no `milan-ctrld` |
| `aecp-descriptors` | READ_DESCRIPTOR returns the ENTITY and the current CONFIGURATION | as `adp-discovery`, or it FAILed |
| `identify` | the current configuration has an IDENTIFY control; it takes SET_CONTROL 255 then 0, and GET_CONTROL reads each back | as `aecp-descriptors`, or it FAILed |
| `relay-untag` | a priority-tagged ADP frame reaches usb0 untagged, ADP from usb0 reaches eth0, an AAF frame stays off usb0 | no `control-relay.sh` |

A SKIP names the missing piece. A check that needs an earlier one's result repeats that SKIP, or names the earlier check that FAILed.

`--require` turns chosen SKIPs into FAILs, so a run on a full image cannot pass by skipping.

An AEM response counts only if it comes from the entity to this controller and names the entity and the command.

Its sequence ID must also match, its `sv` and version must be 0, and it must not be unsolicited.

A READ_DESCRIPTOR response must carry the descriptor asked for, in the configuration asked for. Descriptors shorter than their fixed fields are refused.

When ADP marks `identify_control_index` valid, it must name one of the IDENTIFY controls the descriptors show, and that one is tested.

Without a valid index, the configuration must have exactly one IDENTIFY control. Nothing would say which of several to test.

Each check has failing-first cases in `selftest.py`. A simulated guest carries a defect, and the self-test proves the check FAILs, for the stated reason.

## What a PASS proves

- The image boots its own kernel and init on the board's CPU complex, and rcS runs to completion.
- The services the checks probe are running: `milan-ctrld`, and the control relay by its own status.
- The entity answers the smoke set's discovery and AEM commands, with the fields the checks validate.
- The control relay copies, untags and blocks the three probe frames as designed.
- The gadget script builds and links every function, and fails only at binding, for the absent UDC.

Init scripts the checks do not probe may fail without a FAIL here. Their output is in the console log.

## What it cannot prove

TCG is not a timing model. Guest time stretches and jumps with host load, so nothing measured here says anything about the board.

- No latency, jitter or scheduling result: interrupt threads, PREEMPT_RT priorities and CPU isolation behave differently.
- No gPTP accuracy: there is no PHC and no hardware timestamp.
- No media timing: there is no TDM, no McASP and no audio clock.
- No stream shaping: CBS and mqprio are replaced by a plain VLAN.
- No AF_XDP: media uses packet sockets on one queue pair.

The board's hardware is absent, so none of its drivers run here.

- No CPSW switch, PHY or link behaviour.
- No USB device controller, so no USB host enumerates the gadget.
- No SD card, U-Boot, RAUC slot switch or watchdog.

Interoperability is limited to the frames the smoke set itself sends. Other controllers and other entities are board work.

The AVDECC checks validate the fields they read, not every field of every PDU. Full protocol conformance is board work too.

A profiled guest differs from the shipped image in the listed ways. A PASS covers that profiled guest, not the shipped bytes.

## In CI

The `virtual-smoke` workflow runs on every pull request and every push to `main`. It runs the self-tests, then the smoke set.

CI boots the pinned public release image from `tests/virtual/public-image.sh`. Its sha256 is checked before boot.

That image has no AVB stack and no real-time kernel. So CI requires `guest` and `configfs-gadget`, and the AVDECC and relay checks SKIP, saying why.

When a public release carries the Milan bridge, `tests/virtual/public-image.sh` moves to it and CI requires every check.

The workflow uses no `if:`, no cache and no action beyond checkout and upload-artifact. So `act` and a plain bash runner reproduce it locally.

## Adding a check

1. Add a method to `SmokeSet` in `checks.py` and list its name in `SmokeSet.CHECKS`, the one list `run.py` reads too.
2. SKIP only when the image lacks the feature, and name what is missing.
3. Teach `selftest.py`'s simulated guest the conforming behaviour and one defect, and assert the FAIL's reason.
4. Add the row to the table above, and the limit to the list above.
