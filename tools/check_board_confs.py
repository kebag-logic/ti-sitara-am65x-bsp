#!/usr/bin/env python3
"""Check boards/*.conf against the scripts that read them.

Usage: tools/check_board_confs.py

- Each line is a comment, blank, or NAME=VALUE: one unquoted word or one
  double-quoted string, expanding only names set above it. Sourcing such a
  file runs no command. A file that fails this is never sourced here.
- No key set twice; no empty value but LOADER_TREES.
- Every key a script reads is set: `. boards/BOARD.conf` then `$KEY`, or
  `board-conf.sh BOARD KEY`, or a helper named after the board (`myir KEY`).
  A script that sources a conf chosen at run time (build.sh) reads every conf.
- Every key is read by some script, or by another key of its conf.
- A conf value in a code line of any tracked shell or Python script is a
  second copy, and fails. Device tree names count in the top-level scripts
  only: the kernel patch scripts and tests name the kernel's own files.

Not searched, as their values occur for other reasons: UBOOT_TREE and
LOADER_TREES (the clones fetch.sh makes, which it and the U-Boot tools name),
DTB_DIR (also the directory of the scripts in it), UBOOT_VARIANT and SSH_HOST
(common words).
"""

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT

from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BOARDS = sorted(p.stem for p in (ROOT / 'boards').glob('*.conf'))
EMPTY_OK = {'LOADER_TREES'}
FACT_KEYS = ['STAGE_DIR', 'BOOT_DIR', 'UBOOT_R5_CONFIG', 'UBOOT_A53_CONFIG', 'UBOOT_R5_IMAGE']

REF = r'\$\{?([A-Z][A-Z0-9_]*)\}?'
WORD = r'(?:[^\s"\'\\`$;&|<>()]|' + REF + r')*'
QUOTED = r'"(?:[^"\\`$]|' + REF + r')*"'
ASSIGNMENT = re.compile(r'([A-Z][A-Z0-9_]*)=(' + QUOTED + '|' + WORD + r')(\s+#.*)?')
SOURCE = re.compile(r'^\s*\.\s+"?\$\{?\w+\}?/([^"\s]+)')
CONF = re.compile(r'boards/(\w+|\$\{[^}]*\})\.conf')
SET_IN_SCRIPT = re.compile(r'(?:^|[\s;(])([A-Z][A-Z0-9_]*)\+?=|\bfor\s+([A-Z][A-Z0-9_]*)\s+in\b')
CONF_NAMESPACE = re.compile(r'(UBOOT|DTB|KERNEL)_')

errors = []


def parse_conf(board):
    """KEY -> value of boards/BOARD.conf, expanded as sh would; None if not plain."""
    path = f'boards/{board}.conf'
    values = {}
    for n, line in enumerate((ROOT / path).read_text().splitlines(), 1):
        if not line.strip() or line.startswith('#'):
            continue
        m = ASSIGNMENT.fullmatch(line)
        if not m:
            errors.append(f'{path}:{n}: not a plain NAME=VALUE: {line}')
            return None
        key, raw = m.group(1), m.group(2).strip('"')
        unset = [r for r in re.findall(REF, raw) if r not in values]
        if unset:
            errors.append(f'{path}:{n}: {key} uses {", ".join(unset)}, not set above it')
        if key in values:
            errors.append(f'{path}:{n}: {key} set a second time')
        values[key] = re.sub(REF, lambda r: values.get(r.group(1), ''), raw)
        if not values[key] and key not in EMPTY_OK:
            errors.append(f'{path}:{n}: {key} is empty')
    if not values.get('STAGE_DIR', '.kstage').startswith('.kstage'):
        errors.append(f'{path}: STAGE_DIR does not start with .kstage, which .gitignore ignores')
    return values


def readers():
    """The tracked shell and Python scripts, beside the kernel trees and this file."""
    out = subprocess.run(['git', '-C', str(ROOT), 'ls-files', '-z', '--', '.', ':!:linux', ':!:milan-linux'],
                         check=True, capture_output=True).stdout.decode()
    for name in out.split('\0'):
        path = ROOT / name
        if not name or name == 'tools/check_board_confs.py' or not path.is_file():
            continue
        if name.endswith(('.sh', '.py')) or ('.' not in Path(name).name and is_script(path)):
            yield name


