#!/bin/sh
# SPDX-License-Identifier: MIT
# Sent by dev-piece.sh to the board. Standard input carries the archive.
set -eu
fail() { echo "deploy: $*" >&2; exit 1; }
id=$1 piece=$2
shift 2
if [ -r /run/board ]; then
	[ "$(cat /run/board)" = "$id" ] || fail "wrong board"
else
	grep -Fxq "compatible=$id" /etc/rauc/system.conf || fail "unknown board"
fi

case $piece in
kernel|dtb|slot)
	# Require agreement between the boot arguments and the actual root mount.
	active=$(awk '{for(i=1;i<=NF;i++) if ($i ~ /^rauc.slot=/) print substr($i,11)}' /proc/cmdline)
	case $active in A) live=2 spare=3 ;; B) live=3 spare=2 ;; *) fail "no unique A/B slot" ;; esac
	dev=mmcblk1p$spare
	live_id=$(cat /sys/class/block/mmcblk1p$live/dev)
	spare_id=$(cat /sys/class/block/$dev/dev)
	[ "$(awk '$5=="/"{print $3}' /proc/self/mountinfo)" = "$live_id" ] || fail "unexpected root"
	[ "$live_id" != "$spare_id" ] || fail "same slot"
	awk -v d="$spare_id" '$3==d{exit 1}' /proc/self/mountinfo || fail "spare mounted"
	mnt=$(mktemp -d /run/dev-slot.XXXXXX)
	mount -t ext4 "/dev/$dev" "$mnt"
	new=
	cleanup() {
		if [ -n "$new" ]; then rm -rf "$new"; fi
		sync
		umount "$mnt"
		rmdir "$mnt"
	}
	trap cleanup EXIT
	[ -f "$mnt/etc/rauc/system.conf" ] || fail "unpopulated spare"
	for path in "$mnt/boot" "$mnt/lib/modules"; do
		case $(readlink -f "$path") in "$mnt"/*) ;; *) fail "unsafe slot path" ;; esac
	done
	old=$mnt/.bsp-previous
	[ ! -L "$old" ] || fail "invalid backup"
	if [ "$piece" = slot ]; then
		[ -f "$old/board" ] && [ "$(cat "$old/board")" = "$id" ] || fail "no matching backup"
		for path in "$old/boot" "$old/lib" "$old/lib/modules" "$old/discard"; do
			[ -d "$path" ] && [ ! -L "$path" ] || fail "invalid backup"
		done
		# Either move pair can stop with the only image in the backup.
		if [ ! -f "$mnt/boot/Image.gz" ]; then
			saved=$old/boot/Image.gz
			[ -f "$saved" ] && [ -s "$saved" ] && [ ! -L "$saved" ] || fail "unpopulated spare"
		fi
		for path in "$old"/boot/* "$old"/lib/modules/*; do
			[ -e "$path" ] || continue
			dst=$mnt/${path#"$old"/}
			if [ -e "$dst" ]; then mv "$dst" "$old/discard/"; fi
			mv "$path" "$dst"
		done
		rm -rf "$old"
		echo "restored $dev"
		exit
	fi
	[ ! -e "$old" ] || fail "rollback-slot first"
	[ -f "$mnt/boot/Image.gz" ] && [ -s "$mnt/boot/Image.gz" ] || fail "unpopulated spare"
	[ -s "$mnt/boot/$1" ] || fail "wrong device tree"
	if [ "$piece" = kernel ]; then
		case $2 in ''|.*|-*|*[!A-Za-z0-9._+-]*) fail "invalid module release" ;; esac
		[ -d "$mnt/lib/modules/$2" ] && [ ! -L "$mnt/lib/modules/$2" ] || fail "use a populated spare with matching module release"
	fi
	new=$(mktemp -d "$mnt/.bsp-upload.XXXXXX")
	tar -C "$new" -xf -
	# A link could stand for a file of the spare itself, gone once the trees are swapped.
	links=$(find "$new" ! -type f ! -type d) || fail "cannot check the upload"
	[ -z "$links" ] || fail "only files and folders belong in an upload"
	[ -s "$new/$1" ] || fail "wrong device tree"
	if [ "$piece" = kernel ]; then
		# The sums of the whole build come last: tar can accept EOF between members.
		sums=$new/dev-kernel.sha256
		[ -s "$sums" ] || fail "incomplete kernel upload"
		for file in "$1" Image.gz "$2/modules.order" "$2/modules.dep" "$2/modules.dep.bin"; do
			[ -s "$new/$file" ] && grep -Fq "  $file" "$sums" || fail "missing or empty: $file"
		done
		report=$(cd "$new" && sha256sum -c dev-kernel.sha256 2>&1) ||
			fail "not the build's files: $(echo "$report" | grep -v ': OK$' | head -3)"
		sent=$(cd "$new" && find . -type f ! -path ./dev-kernel.sha256 | sort)
		[ "$sent" = "$(sed 's,^[0-9a-f]*  ,./,' "$sums" | sort)" ] || fail "files the build does not list"
	fi
	mkdir -p "$old/boot" "$old/lib/modules" "$old/discard"
	echo "$id" > "$old/board"
	replace() {
		mv "$mnt/$1/$2" "$old/$1/"
		mv "$new/$2" "$mnt/$1/"
	}
	replace boot "$1"
	if [ "$piece" = kernel ]; then
		replace lib/modules "$2"
		replace boot Image.gz
	fi
	echo "staged on /dev/$dev only, boot selection unchanged"
	exit ;;
esac

dir=$(mktemp -d /run/bsp-dev.XXXXXX)
mounted=
restart() {
	case $piece in milan|flexptpd) /etc/init.d/S95avb restart ;; esac
}
undo() {
	for path in $mounted; do umount "/$path"; done
	rm -rf "$dir"
	if [ -n "$mounted" ]; then restart; fi
}
trap undo EXIT
tar -C "$dir" -xf -
for path do
	case $piece in
	milan|flexptpd) file=$dir/$path ;;
	module)
		case $path in lib/modules/"$(uname -r)"/kernel/*) ;; *) fail "kernel mismatch" ;; esac
		file=$dir/${path##*/} ;;
	*) file=$dir/${path##*/} ;;
	esac
	[ -s "$file" ] && [ -f "/$path" ] && [ ! -L "/$path" ] || fail "need existing regular file /$path"
	if [ -x "/$path" ]; then chmod 755 "$file"; fi
	mount -o bind "$file" "/$path"
	mounted="$path $mounted"
done
restart
trap - EXIT
echo "temporary mounts:$mounted (reboot to undo)"
