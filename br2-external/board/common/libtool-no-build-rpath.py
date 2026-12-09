#!/usr/bin/env python3
"""Keep Buildroot's output directory out of the RPATH of what libtool links.

Usage: libtool-no-build-rpath.py PACKAGE_BUILD_DIR BUILDROOT_OUTPUT_DIR
(a post-configure hook of the target libtool packages, see external.mk).

libtool puts into a binary's RPATH the build tree's .libs directories and the
staging sysroot's and the toolchain's library directories. Buildroot never
relinks at install, and fix-rpath later overwrites those entries with X's:
the binary keeps as many bytes as the output directory's path is long, so its
layout depends on where Buildroot ran. Rewritten here, libtool skips every
directory inside the output directory. An installed RPATH (/usr/lib/...) is
kept, and fix-rpath finds nothing more to remove.
"""
import pathlib
import re
import sys

build, base = pathlib.Path(sys.argv[1]), sys.argv[2].rstrip("/")
if not re.fullmatch(r"/[A-Za-z0-9/._+-]+", base):
    sys.exit(f"{sys.argv[0]}: {base!r}: not a plain absolute path")
# The flag libtool.m4 sets for GNU ld, in its two spellings; evaluated per
# directory as: eval flag=\"$hardcode_libdir_flag_spec\"
spec = re.compile(r'^hardcode_libdir_flag_spec="\\\$(?:\{wl\}|wl)-rpath \\\$(?:\{wl\}|wl)\\\$libdir"$', re.M)
new = ('hardcode_libdir_flag_spec="\\`case \\$libdir in \'%s/\'*) ;; '
       '*) echo \\${wl}-rpath \\${wl}\\$libdir ;; esac\\`"' % base)
for script in sorted(build.rglob("libtool")):
    if not script.is_file():
        continue
    text = script.read_text()
    patched, count = spec.subn(lambda m: new, text)
    if count:
        script.write_text(patched)
        print(f"libtool-no-build-rpath: {script}: {count} rpath flag(s)")
