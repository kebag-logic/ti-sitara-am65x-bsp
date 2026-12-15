// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_loopback.c - the stream-port loopback's line (loopback.h), written as
// listener.c writes it and read through its tap as talker.c reads it.
//
//   - a frame written at media clock frame f comes out of the slot that starts
//     LOOPBACK_DELAY_FRAMES after it, bit for bit, at every placement: the
//     delay is that many frames, never one more or less;
//   - a frame nobody wrote is silence: before the first write, in a gap
//     between two writes, and a whole line later, when its cell comes round;
//   - a cut voids every frame the line holds, of that channel alone, and the
//     frames written after it play;
//   - a write at or before the last frame written (the timeline stepped back)
//     voids what the line held, so an old frame never answers its number again;
//   - the two channels have their own source: one cut or stepped back leaves
//     the other;
//   - a frame written after the talker read its place is counted late;
//   - the generation wraps without an old frame coming back;
//   - a listener thread writing and cutting against a talker thread reading:
//     every sample read is silence or the sample of the frame asked for;
//   - the tap is the model's: two channels, every port's last two clusters.
//
// Built and run by make check. Exit 0 = pass, 1 = fail.

#include "loopback.h"

#include <errno.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define FPP 6u
#define DELAY LOOPBACK_DELAY_FRAMES
#define BASE INT64_C(86400000000000)    // a media clock frame of gPTP time's order

static int failures;

static void check(const char *what, int ok)
{
	printf("%s  %s\n", ok ? "ok  " : "FAIL", what);
	failures += ok ? 0 : 1;
}

// A frame's sample on a channel: never 0, so silence is told from it
static int32_t sample_of(int64_t frame, unsigned k)
{
	return (int32_t)(((uint64_t)frame * 2654435761u + k * 40503u) | 1u);
}

// frames f .. f + n - 1 of channel k, as PDUs of 6 frames of 8 channels give
// them: the channel is the PDU's fourth
static void put(struct loopback *l, unsigned k, int64_t f, unsigned n)
{
	enum { STRIDE = 8 };
	for (unsigned done = 0; done < n; done += FPP) {
		int32_t pdu[FPP * STRIDE];
		const unsigned frames = n - done < FPP ? n - done : FPP;
		for (unsigned j = 0; j < frames; ++j) {
			for (unsigned c = 0; c < STRIDE; ++c) {
				pdu[j * STRIDE + c] = c == 3u ? sample_of(f + (int64_t)(done + j), k) : 0x55555555;
			}
		}
		loopback_write(l, k, f + (int64_t)done, &pdu[3], STRIDE, frames);
	}
}

// The slot of frames F .. F + 5: what channel k carries of line frame g
static int32_t slot(struct loopback *l, int64_t F, int32_t out[FPP * LOOPBACK_CLUSTERS])
{
	l->tap.read(&l->tap, F, out, FPP);
	return out[0];
}

// Whether the slots from F on carry frames from .. from + n - 1 of channel k
// exactly DELAY frames late, and silence in every other frame of [F, F + span)
static int carried(struct loopback *l, unsigned k, int64_t F, unsigned span, int64_t from, unsigned n)
{
	int ok = 1;
	for (int64_t s = F; s < F + (int64_t)span; s += FPP) {
		int32_t out[FPP * LOOPBACK_CLUSTERS];
		slot(l, s, out);
		for (unsigned j = 0; j < FPP; ++j) {
			const int64_t g = s + (int64_t)j - DELAY;
			const int32_t want = g >= from && g < from + (int64_t)n ? sample_of(g, k) : 0;
			ok = ok && out[j * LOOPBACK_CLUSTERS + k] == want;
		}
	}
	return ok;
}

