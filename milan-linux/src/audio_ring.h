// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// audio_ring.h - milan-mediad -Z: the USB capture handed from the CPU1 playout thread to the talker loop through
// a single-writer single-reader ring, polled, no wake and no system call on the talker's side.
//
// An audio_src around another (the gadget's ALSA capture). Until audio_ring_on() it is that source, unchanged: the
// talker reads the PCM itself, as without -Z. audio_ring_on(), called by the reader (the talker, when its loop
// starts), moves what the PCM holds into the ring and hands the PCM to the writer: from then on the playout thread
// takes it on each of its 125 us ticks (audio_ring_fill), whether or not an input plays, and the reader takes
// frames from the ring. It stays so until close: there is no way back, and none is needed (the ring works for a
// talker that sleeps as well).
//
// avail() is the head less the tail, head and tail on their own cache lines; an overrun of the PCM, which the
// writer recovers from, reaches the reader as one negative avail(), as from the PCM itself (audio_src.h).

#ifndef MILAN_AUDIO_RING_H
#define MILAN_AUDIO_RING_H

#include "audio_src.h"

// `inner` is the ring's from now on (closed with it). Room for `frames` frames at least, and for all of inner's
// buffer. NULL with errno.
struct audio_src *audio_ring_open(struct audio_src *inner, unsigned frames);
// The reader: the ring takes over the PCM now. Once; later calls do nothing.
void audio_ring_on(struct audio_src *s);
// The writer: what the PCM holds now, into the ring, as far as it has room. Nothing until audio_ring_on().
void audio_ring_fill(struct audio_src *s);
struct pf_set;
// The reader, the prefetch (loop_prefetch.h): the cells its next read of `frames` frames copies from, from its
// tail on (the wrap: two spans), the tail's line and the head's. Nothing before audio_ring_on(). The cells are the
// playout thread's writes, coherent between the cores: a line the writer then writes is only taken back.
void audio_ring_lines(const struct audio_src *s, unsigned frames, struct pf_set *set);

#endif // MILAN_AUDIO_RING_H
