#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Replace one function of an image's service script, located by bash's parser.
# Usage: shell-functions.sh replace SCRIPT NAME BOARD PROFILED [NEEDED...]
#        shell-functions.sh show SCRIPT NAME
# replace swaps SCRIPT's NAME() for the one in the file PROFILED, after these
# checks, each of which refuses with one line on stderr and exit 1:
#   - SCRIPT parses under sh -n and bash -n;
#   - NAME() as bash parses it equals the one in the file BOARD, so comments
#     and layout may differ, but no command or word;
#   - the definition is a whole top-level command, made once;
#   - the dispatch, case "${1:-status}" in, runs NAME() alone for NAME;
#   - SCRIPT defines every function in NEEDED.
# Afterwards the result must parse, define NAME() as PROFILED does, keep every
# other function, and run the same top-level commands. show prints NAME() as
# bash parses SCRIPT (exit 1 when it has none). Exit 2 is a usage error.
# Requirement VT-5 of docs/virtual-testing.md.

set -euo pipefail

READ_S=10  # a top-level loop never ends under the reader, whose tests all pass
tmp=  # replace's scratch directory, removed on exit
trap '[ -z "$tmp" ] || rm -rf "$tmp"' EXIT

die() { echo "$*" >&2; exit 1; }

# The reader sources SCRIPT with none of its commands executed. With extdebug,
# a command whose DEBUG trap fails is skipped, so only function definitions
# take effect: what is left is bash's own table of the script's functions.
# Text in a comment, a quoted string or a here-document defines nothing.
# Skipped tests count as true, so a definition inside an if or a loop is made
# too; replace refuses those as not top-level. --posix finds the special
# built-ins (trap, unset, set) before any function the script defines.
# Modes: fn NAME prints NAME()'s line, then its text (exit 3: no NAME());
# table NAME prints every other function; commands prints each command,
# NUL-terminated; dispatch WORD lets the top-level case run with $1 = WORD and
# prints each command it would run.
read_script() { # <script> <mode> [arg]
	local file=$1
	case $file in /*) ;; *) file=$PWD/$file ;; esac  # "." would search PATH for a bare name
	timeout "$READ_S" bash --posix -c '
		__vt_file=$1 __vt_mode=$2 __vt_arg=${3-} __vt_cased=0
		shopt -s extdebug
		__vt_debug() {
			[ "${BASH_SOURCE[1]-}" = "$__vt_file" ] || return 0  # the reader itself runs
			if [ "$__vt_mode" = dispatch ] && [ "$__vt_cased" = 0 ] &&
				[ "${BASH_COMMAND%" "}" = "case \"\${1:-status}\" in" ]; then
				__vt_cased=1
				return 0  # the case runs: it only expands its word and patterns
			fi
			case $__vt_mode in
			commands) printf "%s\0" "$BASH_COMMAND" ;;
			dispatch) [ "$__vt_cased" = 0 ] || printf "%s\n" "$BASH_COMMAND" ;;
			esac
			return 1
		}
		set --
		[ "$__vt_mode" != dispatch ] || set -- "$__vt_arg"
		trap __vt_debug DEBUG
		. "$__vt_file"
		trap - DEBUG
		unset -f builtin declare printf echo read
		case $__vt_mode in
		fn)
			builtin declare -F "$__vt_arg" >/dev/null || exit 3
			set -- $(builtin declare -F "$__vt_arg")  # NAME LINE FILE
			builtin printf "%s\n" "$2"
			builtin declare -f "$__vt_arg" ;;
		table)
			for __vt_name in $(builtin declare -F | while read -r _ _ n; do echo "$n"; done); do
				case $__vt_name in __vt_debug|"$__vt_arg") ;; *) builtin declare -f "$__vt_name" ;; esac
			done ;;
		esac
	' reader "$file" "$2" "${3-}"
}

# Sets FN to NAME()'s text as bash parses FILE (empty when FILE has none) and
# LINE to the line its definition starts on.
fn_text() { # <file> <name>
	local rc=0 out
	out=$(read_script "$1" fn "$2") || rc=$?
	case $rc in
	0) LINE=${out%%$'\n'*}; FN=${out#*$'\n'} ;;
	3) LINE=; FN= ;;
	124) die "${1##*/} could not be read in $READ_S s (a loop at its top level?)" ;;
	*) die "${1##*/} could not be read (bash exit status $rc)" ;;
	esac
}