static void delay_checks(void)
{
	struct loopback l;
	// the number itself, as docs/avb-loopback.md gives it: every check below
	// takes DELAY from the header, so a changed header is caught here
	check("the delay: 96 frames, 2 ms at 48 kHz", LOOPBACK_DELAY_FRAMES == 96);
	check("the line for a 2.126 ms window: made", loopback_init(&l, 103) == 0);
	check("the line: a power of two of frames, the delay, the window and room", l.line_frames >= DELAY + 103u + 64u &&
	      (l.line_frames & (l.line_frames - 1u)) == 0u);
	check("the tap: two channels, the last two clusters of every output port",
	      l.tap.channels == LOOPBACK_CLUSTERS && l.tap.from_end == LOOPBACK_CLUSTERS && l.tap.all_ports);
	check("nothing written: every slot is silence", carried(&l, 0, BASE, 600, 0, 0) && carried(&l, 1, BASE, 600, 0, 0));

	// 30 PDUs of 6 frames on channel 0, each read back DELAY frames later
	for (unsigned p = 0; p < 30; ++p) {
		put(&l, 0, BASE + 6 * (int64_t)p, FPP);
	}
	check("180 frames written: out of the slots 96 frames later, bit for bit, silence before and after",
	      carried(&l, 0, BASE - 12, 180 + DELAY + 60, BASE, 180));
	check("the other channel, not written: silence", carried(&l, 1, BASE - 12, 180 + DELAY + 60, 0, 0));
	int32_t out[FPP * LOOPBACK_CLUSTERS];
	check("one frame sooner or later is another frame: the delay is 96, not 95 or 97",
	      slot(&l, BASE + DELAY - 1, out) == 0 && slot(&l, BASE + DELAY, out) == sample_of(BASE, 0) &&
	      slot(&l, BASE + DELAY + 1, out) == sample_of(BASE + 1, 0));

	// a second placement, somewhere else on the media clock: the same delay
	const int64_t again = BASE + 7777;
	put(&l, 0, again, 48);
	check("placed again 7777 frames on: the same 96 frames", carried(&l, 0, again, 48 + DELAY + 12, again, 48));

	// a gap: frames nobody wrote between two runs are silence, the runs intact
	const int64_t gap = BASE + 20000;
	put(&l, 1, gap, 12);
	put(&l, 1, gap + 30, 12);
	int ok = 1;
	for (int64_t s = gap + DELAY - 6; s < gap + DELAY + 54; s += FPP) {
		slot(&l, s, out);
		for (unsigned j = 0; j < FPP; ++j) {
			const int64_t g = s + (int64_t)j - DELAY;
			const int in = (g >= gap && g < gap + 12) || (g >= gap + 30 && g < gap + 42);
			ok = ok && out[j * LOOPBACK_CLUSTERS + 1] == (in ? sample_of(g, 1) : 0);
		}
	}
	check("18 frames lost between two runs: silence there, both runs whole", ok);

	// a whole line later the cells come round: they still hold the old frames'
	// samples, which must not come out
	check("a line's length later, the same cells: silence",
	      carried(&l, 1, gap + (int64_t)l.line_frames, 60 + DELAY, 0, 0) &&
	      carried(&l, 0, BASE + (int64_t)l.line_frames - 12, 180 + DELAY + 60, 0, 0));
	check("and 7 lines later", carried(&l, 0, BASE + 7 * (int64_t)l.line_frames - 12, 180 + DELAY + 60, 0, 0));
	loopback_close(&l);
}