def is_script(path):
    with path.open('rb') as f:
        first = f.readline()
    return first.startswith(b'#!') and (b'sh' in first or b'python' in first)


def code_lines(name):
    """(line number, text) of NAME's lines, comments dropped."""
    lines = []
    for n, line in enumerate((ROOT / name).read_text(errors='replace').splitlines(), 1):
        code = re.sub(r'(^|\s)#.*', '', line)
        if code.strip():
            lines.append((n, code))
    return lines


def reads(name, lines, keys_anywhere):
    """(board, key, line number) for each conf key NAME reads."""
    boards = '|'.join(BOARDS)
    call = re.compile(r'board-conf\.sh["\']?\)?[,\s]+["\']?(' + boards + r')["\']?[,\s]+["\']?([A-Z][A-Z0-9_]*)')
    text = '\n'.join(code for _, code in lines)
    helpers = [b for b in BOARDS if re.search(rf'(^|\s){b}\(\)\s*\{{|def {b}\(', text, re.M)]
    helper = re.compile(r'\b(' + '|'.join(helpers) + r')(?:\s+|\(["\'])([A-Z][A-Z0-9_]*)\b') if helpers else None
    sourced, set_here = [], set()
    for _, code in lines:
        set_here.update(a or b for a, b in SET_IN_SCRIPT.findall(code))
        m = SOURCE.match(code)
        conf = CONF.fullmatch(m.group(1)) if m else None
        if conf:
            sourced += [conf.group(1)] if conf.group(1) in BOARDS else BOARDS
        elif m:
            set_here.update(names_set_by(m.group(1), name))
    for n, code in lines:
        for board, key in call.findall(code) + (helper.findall(code) if helper else []):
            yield board, key, n
        for key in re.findall(REF, code):
            if key not in set_here and (key in keys_anywhere or CONF_NAMESPACE.match(key)):
                for board in sourced:
                    yield board, key, n


def names_set_by(path, script):
    """The names a file sourced by SCRIPT sets, PATH relative to the BSP or to SCRIPT."""
    for base in (ROOT, (ROOT / script).parent):
        if (base / path).is_file():
            return {a or b for _, code in code_lines(base / path) for a, b in SET_IN_SCRIPT.findall(code)}
    return set()


def copies(name, lines, conf, board):
    """Each value of CONF written again in a code line of NAME."""
    facts = [(key, conf[key]) for key in FACT_KEYS if conf.get(key)]
    facts.append(('UBOOT_OUT', 'out_' + conf['UBOOT_OUT']))
    if '/' not in name and name.endswith('.sh'):
        facts += [(key, value) for key, value in conf.items() if re.fullmatch(r'DTB_\w*NAME|DTB_STOCK', key)]
    for key, fact in facts:
        pattern = re.compile(r'(?:^|(?<=[^-\w.])|(?<=:-))' + re.escape(fact) + r'(?![-\w])')
        for n, code in lines:
            if pattern.search(code):
                errors.append(f'{name}:{n}: {fact} is boards/{board}.conf\'s {key}: {code.strip()}')


def main():
    confs = {board: parse_conf(board) for board in BOARDS}
    plain = {board: conf for board, conf in confs.items() if conf is not None}
    keys_anywhere = set().union(*plain.values())
    used = {board: set() for board in BOARDS}
    for board, conf in plain.items():
        for value_line in (ROOT / f'boards/{board}.conf').read_text().splitlines():
            used[board].update(re.findall(REF, value_line.partition('=')[2]))
    scripts = {name: code_lines(name) for name in readers()}
    for name, lines in scripts.items():
        for board, key, n in reads(name, lines, keys_anywhere):
            used[board].add(key)
            if board in plain and key not in plain[board]:
                errors.append(f'{name}:{n}: reads {key}, which boards/{board}.conf does not set')
        for board, conf in plain.items():
            copies(name, lines, conf, board)
    for board, conf in plain.items():
        for key in conf:
            if key not in used[board]:
                errors.append(f'boards/{board}.conf: no script reads {key}')
    for error in dict.fromkeys(errors):
        print(error, file=sys.stderr)
    if errors:
        return 1
    print(f'board confs: OK ({len(BOARDS)} boards, {len(scripts)} scripts)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
