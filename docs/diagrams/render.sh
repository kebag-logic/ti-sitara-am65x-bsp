#!/bin/sh
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
#
# Regenerate every diagram under docs/diagrams/:
#   <name>.gen.py           writes <name>.drawio, exported to <name>.svg
#   <name>.wavedrom.json    rendered to <name>.svg (a timing diagram)
#
# Needs python3, the draw.io desktop CLI (DRAWIO, default drawio) under
# xvfb-run, and wavedrom-cli (WAVEDROM, default wavedrom-cli).
#
# usage: docs/diagrams/render.sh [name ...]
set -eu
here=$(cd "$(dirname "$0")" && pwd)
DRAWIO=${DRAWIO:-drawio}
WAVEDROM=${WAVEDROM:-wavedrom-cli}
cd "$here"
names=${*:-$(ls *.gen.py *.wavedrom.json 2>/dev/null | sed -e 's/\.gen\.py$//' -e 's/\.wavedrom\.json$//' | sort -u)}
for n in $names; do
	if [ -f "$n.gen.py" ]; then
		python3 -I "$n.gen.py"
		xvfb-run -a "$DRAWIO" --disable-gpu --no-sandbox --export --format svg \
			--border 10 --output "$n.svg" "$n.drawio" > /dev/null 2>&1
	elif [ -f "$n.wavedrom.json" ]; then
		"$WAVEDROM" -i "$n.wavedrom.json" -s "$n.svg"
	else
		echo "render.sh: no source for $n" >&2
		exit 1
	fi
	[ -s "$n.svg" ] || { echo "render.sh: $n.svg not written" >&2; exit 1; }
	echo "rendered $n.svg"
done
