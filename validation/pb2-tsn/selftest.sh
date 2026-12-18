#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Self-test of the validation kit itself (checks V1.1, V1.2, V1.3), on a host
# with python3. No board, no network.
#
#   V1.1  every script gives the expected verdict on the committed samples,
#         including one failing sample per script
#   V1.2  latency-peer.py reports known injected latencies within 1 us
#         (nanosecond and microsecond captures, across a 32-bit AVTP wrap)
#   V1.3  ramp-check.py finds one dropped frame, one repeated frame and one
#         flipped bit, each at its position, in a 10-minute 8-channel ramp
#
# usage: selftest.sh [--skip-v13]
#   BUSYBOX=/path/to/busybox selftest.sh   runs the board scripts under BusyBox ash/awk
#
# Exit 0 = every check passed, 1 = a check failed.

set -u

HERE=$(cd "$(dirname "$0")" && pwd)
S=$HERE/samples
PY="python3 -I"
SKIP_V13=no
[ "${1:-}" = --skip-v13 ] && SKIP_V13=yes
FAILS=0
T=$(mktemp -d) && [ -n "$T" ] && [ -d "$T" ] || { echo "$0: no temporary directory (mktemp): not run" >&2; exit 1; }
trap 'rm -rf "$T"' EXIT INT TERM

ok()   { echo "  ok    $*"; }
bad()  { echo "  FAIL  $*"; FAILS=$((FAILS + 1)); }

# run a command, compare its exit code
expect() { # <want rc> <label> <cmd...>
	w=$1; l=$2; shift 2
	"$@" > "$T/out" 2>&1; r=$?
	if [ "$r" -eq "$w" ]; then ok "$l (exit $r)"; else bad "$l: exit $r, want $w"; sed 's/^/        /' "$T/out" | tail -5; fi
}

# the board scripts: plain sh, or BusyBox applets first in PATH
SH=sh
BBENV=
if [ -n "${BUSYBOX:-}" ]; then
	mkdir -p "$T/bb"
	for a in sh awk sed cat dirname basename rm mkdir sort tail head grep tr cut wc sleep mv touch ls expr; do
		ln -s "$BUSYBOX" "$T/bb/$a"
	done
	SH="env PATH=$T/bb:$PATH $T/bb/sh"
	BBENV="env PATH=$T/bb:$PATH"
	echo "board scripts run under $BUSYBOX"
fi
# the boot-order tests: their scripts and every tool the board takes from
# BusyBox (od, kill and date as well), BusyBox's first
SHB=sh
if [ -n "${BUSYBOX:-}" ]; then
	mkdir -p "$T/bbb"
	for a in "$T"/bb/* od kill date; do ln -s "$BUSYBOX" "$T/bbb/${a##*/}"; done
	SHB="env PATH=$T/bbb:$PATH $T/bbb/sh"
fi

expect 0 "pause off before first ifup" $PY "$HERE/test-pause-pre-up.py"

expect 0 "avb-trace.sh: persistent daemon trace on a procfs fixture" sh "$HERE/test-avb-trace.sh"

echo "V1.1 every script on the committed samples"
for s in check-rt.sh check-gptp.sh check-shaper.sh check-usbnet.sh check-prio.sh; do
	expect 0 "$s --self-test" $SH "$HERE/$s" --self-test
