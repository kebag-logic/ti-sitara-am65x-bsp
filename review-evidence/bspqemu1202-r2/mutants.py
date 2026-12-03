#!/usr/bin/env python3
"""Mutation probes of tests/virtual for PR #33 round 2: each mutant is applied to a
disposable copy, selftest.py runs there, and a mutant that still yields OK survived.
M1-M6 are round 1's reviewer mutants, re-pointed at the new code; M7 on cover the
round 1 findings.
usage: python3 -I mutants.py CHECKOUT SCRATCH_DIR
CHECKOUT is a checkout of the head; SCRATCH_DIR is disposable.
"""
import shutil
import subprocess
import sys
from pathlib import Path

clone, scratch = Path(sys.argv[1]), Path(sys.argv[2])
MUTANTS = [
    ("M1", "checks.py", 'f"IDENTIFY values {seen}, want [255, 255, 0, 0]"', 'f"IDENTIFY values {seen:x}"',
     "identify's FAIL path crashes instead of stating its reason"),
    ("M2", "machine.py", "redact(bytes(self.buffer))[-ERROR_TAIL:]", "redact(bytes(self.buffer)[-ERROR_TAIL:])",
     "error tail cut before redaction"),
    ("M3", "guest-profile.sh", '[ "$(count_line "$gptp" "$exec_line")" = 1 ] ||', "true ||",
     "avb-gptp.sh guard removed"),
    ("M4", "checks.py", '"the image has no AVDECC entity daemon (milan-ctrld)"', '""',
     "adp-discovery SKIP no longer names the daemon"),
    ("M5", "checks.py", "if (response is None or response.controller_entity_id != CONTROLLER_ID\n",
     "if (response is None\n", "responses to another controller accepted"),
    ("M6", "checks.py", 'if entity["entity_id"] != self.entity.entity_id:', 'if entity["entity_id"] is None:',
     "control: ENTITY/ADP entity_id comparison removed"),
    ("M7", "machine.py", 'return UNFINISHED_IDENTITY.sub(rb"\\1" + WITHHELD[:-1], data)', "return data",
     "a banner cut before its parenthesis is not withheld"),
    ("M8", "checks.py", "if response.target_entity_id != self.entity.entity_id:", "if False:",
     "AEM target_entity_id unchecked"),
    ("M9", "checks.py", "if response.source != self.entity.source:", "if False:", "AEM source MAC unchecked"),
    ("M10", "checks.py", "if response.destination != CONTROLLER_MAC:", "if False:", "AEM destination unchecked"),
    ("M11", "avdecc.py", "    if pdu[1] & HEADER_SV_VERSION:\n        return None\n    status_length",
     "    if False:\n        return None\n    status_length", "AEM version bits unchecked"),
    ("M12", "avdecc.py", "    if pdu[1] & HEADER_SV_VERSION:\n        return None\n    if struct",
     "    if False:\n        return None\n    if struct", "ADP version bits unchecked"),
    ("M13", "avdecc.py", "if (got_configuration, got_type, got_index) != (configuration, descriptor_type, descriptor_index):",
     "if False:", "READ_DESCRIPTOR response identity unchecked"),
    ("M14", "checks.py", "self._descriptor(av.DESCRIPTOR_CONTROL, i, self.configuration)",
     "self._descriptor(av.DESCRIPTOR_CONTROL, i)", "CONTROL read from configuration 0"),
    ("M15", "avdecc.py", "if offset < CONFIGURATION_FIXED:", "if False:", "descriptor_counts may overlap the header"),
    ("M16", "avdecc.py", "len(descriptor) < CONTROL_FIXED", "len(descriptor) < 90", "short CONTROL accepted"),
    ("M17", "avdecc.py", "if not CONTROL_FIXED <= values_offset <= len(descriptor):", "if False:",
     "CONTROL values_offset unchecked"),
    ("M18", "avdecc.py", "if current >= configurations:", "if False:", "current_configuration unchecked"),
    ("M19", "checks.py", "and self.entity.identify_control_index != index):", "and False):",
     "ADP identify_control_index not cross-checked"),
    ("M20", "checks.py", "and adp.destination == av.ADP_MULTICAST", "", "ADP reply destination unchecked"),
    ("M21", "checks.py", 'elif found["udc_refused"] in ("", "0"):', "elif False:",
     "gadget-up failure not tied to the absent UDC"),
    ("M22", "checks.py", "        if missing:\n", "        if False:\n", "missing gadget status lines unchecked"),
    ("M23", "checks.py", 'if found["down_rc"] != "0":', "if False:", "failed teardown status unchecked"),
    ("M24", "checks.py", '            return Result(name, "SKIP", before.detail)',
     '            return Result(name, "SKIP", "no entity")', "dependent SKIP no longer names the piece"),
    ("M25", "guest-profile.sh", '= "$(board_start)" ] ||', '= "$(board_start)" ] || true ||',
     "shaper start() text unchecked"),
    ("M26", "guest-profile.sh", """[ "$blocks" = 1 ] && [ "$(grep -c -- '-[DEC] "hw:CARD=' "$bridge")" = 3 ] ||""",
     "true ||", "bridge ALSA block unchecked"),
    ("M27", "guest-profile.sh", """[ "$(grep -c '^AVB_XSK=' "$avb")" = 1 ] ||""", "true ||", "avb.env AVB_XSK unchecked"),
    ("M28", "image.py", "except subprocess.CalledProcessError as error:", "except ImportError as error:",
     "a failed staging tool escapes as a traceback"),
    ("M29", "run.py", '        print(f"smoke: {error}", file=sys.stderr)\n        return 2',
     "        raise", "a QEMU start failure escapes run.smoke"),
    ("M30", "machine.py", "            self.stop()\n            raise MachineError(f\"QEMU did not start",
     "            raise MachineError(f\"QEMU did not start", "a failed start leaves its sockets behind"),
    ("M31", "machine.py", "        except OSError:\n            self.stop()\n            raise",
     "        except OSError:\n            raise", "an unbindable frame socket leaves its directory behind"),
    ("M32", "run.py", "r.detail = machine.redact(r.detail.encode()).decode()", "pass", "report details unredacted"),
    ("M33", "image.py", 'raise InputError(f"{what} failed (exit status {error.returncode}):\\n{reason}") from None',
     'raise InputError(f"{what} failed (exit status {error.returncode})") from None',
     "the tool's reason is dropped"),
]
killed = 0
for ident, name, old, new, what in MUTANTS:
    copy = scratch / f"mut-{ident}"
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(clone / "tests/virtual", copy)
    path = copy / name
    text = path.read_text()
    if text.count(old) != 1:
        print(f"{ident} PATTERN {text.count(old)}x in {name}: {what}")
        continue
    path.write_text(text.replace(old, new))
    out = subprocess.run([sys.executable, "-I", str(copy / "selftest.py")], capture_output=True, text=True,
                         timeout=300).stderr.strip().splitlines()[-1]
    verdict = "SURVIVED" if out.startswith("OK") else "KILLED"
    killed += verdict == "KILLED"
    print(f"{ident} {verdict} ({out}): {what}")
    shutil.rmtree(copy)
print(f"{killed}/{len(MUTANTS)} killed")
