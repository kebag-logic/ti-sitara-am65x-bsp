#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise the CI comparison on a fork with a changed kernel and a stale directory mode."""
import os
import re
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest

from unittest.mock import patch

from check_embedded_bridge_off import ROOT, SCRIPT, slot_manifest


def git(repo, *args):
    return subprocess.check_output(['git', '-C', repo, *args], text=True).strip()


class OffComparisonTests(unittest.TestCase):
    def test_directory_owner_and_group(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / 'kernel').mkdir()
            (repo / 'kernel/.config').touch()
            slot = repo / 'slot'
            etc = slot / 'etc'
            etc.mkdir(parents=True)
            slot.with_suffix('.boot-stage').touch()
            original = slot_manifest(repo, slot, {})
            # Model chown without requiring privileges on the host.
            lstat = Path.lstat
            for field in ('st_uid', 'st_gid'):
                def changed(path):
                    info = lstat(path)
                    if path != etc:
                        return info
                    fields = list(info)
                    fields[getattr(stat, field.upper())] += 1
                    return os.stat_result(fields)

                with self.subTest(field=field), patch.object(Path, 'lstat', changed):
                    current = slot_manifest(repo, slot, {})
                    self.assertNotEqual(original.get('etc'), current.get('etc'))

    def test_release_drift_and_switch_back(self):
        workflow = (ROOT / '.github/workflows/checks.yml').read_text()
        command, = (line.strip() for line in workflow.splitlines()
                    if line.lstrip().startswith('python3 tools/check_embedded_bridge_off.py '))
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            repo = work / 'bsp'
            subprocess.run(['git', 'clone', '-q', '--shared', ROOT, repo], check=True)
            fork = git(repo, 'rev-parse', 'HEAD')
            git(repo, 'config', 'user.name', 'Fixture')
            git(repo, 'config', 'user.email', 'fixture@example.invalid')

            # Both tips change the default tag. Only their merge-base exposes
            # the candidate's release drift. HEAD models the CI merge checkout.
            kernel = repo / SCRIPT
            original = kernel.read_text()
            changed, substitutions = re.subn(r'KVER:-[^}]+', 'KVER:-fixture', original, count=1)
            self.assertEqual(substitutions, 1)
            kernel.write_text(changed)
            git(repo, 'commit', '-qam', 'Change base kernel tag')
            base = git(repo, 'rev-parse', 'HEAD')
            git(repo, 'checkout', '-q', '--detach', fork)
            kernel.write_text(changed)
            hook = repo / 'br2-external/board/bb-pocketbeagle2/post-build.sh'
            with hook.open('a') as f:
                f.write('\nif [ "${EMBEDDED_BRIDGE:-0}" = 1 ]; then chmod 0700 "$TARGET_DIR/etc"; fi\n')
            git(repo, 'commit', '-qam', 'Change candidate kernel tag and directory mode')
            candidate = git(repo, 'rev-parse', 'HEAD')
            git(repo, 'merge', '-q', '--no-edit', base)

            env = dict(os.environ, BASE_SHA=base, CANDIDATE_SHA=candidate, RUNNER_TEMP=tmp,
                       firmware=str(FIRMWARE))
            result = subprocess.run(['bash', '-eu', '-c', command], cwd=repo, env=env,
                                    text=True, capture_output=True)
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn('FAIL: clean off build differs from base: kernel fetch\n', result.stdout)
            self.assertIn('FAIL: on -> off build differs from base: etc, kernel fetch\n', result.stdout)


if __name__ == '__main__':
    FIRMWARE = Path(sys.argv.pop(1)).resolve()
    unittest.main()
