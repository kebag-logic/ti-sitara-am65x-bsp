#!/bin/bash
# The round 4 test of log.showSignature (tools/test_public_text.py at the round 4 head) against four checkers:
# round 3's as published (e9d774c) and with R989-3's M4 (--no-show-signature removed), and round 4's first commit
# (15ade09, still git log) with and without M4. usage: signature_test_fail_first.sh REPO TEST_FILE
set -u
repo=$1 test=$2
t=$(mktemp -d)
cp "$test" "$t/test_public_text.py"
git -C "$repo" show e9d774c:tools/public-text-allow.txt > "$t/public-text-allow.txt"
for rev in e9d774c 15ade09; do
	for m4 in no yes; do
		git -C "$repo" show "$rev:tools/check_public_text.py" > "$t/check_public_text.py"
		[ "$m4" = yes ] && sed -i 's/"--no-show-signature", //' "$t/check_public_text.py"
		echo "$rev checker, M4 applied: $m4: $(cd "$t" && python3 -B -m unittest test_public_text.Range.test_local_signature_display_is_not_used 2>&1 | tail -1)"
	done
done
rm -rf "$t"
