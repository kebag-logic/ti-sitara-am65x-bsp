#!/usr/bin/env python3
"""Mutation probes of the checks pull request #34 adds, round 6.

Each mutant replaces one exact text, found once, in a disposable copy of tools/; the suites test_public_text and
test_host_scripts then run there. A mutant whose suites still pass SURVIVED. A mutant whose text is not in the
file exactly once is INVALID and counts as not killed.

Round 3's list. Rows whose code round 4 rewrote are re-pointed at the code that holds the same behaviour now
(P3, P11, H1, H2, H5, H7, R1, R4, R5, X1, X2, N2, N3, N7); P3 and X2, a MAC boundary that round 4 removed, are inverted: the mutant adds it back.
Rows whose behaviour round 4 removed by construction have no row:
  H4: the shell word list (dash, ash): the table lists exact lines, and any other fails;
  C2: the same word list;
  R2: the other-shell word list: a ksh or zsh shebang is not in the table, so it fails;
  R3: the same word list;
  R5b: the python word: the table lists #!/usr/bin/python3 and #!/usr/bin/env python3 only (R5 re-pointed);
  N1: file(1): it is no longer used;
  N5: the missing file(1) message: file(1) is no longer used;
  N8: HEX_RUN_END: no context ever excludes six pairs;
Then R989-3's rows that round 4 rewrote, re-pointed, and the round 4 rows (W: checked statuses, MAC, wide
text, tree types, names, the defconfig clone). Round 5 re-points P2, C1, D2, D4, D5, D8, R15, R989-3-M13p
and W2e at the lines it rewrote, and adds T1-T14: failed inspections, a subdirectory run, names and messages
on one line, encodings and line breaks, then R989-4's M06 and R990-4's P-C1, whose lines round 5 rewrote,
re-pointed. Round 6 re-points D9, N9, T3 and T6 at the lines it rewrote, and adds U1-U25: a defconfig that
is not a readable regular file, WORK_DIR and copy failures, the ERR backstop, a malformed symbol, the pin
read, the top directory's own newlines in every entry point, warnings, the locale, the shell's path, an
empty parser message, then R989-5's surviving D-M3, D-M4, S-M5 and P-M5, ported. 111 mutants.

usage: python3 -I mutants.py CHECKOUT SCRATCH_DIR [JOBS]
CHECKOUT is a checkout of the head; SCRATCH_DIR is disposable. Needs git, bash, sh, make and python3.
Prints one verdict per mutant, then the tally; exits 0 when every mutant is killed and 1 otherwise.
"""
import concurrent.futures
import shutil
import subprocess
import sys
from pathlib import Path

