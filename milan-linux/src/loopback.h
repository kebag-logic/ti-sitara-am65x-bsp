// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// loopback.h - the stream-port loopback: what a controller maps onto the
// clusters "Loopback In 01" and "Loopback In 02" of a STREAM_PORT_INPUT comes
// out of the clusters "Loopback Out 01" and "Loopback Out 02" of every
// STREAM_PORT_OUTPUT, bit for bit, a constant delay later. A received stream
// channel mapped onto Loopback In, and Loopback Out mapped onto a talker
// stream channel, sends that channel back to the network, so any channel of
// any received stream can be checked from elsewhere.
//
// The model gives every stream port the two clusters, its last two (the
// configs' yaml): four pairs of Loopback In that all feed this one pair of
// line channels, and four pairs of Loopback Out that all read it. One line
// channel has one source: milan-ctrld refuses a mapping onto a Loopback In
// whose channel another input port's map already feeds (milan_ctrld.c
// loop_in_free), and the listener takes the first it finds otherwise.
//
// The line holds one cell per channel and media clock frame: a tag, the
// frame's number under the channel's generation, and the sample. The listener
// writes a PDU's routed samples at the frame its presentation time names
// (listener.c, the frame the USB playout takes them at), and only while its
// input is MEDIA_LOCKED. The talker's slot of frames F .. F + 5 reads frames
// F - LOOPBACK_DELAY_FRAMES on (talker.h talker_tap). A cell whose tag is not
// the frame asked for is silence. So a sample received with presentation time
// T leaves in a stream presented LOOPBACK_DELAY_FRAMES and that stream's PTO
// after T, at every placement: both ends count frames of the board's media
// clock, and no servo or fill level lies between them.
//
// Silence, never a stale frame: a channel nobody maps is never written. An
// input that is not locked does not write, and when the source of a channel
// goes (its input unlocks or stops, its route is removed, another takes it),
// the listener cuts the channel: its generation moves on, and every frame
// still in the line is void at once. A write at or before the last frame
// written (the timeline stepped back) cuts it too, so no old cell answers a
// frame number that comes round again. The talker never takes a frame twice:
// a slot that the talker's timeline put back (a gPTP step rebases it) reads
// silence for every frame of the current generation it has passed, until it
// passes them again or the listener cuts. When the generation wraps the cut
// voids every tag first, so a tag of the old generation 0 never answers. A
// frame the talker has read before the listener wrote it is silence in the
// stream, and counted late; a read that overlaps the write may miss it
// uncounted, so late is a lower bound.
//
// A controller's map change reaches the two threads apart: the talker reads
// the datapath block at the end of a slot, the listener about every 10 ms, and
// either tries again at its next turn when the block is being written. So each
// line channel carries its input selection twice: the one the listener has
// applied (cut first, then published, before map_seq) and the one the talker's
// own snapshot of the maps names (loopback_select on both). While
// the two differ the talker reads the channel as silence: no output the
// talker's maps connect ever carries a source those maps do not, whichever
// thread sees the change first. The talker checks both again after a slot's
// reads, so a change while it reads silences that slot too. A change that
// leaves a channel's selection as it was (another port's run, an output map)
// mutes nothing. The first slot on the new maps is the one after the talker has
// taken them. Until one of the two threads takes them, an output already
// connected can still carry the old source.
//
// No lock and no wait on either thread: the writer's three stores a sample and
// the reader's three loads are sequentially consistent, so a reader that finds
// the tag before and after the sample has the sample that tag was written with.

#ifndef MILAN_LOOPBACK_H
#define MILAN_LOOPBACK_H

#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>

#include "datapath.h"
#include "talker_tap.h"