static void cut_checks(void)
{
	struct loopback l;
	struct loopback_counts n;
	int32_t out[FPP * LOOPBACK_CLUSTERS];
	(void)loopback_init(&l, 103);
	const int64_t f = BASE + 500;
	put(&l, 0, f, 120);
	put(&l, 1, f, 120);
	// the talker has sent the first 48; then channel 0's source goes
	int before = carried(&l, 0, f + DELAY, 48, f, 120) && carried(&l, 1, f + DELAY, 48, f, 120);
	loopback_cut(&l, 0);
	check("a source going: its frames played until then", before);
	check("cut: the 72 frames still in the line are silence at once", carried(&l, 0, f + DELAY + 48, 120, 0, 0));
	check("cut: the other channel plays on", carried(&l, 1, f + DELAY + 48, 120, f, 120));
	put(&l, 0, f + 200, 24);
	check("after the cut, new frames play, 96 frames late", carried(&l, 0, f + 200 + DELAY - 6, 48, f + 200, 24));
	loopback_report(&l, &n);
	check("one cut counted on channel 0, none on channel 1", n.cuts[0] == 1 && n.cuts[1] == 0);

	// the timeline steps back: frames written ahead belong to the old one
	const int64_t t = BASE + 5000;
	put(&l, 1, t, 96);
	put(&l, 1, t - 40, 12);             // 40 frames back: its frames and nothing else
	loopback_report(&l, &n);
	check("a write behind the last one: the line is cut", n.cuts[1] == 1);
	int ok = 1;
	for (int64_t s = t - 48 + DELAY; s < t + 120 + DELAY; s += FPP) {
		slot(&l, s, out);
		for (unsigned j = 0; j < FPP; ++j) {
			const int64_t g = s + (int64_t)j - DELAY;
			ok = ok && out[j * LOOPBACK_CLUSTERS + 1] == (g >= t - 40 && g < t - 28 ? sample_of(g, 1) : 0);
		}
	}
	check("stepped back: the 12 new frames play, none of the 96 written before", ok);
	put(&l, 1, t - 28, 6);
	loopback_report(&l, &n);
	check("the next PDU follows on: no further cut", n.cuts[1] == 1);
	put(&l, 1, t - 28, 6);
	loopback_report(&l, &n);
	check("the same frames written twice: a cut, as a step back", n.cuts[1] == 2);

	// a frame written after the talker read its place: silence went out, late
	const int64_t late = BASE + 9000;
	slot(&l, late + DELAY, out);        // the talker has read line frames late .. late + 5
	put(&l, 0, late, 12);               // 6 of them too late, 6 in time
	loopback_report(&l, &n);
	check("6 of 12 frames written after their slot: 6 late", n.late[0] == 6);
	l.tap.restart(&l.tap);
	put(&l, 0, late - 600, 6);
	loopback_report(&l, &n);
	check("the talker's slots started again: nothing is late before its first read", n.late[0] == 6);

	// more cuts than generations: an old frame's tag never comes back
	const int64_t w = BASE + 20000;
	put(&l, 0, w, 6);
	for (unsigned i = 0; i < 0x10000u + 7u; ++i) {
		loopback_cut(&l, 0);
		if (i == 0xFFFEu - 3u) {
			put(&l, 0, w + 6, 6);   // written under a late generation, void after the next cut
		}
	}
	check("65543 cuts: the frames written before them are silence", carried(&l, 0, w + DELAY, 12, 0, 0));
	put(&l, 0, w + 12, 6);
	check("and a frame written after them plays", carried(&l, 0, w + DELAY, 18, w + 12, 6));
	loopback_close(&l);
}

// A listener against a talker, each on its own thread: the writer writes PDUs
// of both channels along the media clock, steps back and cuts now and then; the
// reader reads slots around the writer's place, a line behind it too, where
// the writer overwrites the cells. Every sample read must be the frame's own
// or silence, on its own channel.
struct race {
	struct loopback l;
	atomic_llong at;                // the writer's frame
	atomic_bool stop;
	unsigned long long reads, held, wrong;
};

static void *race_writer(void *arg)
{
	struct race *r = arg;
	int64_t f = BASE;
	for (unsigned long n = 0; !atomic_load(&r->stop); ++n) {
		put(&r->l, 0, f, FPP);
		put(&r->l, 1, f, FPP);
		f += FPP;
		if (n % 1021u == 1020u) {
			loopback_cut(&r->l, n % 2u);
		}
		if (n % 4099u == 4098u) {
			f -= 30;                // a step back
		}
		atomic_store(&r->at, f);
	}
	return NULL;
}