MUTANTS = [
    ('P1', 'check_public_text.py', '"--unified=0", f"{base}...{head}", "--", name)', '"--unified=0", f"{base}..{head}", "--", name)', 'the diff runs from the base, not from the fork point'),
    ('P2', 'check_public_text.py', 'HOME = re.compile(r"(?<![\\w.-])(?:/var)?/(?:home|Users)/', 'HOME = re.compile(r"(?:/var)?/(?:home|Users)/', 'HOME look-behind removed'),
    ('P3', 'check_public_text.py', 'MAC = re.compile(r"(?=(', 'MAC = re.compile(r"(?<![0-9A-Fa-f])(?=(', 'inverted: a look-behind added, so a label ending in a hex digit hides a MAC'),
    ('P4', 'check_public_text.py', '            if row.startswith("@@"):', '            if row.startswith(("@@", "+++")):', "re-pointed: an added line starting with '++ ' is taken for a header"),
    ('P5', 'check_public_text.py', 'git("diff", "--name-only", "-z", "--diff-filter=d", f"{base}...{head}").split("\\0")', 'git("diff", "--name-only", "--diff-filter=d", f"{base}...{head}").split("\\n")', 'file names read quoted, newline-separated'),
    ('P7', 'check_public_text.py', 'address = ipaddress.IPv4Address(bytes(octets))', 'address = ipaddress.IPv4Address(match.group(1))', 'leading-zero octets parsed by ipaddress'),
    ('P8', 'check_public_text.py', '/(?:home|Users)/([A-Za-z_][\\w.-]*)")', '/(?:home|Users)/([A-Za-z_][\\w.-]*)/")', 'a home path needs a trailing slash'),
    ('P9', 'check_public_text.py', '        findings += [f"file name {shown(name)}: {what}" for what in line_findings(name, allowed)]\n', '', 'file names not scanned'),
    ('P10', 'check_public_text.py', '        findings += [f"commit {commit[:12]}: {what}" for what in line_findings(message, allowed)]\n', '', 'commit messages not scanned'),
    ('P11', 'check_public_text.py', '    for commit, parents, message in commits(base, head):\n', '    for commit, parents, message in commits(base, head):\n        if parents > 1:\n            continue\n', 'merge messages not scanned'),
    ('P12', 'check_public_text.py', '            try:\n                networks.append(ipaddress.IPv4Network(entry[0]))\n            except ValueError as error:\n', '            networks.append(ipaddress.IPv4Network(entry[0]))\n            try:\n                pass\n            except ValueError as error:\n', 'a malformed allow entry escapes as a traceback'),
    ('P13', 'check_public_text.py', '    except FileNotFoundError:\n        raise InputError("git is not installed") from None\n', '', 'a missing git is reported as a git that cannot run'),
    ('P14', 'check_public_text.py', 'for row in diff.split("\\n"):', 'for row in diff.splitlines():', 'a form feed splits a line'),
    ('P15', 'check_public_text.py', '(?:serial|disk)/by-id/', 'serial/by-id/', 'disk by-id paths not refused'),
    ('P16', 'check_public_text.py', 'if universal_unicast and not all_zero and', 'if universal_unicast and', 'the all-zero MAC refused'),
    ('P17', 'check_public_text.py', 'if any(address in n for n in PRIVATE_NETWORKS) and not any(address in n for n in allowed):', 'if any(address in n for n in PRIVATE_NETWORKS):', 'the allow list ignored'),
    ('P18', 'check_public_text.py', 'if not 1 <= len(argv) <= 2 or not argv[0].strip("0"):', 'if not 1 <= len(argv) <= 2:', 'an all-zero base accepted'),
    ('D1', 'check_defconfigs.sh', '                    findings+=("dropped: $line (no line for $symbol: unknown, hidden by a dependency, or no prompt)")', '                    :', 're-pointed: an unset line for an unknown or hidden symbol passes'),
    ('D2', 'check_defconfigs.sh', '        elif has -x \'BR2_LEGACY=y\' "$out/.config"; then', '        elif false; then', 're-pointed: an unset line naming a legacy option passes'),
    ('D3', 'check_defconfigs.sh', 'shopt -s nullglob\n', '', 'an empty configs directory reaches make'),
    ('D4', 'check_defconfigs.sh', '                elif has "^$symbol=" "$resolved"; then', '                elif false; then', 'an unset line overridden by a select is reported as unknown'),
    ('D5', 'check_defconfigs.sh', 'has -xF -- "$line" "$resolved" || findings+=', 'true || findings+=', 'a dropped value line passes'),
    ('D6', 'check_defconfigs.sh', 'if [ ! -f "$BUILDROOT/Makefile" ] || [ ! -f "$BUILDROOT/Config.in" ]; then', 'if false; then', 'a BUILDROOT that is not a Buildroot tree is used'),
    ('D7', 'check_defconfigs.sh', 'if [ $# -ne 1 ] || [ -z "$1" ]; then', 'if false; then', 'no usage error for a missing WORK_DIR'),
    ('D8', 'check_defconfigs.sh', '    if has -x \'BR2_LEGACY=y\' "$resolved"; then', '    if false; then', 'a resolved .config that sets BR2_LEGACY passes'),
    ('D9', 'check_defconfigs.sh', '    copy "$resolved" "$out/.config"\n    if [ "${#findings[@]}" -eq 0 ]; then', '    if [ "${#findings[@]}" -eq 0 ]; then', 'the probes leave the last probed .config behind'),
    ('H1', 'check_syntax.py', '    b"#!/usr/bin/env bash": "bash",\n', '', 'env bash shebangs not followed'),
    ('H2', 'check_syntax.py', '    b"#!/usr/bin/env sh": "sh",\n', '', 'env sh shebangs not followed'),
    ('H5', 'check_syntax.py', '            return None, f"its shebang {first!r} is not in the table of tools/check_syntax.py"', '            return None, None', 'a shebang the table does not list passes unparsed'),
    ('H7', 'check_syntax.py', '"bash": (("bash", "-n"),)}', '"bash": ()}', 'bash syntax not checked'),
    ('C1', 'check_public_text.py', '(?<![\\w.-])(?:/var)?/(?:home|Users)/', '(?:/var)?/(?:home|Users)/', 'control: HOME look-behind removed'),
    ('R1', 'check_syntax.py', 'SHELL_PARSERS = {"sh": (("sh", "-n"), ("bash", "--posix", "-n")),', 'SHELL_PARSERS = {"sh": (("sh", "-n"),),', 'sh scripts no longer parsed by bash --posix'),
    ('R4', 'check_syntax.py', '        named = SHEBANGS.get(first)\n', '        named = SHEBANGS.get(first.rstrip(b"\\r"))\n', 'a CRLF shebang taken for its table entry'),
    ('R5', 'check_syntax.py', '    b"#!/usr/bin/python3": "python",\n', '', '#!/usr/bin/python3 scripts not parsed'),
    ('R6', 'check_public_text.py', '"--diff-filter=d"', '"--diff-filter=AM"', 'ported: a rename to a bytecode or private name passes'),
    ('R7', 'check_public_text.py', '        elif len(lines) != 1:', '        elif len(lines) > 2:', 'ported: a two-line message passes'),
    ('R8', 'check_public_text.py', '        if not message.strip():\n', '        if False:\n', 'ported: an empty message passes'),
    ('R11', 'check_defconfigs.sh', '    while IFS= read -r line || [ -n "$line" ]; do', '    while IFS= read -r line; do', 'a last line without a newline is not checked'),
    ('R12', 'check_defconfigs.sh', "            '#'*) continue ;;\n", '', 'comment lines are checked as values'),
    ('R13', 'check_defconfigs.sh', "            '' | '#') continue ;;", "            '#') continue ;;", 'blank lines are checked as values'),
    ('R15', 'check_defconfigs.sh', 'elif has "^$symbol=" "$resolved"; then', 'elif has "^$symbol=y" "$resolved"; then', 'an unset line overridden by a string or numeric value is reported as unknown'),
    ('R16', 'run_host_tests.sh', '    [ "$test" = tools/test_doc_checks.py ] || modules+=', '    modules+=', "the documentation checkers' tests run in host-tests again"),
    ('X1', 'check_syntax.py', '        named = SHEBANGS.get(first)\n', '        named = next((lang for line, lang in SHEBANGS.items() if first.startswith(line)), None)\n', 'a first line that starts with a table entry (an option or a setting after it) chooses its parser'),
    ('X2', 'check_public_text.py', '{4}[0-9A-Fa-f]{2}))")', '{4}[0-9A-Fa-f]{2})(?![0-9A-Fa-f:-]))")', 'inverted: a trailing boundary added, so a separator or hex digit after six pairs hides them'),
    ('X3', 'check_public_text.py', '\\.py[co]\\Z', '\\.pyc\\Z', 'pyo bytecode allowed'),
    ('N2', 'check_syntax.py', '    return (implied[0] if implied else None), None', '    return None, None', '.sh and .py files without a shebang skipped'),
    ('N3', 'check_syntax.py', '        if implied and named not in implied[1]:', '        if False:', 'a .sh file naming Python, or a .py file naming a shell, passes'),
    ('N4', 'run_host_tests.sh', 'shopt -s nullglob\nsuites=', 'suites=', 'no test suite runs unittest on a literal pattern'),
    ('N6', 'check_public_text.py', '"--no-textconv", "--text",', '"--no-textconv",', 'a file git calls binary is not read'),
    ('N7', 'check_public_text.py', 'MAC = re.compile(r"(?=(', 'MAC = re.compile(r"((', 'windows no longer overlap: six pairs inside a longer run are read from its start only'),
    ('N9', 'check_public_text.py', '    except OSError as error:  # found, but cannot start', '    except LookupError as error:  # found, but cannot start', 'a git that cannot start escapes as a traceback'),
    ('N10', 'check_public_text.py', "{lines[0] if lines else f'exit status {error.returncode}'}", "{'; '.join(lines)}", "git's hint lines printed too"),
    ('N11', 'check_public_text.py', "lines[0] if lines else f'exit status {error.returncode}'", "lines[0] if lines else ''", 'a failing git without stderr says nothing'),
    ('R989-3-M1p', 'check_syntax.py', '        if mode in (GITLINK, SYMLINK):\n            continue\n', '', 'a submodule or a symbolic link is read as a file'),
    ('R989-3-M4p', 'check_public_text.py', 'git("rev-list", "--parents", f"{base}..{head}")', 'git("log", "--format=%H %P", f"{base}..{head}")', 'the commit list read through git log, which log.showSignature adds to'),
    ('R989-3-M6p', 'check_syntax.py', 'NOT_A_SHEBANG_START = b"\\xef\\xbb\\xbf\\0 \\t\\r\\v\\f"', 'NOT_A_SHEBANG_START = b"\\xef\\xbb\\xbf \\t\\r\\v\\f"', 'a #! after NUL bytes is not reported'),
    ('R989-3-M7p', 'check_syntax.py', '        named = SHEBANGS.get(first)\n', '        named = next((lang for line, lang in SHEBANGS.items() if line in first), None)\n', 'a table entry anywhere in the first line chooses the parser'),
    ('R989-3-M13p', 'check_syntax.py', '                failures.append(f"{shown(path)}:{getattr(error, \'lineno\', \'?\')}: python: "\n                                f"{getattr(error, \'msg\', error)}")', '                pass', 'a Python syntax error is not counted'),
    ('W2a', 'check_syntax.py', '    if result.returncode:\n        raise Failure(f"git {args[0]} failed', '    if False:\n        raise Failure(f"git {args[0]} failed', 'a git that fails is read as its partial listing'),
    ('W2b', 'check_syntax.py', '    except OSError as error:  # missing, not executable, or not a program', '    except LookupError as error:', 'a parser that cannot run is a traceback'),
    ('W2c', 'check_syntax.py', '                if result.returncode:\n                    failures.append(', '                if False:\n                    failures.append(', 'a shell syntax error is not counted'),
    ('W2d', 'run_host_tests.sh', 'python3 -I tools/check_syntax.py || failed=$((failed + 1))', 'python3 -I tools/check_syntax.py || true', 'host-tests passes when the syntax check fails'),
    ('W2e', 'check_syntax.py', '            failures.append(f"{shown(path)}: tracked, but cannot be read: {error.strerror}")\n', '', 'a tracked file that cannot be read passes'),
    ('W3a', 'check_public_text.py', ' and text not in macs:', ':', 'one address in a line is reported once per appearance'),
    ('W4a', 'check_public_text.py', '    for mark, encoding in WIDE_TEXT_MARKS:\n        if head.startswith(mark):', '    for mark, encoding in WIDE_TEXT_MARKS:\n        if False:', 'UTF-16 and UTF-32 text read as UTF-8'),
    ('W4b', 'check_public_text.py', 'WIDE_TEXT_MARKS = ((b"\\xff\\xfe\\x00\\x00", "UTF-32"), (b"\\x00\\x00\\xfe\\xff", "UTF-32"),', 'WIDE_TEXT_MARKS = (', "UTF-32 text named UTF-16 (its mark starts with UTF-16's)"),
    ('W5a', 'check_public_text.py', '    if kind != "blob":\n        return []', '    if False:\n        return []', "a submodule's commit is read as a blob"),
    ('W6a', 'check_public_text.py', 'return git_bytes(*args).decode("utf-8", errors="surrogateescape")', 'return git_bytes(*args).decode("utf-8", errors="replace")', 'a name that is not UTF-8 goes back to git changed'),
    ('W8a', 'check_defconfigs.sh', '            echo "defconfigs: cannot clone Buildroot $version from $url: $(head -n 1 "$work/clone.log")" >&2\n            exit 2', '            echo "defconfigs: cannot clone Buildroot $version from $url: $(head -n 1 "$work/clone.log")" >&2\n            exit 1', 'a failed clone is exit 1, a finding, not 2'),
    ('W8b', 'check_defconfigs.sh', '    if [ "$cloned" != "$version" ]; then', '    if false; then', 'a reused clone at another release is used'),
    ('T1', 'check_defconfigs.sh', '    if [ "$status" -gt 1 ]; then', '    if false; then', "R990-4 F1: a grep that fails reads as no match"),
    ('T2', 'check_defconfigs.sh', '        exit 1\n    fi\n    return "$status"', '        return 1\n    fi\n    return "$status"', 'R990-4 F1: a failed inspection is a no and the run goes on'),
    ('T3', 'check_public_text.py', '            os.chdir(top)\n', '            pass\n', 'R989-4 F1: a run from a subdirectory reads no added line'),
    ('T4', 'check_public_text.py', '        except (OSError, UnicodeDecodeError) as error:', '        except OSError as error:', 'R989-4 F2 Q4: an allow list that is not UTF-8 escapes as a traceback'),
    ('T5', 'check_syntax.py', '    return name if name.isprintable() else repr(name)', '    return name', 'R989-4 F2 P1, R990-4 F3: a name prints raw'),
    ('T6', 'check_syntax.py', '    root = Path(os.fsdecode(git_lines(', '    root = Path(bytes.decode(git_lines(', 'R989-4 F2 P2: a repository name that is not UTF-8 escapes as a traceback'),
    ('T7', 'check_syntax.py', '            except (MemoryError, RecursionError) as error:', '            except ImportError as error:', 'R989-4 F2 P3: a source too deep to parse escapes as a traceback'),
    ('T8', 'check_syntax.py', '                result = run(*parser, cwd=root, stdin=data)', '                result = run(*parser, f"./{path}", cwd=root)', "R990-4 F3: the parser's message repeats the raw name"),
    ('T9', 'check_syntax.py', '    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in lines[0]) if lines else \\', '    return lines[0] if lines else \\', "R990-4 F3: a control character of a parser's message prints raw"),
    ('T10', 'check_syntax.py', '        elif named == "python":', '        elif named == "python" and not data.startswith(b"#!/usr/bin/python3\\n"):', "R990-4 F2's A2: a #!/usr/bin/python3 source is not parsed"),
    ('T11', 'check_public_text.py', ', (b"\\x00\\x00\\xfe\\xff", "UTF-32")', '', "R989-4 F3's M10, R990-4 F2's A1: UTF-32 BE text passes"),
    ('T12', 'run_host_tests.sh', '[ "$test" = tools/test_doc_checks.py ] || modules+=("${module%.py}")', '[ "$test" = tools/test_doc_checks.py ] || modules+=("$(basename "$test" .py)")', "R990-4 F4: a helper program's failure decides the wrapper's status"),
    ('T13', 'check_public_text.py', '        lines = message.strip("\\n").splitlines()', '        lines = message.strip("\\n").split("\\n")', 'R989-4 S1: a CR or a form feed hides a trailer'),
    ('T14', 'check_public_text.py', '(?<![\\w.-])(?:/var)?/(?:home|Users)/', '(?<![\\w.-])/(?:home|Users)/', 'R989-4 S2: a /var/home path passes'),
    ('R989-4-M06p', 'check_syntax.py', '                if result.returncode:\n                    failures.append(f"{shown(path)}: {\' \'.join(parser)}', '                if result.returncode and False:\n                    failures.append(f"{shown(path)}: {\' \'.join(parser)}', "R989-4's M06, re-pointed at shown(): a shell parser's exit status ignored"),
    ('R990-4-P-C1p', 'check_defconfigs.sh', 'has -xF -- "$line" "$resolved" || findings+=', 'true || findings+=', "R990-4's P-C1, re-pointed at has(): a dropped value passes"),
    ('U1', 'check_defconfigs.sh', '    if [ ! -f "$defconfig" ]; then\n        why="not a regular file"', '    if false; then\n        why="not a regular file"', 'R989-5 F1: a directory defconfig is resolved as a default configuration'),
    ('U2', 'check_defconfigs.sh', '    elif [ ! -r "$defconfig" ]; then\n', '    elif false; then\n', 'R989-5 F1: an unreadable defconfig resolves "0 lines" and passes'),
    ('U3', 'check_defconfigs.sh', 'error=$(mkdir -p -- "$1" 2>&1) && work=', 'work=', 'R989-5 F2: WORK_DIR is never made, and a failure to make it is not named'),
    ('U4', 'check_defconfigs.sh', '    error=$(cp -- "$1" "$2" 2>&1) ||\n', '    error=$(cp -- "$1" "$2" 2>&1) || true ||\n', 'R989-5 F2: a failed copy goes on as if it worked'),
    ('U5', 'check_defconfigs.sh', "trap 'echo \"defconfigs: cannot continue: ", "true 'echo \"defconfigs: cannot continue: ", 'R989-5 F2: an undecided failure exits 1, the verdict code, without a defconfigs line'),
    ('U6', 'check_defconfigs.sh', '                if [[ ! $symbol =~ ^[A-Za-z0-9_]+$ ]]; then', '                if false; then', "R989-5 F3: a symbol with a regex character becomes grep's pattern"),
    ('U7', 'check_defconfigs.sh', 'value=$(sed -n "$1" "$repo/fetch.sh" 2>"$work/fetch.sh.err") || status=$?', 'value=$(sed -n "$1" "$repo/fetch.sh" 2>"$work/fetch.sh.err") || true', 'R990-5 F3: output of a failed pin read is taken as the pin'),
    ('U8', 'check_defconfigs.sh', 'if [ -n "${BUILDROOT:-}" ]; then\n    pin="not read: BUILDROOT is given"', 'if false; then\n    pin="not read: BUILDROOT is given"', 'R990-5 F3: with BUILDROOT given, fetch.sh is still required'),
    ('U9', 'check_syntax.py', '"--show-toplevel").removesuffix(b"\\n")))', '"--show-toplevel").rstrip(b"\\n")))', "R989-5 F4, R990-5 F1: syntax strips the top directory's own newlines"),
    ('U10', 'check_public_text.py', 'top = git_bytes("rev-parse", "--show-toplevel").removesuffix(b"\\n")', 'top = git_bytes("rev-parse", "--show-toplevel").rstrip(b"\\n")', "R989-5 F4, R990-5 F1: public-text strips the top directory's own newlines"),
    ('U11', 'run_host_tests.sh', 'rev-parse --show-toplevel && echo .) ||', 'rev-parse --show-toplevel) ||', "R990-5 F1: the wrapper's $(...) strips the top directory's own newlines"),
    ('U12', 'check_defconfigs.sh', 'rev-parse --show-toplevel && echo .) ||', 'rev-parse --show-toplevel) ||', "R990-5 F1: the defconfig check's $(...) strips the top directory's own newlines"),
    ('U13', 'check_public_text.py', '        except OSError as error:\n            raise InputError(f"cannot enter', '        except ImportError as error:\n            raise InputError(f"cannot enter', 'R989-5 F4: a top directory that cannot be entered is a traceback'),
    ('U14', 'check_syntax.py', '    if not root.is_dir():\n', '    if False:\n', 'R989-5 F4: a top directory that is not there is named as a git that cannot run'),
    ('U15', 'check_syntax.py', '                    warnings.simplefilter("ignore")\n', '                    pass\n', "R989-5 F5: Python's SyntaxWarning prints a name raw"),
    ('U16', 'check_syntax.py', '    sys.stdout.reconfigure(errors="backslashreplace")  # a message the locale cannot encode: escapes\n', '', 'R989-5 F6: syntax gives a traceback in a locale that is not UTF-8'),
    ('U17', 'check_public_text.py', '    sys.stdout.reconfigure(errors="backslashreplace")  # a message the locale cannot encode: escapes\n', '', 'R989-5 F6: public-text gives a traceback, exit 1, in a locale that is not UTF-8'),
    ('U18', 'check_syntax.py', '(sh is {shown(os.path.realpath(sh)) if sh', '(sh is {os.path.realpath(sh) if sh', "R990-5 F2: the shell's path prints raw"),
    ('U19', 'check_syntax.py', 'detail = f": {error}" if str(error) else ""', 'detail = f": {error}"', 'R989-5 S3: an exception without a message leaves an empty ": "'),
    ('U20', 'check_defconfigs.sh', "        error=${error%%$'\\n'*}\n", '', "R989-5 D-M3, ported: grep's message is not cut to one line"),
    ('U21', 'check_defconfigs.sh', '${error:-grep exit status $status}', '${error}', 'R989-5 D-M4, ported: a grep that fails silently gives an empty reason'),
    ('U22', 'check_syntax.py', '            except (MemoryError, RecursionError) as error:', '            except MemoryError as error:', 'R989-5 S-M5, ported: a call chain too deep to parse is a traceback'),
    ('U23', 'check_public_text.py', '        except (OSError, UnicodeDecodeError) as error:', '        except UnicodeDecodeError as error:', 'R989-5 P-M5, ported: an allow list that cannot be opened is a traceback'),
    ('U24', 'check_defconfigs.sh', '    copy "$defconfig" "$lines_from"\n', '    cat -- "$defconfig" >"$lines_from" 2>/dev/null || true\n', 'a failed copy of the defconfig is read as an empty one'),
    ('U25', 'check_defconfigs.sh', '    lines_from=$work/out/$name.lines\n    copy "$defconfig" "$lines_from"\n', '    lines_from=$defconfig\n', 'a defconfig read in place: a failure on reading it is the end of the file (killed only where the copy fails)'),
]


