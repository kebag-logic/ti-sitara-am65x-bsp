# USB-to-Milan NCM acceptance

The USB-to-Milan profile selects `TDM8_NET_FUNCTION=ncm`.

Other profiles keep ECM unless explicitly changed.

`TDM8_ECM=yes` remains the network enable flag; its two address variables and `TDM8_USB0_IP` retain their existing policy and private overlay overrides.

The builder requests the kernel-required `usb%d` name template and verifies the assigned interface is `usb0` before applying its IP policy.

The product, VID/PID and audio attributes are unchanged.

Both PB2 gadget builders read `VERSION_ID` from `/etc/os-release` before binding.
For a canonical numeric `MAJOR.MINOR.PATCH` with MAJOR below 4, the four
BCD nibbles hold two decimal digits each for minor and patch. Thus 3.96.28
gives `0x9628` and 3.96.5 gives `0x9605`. From MAJOR 4 to 9 they hold the
major, a one-digit minor and a two-digit patch: 4.0.0 gives `0x4000` and
4.1.0 gives `0x4100`. A missing, malformed or duplicate field, a minor or
patch above 99 (including 3.100.1), or a 4.x minor above 9 emits a
diagnostic and uses `0x0000`. Overflow never wraps. A failed descriptor write
stops setup before bind.

UAC2 is linked first, retaining interfaces 0, 1, 2 in the duplex profile.

NCM uses interfaces 3 and 4.

Never reorder the configuration symlinks.

No MS compatible ID is applied to audio: the UAC2 driver binds by class.

## Kernel/build integration

The pinned kernel already has `f_ncm` and `os_desc/interface.ncm`.

Its normal configfs `use`, `b_vendor_code` and `qw_sign` only implement OS 1.0, however.

`res/tdm8-pb2/apply-ncm-kernel.sh` applies `ncm-patches/` in order.

Patch 0001 adds an opt-in `use_ms_os_20` attribute, BOS platform capability and vendor-IN request handling at wIndex 7.

Patch 0002 adds an NCM `if_ctrl_name` attribute: the control interface's string (iInterface). The profile sets it from `TDM8_NCM_NAME`.

Patch 0003 moves u_ether's network work out of the USB completions into a threaded NAPI poll. The completions only queue each transfer. The poll then unwraps and delivers what came in (through GRO), frees what went out and wakes the transmit queue. Before, all of it ran in the USB controller's interrupt thread, on the playout's CPU, ahead of the audio's isochronous requests. `avb-irq.sh usbnet` places the poll's thread (`napi/usb0-*`) on `AVB_USB_NET_CPU`. Only `u_ether.ko` changes.

`res/tdm8-pb2/apply-uac2-kernel.sh` then applies `uac2-patches/`. Its 0001 adds f_uac2's `c_req_number`: the requests queued on the host-to-board endpoint alone. The profile sets 16 from `TDM8_OUT_REQ_NUMBER`; the board-to-host endpoint keeps `TDM8_REQ_NUMBER`.

The PocketBeagle build's `shim` step applies both.

Custom builds bypassing `shim` must patch their kernel build tree explicitly. Merge the NCM gadget/host symbols from `res/kernel/bosphorus_am62x_defconfig`.

Rebuild the kernel and matching modules, then stage them together with the new rootfs.

The extension projects compatible IDs from the existing per-function table, using interface numbers assigned at bind.

It rejects extended properties rather than silently omitting them, and supports no alternate enumeration.

It is disabled by default and leaves OS 1.0 available when enabled.

The gadget builder refuses an NCM setup if the kernel lacks the new attribute.

With `TDM8_NCM_NAME` set, it also refuses a kernel lacking `if_ctrl_name`, before binding.

Windows still names the adapter after its in-box INF ("UsbNcm Host Device"). Only a signed INF of our own changes that.

**Private overlays:** if they replace `/etc/avb/uac2-milan.env`, add `TDM8_NET_FUNCTION=ncm` there too, preserving the existing addresses, serial, audio settings and product string. Keep its `usb-net.env` line too: it reads the owner's RNDIS selection (docs/integrator/usb-rndis.md).

Inspect the final assembled rootfs, not only the public source profile.

Deploy through the normal next-boot image process; these tests do not require restarting a live gadget.

## Desk tests

From the BSP root, with an isolated patched kernel tree:

```sh
res/tdm8-pb2/apply-ncm-kernel.sh /path/to/kernel
res/tdm8-pb2/apply-uac2-kernel.sh /path/to/kernel
validation/usb-ncm/selftest.sh /path/to/kernel /path/to/new-results
```

No root or USB access is used.

The production shell builder runs against a regular-file configfs emulator with all system paths redirected and all hardware commands stubbed.

A second emulated kernel lacks `if_ctrl_name`: the builder must stop before binding.