done
expect 0 "avb-shaper.sh's PHY step (link modes, flow control off), ethtool faked" sh "$HERE/test-shaper-phy.sh"
expect 0 "test-strict-psil.sh: the B5 arm checked, the flood steered, the capture on the peer's disk, tools faked" sh "$HERE/test-strict-psil-host.sh"
expect 0 "grade-psil.py: B5 graded per AAF stream and CRF on a four-AAF-plus-CRF fixture" $PY "$HERE/test-grade-psil.py"
expect 0 "avb-link.sh check: no flow control, no EEE, ethtool and milan-phyreg faked" sh "$HERE/test-link-check.sh"
expect 0 "avb-gptp.sh start: at boot back once flexptpd has made its status block; a restart waits its second" $SHB "$HERE/test-gptp-start.sh"
expect 0 "milan-bridge.sh start: milan-mediad as soon as milan-ctrld's datapath block is there; failures as before" $SHB "$HERE/test-bridge-start.sh"
expect 0 "parallel PB2 init and admission barrier" $SHB "$HERE/test-rc-parallel.sh"
expect 0 "early AVB startup, port failure and fallback" $SHB "$HERE/test-avb-early.sh"
expect 0 "S95avb restart: the queues before the PHY attach, the RX steering while it trains, admission last; every failure closes the port" $SHB "$HERE/test-avb-restart-min.sh"
expect 0 "resume-port under a burst of reopens: superseded events leave quietly, the stack is never stopped" $SHB "$HERE/test-avb-resume-burst.sh"
expect 0 "S06usb_gadgets: the AVB gadget once, before udev; S99usb_gadgets keeps its stop" $SHB "$HERE/test-usb-gadgets-early.sh"
expect 0 "avb-irq.sh's usbnet step, on sysfs and procfs trees of their own" sh "$HERE/test-irq-usbnet.sh"
expect 0 "avb-irq.sh's usbprio step, on a procfs tree of its own" sh "$HERE/test-irq-usbprio.sh"
expect 0 "avb-irq.sh's mmcprio step, on a procfs tree of its own" sh "$HERE/test-irq-mmcprio.sh"
expect 0 "avb-irq.sh's napi, napi-verify and check steps, on procfs and sysfs trees of their own" sh "$HERE/test-irq-napi.sh"
expect 0 "S95avb failing closed on an A/B card: not marked good, the deadline's reboot (the evidence saved to /data first), the chooser's other slot" sh "$HERE/test-boot-chain.sh"
expect 0 "the same on the SK-AM62B-P1's card: its chooser, pb2-boot.cmd.in through res/ab/sk-boot.sed" env BOOT_BOARD=sk sh "$HERE/test-boot-chain.sh"
expect 0 "the SK's boot script differs from the PocketBeagle 2's only in its LEDs, device tree and boot tag" sh "$HERE/../../res/ab/test-sk-boot-cmd.sh"
expect 0 "board-detect.sh: the SK's board data from the device tree, nothing on a PocketBeagle 2" sh "$HERE/test-board-detect.sh"
expect 0 "avb-management.sh over avb-irq.sh and avb-cgroup.sh: CPU 0 policy by queue, fail closed" $PY "$HERE/test-management.py"
if unshare -rnm true 2>/dev/null && command -v cc > /dev/null; then
	expect 0 "milan-napi against this host's kernel, on a veth" sh "$HERE/test-milan-napi.sh"
else
	echo "  skip  milan-napi on a veth: no unprivileged user namespaces (unshare -rnm) or no cc"
fi
expect 0 "trace-skip-analyze.py: the longest work before a talker skip, on synthetic traces" $PY "$HERE/test-trace-skip-analyze.py"
if command -v cc > /dev/null; then
	expect 0 "trace-skip.sh and its trigger: the trace frozen at a skip, on a fake tracefs and media block" sh "$HERE/test-trace-skip.sh"
else
	echo "  skip  trace-skip on a fake tracefs: no cc"
fi
expect 0 "avb-cgroup.sh: logins confined to CPU 0, on procfs and cgroup2 trees of their own" sh "$HERE/test-cgroups.sh"
expect 0 "S99bootgood: the AVB port expected from the booted device tree, on fake roots" sh "$HERE/test-bootgood-port.sh"
# the traffic order: avb-shaper.sh's layout and avb-prio.sh on a veth, frame by
# frame, in a user, network and mount namespace of its own (unshare -rnm)
if unshare -rnm true 2>/dev/null; then
	expect 0 "the traffic order: avb-shaper.sh's layout and avb-prio.sh, frame by frame, on a veth" \
		$BBENV sh "$HERE/test-prio-netns.sh"
else
	echo "  skip  the traffic order on a veth: no unprivileged user namespaces (unshare -rnm)"
