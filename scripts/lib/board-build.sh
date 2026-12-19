# The steps the build-tdm8-uac2*.sh scripts share: the kernel's source,
# configuration and build, the pieces of a boot menu and a live update, and
# the bundle check. The sourcing script defines KVER, KSRC, BOARD, JOBS, STAGE,
# OUTDIR, BOOTDIR, KERNEL_DTBS, M, the kernel's make, and for the bundle check
# RAUC_CERT.

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT

# kernel_makefile_tag: the upstream tag of the release the kernel Makefile on stdin names.
kernel_makefile_tag() {
	awk '
		$1 == "VERSION" { major = $3 }
		$1 == "PATCHLEVEL" { minor = $3 }
		$1 == "SUBLEVEL" { sublevel = $3 }
		$1 == "EXTRAVERSION" { extra = $3 }
		END {
			if (major ~ /^[0-9]+$/ && minor ~ /^[0-9]+$/ && sublevel ~ /^[0-9]+$/)
				printf "v%s.%s%s%s", major, minor, sublevel ? "." sublevel : "", extra
		}'
}

# kernel_fetch: KSRC holds release KVER, cloned when it is empty. An older tree is refused before anything is
# patched: its Makefile must name KVER, and a git checkout must be at linux.pin's commit. Another KVER than the
# pin's is compared with the checkout's own tag. Local edits are kept.
kernel_fetch() {
	local release head="" want=""
	if [ ! -f "$KSRC/Makefile" ]; then
		git clone --depth 1 --branch "$KVER" \
			https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git "$KSRC" || return 1
	fi
	release=$(kernel_makefile_tag < "$KSRC/Makefile")
	if [ -e "$KSRC/.git" ]; then
		head=$(git -C "$KSRC" rev-parse --verify HEAD) || return 1
		if [ "$KVER" = "$(sed -n 's/^KERNEL_TAG=//p' "$HERE/linux.pin")" ]; then
			want=$(sed -n 's/^KERNEL_REV=//p' "$HERE/linux.pin")
		else
			want=$(git -C "$KSRC" rev-parse --quiet --verify "refs/tags/$KVER^{commit}") || want="no such tag"
		fi
	fi
	[ "$release" != "$KVER" ] || [ "$head" != "$want" ] || return 0
	printf 'Kernel tree %s is %s, expected %s. Move the tree aside and rerun fetch for a fresh checkout.\n' \
		"$KSRC" "${release:-unknown}${head:+ ($head)}" "$KVER${want:+ ($want)}" >&2
	return 1
}

# config_from_board: the live board's own configuration, if BOARD answers.
config_from_board() {
	ssh -o BatchMode=yes "$BOARD" 'zcat /proc/config.gz' > "$KSRC/.config" 2>/dev/null \
		&& [ -s "$KSRC/.config" ] || return 1
	echo "config: pulled /proc/config.gz from $BOARD"
}

# config_merge FRAGMENT...: the fragments over the base configuration.
config_merge() {
	( cd "$KSRC" && ARCH=arm64 ./scripts/kconfig/merge_config.sh -m -O . .config "$@" )
}

# olddefconfig only rewrites .config; setlocalversion (and so `make
# kernelrelease`) reads include/config/auto.conf, which stays at the previous
# board's value until a build syncs it. The TDM8 scripts share ./linux, so
# refresh it here or `stage`/`deploy` name things wrongly.
config_sync() {
	M olddefconfig
	M syncconfig
	echo "kernelrelease=$(M -s kernelrelease)"
}

# config_require VALUES WHY SYMBOL...: each SYMBOL is set to one of VALUES
# (a bracket expression or one letter), or the build stops saying WHY.
config_require() {
	local values=$1 why=$2 s
	shift 2
	for s; do
		grep -q "^$s=$values" "$KSRC/.config" || { echo "$s $why" >&2; exit 1; }
	done
}

