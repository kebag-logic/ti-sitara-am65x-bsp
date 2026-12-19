#!/bin/sh
# Host checks for a branch before a build or merge.
# Usage: PATCHED_KERNEL=/path/to/patched/linux FLEXPTP_TREE=/path/to/flexptp tools/local-ci.sh [BASE]
# FLEXPTP_TREE is a clone of the flexPTP fork that holds the pinned revision.
# CI_OUTPUT_DIR optionally names a new directory for retained test receipts.
# Root-only fixtures use noninteractive sudo when invoked without root.
set -eu
cd "$(dirname "$0")/.."
PATCHED_KERNEL=${PATCHED_KERNEL:?set PATCHED_KERNEL to the NCM/UAC2-patched kernel source}
[ -f "$PATCHED_KERNEL/drivers/usb/gadget/u_ms_os_20.h" ] || {
    echo "missing NCM serializer in PATCHED_KERNEL=$PATCHED_KERNEL" >&2
    exit 1
}
FLEXPTP_TREE=${FLEXPTP_TREE:?set FLEXPTP_TREE to a clone of the flexPTP fork (br2-external/package/flexptp-gptp/flexptp.pin)}
if [ -n "${CI_OUTPUT_DIR:-}" ]; then
    mkdir "$CI_OUTPUT_DIR"
else
    CI_OUTPUT_DIR=$(mktemp -d "${TMPDIR:-/tmp}/bsp-local-ci.XXXXXX")
fi
CI_OUTPUT_DIR=$(CDPATH= cd -- "$CI_OUTPUT_DIR" && pwd)
echo "Local CI receipts: $CI_OUTPUT_DIR"
as_root() {
    if [ "$(id -u)" -eq 0 ]; then
        "$@"
    else
        sudo -n "$@"
    fi
}
python3 tools/version.py check --base "${1:-origin/main}"
python3 tools/check_board_confs.py
sh tools/check-tdm8-env.sh
python3 tools/test_version.py
python3 tools/test_provision.py
python3 tools/test_runtime_cleanup.py
python3 tools/test_kernel_fetch.py
python3 tools/test_install_kernel_modules.py
python3 validation/pb2-tsn/test-board-findings.py
python3 tools/test_boot_tree.py
python3 tools/test_sk_rootfs_check.py
python3 tools/test_makefile.py
python3 tools/test_fetch_milan_fpga.py
python3 tools/test_release_guard.py
python3 tools/test_dev_piece.py
python3 tools/test_build_receipt.py
python3 tools/test_package_hashes.py
python3 tools/test_check_privacy.py
as_root python3 tools/test_growrootfs.py
python3 tools/test_doc_checks.py
python3 tools/check_doc_links.py
python3 tools/check_doc_style.py
python3 tools/check_doc_placeholders.py
python3 validation/pb2-tsn/test-linkpol-dt.py "$CI_OUTPUT_DIR/linkpol-dt"
python3 validation/pb2-tsn/test-built-dtb.py "$CI_OUTPUT_DIR/built-dtb"
sh validation/pb2-tsn/selftest.sh
python3 validation/pb2-tsn/test-cpsw-q8.py "$PATCHED_KERNEL"
python3 validation/pb2-tsn/test-q8-lifecycle.py "$PATCHED_KERNEL"
python3 validation/pb2-tsn/test-cbs-restore.py "$PATCHED_KERNEL"
python3 validation/pb2-tsn/test-q8-regdump.py "$PATCHED_KERNEL"
python3 validation/pb2-tsn/test-q8-patch-prefix.py "$PATCHED_KERNEL"
python3 validation/pb2-tsn/test-napi-dump.py "$PATCHED_KERNEL"
python3 validation/pb2-tsn/test-ale-classifier.py "$PATCHED_KERNEL" "$CI_OUTPUT_DIR/ale-classifier"
python3 validation/pb2-tsn/test-cpsw-strict.py "$PATCHED_KERNEL"
python3 validation/pb2-tsn/test-cpsw-lifecycle.py "$PATCHED_KERNEL"
python3 validation/pb2-tsn/test-cpsw-rx-port.py "$PATCHED_KERNEL"
python3 validation/pb2-tsn/test-pmic-irq-ack.py "$PATCHED_KERNEL" "$CI_OUTPUT_DIR/pmic-irq-ack"
python3 validation/pb2-tsn/test-sk-phy-int-output.py "$PATCHED_KERNEL" "$CI_OUTPUT_DIR/sk-phy-int-output"
sh validation/pb2-tsn/test-bridge-identify.sh
python3 validation/pb2-tsn/test-management.py
python3 validation/pb2-tsn/test-prio-bpf.py
python3 tools/test_flexptp.py "$FLEXPTP_TREE" "$CI_OUTPUT_DIR/flexptp"
sh validation/usb-ncm/selftest.sh "$PATCHED_KERNEL" "$CI_OUTPUT_DIR/usb-ncm"
cc -std=c11 -O2 -Wall -Wextra -Werror -I"$PATCHED_KERNEL/drivers/usb/gadget/function" \
    validation/pb2-tsn/test-uac-diag.c -o "$CI_OUTPUT_DIR/test-uac-diag"
"$CI_OUTPUT_DIR/test-uac-diag"
cc -std=gnu11 -O2 -Wall -Wextra -Werror -Imilan-linux/src milan-linux/tests/test_pace.c -o "$CI_OUTPUT_DIR/test_pace"
"$CI_OUTPUT_DIR/test_pace"
python3 validation/pb2-tsn/test-uac-completion-hooks.py "$PATCHED_KERNEL/drivers/usb/gadget/function/u_audio.c" "$CI_OUTPUT_DIR/uac-hooks"
python3 validation/host-linux/test_host_kit.py
python3 validation/control-relay/test_verifiers.py --output "$CI_OUTPUT_DIR/relay-verifiers"
as_root unshare -nm python3 validation/control-relay/test_netns.py --output "$CI_OUTPUT_DIR/relay-netns"