fi
expect 0 "aaf-analyze pass sample (A3.1/A3.2 criteria)" $PY "$HERE/aaf-analyze.py" "$S/aaf-pass.pcap" \
	--stream 020000fffe000012 --expect-rate 8000 --rate-tol-ppm 2000 --expect-step-ns 125000 \
	--expect-format INT_32BIT --expect-channels 8 --expect-nsr 48000 --expect-spf 6 --expect-bit-depth 32 \
	--expect-vid 2 --expect-pcp 3 --max-arrival-dev-us 5 --wav "$T/pass.wav"
expect 1 "aaf-analyze fail sample (gap, tv=0, step)" $PY "$HERE/aaf-analyze.py" "$S/aaf-fail.pcap" \
	--expect-step-ns 125000 --wav "$T/fail.wav" --stream 020000fffe000013
expect 1 "aaf-analyze pass sample against the wrong format" $PY "$HERE/aaf-analyze.py" "$S/aaf-pass.pcap" \
	--expect-channels 2
expect 2 "aaf-analyze usage error" $PY "$HERE/aaf-analyze.py" "$T/missing.pcap"
expect 0 "ramp-check on the payload of the pass capture" $PY "$HERE/ramp-check.py" "$T/pass.wav"
expect 1 "ramp-check on the payload of the fail capture" $PY "$HERE/ramp-check.py" "$T/fail.wav"
expect 0 "ramp-check pass sample" $PY "$HERE/ramp-check.py" "$S/ramp-pass.wav" --min-seconds 0.09
expect 1 "ramp-check fail sample" $PY "$HERE/ramp-check.py" "$S/ramp-fail.wav"
expect 2 "ramp-check usage error" $PY "$HERE/ramp-check.py" "$S/aaf-pass.pcap"
$PY "$HERE/ramp-check.py" "$S/ramp-fail.wav" --json > "$T/rf.json" 2>&1
if $PY -c 'import json,sys; r=json.load(open(sys.argv[1])); e=r["events"][0]
sys.exit(0 if (r["dropped_frames"], e["kind"], e["frame"], e["first_missing_counter"]) == (1, "drop", 1064, 1000) else 1)' "$T/rf.json"
then ok "ramp-check names the planted drop: file frame 1064, counter 1000"; else bad "ramp-check drop position"; cat "$T/rf.json"; fi
$PY "$HERE/ramp-gen.py" "$T/regen.wav" --channels 2 --frames 4800 --lead-silence 64 > /dev/null
if cmp -s "$T/regen.wav" "$S/ramp-pass.wav"; then ok "ramp-gen reproduces ramp-pass.wav byte for byte"; else bad "ramp-gen output differs from ramp-pass.wav"; fi
expect 2 "ramp-gen usage error" $PY "$HERE/ramp-gen.py" "$T/x.wav" --channels 0
expect 0 "latency-peer pass sample" $PY "$HERE/latency-peer.py" "$S/latency-pass.pcap"
expect 1 "latency-peer fail sample (one 2.5 ms frame)" $PY "$HERE/latency-peer.py" "$S/latency-fail.pcap"
expect 2 "latency-peer usage error" $PY "$HERE/latency-peer.py" "$T/missing.pcap"

echo "V1.2 latency-peer.py against known injected latencies"
$PY "$S/make-samples.py" --v12 "$T/v12"
for res in ns us; do
	$PY "$HERE/latency-peer.py" "$T/v12/known-$res.pcap" --allow-negative --max-us 1e9 --csv "$T/v12/got-$res.csv" > /dev/null
	if $PY -c 'import sys
k = [l.split(",") for l in open(sys.argv[1]).read().split()[1:]]
g = [l.split(",") for l in open(sys.argv[2]).read().split()[1:]]
if len(k) != len(g): print(f"{len(g)} frames reported, {len(k)} injected"); sys.exit(1)
err = [abs(int(b[4]) - int(a[2])) for a, b in zip(k, g)]
seq = all(int(a[1]) == int(b[1]) for a, b in zip(k, g))
print(f"{len(err)} frames, max |error| {max(err)} ns, sequence order {seq}")
sys.exit(0 if max(err) <= 1000 and seq else 1)' "$T/v12/known.csv" "$T/v12/got-$res.csv" > "$T/cmp" 2>&1
	then ok "$res capture: $(cat "$T/cmp")"; else bad "$res capture: $(cat "$T/cmp")"; fi
