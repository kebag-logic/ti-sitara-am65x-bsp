#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The kernel configuration of the fixed 1.4 GHz (no power steering).

res/kl-pb2-am62.config sets every symbol config_require_cpu_lock
(scripts/lib/board-build.sh) holds the build to, the same way; the real gate
passes a configuration with them and stops on each one changed. No kernel
tree: the gate reads only KSRC/.config.
"""
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / 'scripts/lib/board-build.sh'
FRAGMENT = ROOT / 'res/kl-pb2-am62.config'
BUILDER = ROOT / 'build-tdm8-uac2-pb2.sh'


def gate_symbols():
    """(required =y, forbidden) symbols, read from the gate's own source."""
    body = LIB.read_text().split('config_require_cpu_lock() {', 1)[1].split('\n}\n', 1)[0]
    body = body.replace('\\\n', ' ')
    required, forbidden = [], []
    for line in body.splitlines():
        words = re.findall(r'CONFIG_\w+', line)
        if line.strip().startswith('config_require y'):
            required += words
        elif line.strip().startswith('config_forbid'):
            forbidden += words
    return required, forbidden


def fragment():
    values = {}
    for line in FRAGMENT.read_text().splitlines():
        m = re.match(r'(CONFIG_\w+)=(.*)', line)
        if m:
            values[m.group(1)] = m.group(2)
        m = re.match(r'# (CONFIG_\w+) is not set', line)
        if m:
            values[m.group(1)] = 'n'
    return values


def run_gate(config_text):
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / '.config').write_text(config_text)
        script = f'set -e; KSRC={tmp}; . {LIB}; config_require_cpu_lock'
        return subprocess.run(['bash', '-c', script], capture_output=True, text=True)


class CpuLockConfig(unittest.TestCase):
    def setUp(self):
        self.required, self.forbidden = gate_symbols()
        self.good = ''.join(f'{s}=y\n' for s in self.required)
        self.good += ''.join(f'# {s} is not set\n' for s in self.forbidden)
        # neighbours that a loose match would take for the symbols themselves
        self.good += 'CONFIG_CPU_IDLE_GOV_MENU=y\nCONFIG_CPU_FREQ_GOV_ATTR_SET=y\n'

    def test_gate_lists(self):
        for s in ['CONFIG_CPU_FREQ_STAT', 'CONFIG_CPU_FREQ_DEFAULT_GOV_PERFORMANCE',
                  'CONFIG_THERMAL_STATISTICS', 'CONFIG_K3_THERMAL']:
            self.assertIn(s, self.required)
        for s in ['CONFIG_CPU_FREQ_GOV_SCHEDUTIL', 'CONFIG_CPU_FREQ_GOV_ONDEMAND',
                  'CONFIG_CPU_FREQ_GOV_USERSPACE', 'CONFIG_CPU_FREQ_GOV_POWERSAVE',
                  'CONFIG_CPU_FREQ_GOV_CONSERVATIVE', 'CONFIG_CPU_IDLE']:
            self.assertIn(s, self.forbidden)

    def test_fragment_sets_them(self):
        values = fragment()
        # the cpufreq driver itself comes from arm64 defconfig
        for s in self.required:
            if s in ('CONFIG_ARM_TI_CPUFREQ', 'CONFIG_CPUFREQ_DT'):
                continue
            self.assertEqual(values.get(s), 'y', s)
        for s in self.forbidden:
            self.assertEqual(values.get(s), 'n', s)
        # ACPI's processor driver selects CPU_IDLE: it goes too
        self.assertEqual(values.get('CONFIG_ACPI_PROCESSOR'), 'n')

    def test_builder_calls_gate(self):
        config = BUILDER.read_text().split('\nconfig() {', 1)[1].split('\n}\n', 1)[0]
        self.assertIn('config_require_cpu_lock', config)

    def test_good_passes(self):
        result = run_gate(self.good)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_each_change_refused(self):
        cases = [(f'{s}=y\n', f'{s}=m\n') for s in self.required]
        cases += [(f'{s}=y\n', '') for s in self.required]
        cases += [(f'# {s} is not set\n', f'{s}=y\n') for s in self.forbidden]
        cases.append(('# CONFIG_CPU_FREQ_GOV_SCHEDUTIL is not set\n', 'CONFIG_CPU_FREQ_GOV_SCHEDUTIL=m\n'))
        for old, new in cases:
            with self.subTest(old=old.strip(), new=new.strip()):
                self.assertIn(old, self.good)
                result = run_gate(self.good.replace(old, new))
                self.assertNotEqual(result.returncode, 0)
                symbol = re.search(r'CONFIG_\w+', old).group(0)
                self.assertIn(symbol, result.stderr)


if __name__ == '__main__':
    unittest.main()
