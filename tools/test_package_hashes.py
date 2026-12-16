#!/usr/bin/env python3
"""Every archive the release image downloads is hash-checked: the release defconfig forces hash checks, and every
br2-external package that downloads has a .hash file (without one, Buildroot only warns and uses the cached archive;
with one, an archive it does not list stops the build)."""
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ROOT / 'br2-external/package'
DEFCONFIG = ROOT / 'br2-external/configs/bb_pocketbeagle2_avb_defconfig'

# selectable instead of pipewire-upstream, not in the release image: no .hash yet (a follow-up)
NOT_IN_RELEASE = {'pipewire-milan'}


def downloads(mk):
    name = mk.parent.name
    prefix = name.upper().replace('-', '_')
    text = mk.read_text()
    if not re.search(rf'^{prefix}_SITE\s*=', text, re.M):
        return False
    if re.search(rf'^{prefix}_SITE_METHOD\s*=\s*local\s*$', text, re.M):
        return False
    return True


def hashed(folder):
    path = folder / f'{folder.name}.hash'
    if not path.exists():
        return []
    return [line for line in path.read_text().splitlines()
            if re.match(r'^sha256\s+[0-9a-f]{64}\s+\S+$', line)]


class PackageHashTests(unittest.TestCase):

    def test_the_release_defconfig_forces_hash_checks(self):
        self.assertIn('BR2_DOWNLOAD_FORCE_CHECK_HASHES=y', DEFCONFIG.read_text().splitlines())

    def test_every_package_that_downloads_has_a_hash_file(self):
        checked = []
        for mk in sorted(PACKAGES.glob('*/*.mk')):
            name = mk.parent.name
            if name in NOT_IN_RELEASE:
                continue
            if downloads(mk):
                with self.subTest(package=name):
                    self.assertTrue(hashed(mk.parent), f'{name}: no sha256 line in {name}.hash')
                checked.append(name)
        self.assertIn('pipewire-upstream', checked)
        self.assertIn('flexptp-gptp', checked)

    def test_local_packages_do_not_download(self):
        self.assertFalse(downloads(PACKAGES / 'milan-obs/milan-obs.mk'))
        self.assertFalse(downloads(PACKAGES / 'milan-bridge/milan-bridge.mk'))

    def test_the_pipewire_upstream_hash_names_its_version(self):
        mk = (PACKAGES / 'pipewire-upstream/pipewire-upstream.mk').read_text()
        version = re.search(r'^PIPEWIRE_UPSTREAM_VERSION\s*=\s*(\S+)', mk, re.M).group(1)
        # git4 is the archive format suffix of the pinned Buildroot's git downloads
        self.assertTrue(any(line.endswith(f'  pipewire-upstream-{version}-git4.tar.gz')
                            for line in hashed(PACKAGES / 'pipewire-upstream')))


if __name__ == '__main__':
    unittest.main()