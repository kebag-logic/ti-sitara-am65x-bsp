#!/bin/sh
# Host checks for a branch before a build or merge.
set -eu
cd "$(dirname "$0")/.."
python3 tools/version.py check --base "${1:-origin/main}"
python3 tools/test_version.py
python3 tools/test_provision.py
python3 tools/test_growrootfs.py
python3 tools/test_doc_checks.py
python3 tools/check_doc_links.py
python3 tools/check_doc_style.py
python3 validation/pb2-tsn/test-linkpol-dt.py
sh validation/pb2-tsn/selftest.sh
sh validation/usb-ncm/selftest.sh
sh validation/control-relay/selftest.sh
