#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compare main and the off build at fixed provenance without compiling images.

Usage: check_embedded_bridge_off.py BASE MILAN_FPGA NEWDIR [CANDIDATE]
Both revisions are checked out under NEWDIR. The firmware tree is read only.
Package recipes are dry-run. Kernel products are labelled fixture files so
the slot assembler reveals which phase and variant supplied each file.
"""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = 'build-tdm8-uac2-pb2.sh'

# Source the normal entry point with its harmless fetch phase (both fixture
# kernels already exist). All path selection and slot assembly are production.
PHASE = r'''
set -eu
action=$1 label=$2 slot=$3
set -- fetch
source "$0"
if [ "$action" = seed ]; then
    mkdir -p "$KSRC/arch/arm64/boot" "$STAGE/lib/modules/fixture" "$OUTDIR" "$SK_OUTDIR" "$BOOTDIR"
    dts
    config_from_board() { return 0; }
    config_merge() { cat "$@" >> "$KSRC/.config"; }
    config_sync() { :; }
    config_require() { :; }
    cmdline_slot() { :; }
    : > "$KSRC/.config"
    config
    echo "$label" > "$KSRC/arch/arm64/boot/Image.gz"
    echo "$label" > "$STAGE/lib/modules/fixture/driver.ko"
    echo driver.ko > "$STAGE/lib/modules/fixture/modules.order"
    for d in $KERNEL_DTBS; do echo "$label $d" > "$OUTDIR/$d.dtb"; done
    for d in $SK_DTBS; do echo "$label $d" > "$SK_OUTDIR/$d.dtb"; done
    echo "$label" > "$BOOTDIR/variant"
else
    cat "$BOOTDIR/variant" > "$slot.boot-stage"
    ab_slot_tree "$slot" fixture "$slot.tar.gz"
fi
'''


def run(*args, **kwargs):
    return subprocess.check_output(args, text=True, **kwargs)


def slot_manifest(repo, slot, recipes):
    files = recipes.copy()
    kernel = repo / 'kernel'
    files['kernel config fragments'] = (kernel / '.config').read_bytes()
    for path in (kernel / 'arch/arm64/boot/dts').rglob('*'):
        if path.is_file():
            files[str(path.relative_to(kernel))] = path.read_bytes()
    files['boot staging'] = slot.with_suffix('.boot-stage').read_text()
    for path in (slot, *slot.rglob('*')):
        key = str(path.relative_to(slot))
        info = path.lstat()
        # st_mode includes both the file type and its permission bits.
        metadata = (info.st_mode, info.st_uid, info.st_gid)
        if stat.S_ISLNK(info.st_mode):
            files[key] = (*metadata, os.readlink(path))
        elif stat.S_ISREG(info.st_mode):
            files[key] = (*metadata, hashlib.sha256(path.read_bytes()).hexdigest())
        else:
            files[key] = metadata
    return files


def archive_target(repo, target, slot):
    """Check the stamps from this hook run before normalizing the comparison."""
    version = (repo / 'VERSION').read_text().strip()
    identity = run('python3', repo / 'tools/version.py', 'build-id').strip()
    stamp = target / 'etc/bsp-version'
    if stamp.read_text() != version + '\n':
        raise ValueError(f'{stamp}: expected {version}')
    stamp.write_text('<VERSION>\n')
    release = target / 'etc/os-release'
    fields = {'VERSION_ID': version, 'VERSION': identity, 'BUILD_ID': identity}
    lines = release.read_text().splitlines()
    for key, value in fields.items():
        lines[lines.index(f'{key}="{value}"')] = f'{key}="<identity>"'
    release.write_text('\n'.join(lines) + '\n')
    run('tar', '-czf', str(slot) + '.tar.gz', '-C', target, '.')


def release_recipes(repo, env):
    # Intercept the production fetch on an empty tree. Keep every argument
    # (including the upstream URL and effective tag) at a common checkout path.
    env = dict(env, EMBEDDED_BRIDGE='0')
    for key in ('KVER', 'KSRC', 'PATCHED_KERNEL', 'BR_OUT', 'BR_HOST', 'IMAGES'):
        env.pop(key, None)
    fetch = r'git() { printf "%s\n" "$@"; }; set -- fetch; source "$0"'
    recipe = run('bash', '-c', fetch, repo / SCRIPT, env=env, cwd=repo)
    # SK delegates fetch to PB2. Stub it in the child shell as well.
    sk = ('git() { :; }; export -f git; set -- fetch; source "$0"; '
          r'printf "%s\n" "$STAGE" "$BOOTDIR" "$OUTDIR" "$BR_OUT" "$BR_HOST"')
    sk_dirs = run('bash', '-c', sk, repo / 'build-tdm8-uac2-sk.sh', env=env, cwd=repo)
    target = r'fixture-dirs: ; @printf "%s\n" "$(BR_OUT)" "$(BR_HOST)" "$(IMAGES)" "$(PATCHED_KERNEL)"'
    dirs = run('make', '--no-print-directory', '--eval', target, 'fixture-dirs', env=env, cwd=repo)
    return {key: value.replace(str(repo), '<bsp>').replace(str(repo.parent), '<work>')
            for key, value in [('kernel fetch', recipe), ('SK staging', sk_dirs), ('make directories', dirs)]}


def snapshots(repo, work, firmware, switch):
    env = dict(os.environ, SOURCE_DATE_EPOCH='1', KSRC=str(repo / 'kernel'))
    recipes = release_recipes(repo, env)
    for name in ('kernel', 'kernel-embedded-bridge'):
        (repo / name).mkdir()
        (repo / name / 'Makefile').touch()
        ti = repo / name / 'arch/arm64/boot/dts/ti'
        ti.mkdir(parents=True)
        for board in ('k3-am62-pocketbeagle2', 'k3-am625-sk'):
            (ti / f'{board}.dts').touch()
        (ti / 'Makefile').write_text('dtb-$(CONFIG_ARCH_K3) += k3-am62-pocketbeagle2.dtb\n'
                                     'dtb-$(CONFIG_ARCH_K3) += k3-am625-sk.dtb\n')
    slot = work / 'slot'
    slot.mkdir()
    target = work / 'rootfs'
    target.mkdir()
    external = repo / 'br2-external'
    config = (external / 'configs/bb_pocketbeagle2_avb_defconfig').read_text()
    overlays = next(line for line in config.splitlines() if line.startswith('BR2_ROOTFS_OVERLAY='))
    for overlay in overlays.split('"')[1].split():
        source = overlay.replace('$(BR2_EXTERNAL_KL_AM62X_PATH)', str(external))
        shutil.copytree(source, target, dirs_exist_ok=True, symlinks=True)
    # Verify both recipes including the set of linked and installed binaries.
    manifests = {**recipes, 'defconfig': config, 'kernel revision': run('git', 'rev-parse', 'HEAD:linux', cwd=repo)}
    for directory in ('res/tdm8/patches', 'res/tdm8-pb2/ethcap-patches', 'res/tdm8-pb2/uac2-patches',
                      'res/tdm8-pb2/ncm-patches'):
        for patch in (repo / directory).glob('*.patch'):
            manifests[str(patch.relative_to(repo))] = hashlib.sha256(patch.read_bytes()).hexdigest()
    for profile in ('config', 'config/sk-am62b'):
        manifests[profile] = run('make', '--no-print-directory', '-Bn', 'install', 'CFG=' + profile,
                                 'MILAN_FPGA=' + str(firmware), cwd=repo / 'milan-linux', env=dict(env, EMBEDDED_BRIDGE='0'))
    def phase(option, action, label):
        phase_env = dict(env, EMBEDDED_BRIDGE=option)
        if action == 'assemble':
            # Production extracts as root. The fixture archives the caller's
            # own target: restore its numeric ownership and full permissions
            # even as a normal user, or fail if the host cannot represent them.
            phase_env['TAR_OPTIONS'] = '--numeric-owner --same-owner --same-permissions'
        run('bash', '-c', PHASE, repo / SCRIPT, action, label, slot, env=phase_env, cwd=repo)

    phase('0', 'seed', 'release')

    # Supply the package outputs consumed by both board hooks. Marker binaries
    # stand in for the two model-specific daemons; entity data are real.
    for profile, dest in [('config', target), ('config/sk-am62b', target / 'usr/share/board/sk-am62b')]:
        (dest / 'etc/milan').mkdir(parents=True, exist_ok=True)
        shutil.copyfile(repo / 'milan-linux' / profile / 'entity.conf', dest / 'etc/milan/entity.conf')
        (dest / 'usr/sbin').mkdir(parents=True, exist_ok=True)
        (dest / 'usr/sbin/milan-ctrld').write_text(profile)
    (target / 'etc/ssh').mkdir(exist_ok=True)
    (target / 'etc/ssh/sshd_config').touch()
    (target / 'etc/inittab').write_text('ttyS3::respawn:/sbin/getty -L ttyS3 115200 vt100 # GENERIC_SERIAL\n')
    (target / 'etc/fstab').touch()
    (target / 'etc/hosts').touch()
    hooks = next(line for line in config.splitlines() if line.startswith('BR2_ROOTFS_POST_BUILD_SCRIPT='))
    def post_build(option):
        for hook in hooks.split('"')[1].split():
            path = hook.replace('$(BR2_EXTERNAL_KL_AM62X_PATH)', str(external))
            run('sh', path, target, env=dict(env, EMBEDDED_BRIDGE=option))

    post_build('0')
    archive_target(repo, target, slot)

    phase('0', 'assemble', 'release')
    yield 'clean off build', slot_manifest(repo, slot, manifests)
    if switch:
        phase('1', 'seed', 'bridge')
        # Repeat the module installation from the real post-build entry point
        # on one target directory while the two kernel builds coexist.
        for option, label in [('1', 'bridge'), ('0', 'release')]:
            post_build(option)
            module = target / 'lib/modules/fixture/driver.ko'
            if module.read_text().strip() != label:
                raise ValueError(f'option {option} selected the wrong rootfs module')
        slot = work / 'after-switch'
        slot.mkdir()
        archive_target(repo, target, slot)
        phase('0', 'assemble', 'release')
        yield 'on -> off build', slot_manifest(repo, slot, manifests)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base')
    parser.add_argument('firmware', type=Path)
    parser.add_argument('newdir', type=Path)
    parser.add_argument('candidate', nargs='?', default='HEAD')
    args = parser.parse_args()
    args.newdir.mkdir(parents=True)
    baseline = None
    failed = False
    for name, rev in [('main', args.base), ('candidate', args.candidate)]:
        work = args.newdir.resolve() / name
        repo = work / 'bsp'
        run('git', 'clone', '-q', '--shared', '--no-checkout', ROOT, repo)
        run('git', 'checkout', '-q', '--detach', run('git', '-C', ROOT, 'rev-parse', rev).strip(), cwd=repo)
        for label, files in snapshots(repo, work, args.firmware.resolve(), name == 'candidate'):
            if baseline is None:
                baseline = files
                continue
            changed = sorted(k for k in baseline.keys() | files.keys() if baseline.get(k) != files.get(k))
            if changed:
                print(f'FAIL: {label} differs from base: ' + ', '.join(changed))
                failed = True
            else:
                print(f'PASS: {label}, {len(files)} rootfs, kernel, module, DTB and recipe entries agree')
    return int(failed)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(f'FAIL: {error}')