// "Loopback In 01", "Loopback In 02" and "Loopback Out 01", "Loopback Out 02":
// the last two clusters of every STREAM_PORT_INPUT and STREAM_PORT_OUTPUT
#define LOOPBACK_CLUSTERS MILAN_DP_LOOPBACK_CLUSTERS
// From a sample's presentation time at Loopback In to the talker's slot that
// carries it: 2 ms. The talker builds a slot one class interval before its
// time, and the listener writes a PDU up to a drain tick after it came: the
// rest, about 1.6 ms, is for a listener that runs late.
#define LOOPBACK_DELAY_FRAMES 96
#define LOOPBACK_MIN_FRAMES 1024u
#define LOOPBACK_STREAM_CHANNELS 8u     // an AAF input's channels at most (Milan v1.2 6.4)
// A line channel's input selection: none, or channel `channel` of STREAM_INPUT `stream`
#define LOOPBACK_NONE 0u
#define LOOPBACK_SEL(stream, channel) (0x80000000u | (unsigned)(stream) << 8 | (unsigned)(channel))
#define LOOPBACK_SEL_STREAM(sel) ((sel) >> 8 & 0xFFu)
#define LOOPBACK_SEL_CHANNEL(sel) ((sel) & 0xFFu)

struct loopback_counts {
	uint64_t frames[LOOPBACK_CLUSTERS];     // written by the listener
	uint64_t late[LOOPBACK_CLUSTERS];       // of them, after the talker had read their frame (at least)
	uint64_t cuts[LOOPBACK_CLUSTERS];       // times the channel's frames were voided
	uint64_t sent[LOOPBACK_CLUSTERS];       // read by the talker with a sample
};

struct loopback_channel {
	atomic_uint generation;         // the cuts so far (the tags carry it modulo GEN_NONE); the listener's
	atomic_uint applied;            // the input selection the listener has applied (LOOPBACK_SEL), its to move
	unsigned wanted;                // the talker's: the selection its snapshot of the maps names
	_Atomic uint64_t *tag;          // line_frames of them
	_Atomic int32_t *sample;
	int64_t last;                   // the listener's: the last frame it wrote, INT64_MIN for none
	// the talker's: under generation floor_gen, the frames before read_floor
	// have been read; INT64_MIN for none
	int64_t read_floor;
	unsigned floor_gen;             // the cuts (generation) when read_floor was set
	atomic_ullong frames;
	atomic_ullong late;
	atomic_ullong cuts;
	atomic_ullong sent;
};

struct loopback {
	struct talker_tap tap;          // first: Loopback Out 01 and 02, on every output port
	unsigned line_frames;           // a power of two
	atomic_llong read_next;         // the frame after the last the talker read, INT64_MIN for none
	unsigned n_inputs;              // the listener's AAF inputs and their runs, for the talker's selection
	unsigned run[MILAN_DP_MAX_PORTS];
	struct loopback_channel ch[LOOPBACK_CLUSTERS];
};

// The line, with room for frames written ahead_frames before their
// presentation time. 0 or ENOMEM. Allocates: before the threads start.
int loopback_init(struct loopback *l, unsigned ahead_frames);
void loopback_close(struct loopback *l);
// The listener's inputs: n of them, input p's run of channels[p] clusters on
// STREAM_PORT_INPUT p. Before the threads start, as the listener is configured.
void loopback_inputs(struct loopback *l, unsigned n, const unsigned *channels);

// Each line channel's input selection in the maps of `dp`: the first row, in
// port order, that names a Loopback In cluster (a port's last two, past its
// run of channels[p]) with a stream below n and a channel of an AAF stream;
// LOOPBACK_NONE for none. The listener routes by it, the talker gates by it.
void loopback_select(const struct milan_dp *dp, unsigned n, const unsigned *channels,
		     unsigned sel[LOOPBACK_CLUSTERS]);
// The listener's thread: the selections it has applied, after it cut what changed
void loopback_applied(struct loopback *l, const unsigned sel[LOOPBACK_CLUSTERS]);

// The listener's thread. Frames f .. f + frames - 1 of line channel k: frame
// j's sample is samples[j * stride].
void loopback_write(struct loopback *l, unsigned k, int64_t f, const int32_t *samples, unsigned stride,
		    unsigned frames);
// Line channel k has lost its source: every frame written so far is void.
void loopback_cut(struct loopback *l, unsigned k);

void loopback_report(const struct loopback *l, struct loopback_counts *out);

#endif // MILAN_LOOPBACK_H
