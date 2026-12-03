#!/usr/bin/env python3
"""Mutation probes of tests/virtual for PR #33 round 5: each mutant is applied to a
disposable copy, selftest.py runs there, and a mutant that still yields OK survived.
Round 4's list, with R3, R4, R5, R12, R13, N13 and R15 re-pointed at the code
that replaced their targets (the pin's span check, the QEMU end formatter).
S1-S13 cover round 5: symbolic links, the end of QEMU in each mode, a pin's
name binding, its fields and numbers, the cache's pin dependency and the
script's mode. Mutants run in parallel, 8 at a time.
70 mutants.
usage: python3 -I mutants.py CHECKOUT SCRATCH
"""
import concurrent.futures
import shutil
import subprocess
import sys
from pathlib import Path

clone, scratch = Path(sys.argv[1]), Path(sys.argv[2])  # a checkout of the head; a scratch directory
MUTANTS = [
    ('M1', 'checks.py', 'f"IDENTIFY values {seen}, want [255, 255, 0, 0]"', 'f"IDENTIFY values {seen:x}"', "identify's FAIL path crashes instead of stating its reason"),
    ('M2', 'machine.py', 'redact(bytes(self.buffer))[-ERROR_TAIL:]', 'redact(bytes(self.buffer)[-ERROR_TAIL:])', 'error tail cut before redaction'),
    ('M4', 'checks.py', '"the image has no AVDECC entity daemon (milan-ctrld)"', '""', 'adp-discovery SKIP no longer names the daemon'),
    ('M5', 'checks.py', 'if (response is None or response.controller_entity_id != CONTROLLER_ID\n', 'if (response is None\n', 'responses to another controller accepted'),
    ('M6', 'checks.py', 'if entity["entity_id"] != self.entity.entity_id:', 'if entity["entity_id"] is None:', 'control: ENTITY/ADP entity_id comparison removed'),
    ('M7', 'machine.py', 'return UNFINISHED_IDENTITY.sub(rb"\\1" + WITHHELD[:-1], data)', 'return data', 'a banner cut before its parenthesis is not withheld'),
    ('M8', 'checks.py', 'if response.target_entity_id != self.entity.entity_id:', 'if False:', 'AEM target_entity_id unchecked'),
    ('M9', 'checks.py', 'if response.source != self.entity.source:', 'if False:', 'AEM source MAC unchecked'),
    ('M10', 'checks.py', 'if response.destination != CONTROLLER_MAC:', 'if False:', 'AEM destination unchecked'),
    ('M11', 'avdecc.py', '    if pdu[1] & HEADER_SV_VERSION:\n        return None\n    status_length', '    if False:\n        return None\n    status_length', 'AEM version bits unchecked'),
    ('M12', 'avdecc.py', '    if pdu[1] & HEADER_SV_VERSION:\n        return None\n    if struct', '    if False:\n        return None\n    if struct', 'ADP version bits unchecked'),
    ('M13', 'avdecc.py', 'if (got_configuration, got_type, got_index) != (configuration, descriptor_type, descriptor_index):', 'if False:', 'READ_DESCRIPTOR response identity unchecked'),
    ('M14', 'checks.py', 'self._descriptor(av.DESCRIPTOR_CONTROL, i, self.configuration)', 'self._descriptor(av.DESCRIPTOR_CONTROL, i)', 'CONTROL read from configuration 0'),
    ('M15', 'avdecc.py', 'if offset < CONFIGURATION_FIXED:', 'if False:', 'descriptor_counts may overlap the header'),
    ('M16', 'avdecc.py', 'len(descriptor) < CONTROL_FIXED', 'len(descriptor) < 90', 'short CONTROL accepted'),
    ('M17', 'avdecc.py', 'if not CONTROL_FIXED <= values_offset <= len(descriptor):', 'if False:', 'CONTROL values_offset unchecked'),
    ('M18', 'avdecc.py', 'if current >= configurations:', 'if False:', 'current_configuration unchecked'),
    ('M19', 'checks.py', '            if index not in identify:\n', '            if False:\n', "ADP's identify_control_index not checked against the IDENTIFY controls"),
    ('M20', 'checks.py', 'and adp.destination == av.ADP_MULTICAST', '', 'ADP reply destination unchecked'),
    ('M21', 'checks.py', 'elif found["udc_refused"] in ("", "0"):', 'elif False:', 'gadget-up failure not tied to the absent UDC'),
    ('M22', 'checks.py', '        if missing:\n', '        if False:\n', 'missing gadget status lines unchecked'),
    ('M23', 'checks.py', 'if found["down_rc"] != "0":', 'if False:', 'failed teardown status unchecked'),
    ('M24', 'checks.py', '            return Result(name, "SKIP", before.detail)', '            return Result(name, "SKIP", "no entity")', 'dependent SKIP no longer names the piece'),
    ('M26', 'guest-profile.sh', '"exec /usr/sbin/flexptpd -s -i $IF', '"exec /usr/sbin/flexptpd -i $IF', 'gPTP keeps hardware timestamps'),
    ('M27', 'guest-profile.sh', '\t\t-S 0 \\\n\t\t-c "$USBCH"', '\t\t-c "$USBCH"', 'the profiled bridge loses -S 0'),
    ('M28', 'image.py', 'except subprocess.CalledProcessError as error:', 'except ImportError as error:', 'a failed staging tool escapes as a traceback'),
    ('M29', 'run.py', '        print(f"smoke: {error}", file=sys.stderr)\n        return 2', '        raise', 'a QEMU start failure escapes run.smoke'),
    ('M30', 'machine.py', '            self.stop()\n            raise MachineError(f"QEMU did not start', '            raise MachineError(f"QEMU did not start', 'a failed start leaves its sockets behind'),
    ('M31', 'machine.py', '        except OSError:\n            self.stop()\n            raise', '        except OSError:\n            raise', 'an unbindable frame socket leaves its directory behind'),
    ('M32', 'run.py', 'r.detail = machine.redact(r.detail.encode()).decode()', 'pass', 'report details unredacted'),
    ('M33', 'image.py', 'raise InputError(f"{what} failed (exit status {error.returncode}):\\n{reason}") from None', 'raise InputError(f"{what} failed (exit status {error.returncode})") from None', "the tool's reason is dropped"),
    ('N9', 'image.py', '    except DECOMPRESSION_ERRORS as error:', '    except ImportError as error:', 'damaged compressed input escapes as a traceback'),
    ('N10', 'image.py', '    except (OSError, ValueError):  # ValueError covers a UnicodeDecodeError too\n        return None', '    except ImportError:\n        return None', 'an unreadable cache record escapes'),
    ('N11', 'image.py', '    if not isinstance(recorded, dict) or not all(', '    if False and not all(', 'a cache record of another shape is trusted'),
    ('N12', 'run.py', '    if unknown:\n        raise argparse.ArgumentTypeError(', '    if False:\n        raise argparse.ArgumentTypeError(', 'R23: unknown --require names accepted'),
    ('N13', 'run.py', '        if status:\n            # QEMU', '        if False:\n            # QEMU', "boot passes QEMU's error status through"),
    ('N14', 'checks.py', '        elif len(identify) > 1:\n', '        elif False:\n', 'several IDENTIFY controls with no valid index accepted'),
    ('N15', 'checks.py', '            index = self.entity.identify_control_index\n', '            index = identify[0]\n', "ADP's valid index no longer picks among several"),
    ('N16', 'avdecc.py', '    if length < AECP_HEADER_AFTER_TARGET or len(pdu) < COMMON_HEADER + length:', '    if len(pdu) < COMMON_HEADER + length:', 'R21: control_data_length below 12 accepted'),
    ('N17', 'avdecc.py', '    if len(payload) != 5 or payload[:4] != control_payload(descriptor_index):', '    if payload[:4] != control_payload(descriptor_index):', 'R22: IDENTIFY response with extra octets'),
    ('N18', 'checks.py', '        self.machine.eth.drain()\n        for _ in range(int(DISCOVERY_S)):', '        for _ in range(int(DISCOVERY_S)):', 'R24: stale frames not drained before discovery'),
    ('R1', 'guest-profile.sh', "'$1 == name && $2 == sum {", "'$1 == name {", 'a version with a listed name but another sha256 is edited'),
    ('R2', 'guest-profile.sh', '\t[ -n "$pin" ] ||\n', '\t[ -n "$pin" ] || return 0\n\t[ -n "$pin" ] ||\n', 'an unlisted version is left as it is, not refused'),
    ('R3', 'guest-profile.sh', '\t[ "$end" = "$last" ] ||\n', '\ttrue ||\n', 'a pin naming other lines is applied'),
    ('R4', 'guest-profile.sh', '\t[ "$end" = "$last" ] ||\n', '\t[ -n "$end" ] ||\n', "R987-4 F1 cases A and B: a pin whose last line is not start()'s first closing brace is applied"),
    ('R5', 'guest-profile.sh', '\t\tNR == first && $0 != "start() {" { exit }\n', '', 'a pin whose first line is not start() { is applied'),
    ('R6', 'guest-profile.sh', 'head -n "$((first - 1))" "$script"', 'head -n "$first" "$script"', "the board's start() { line is kept above the virtual one"),
    ('R7', 'guest-profile.sh', 'tail -n "+$((last + 1))" "$script"', 'tail -n "+$last" "$script"', "the board's closing brace is kept below the virtual start()"),
    ('R8', 'guest-profile.sh', '\tcat "$work/new" > "$script"\n', '\t:\n', 'the edit is never written'),
    ('R9', 'guest-profile.sh', 'note "$name (sha256 $sum): start()', 'note "$name: start()', 'profile.txt no longer names the version it edited'),
    ('R10', 'guest-profile.sh', '\t\t-i "$IF" \\\n\t\t-S 0 \\\n', '\t\t-i "$IF" \\\n\t\t-x \\\n\t\t-S 0 \\\n', 'the profiled bridge keeps AF_XDP (-x)'),
    ('R11', 'guest-profile.sh', '\tvlan_up\n\ttc qdisc del', '\ttc qdisc del', 'the profiled shaper no longer makes the stream VLAN'),
    ('R12', 'machine.py', '    if status < 0:\n', '    if False:\n', 'a QEMU a signal killed is reported as an exit status'),
    ('R13', 'run.py', '        if status:\n            # QEMU', '        if status > 0:\n            # QEMU', "R987-3's U01: a QEMU a signal killed is exit 0"),
    ('R14', 'image.py', 'name = kind.__qualname__ if module == "builtins" else f"{module}.{kind.__qualname__}"', 'name = kind.__qualname__', 'the decompression error is not named by its module'),
    ('R15', 'machine.py', 'ran = "" if self.process is None else f" ({qemu_end(self.process.poll())}; {self.qemu_output()})"', 'ran = ""', 'a QEMU that started and exited does not say where its reason is'),
    ('R16', 'guest-profile.sh', '[ -f "$inittab" ] || die "no /etc/inittab: not a BusyBox init image"', ':', 'an image without /etc/inittab is refused for another reason'),
    ('S1', 'guest-profile.sh', '[ ! -L "$at" ] || die', 'true || die', "R987-4 F2's OWN-1: a symbolic link is followed on the host"),
    ('S2', 'machine.py', '            ran = "" if self.process is None else f" ({qemu_end(self.process.poll())}; {self.qemu_output()})"\n            self.stop()\n', '            self.stop()\n            ran = "" if self.process is None else f" ({qemu_end(self.process.poll())}; {self.qemu_output()})"\n', "R987-4 F3's OWN-2: QEMU's status is read after stop()"),
    ('S3', 'guest-profile.sh', "'$1 == name && $2 == sum {", "'$2 == sum {", "R988-4 F01's OWN-name: a sha256 listed under another name is accepted"),
    ('S4', 'image.py', '"guest-profile.sh", "profile-pins.txt", ', '"guest-profile.sh", ', "R988-4 F02's OWN-cache-pin: a guest prepared under a removed pin is reused"),
    ('S5', 'guest-profile.sh', '[ "$fields" = 4 ] || die', 'true || die', 'a pin line with a missing or an extra field is used'),
    ('S6', 'guest-profile.sh', "'' | 0* | *[!0-9]*) die", "'') die", 'a pin field that is not a decimal number reaches awk and head'),
    ('S7', 'guest-profile.sh', "'' | 0* | *[!0-9]*) die", "'' | *[!0-9]*) die", 'a pin of line 0, or with a leading zero, is used'),
    ('S8', 'guest-profile.sh', '\tcat "$work/new" > "$script"\n', '\tcat "$work/new" > "$script"\n\tchmod 755 "$script"\n', "R987-4 SG-1: the edit changes the image's mode"),
    ('S9', 'guest-profile.sh', '\tno_link "etc/init.d/$1"\n', '', 'a skipped init script is written through a link'),
    ('S10', 'guest-profile.sh', 'for path in etc/inittab etc/virtual-test etc/network/interfaces etc/fstab; do', 'for path in ; do', '/etc files are read and written through a link'),
    ('S11', 'guest-profile.sh', '\tno_link "$1"\n\t[ -e "$root/$1" ]', '\t[ -e "$root/$1" ]', 'an AVB script is hashed and edited through a link'),
    ('S12', 'machine.py', '    if status is None:\n', '    if False:\n', 'a QEMU still running at a start failure has no wording'),
    ('S13', 'run.py', 'where = f" ({vm.qemu_output()})" if status > 0 else ""', 'where = ""', "boot's error status no longer says where QEMU's reason is"),
]

def run(mutant):
    ident, name, old, new, what = mutant
    copy = scratch / f"mut-{ident}"
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(clone / "tests/virtual", copy)
    path = copy / name
    text = path.read_text()
    if text.count(old) != 1:
        return ident, f"PATTERN {text.count(old)}x in {name}: {what}", False
    path.write_text(text.replace(old, new))
    out = subprocess.run([sys.executable, "-I", str(copy / "selftest.py")], capture_output=True, text=True,
                         timeout=300).stderr.strip().splitlines()[-1]
    shutil.rmtree(copy)
    verdict = "SURVIVED" if out.startswith("OK") else "KILLED"
    return ident, f"{verdict} ({out}): {what}", verdict == "KILLED"


with concurrent.futures.ThreadPoolExecutor(8) as pool:
    results = list(pool.map(run, MUTANTS))
for ident, line, _ in results:
    print(f"{ident} {line}")
print(f"{sum(k for _, _, k in results)}/{len(MUTANTS)} killed")