parses() { # <file>
	sh -n "$1" 2>/dev/null && bash -n "$1" 2>/dev/null
}

# Lines FROM..TO of FILE into OUT; none when TO < FROM.
lines() { # <file> <from> <to> <out>
	if [ "$3" -ge "$2" ]; then sed -n "$2,$3p" "$1" > "$4"; else : > "$4"; fi
}

replace() { # <script> <name> <board> <profiled> [needed...]
	local script=$1 name=$2 board=$3 profiled=$4 base want line end total k
	shift 4
	base=${script##*/}
	parses "$script" || die "$base does not parse (sh -n and bash -n)"
	fn_text "$board" "$name"
	want=$FN
	[ -n "$want" ] || die "shell-functions: $board defines no $name()"
	fn_text "$script" "$name"
	[ -n "$FN" ] || die "$base does not define $name()"
	[ "$FN" = "$want" ] || die "$base's $name() is not the board's one this profile replaces"
	line=$LINE
	for needed in "$@"; do
		fn_text "$script" "$needed"
		[ -n "$FN" ] || die "$base does not define $needed(), which the replacement calls"
	done
	[ "$(read_script "$script" dispatch "$name")" = "$name" ] ||
		die "$base's dispatch (case \"\${1:-status}\" in) does not run $name() alone for $name"

	# Where the definition ends: the first line from its start at which the
	# lines alone parse and define this same NAME().
	tmp=$(mktemp -d)
	total=$(wc -l < "$script")
	end=
	for ((k = line; k <= total; k++)); do
		lines "$script" "$line" "$k" "$tmp/def"
		parses "$tmp/def" || continue
		fn_text "$tmp/def" "$name"
		if [ "$FN" = "$want" ]; then
			end=$k
			break
		fi
	done
	[ -n "$end" ] || die "$base: no lines from $line on hold $name() alone"
	# Top level, and once: what precedes and what follows parse on their own,
	# and without these lines the script defines no other NAME().
	lines "$script" 1 $((line - 1)) "$tmp/before"
	lines "$script" $((end + 1)) "$total" "$tmp/after"
	parses "$tmp/before" && parses "$tmp/after" ||
		die "$base's $name() is not a whole top-level command (lines $line-$end)"
	cat "$tmp/before" "$tmp/after" > "$tmp/without"
	fn_text "$tmp/without" "$name"
	[ -z "$FN" ] || die "$base defines $name() more than once"

	# The result: the same script with only NAME() changed, which the dispatch runs.
	cat "$tmp/before" "$profiled" "$tmp/after" > "$tmp/new"
	fn_text "$profiled" "$name"
	want=$FN
	fn_text "$tmp/new" "$name"
	parses "$tmp/new" && [ -n "$want" ] && [ "$FN" = "$want" ] &&
		[ "$(read_script "$tmp/new" table "$name")" = "$(read_script "$script" table "$name")" ] &&
		cmp -s <(read_script "$tmp/new" commands) <(read_script "$script" commands) &&
		[ "$(read_script "$tmp/new" dispatch "$name")" = "$name" ] ||
		die "$base: replacing $name() would change more than $name()"
	cat "$tmp/new" > "$script"
}

case "${1:-}" in
replace)
	[ $# -ge 5 ] || { echo "usage: $0 replace SCRIPT NAME BOARD PROFILED [NEEDED...]" >&2; exit 2; }
	shift
	replace "$@" ;;
show)
	[ $# = 3 ] || { echo "usage: $0 show SCRIPT NAME" >&2; exit 2; }
	fn_text "$2" "$3"
	[ -n "$FN" ] || exit 1
	printf '%s\n' "$FN" ;;
*) echo "usage: $0 {replace|show} ..." >&2; exit 2 ;;
esac
