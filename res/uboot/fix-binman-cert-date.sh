#!/bin/sh
# Usage: fix-binman-cert-date.sh [<u-boot-src>]   (default: ../../u-boot-pb)
# Inputs: writable U-Boot source tree. Output: patched binman OpenSSL helper.
# This operates on host files; rebuild the affected bootloader afterward.

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT

# Make binman's TI x509 certificates the same on every build of one commit.
#
# binman signs tiboot3.bin and tispl.bin with `openssl req -new -x509`, which
# dates the certificate from now() for 30 days and draws a random serial. Two
# builds of one commit then differ in every certificate, and in its signature.
#
# With SOURCE_DATE_EPOCH set, the patched helper passes:
#
#   -set_serial  the first 63 bits of the sha256 of the certificate's config,
#                which holds the image's sha512: one serial per signed image
#   -not_before  SOURCE_DATE_EPOCH
#   -not_after   SOURCE_DATE_EPOCH + 30 days, openssl's default length
#
# The dates need `openssl req -not_before`, OpenSSL 3.4 or later; an older
# openssl keeps now(), and binman says so. The boot ROM does not check either
# date. Without SOURCE_DATE_EPOCH nothing changes.
#
# Idempotent.
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
UB=${1:-$(cd "$HERE/../.." && pwd)/u-boot-pb}
O="$UB/tools/binman/btool/openssl.py"

[ -f "$UB/Makefile" ] || { echo "not a U-Boot tree: $UB" >&2; exit 1; }
[ -f "$O" ] || { echo "no $O - nothing to fix" >&2; exit 0; }

if grep -q '^def pinned_cert_args' "$O"; then
	echo "binman: certificate dates already pinned"
	exit 0
fi

python3 - "$O" <<'PY'
import sys
p = sys.argv[1]
s = open(p).read()


def replace_exactly(s, old, new, count, label):
    if s.count(old) != count:
        sys.exit(f"openssl.py: expected {count} {label}, found {s.count(old)}; "
                 "this tree does not match the U-Boot this script was written for")
    return s.replace(old, new)


helper = '''@functools.lru_cache(maxsize=None)
def openssl_can_date_certs():
    probe = subprocess.run(['openssl', 'req', '-help'], capture_output=True,
                           text=True, check=False)
    return '-not_before' in probe.stdout + probe.stderr


def pinned_cert_args(config_fname):
    """openssl req arguments that make a certificate a function of its inputs

    Set only with SOURCE_DATE_EPOCH: the serial comes from the config, the
    validity from the epoch (fix-binman-cert-date.sh in the BSP).
    """
    epoch = os.environ.get('SOURCE_DATE_EPOCH')
    if not epoch:
        return []
    with open(config_fname, 'rb') as fd:
        digest = hashlib.sha256(fd.read()).digest()
    args = ['-set_serial', str(int.from_bytes(digest[:8], 'big') >> 1)]
    if not openssl_can_date_certs():
        print('binman: openssl req has no -not_before: certificate dated now()')
        return args

    def stamp(t):
        return time.strftime('%Y%m%d%H%M%SZ', time.gmtime(t))

    start = int(epoch)
    return args + ['-not_before', stamp(start),
                   '-not_after', stamp(start + 30 * 24 * 3600)]


'''
s = replace_exactly(s, "                '-sha512']\n",
                    "                '-sha512'] + pinned_cert_args(config_fname)\n",
                    4, "'req -x509' calls")
anchor = "class Bintoolopenssl(bintool.Bintool):\n"
s = replace_exactly(s, anchor, helper + anchor, 1, "Bintoolopenssl class")
s = replace_exactly(s, "import hashlib\n",
                    "import functools\nimport hashlib\nimport os\nimport subprocess\nimport time\n",
                    1, "'import hashlib' line")
open(p, "w").write(s)
PY

( cd "$UB/tools" && python3 -c "from binman.btool import openssl" ) \
	|| { echo "binman: openssl.py does not import after patching" >&2; exit 1; }

# binman's stamp file makes make skip the certificates it would now redo
rm -f "$UB"/out_*/*/.binman_stamp 2>/dev/null || true

echo "binman: certificate serial and dates follow SOURCE_DATE_EPOCH ($O)"
