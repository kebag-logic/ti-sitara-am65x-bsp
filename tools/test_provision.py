#!/usr/bin/env python3
"""Exercise first-boot identity, persistence, SSH and owner overrides on a host."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/bridge-provision.sh'


class ProvisionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for name in ['etc/network', 'etc/ssh', 'etc/milan', 'data', 'run']:
            (self.root / name).mkdir(parents=True, exist_ok=True)
        (self.root / 'etc/milan/entity.conf').write_bytes((ROOT / 'milan-linux/config/entity.conf').read_bytes())
        self.soc = self.root / 'soc-id'
        self.soc.write_text('123456abcdef')
        self.env = dict(os.environ, ROOT=str(self.root), SOC_ID_FILE=str(self.soc))

    def run_boot(self, action='identity'):
        subprocess.run(['sh', str(SCRIPT), action], env=self.env, check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        p = self.root / 'run/avb/identity.env'
        return p.read_text() if p.exists() else ''

    def test_stable_and_distinct_unicast(self):
        first = self.run_boot()
        self.assertEqual(first, self.run_boot())
        fields = dict(line.split('=', 1) for line in first.splitlines())
        macs = [fields[key].strip("'") for key in ['TDM8_ECM_DEV_ADDR', 'TDM8_ECM_HOST_ADDR']]
        self.assertNotEqual(*macs)
        for mac in macs:
            self.assertEqual(len(mac.split(':')), 6)
            self.assertEqual(int(mac[:2], 16) & 3, 2)
        self.assertEqual(fields['TDM8_USB0_IP'], "''")
        model = dict(line.split('=', 1) for line in (ROOT / 'milan-linux/config/entity.conf').read_text().splitlines() if line and not line.startswith('#'))['entity_model_id'][2:].upper()
        self.assertTrue(fields['TDM8_SERIAL'].strip("'").startswith(model + '-'))

    def test_owner_precedence_and_write_once(self):
        first = self.run_boot()
        p = self.root / 'data/etc/avb/local.env'
        self.assertEqual(first, p.read_text())
        before = p.stat().st_mtime_ns
        self.soc.write_text('987654fedcba')
        self.assertEqual(first, self.run_boot())
        self.assertEqual(before, p.stat().st_mtime_ns)
        custom = first.replace("TDM8_SERIAL='", "TDM8_SERIAL='owner-")
        p.write_text(custom)
        self.assertEqual(custom, self.run_boot())
        self.assertEqual(custom, p.read_text())

    def test_unavailable_persistence(self):
        # A regular file in place of the directory fails writes even as root.
        unavailable = self.root / 'unavailable'
        unavailable.write_text('not a directory')
        self.env['PERSIST_DIR'] = str(unavailable)
        self.assertEqual(self.run_boot(), self.run_boot())
        self.assertEqual(unavailable.read_text(), 'not a directory')

    def test_partial_owner_configuration(self):
        p = self.root / 'data/etc/avb/local.env'
        p.parent.mkdir(parents=True)
        p.write_text("TDM8_SERIAL='owner-unit'\nTDM8_USB0_IP='198.51.100.2/24'\n")
        before = p.read_bytes()
        result = self.run_boot()
        self.assertIn("TDM8_SERIAL='owner-unit'", result)
        self.assertIn("TDM8_USB0_IP='198.51.100.2/24'", result)
        self.assertEqual(before, p.read_bytes())

    def test_ssh_and_network_persistence(self):
        network = self.root / 'data/etc/network/interfaces.d/local'
        network.parent.mkdir(parents=True)
        network.write_text('auto lo\niface lo inet loopback\n')
        (self.root / 'data/etc/hostname').write_text('bosphorus-owner\n')
        self.run_boot('access')
        keys = list((self.root / 'data/etc/ssh').glob('*_key'))
        self.assertEqual(len(keys), 3)
        snapshots = {p: p.read_bytes() for p in keys}
        self.run_boot('access')
        self.assertEqual(snapshots, {p: p.read_bytes() for p in keys})
        for p in keys:
            self.assertEqual(p.stat().st_mode & 0o777, 0o600)
            self.assertEqual((self.root / 'etc/ssh' / p.name).resolve(), p)
        self.assertEqual((self.root / 'etc/network/interfaces').read_bytes(), network.read_bytes())
        self.assertEqual((self.root / 'etc/hostname').read_text(), 'bosphorus-owner\n')
        self.assertFalse((self.root / 'data/etc/ssh/authorized_keys').exists())

    def test_hostname_alone(self):
        (self.root / 'data/etc').mkdir()
        (self.root / 'data/etc/hostname').write_text('bosphorus-owner\n')
        self.run_boot('hostname')
        self.assertEqual((self.root / 'etc/hostname').read_text(), 'bosphorus-owner\n')
        self.assertFalse((self.root / 'run/avb/identity.env').exists())
        self.assertFalse((self.root / 'data/etc/ssh').exists())

    def test_hostname_before_syslogd(self):
        # Buildroot's S01syslogd: syslogd tags each line with the hostname it started with
        init = SCRIPT.parents[2] / 'etc/init.d'
        early = [p.name for p in init.iterdir()
                 if p.name < 'S01syslogd' and '/usr/sbin/bridge-provision.sh hostname' in p.read_text()]
        self.assertEqual(early, ['S00hostname'])
        self.assertTrue((init / 'S00hostname').stat().st_mode & 0o111)

    def test_ssh_without_writable_data(self):
        unavailable = self.root / 'unavailable'
        unavailable.write_text('not a directory')
        self.env['PERSIST_DIR'] = str(unavailable)
        self.run_boot('access')
        self.assertEqual(len(list((self.root / 'run/ssh').glob('*_key'))), 3)

    def test_invalid_identifier(self):
        self.soc.write_text('000000000000')
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_boot()
        self.assertFalse((self.root / 'data/etc/avb/local.env').exists())


if __name__ == '__main__':
    unittest.main()
