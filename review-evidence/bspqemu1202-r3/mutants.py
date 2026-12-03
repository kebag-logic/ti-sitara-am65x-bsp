#!/usr/bin/env python3
"""Mutation probes of tests/virtual for PR #33 round 3: each mutant is applied to a
disposable copy, selftest.py runs there, and a mutant that still yields OK survived.
M1-M33 are round 2's (M3 and M25-M27 re-pointed at shell-functions.sh); N1-N7
and N9-N18 (there is no N8) cover round 3: the parser-based profile guards,
damaged input, the cache record, --require, boot's exit status, several IDENTIFY
controls, and the reviewers' R12-R15, R21 and R23 re-pointed at the code that
replaced their targets. 50 mutants.
usage: python3 -I mutants.py CHECKOUT SCRATCH
"""
import shutil
import subprocess
import sys
from pathlib import Path

clone, scratch = Path(sys.argv[1]), Path(sys.argv[2])  # a checkout of the head; a scratch directory
MUTANTS = [
    ("M1", "checks.py", 'f"IDENTIFY values {seen}, want [255, 255, 0, 0]"', 'f"IDENTIFY values {seen:x}"',
     "identify's FAIL path crashes instead of stating its reason"),
    ("M2", "machine.py", "redact(bytes(self.buffer))[-ERROR_TAIL:]", "redact(bytes(self.buffer)[-ERROR_TAIL:])",
     "error tail cut before redaction"),
    ("M3", "shell-functions.sh", 'parses "$script" || die "$base does not parse', 'true || die "$base does not parse',
     "the syntax check is skipped"),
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
    ("M25", "shell-functions.sh", '[ "$FN" = "$want" ] || die "$base\'s $name() is not the board\'s',
     'true || die "$base\'s $name() is not the board\'s', "start() compared with nothing"),
    ("M26", "guest-profile.sh", "sed 's|exec /usr/sbin/flexptpd -i |exec /usr/sbin/flexptpd -s -i |'",
     "sed 's|exec /usr/sbin/flexptpd -i |exec /usr/sbin/flexptpd -i |'", "gPTP keeps hardware timestamps"),
    ("M27", "guest-profile.sh", "\t\t-S 0 \\\n\t\t-c \"$USBCH\"", "\t\t-c \"$USBCH\"",
     "the profiled bridge loses -S 0"),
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
    ("N1", "shell-functions.sh", '[ -n "$FN" ] || die "$base does not define $needed()',
     'true || die "$base does not define $needed()', "R14: a function the replacement calls may be missing"),
    ("N2", "shell-functions.sh", '[ "$(read_script "$script" dispatch "$name")" = "$name" ] ||',
     'true ||', "R15: the dispatch is not checked"),
    ("N3", "shell-functions.sh", 'parses "$tmp/before" && parses "$tmp/after" ||', 'true ||',
     "a definition inside a compound command is replaced"),
    ("N4", "shell-functions.sh", '[ -z "$FN" ] || die "$base defines $name() more than once"',
     'true || die "$base defines $name() more than once"', "R12/R13: a second definition is accepted"),
    ("N5", "shell-functions.sh", '\t\t\tesac\n\t\t\treturn 1\n', '\t\t\tesac\n\t\t\treturn 0\n',
     "the reader runs the script's commands"),
    ("N6", "shell-functions.sh", '\t\tdie "$base: replacing $name() would change more than $name()"',
     '\t\ttrue', "the result is not verified"),
    ("N7", "guest-profile.sh", 'replace_start "$shaper" shaper vlan_up die', 'replace_start "$shaper" shaper',
     "R14: the shaper's vlan_up() is not required"),
    ("N9", "image.py", "    except DECOMPRESSION_ERRORS as error:", "    except ImportError as error:",
     "damaged compressed input escapes as a traceback"),
    ("N10", "image.py", "    except (OSError, UnicodeDecodeError, ValueError):\n        return None",
     "    except ImportError:\n        return None", "an unreadable cache record escapes"),
    ("N11", "image.py", "    if not isinstance(recorded, dict) or not all(", "    if False and not all(",
     "a cache record of another shape is trusted"),
    ("N12", "run.py", "    if unknown:\n        raise argparse.ArgumentTypeError(",
     "    if False:\n        raise argparse.ArgumentTypeError(", "R23: unknown --require names accepted"),
    ("N13", "run.py", "        if status:\n            print(f\"boot: QEMU exited", "        if False:\n            print(f\"boot: QEMU exited",
     "boot passes QEMU's error status through"),
    ("N14", "checks.py", "AEM_IDENTIFY_CONTROL_INDEX_VALID and len(identify) > 1:",
     "AEM_IDENTIFY_CONTROL_INDEX_VALID and False:", "several IDENTIFY controls with no valid index accepted"),
    ("N15", "checks.py", "index = named if named in identify else identify[0]", "index = identify[0]",
     "ADP's valid index no longer picks among several"),
    ("N16", "avdecc.py", "    if length < AECP_HEADER_AFTER_TARGET or len(pdu) < COMMON_HEADER + length:",
     "    if len(pdu) < COMMON_HEADER + length:", "R21: control_data_length below 12 accepted"),
    ("N17", "avdecc.py", "    if len(payload) != 5 or payload[:4] != control_payload(descriptor_index):",
     "    if payload[:4] != control_payload(descriptor_index):", "R22: IDENTIFY response with extra octets"),
    ("N18", "checks.py", "        self.machine.eth.drain()\n        for _ in range(int(DISCOVERY_S)):",
     "        for _ in range(int(DISCOVERY_S)):", "R24: stale frames not drained before discovery"),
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