# config_holds PART...: every line of the PARTs holds in the resolved .config, a later PART's before an earlier one's.
# A line that does not names an option whose dependency is missing.
config_holds() {
	awk -v config="$KSRC/.config" '
		/^CONFIG_/ { s = substr($0, 1, index($0, "=") - 1); want[s] = $0; part[s] = FILENAME }
		/^# CONFIG_.* is not set$/ { want[$2] = ""; part[$2] = FILENAME }
		END {
			while ((getline line < config) > 0)
				if (line ~ /^CONFIG_/) have[substr(line, 1, index(line, "=") - 1)] = line
			for (s in want) if (have[s] != want[s]) {
				printf "%s: %s, resolved to: %s\n", part[s], want[s] ? want[s] : s " not set", have[s] ? have[s] : "not set"
				bad = 1
			}
			exit bad
		}' "$@" >&2 || { echo "config: the lines above did not survive" >&2; exit 1; }
}

# config_refuse SYMBOL...: none of them is set.
config_refuse() {
	local s
	for s; do
		! grep "^$s=" "$KSRC/.config" >&2 || { echo "$s must not be set" >&2; exit 1; }
	done
}

# The kernel and its modules, staged for the root file system.
kernel_build() {
	M -j"$JOBS" Image.gz modules
	rm -rf "$STAGE"
	M INSTALL_MOD_PATH="$STAGE" INSTALL_MOD_STRIP=1 modules_install
	# the TDM peer is built in, or a module of the MYIR kernel
	if ! grep -hx 'kernel/sound/soc/codecs/snd-soc-kl-tdm8-dummy.ko' "$STAGE"/lib/modules/*/modules.builtin; then
		ls -l "$STAGE"/lib/modules/*/kernel/sound/soc/codecs/snd-soc-kl-tdm8-dummy.ko*
	fi
}

# Each of the board's trees, built by the dtb phase, or the script stops.
require_dtbs() {
	local d
	for d in $KERNEL_DTBS; do
		[ -f "$OUTDIR/$d.dtb" ] || { echo "run '$0 dtb' first" >&2; exit 1; }
	done
}

# stage_boot_files REL: the kernel and the board's trees into BOOTDIR.
stage_boot_files() {
	local d
	require_dtbs
	[ -f "$KSRC/arch/arm64/boot/Image.gz" ] || { echo "run '$0 build' first" >&2; exit 1; }
	mkdir -p "$BOOTDIR/ti" "$BOOTDIR/extlinux"
	cp "$KSRC/arch/arm64/boot/Image.gz" "$BOOTDIR/Image-$1.gz"
	for d in $KERNEL_DTBS; do
		cp "$OUTDIR/$d.dtb" "$BOOTDIR/ti/$d.dtb"
	done
}

# extlinux_append CONF...: the kernel arguments of the first entry in CONF...
extlinux_append() {
	grep -h 'append' "$@" 2>/dev/null | head -1 | sed 's/^[[:space:]]*append //'
}

# extlinux_header TITLE DEFAULT: the menu's first lines.
extlinux_header() {
	echo "menu title $1"
	echo "timeout 30"
	echo "prompt 1"
	echo "default $2"
}

# extlinux_kept CONF LABEL...: CONF from its first label on, without the
# labels named, which the script writes itself.
extlinux_kept() {
	local conf=$1
	shift
	awk -v own=" $* " '/^label /{ keep = !index(own, " " $2 " ") } keep' "$conf" 2>/dev/null || true
}

# extlinux_label REL NAME MENU DTB APPEND: one boot menu entry.
extlinux_label() {
	echo "label $2"
	echo "    menu label $3"
	echo "    kernel /Image-$1.gz"
	echo "    fdtdir /"
	echo "    fdt /ti/$4.dtb"
	echo "    append $5"
}

# extlinux_install CONF: standard input replaces CONF in one step.
extlinux_install() {
	cat > "$1.new"
	mv "$1.new" "$1"
}

# upload_kernel REL: the kernel and its modules into the live board's /tmp.
upload_kernel() {
	tar -C "$STAGE/lib/modules" -czf /tmp/kmods-"$1".tgz "$1"
	scp "$KSRC/arch/arm64/boot/Image.gz" "$BOARD":/tmp/Image-"$1".gz
	scp /tmp/kmods-"$1".tgz "$BOARD":/tmp/
}

# bundle_info BUNDLE DIR RAUC: RAUC info on a copy of BUNDLE in DIR, a
# temporary folder. rauc reads a bundle only from a file system whose block
# device it can see, which a container does not show; it trusts tmpfs and a
# container's own root.
bundle_info() {
	cp "$1" "$2/info.raucb"
	"$3" info --keyring="$RAUC_CERT" "$2/info.raucb"
}