done
expect 1 "latency-peer fails on the negative latency without --allow-negative" \
	$PY "$HERE/latency-peer.py" "$T/v12/known-ns.pcap" --max-us 1e9
expect 0 "latency-peer takes the -5 us frame within a talker's --lead-ns 5000" \
	$PY "$HERE/latency-peer.py" "$T/v12/known-ns.pcap" --max-us 1e9 --lead-ns 5000
expect 1 "latency-peer fails on the -5 us frame past a talker's --lead-ns 4999" \
	$PY "$HERE/latency-peer.py" "$T/v12/known-ns.pcap" --max-us 1e9 --lead-ns 4999

if [ "$SKIP_V13" = yes ]; then
	echo "V1.3 skipped (--skip-v13)"
else
	echo "V1.3 ramp-check.py on a 10-minute 8-channel ramp with three planted defects"
	$PY "$HERE/ramp-gen.py" "$T/r10.wav" --channels 8 --rate 48000 --seconds 600 \
		--drop-frame 5000000 --repeat-frame 12000000 --flip 20000000:5:17 > /dev/null
	$PY "$HERE/ramp-check.py" "$T/r10.wav" --json > "$T/r10.json"
	if $PY -c 'import json, sys
r = json.load(open(sys.argv[1]))
ev = {e["kind"]: e for e in r["events"]}
want = [
  ("dropped frames 1", r["dropped_frames"] == 1),
  ("repeated frames 1", r["repeated_frames"] == 1),
  ("bit errors only ch5, 1 bit", r["bit_errors_per_channel"] == [0, 0, 0, 0, 0, 1, 0, 0]),
  ("drop at file frame 5000000, counter 5000000", ev.get("drop", {}).get("frame") == 5000000 and ev["drop"]["first_missing_counter"] == 5000000),
  ("repeat at file frame 12000000, counter 12000000", ev.get("repeat", {}).get("frame") == 12000000 and ev["repeat"]["counter"] == 12000000),
  ("flip at file frame 20000000, counter 20000000, ch 5 bit 17", ev.get("bit-error", {}).get("frame") == 20000000 and ev["bit-error"]["counter"] == 20000000 and ev["bit-error"]["bits"] == [[5, 17]]),
  ("3 events, 600 s checked", r["events_total"] == 3 and r["ramp_seconds_checked"] >= 599.99),
]
for name, good in want: print(("ok " if good else "BAD ") + name)
sys.exit(0 if all(g for _, g in want) else 1)' "$T/r10.json" > "$T/cmp" 2>&1
	then sed 's/^ok /  ok    /' "$T/cmp"; else sed 's/^/        /' "$T/cmp"; bad "V1.3 positions"; fi
	rm -f "$T/r10.wav"
fi

expect 0 "Q8 eight-channel NAPI placement" $PY "$HERE/test-q8-napi.py"

expect 0 "apply-ethcap-kernel.sh stopped by SIGTERM or SIGINT while it writes: every file as it was" \
	$PY "$HERE/test-ethcap-signal.py"

expect 0 "the SK jack's mixer at 0 dB once its card registers, after the codec's defaults (82-sk-jack-mixer.rules)" \
	sh "$HERE/test-sk-jack-mixer.sh"

expect 0 "usb0's control relay refused at S99usb_gadgets: gPTP and the bridge stopped, the slot not marked good" \
	sh "$HERE/test-relay-late.sh"

expect 0 "Q8 wire judge positive and planted loss" $PY "$HERE/test-q8-wire.py"

expect 0 "Q8 aggregate CBS with AAF+CRF, saturated bulk and SSH (desk model)" \
	$PY "$HERE/test-q8-stress.py"

if [ "$FAILS" -eq 0 ]; then echo "SELFTEST: PASS"; exit 0; fi
echo "SELFTEST: FAIL ($FAILS)"
exit 1