static void *race_reader(void *arg)
{
	struct race *r = arg;
	unsigned seed = 12345;
	while (!atomic_load(&r->stop)) {
		const int64_t at = atomic_load(&r->at);
		seed = seed * 1103515245u + 12345u;
		// the slot whose line frames are at the writer, just behind it, or one or two lines behind
		const int64_t behind = (int64_t)((seed >> 8) % 3u) * (int64_t)r->l.line_frames + (int64_t)((seed >> 16) % 40u) - 8;
		const int64_t F = at - behind + DELAY;
		int32_t out[FPP * LOOPBACK_CLUSTERS];
		r->l.tap.read(&r->l.tap, F, out, FPP);
		for (unsigned j = 0; j < FPP; ++j) {
			for (unsigned k = 0; k < LOOPBACK_CLUSTERS; ++k) {
				const int32_t s = out[j * LOOPBACK_CLUSTERS + k];
				r->reads++;
				r->held += s != 0;
				r->wrong += s != 0 && s != sample_of(F - DELAY + (int64_t)j, k);
			}
		}
	}
	return NULL;
}

static void race_checks(void)
{
	static struct race r;
	(void)loopback_init(&r.l, 103);
	atomic_store(&r.at, BASE);
	pthread_t w, rd;
	pthread_create(&w, NULL, race_writer, &r);
	pthread_create(&rd, NULL, race_reader, &r);
	struct timespec ts = {0, 700000000};
	nanosleep(&ts, NULL);
	atomic_store(&r.stop, true);
	pthread_join(w, NULL);
	pthread_join(rd, NULL);
	printf("      writer against reader: %llu samples read, %llu with a frame, %llu wrong\n", r.reads, r.held, r.wrong);
	check("a writing thread against a reading one: no sample but the frame's own, or silence", r.wrong == 0);
	check("and the reader did read frames while the writer wrote", r.held > 1000 && r.reads > r.held);
	loopback_close(&r.l);
}

// What a slot costs each thread: the listener's write of a PDU's 6 frames into
// both channels, and the talker's read of a slot. Not a check: the build
// host's figure, for the report.
static void cost(void)
{
	struct loopback l;
	(void)loopback_init(&l, 103);
	enum { SLOTS = 2000000 };
	int32_t pdu[FPP * 8] = {0}, out[FPP * LOOPBACK_CLUSTERS];
	struct timespec a, b, c;
	clock_gettime(CLOCK_MONOTONIC, &a);
	for (int64_t s = 0; s < SLOTS; ++s) {
		loopback_write(&l, 0, BASE + s * FPP, &pdu[0], 8, FPP);
		loopback_write(&l, 1, BASE + s * FPP, &pdu[1], 8, FPP);
	}
	clock_gettime(CLOCK_MONOTONIC, &b);
	int64_t sum = 0;
	for (int64_t s = 0; s < SLOTS; ++s) {
		l.tap.read(&l.tap, BASE + s * FPP + DELAY, out, FPP);
		sum += out[0];
	}
	clock_gettime(CLOCK_MONOTONIC, &c);
	const double w = ((double)(b.tv_sec - a.tv_sec) * 1e9 + (double)(b.tv_nsec - a.tv_nsec)) / SLOTS;
	const double r = ((double)(c.tv_sec - b.tv_sec) * 1e9 + (double)(c.tv_nsec - b.tv_nsec)) / SLOTS;
	printf("      cost on this host: write %.1f ns a PDU (2 channels), read %.1f ns a slot; %.3f %% of a 125 us slot "
	       "in all (%lld)\n", w, r, (w + r) / 125000.0 * 100.0, (long long)sum);
	loopback_close(&l);
}

int main(void)
{
	delay_checks();
	cut_checks();
	race_checks();
	cost();
	printf("test_loopback: %s\n", failures ? "FAIL" : "PASS");
	return failures ? 1 : 0;
}
