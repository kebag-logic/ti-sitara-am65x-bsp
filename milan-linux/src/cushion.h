// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// cushion.h - how deep the talker's cushion may be in the gadget's capture
// buffer (talker.c).
//
// The talker keeps `target` frames waiting in the UAC2 gadget's capture
// buffer. A host whose frames stop for up to target / 48 ms is ridden without a
// silent PDU (talker_fifo.h), and the servo then refills the buffer through the
// feedback (servo.h).
//
// Frames past `max` are dropped and counted as overruns, so a host that runs
// ahead never fills the buffer itself. A full capture PCM stops, and the
// frames it loses are counted nowhere.
//
// Between two slots the level can rise by what arrives while the talker's wake
// is late. CUSHION_SPARE frames, 2 ms at 48 kHz, stay free above `max` for it.
//
// u_audio caps the buffer at 64 KiB: 682 frames of 24 channels of 32 bits.

#ifndef MILAN_CUSHION_H
#define MILAN_CUSHION_H

#define CUSHION_SPARE 96u

// `max`, or less when a capture buffer of `buffer` frames cannot hold it with
// CUSHION_SPARE frames free; `buffer` 0 is unbounded. 0 when the result would
// not exceed `target` by one PDU of `fpp` frames: no cushion of `target` fits.
unsigned cushion_max(unsigned target, unsigned max, unsigned long buffer, unsigned fpp);

#endif // MILAN_CUSHION_H
