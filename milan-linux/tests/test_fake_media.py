#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""Replacing a fixture must preserve the inode held by existing readers."""
import builtins
import ctypes
import mmap
import os
import sys
from unittest.mock import patch

sys.dont_write_bytecode = True
import aecp

name = f"/milan-fake-media-{os.getpid()}"
old = aecp.FakeMedia(name)
new = None
reader = mmap.mmap(old.f.fileno(), ctypes.sizeof(aecp.Media), access=mmap.ACCESS_READ)
old.m.listener[0].frames_rx = 123456
inode = os.fstat(old.f.fileno()).st_ino
real_open = builtins.open


def checked_open(path, mode="r", *args, **kwargs):
    f = real_open(path, mode, *args, **kwargs)
    if path == old.path:
        # Observe the exact open-before-write window that caused the SIGBUS.
        if os.fstat(old.f.fileno()).st_size != ctypes.sizeof(aecp.Media):
            f.close()
            raise AssertionError("FakeMedia truncated the live reader inode")
    return f


try:
    with patch("builtins.open", checked_open):
        new = aecp.FakeMedia(name)
    assert os.fstat(new.f.fileno()).st_ino != inode
    assert aecp.Media.from_buffer_copy(reader).listener[0].frames_rx == 123456
    old.close()
    old = None
    assert os.stat(new.path).st_ino == os.fstat(new.f.fileno()).st_ino
    print("test_fake_media: PASS (no truncate at open, old mapping retained, replacement survives old close)")
finally:
    reader.close()
    if old is not None:
        old.close()
    if new is not None:
        new.close()