def one(mutant, clone: Path, scratch: Path) -> tuple[str, bool]:
    ident, name, old, new, what = mutant
    copy = scratch / f"mut-{ident}"
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(clone / "tools", copy)
    path = copy / name
    text = path.read_text()
    if text.count(old) != 1:
        shutil.rmtree(copy)
        return f"{ident} INVALID ({text.count(old)} matches in {name}): {what}", False
    path.write_text(text.replace(old, new))
    result = subprocess.run([sys.executable, "-B", "-m", "unittest", "test_public_text", "test_host_scripts"],
                            cwd=copy, capture_output=True, text=True, timeout=600)
    last = result.stderr.strip().splitlines()[-1]
    shutil.rmtree(copy)
    killed = not last.startswith("OK")
    return f"{ident} {'KILLED' if killed else 'SURVIVED'} ({last}): {what}", killed


def main() -> int:
    clone, scratch = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    jobs = int(sys.argv[3]) if len(sys.argv) > 3 else 8
    scratch.mkdir(parents=True, exist_ok=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        results = list(pool.map(lambda m: one(m, clone, scratch), MUTANTS))
    for line, _ in results:
        print(line)
    killed = sum(k for _, k in results)
    print(f"{killed}/{len(MUTANTS)} killed")
    return 0 if killed == len(MUTANTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
