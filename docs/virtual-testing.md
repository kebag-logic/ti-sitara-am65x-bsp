# Virtual testing under QEMU

`tests/virtual/` boots a built image under QEMU and runs a control-plane smoke set. It needs no board, no root and no network.

It answers one question before a board is touched: does this image start its services and speak AVDECC correctly?

Timing and hardware stay board-only. The section [What it cannot prove](#what-it-cannot-prove) lists exactly what a PASS here does not cover.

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

`smoke` exits 0 when no check fails, 1 when one does, and 2 when the input gives no guest. The report lands beside the prepared guest, or in `--report DIR`.

The report holds `smoke.md`, `smoke.json`, the console log and QEMU's log. The prepared guest is cached in `tests/virtual/work/`, keyed by the input's sha256.

The console log replaces the kernel banner's build user and host with placeholders. A report can become a public CI artifact, and no check needs them.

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
- The two virtio NICs are named eth0 and usb0, then raised with no address.
- SD card mounts, the watchdog, root resizing and RAUC's mark-good are skipped.
- With the AVB stack present, media uses packet sockets, as virtio has one queue pair.
- The shaper only makes the AVB VLAN, as virtio has no mqprio or CBS offload.
- gPTP runs with software timestamps, as virtio has no PHC.
- The media daemon simulates the USB host's clock, as QEMU has no USB device controller.

Each AVB change checks the exact text it replaces. If a service script changes shape, the profile refuses the image instead of guessing.

## The checks

| check | PASS means | SKIP when |
|---|---|---|
| `guest` | aarch64, 4 CPUs, eth0 and usb0 present; the report says whether the kernel is PREEMPT_RT | never |
| `configfs-gadget` | the gadget script builds its UAC2 and network functions, links them, refuses an absent UDC and tears down | no `tdm8-uac2.sh` |
| `adp-discovery` | ENTITY_DISCOVER on eth0 gets ENTITY_AVAILABLE from the entity | no `milan-ctrld` |
| `aecp-descriptors` | READ_DESCRIPTOR returns the ENTITY and the current CONFIGURATION | no entity found |
| `identify` | the IDENTIFY control takes SET_CONTROL 255 then 0, and GET_CONTROL reads each back | no descriptors read |
| `relay-untag` | a priority-tagged ADP frame reaches usb0 untagged, ADP from usb0 reaches eth0, an AAF frame stays off usb0 | no `control-relay.sh` |

A SKIP always names the missing piece. `--require` turns chosen SKIPs into FAILs, so a run on a full image cannot pass by skipping.

Each check has a failing-first case in `selftest.py`. A simulated guest carries the defect, and the self-test proves the check reports FAIL.

## What a PASS proves

- The image boots its own kernel and init on the board's CPU complex.
- Its init scripts start the services in their real order, with the image's own configuration.
- The AVDECC entity answers discovery and AEM commands with well-formed frames.
- The control relay's traffic-control rules copy, untag and block frames as designed.
- The gadget script's configfs work is complete up to binding.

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

A profiled guest differs from the shipped image in the listed ways. A PASS covers that profiled guest, not the shipped bytes.

## In CI

The `virtual-smoke` workflow runs on every pull request and every push to `main`. It runs the self-tests, then the smoke set.

CI boots the pinned public release image from `tests/virtual/public-image.sh`. Its sha256 is checked before boot.

That image has no AVB stack and no real-time kernel. So CI requires `guest` and `configfs-gadget`, and the AVDECC and relay checks SKIP, saying why.

When a public release carries the Milan bridge, the pin moves to it and CI requires every check.

The workflow uses no `if:`, no cache and no action beyond checkout and upload-artifact. So `act` and a plain bash runner reproduce it locally.

## Adding a check

1. Add a method to `SmokeSet` in `checks.py` and list it in `run.py`'s `CHECKS`.
2. SKIP only when the image lacks the feature, and name what is missing.
3. Teach `selftest.py`'s simulated guest the conforming behaviour and one defect.
4. Add the row to the table above, and the limit to the list above.