Scratch output is retained.

The C test compiles the actual kernel descriptor serializer with ASan/UBSan and host stubs.

It checks short and oversized reads, wrong recipient/direction/index/value, function scope, invalid configuration and buffer limits.

The Python parser checks the resulting bytes independently and rejects eight mutations.

`fixtures/pre-ncm.json` came from the unmodified builder: the checker rejects it.

`fixtures/ncm-ms-os-20.json` combines the changed builder's configfs dump with the patched kernel serializer's BOS and control-response bytes.

These are **desk fixtures, not a physical USB capture**.

The baseline failure log is in the private handoff.

To check a fixture:

```sh
python3 validation/usb-ncm/check-descriptors.py fixture.json
```

Device acceptance needs a read-only configfs export with the same `files` keys. Confirm function bind order using `lsusb -v`.

Retain actual BOS and OS 2.0 bytes from a host enumeration capture.

Put the complete BOS response in `bos_hex`, the 8-byte setup request in `setup_hex`, and the vendor request's data response in `ms_os_20_hex`.

Use the full 46-byte read, not its preliminary short read.

`lsusb -v` shows BOS but does **not** by itself prove the vendor response; capture that response with USBPcap/usbmon or a host read-only control transfer.

Retain the raw capture privately.

Confirm the NCM IAD/control interface is class 02/subclass 0d, its data interface class 0a, and the CDC NCM functional descriptor is present.

## Linux host acceptance (board test)

The host needs `CONFIG_USB_USBNET` and `CONFIG_USB_NET_CDC_NCM` (built-in or modules); `cdc_ncm` should load from the USB modalias.

An ECM-only explicit module list needs `cdc_ncm` added.

Do not unload `cdc_ether`: other links may still need it.

Keep the existing host MAC-matched static address profile.

Find the actual interface by its provisioned host MAC and USB path, then run:

```sh
validation/usb-ncm/check-linux-host.sh HOST_NETDEV DEVICE_CONTROL_IP [NCM_NAME]
```

Give the profile's `TDM8_NCM_NAME` as `NCM_NAME`: the host's sysfs must show that string for the NCM control interface.

Repeat on each Linux host role, including a peer board when it is actually a USB host.

A board merely serving as an Ethernet peer is not exercising `cdc_ncm`.

Read `lsusb -t`/`ethtool -i` for the bound driver and `lsusb -v` for the NCM/audio layout.

Test ordinary MTU 1500 unicast and AVDECC multicast in both directions with the control bridge enabled.

Re-run the bit-exact USB soak under control traffic: NCM changes the bulk transfer path and batching.

Desk tests and compilation do not establish link or audio performance.

See [Windows acceptance](WINDOWS.md) for laptop checks and source references.

## NCM bulk pacing

Build the kernel with the bridge NCM patches. In a disposable Linux VM with
`dummy_hcd`, `cdc_ncm`, configfs, network namespaces and veth, install the
the bridge overlay's `usb-net-priority.sh` and both `usb-net-*.bpf` files in their
normal locations. Apply the test-only bulk/dummy-hcd-meter.patch to the guest kernel source, build its dummy HCD module, and load it with ref_mbps equal to the rate under test in a fresh guest. Mount configfs and run as root. The test discovers the
host half of its own NCM function by MAC and binds only to `dummy_udc.0`.

```sh
cd validation/usb-ncm/bulk
cc -O2 -Wall -Wextra -Werror markers.c -o markers
cc -O2 -Wall -Wextra -Werror gso-priority.c -o gso-priority
cc -O2 -Wall -Wextra -Werror rt-probe.c -o rt-probe
mkdir run50
./run.sh run50 50
python3 grade.py run50
```

Repeat in a fresh VM with `run2 2` to exercise a lower configfs setting.
The grader can run on the build host if the VM lacks Python. It checks TCP
receiver goodput, gadget byte counters, control delivery in both directions
and captured frame order during saturation. Capture directories survive
the test. Single-direction TCP and 64-byte unlimited UDP exercise both
endpoints. The independent HCD meter tracks the maximum byte excess above
the configured slope across every interval of bulk copies, in each direction.
The allowed excess is one request. The 2 Mbit/s run also captures ADP sent
during a 32-segment UDP send. Only one selected datagram may precede it.
The VM also exercises close/open and USB unbind/rebind. The fake-configfs
and serializer selftests require a C compiler, zlib development headers and Python.

With three vCPUs, repeat in separate boots with a fresh output directory
and a third argument of `rt-spin` or `rt-duty` at 50 Mbit/s. These rows
pin gadget NAPI at FIFO 20 and contend for CPU 0 at FIFO 2. They check
all 1,100 AECP markers both at dequeue and on host receipt, and bound p99
at 50 ms. The host receiver signals readiness before the hog starts.
