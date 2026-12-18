#!/usr/bin/env python3
"""Check that the SK-AM62B-P1 root file system checks read only what is extracted.

build-tdm8-uac2-sk.sh checks the root file system on a partial copy: rootfs()
and ab_bundle_slot() untar a few members of rootfs.tar.gz, then ab_check_board
(and, for a slot, ab_check_slot) read files under it. A file the checks read
but no member brings fails the build as if the image were wrong. This test
reads the script and fails when a path the checks read is not under a member
of each tar list.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'build-tdm8-uac2-sk.sh'
SK_BOARD = '/usr/share/board/sk-am62b'


def function(text, name):
    """The body of the shell function NAME, from its opening line to the first '}' line."""
    m = re.search(r'^' + re.escape(name) + r'\(\) \{\n(.*?)^\}$', text, re.M | re.S)
    if m is None:
        raise AssertionError(f'{SCRIPT.name}: no function {name}')
    return m.group(1)


def reads(body):
    """The root file system paths BODY reads: "$r/...", "$1/..." and "$b/..." (the SK's
    board data), cut at the first variable. Messages (echo ...) are not reads."""
    paths = set()
    for line in body.splitlines():
        line = line.split('echo ', 1)[0]
        for var, rest in re.findall(r'"\$\{?(r|1|b)\}?(/[^"$]*)', line):
            path = (SK_BOARD + rest if var == 'b' else rest).rstrip('/')
            if path:
                paths.add(path)
    return paths


def members(body):
    """The members of the one 'tar ... -xzf' in BODY, continuation lines joined."""
    joined = body.replace('\\\n', ' ')
    lines = [l for l in joined.splitlines() if re.search(r'\btar\b.*-xzf', l)]
    if len(lines) != 1:
        raise AssertionError(f'expected one tar -xzf, found {len(lines)}')
    return [tok.lstrip('.') for tok in lines[0].split() if tok.startswith('./')]


def missing(paths, tar_members):
    """The paths no member brings: a member brings itself and everything under it."""
    return sorted(p for p in paths
                  if not any(p == m or p.startswith(m + '/') for m in tar_members))


class SkRootfsCheckTests(unittest.TestCase):
    def setUp(self):
        self.text = SCRIPT.read_text()
        self.board = reads(function(self.text, 'ab_check_board'))
        self.slot = self.board | reads(function(self.text, 'ab_check_slot'))

    def test_checks_read_something(self):
        # a parser that finds nothing would pass every list
        self.assertIn('/etc/rauc/system.conf', self.board)
        self.assertIn('/usr/sbin/board-detect.sh', self.board)
        self.assertIn(SK_BOARD + '/etc/avb/avb.env', self.board)
        self.assertIn('/boot', self.slot)

    def test_rootfs_extracts_what_ab_check_board_reads(self):
        tar = members(function(self.text, 'rootfs'))
        self.assertEqual(missing(self.board, tar), [])

    def test_bundle_slot_extracts_what_ab_check_slot_reads(self):
        tar = members(function(self.text, 'ab_bundle_slot'))
        self.assertEqual(missing(self.slot, tar), [])

    def test_a_file_read_but_not_extracted_is_found(self):
        # the shape of the gap this test was written for: a new grep on
        # /usr/sbin/milan-bridge.sh, the tar lists unchanged
        script = '''ab_check_board() {
\tlocal r="$1" b="$1/usr/share/board/sk-am62b"
\tgrep -qF "x" "$r/usr/sbin/milan-bridge.sh" 2>/dev/null ||
\t\t{ echo "$r/usr/sbin/milan-bridge.sh: does not force -B none on the SK" >&2; bad=1; }
\t[ -x "$r/usr/sbin/sk-jack-mixer.sh" ] || { echo "$r: no /usr/sbin/sk-jack-mixer.sh" >&2; bad=1; }
}
rootfs() {
\ttar -C "$AB_TMP/rootfs" -xzf "$tar" ./etc ./usr/share/board \\
\t\t./usr/sbin/board-detect.sh ./usr/sbin/sk-jack-mixer.sh
}
'''
        paths = reads(function(script, 'ab_check_board'))
        self.assertEqual(missing(paths, members(function(script, 'rootfs'))),
                         ['/usr/sbin/milan-bridge.sh'])


if __name__ == '__main__':
    unittest.main()
