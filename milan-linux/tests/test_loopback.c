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
//   - the generation wraps without an old frame coming back, also at the exact
//     cut that brings an old generation's number back, and the talker's read
//     floor of the old one does not hold back the new source's frames;
//   - the talker's slot put back (a gPTP step rebases it) before the listener
//     writes again: what it has sent is not sent again, the gap is silence,
//     and the frames written after the listener steps back too play 96 late;
//   - a listener thread moving a channel's source against a talker thread
//     whose maps name the new one: never a sample of the old, also with the
//     move forced between the talker's loads and inside its read;
//   - a listener thread writing and cutting against a talker thread reading:
//     every sample read is silence or the sample of the frame asked for;
//   - the tap is the model's: two channels, every port's last two clusters.
//
// Built and run by make check. Exit 0 = pass, 1 = fail.

#include "loopback.h"

// the line's code itself, with the listener's thread run at two points inside
// the talker's read (interleave_checks)
struct loopback;
static void test_point(struct loopback *l, unsigned k, int at);
#define LOOPBACK_TEST_POINT(l, k, at) test_point(l, k, at)
#include "../src/loopback.c"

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

// The same frame's sample from another write (after the timeline stepped
// back): never 0, never the first's
static int32_t sample2_of(int64_t frame, unsigned k)
{
	return sample_of(frame, k) ^ 0x7E000000;
}

// frames f .. f + n - 1 of channel k, as PDUs of 6 frames of 8 channels give
// them: the channel is the PDU's fourth
static void put_as(struct loopback *l, unsigned k, int64_t f, unsigned n, int32_t (*as)(int64_t, unsigned))
{
	enum { STRIDE = 8 };
	for (unsigned done = 0; done < n; done += FPP) {
		int32_t pdu[FPP * STRIDE];
		const unsigned frames = n - done < FPP ? n - done : FPP;
		for (unsigned j = 0; j < frames; ++j) {
			for (unsigned c = 0; c < STRIDE; ++c) {
				pdu[j * STRIDE + c] = c == 3u ? as(f + (int64_t)(done + j), k) : 0x55555555;
			}
		}
		loopback_write(l, k, f + (int64_t)done, &pdu[3], STRIDE, frames);
	}
}

static void put(struct loopback *l, unsigned k, int64_t f, unsigned n)
{
	put_as(l, k, f, n, sample_of);
}

// The checks below read the same frames more than once, as no talker does: a
// talker never sends a frame twice (loopback.h), so each of their reads is a
// first talker's. step_checks reads as the one talker does.
static void fresh_talker(struct loopback *l)
{
	for (unsigned k = 0; k < LOOPBACK_CLUSTERS; ++k) {
		l->ch[k].read_floor = INT64_MIN;
	}
}

// The slot of frames F .. F + 5: what channel k carries of line frame g
static int32_t slot(struct loopback *l, int64_t F, int32_t out[FPP * LOOPBACK_CLUSTERS])
{
	fresh_talker(l);
	l->tap.read(&l->tap, F, out, FPP);
	return out[0];
}

// Whether the slots from F on carry frames from .. from + n - 1 of channel k
// exactly DELAY frames late, and silence in every other frame of [F, F + span)
static int carried(struct loopback *l, unsigned k, int64_t F, unsigned span, int64_t from, unsigned n)
{
	int ok = 1;
	fresh_talker(l);
	for (int64_t s = F; s < F + (int64_t)span; s += FPP) {
		int32_t out[FPP * LOOPBACK_CLUSTERS];
		l->tap.read(&l->tap, s, out, FPP);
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
	// the talker started again on a slot it has sent: its frames are not sent again
	const int64_t resend = BASE + 12000;
	put(&l, 0, resend, 12);
	slot(&l, resend + DELAY, out);       // sent: line frames resend .. resend + 5
	l.tap.restart(&l.tap);
	l.tap.read(&l.tap, resend + DELAY, out, FPP);
	int unsent = 1;
	for (unsigned j = 0; j < FPP; ++j) {
		unsent = unsent && out[j * LOOPBACK_CLUSTERS] == 0;
	}
	l.tap.read(&l.tap, resend + DELAY + FPP, out, FPP);
	check("the talker's slots started again on a slot already sent: silence there, the next slot plays",
	      unsent && out[0] == sample_of(resend + FPP, 0));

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

	// the exact cut that brings generation 0 back: 65535 cuts after a frame
	// was written under 0, read for the first time, the same frame number
	struct loopback a;
	(void)loopback_init(&a, 103);
	const int64_t x = BASE + 30000;
	put(&a, 0, x, 6);
	for (unsigned i = 0; i < 0xFFFFu; ++i) {
		loopback_cut(&a, 0);
	}
	a.tap.read(&a.tap, x + DELAY, out, FPP);
	int none = 1;
	for (unsigned j = 0; j < FPP; ++j) {
		none = none && out[j * LOOPBACK_CLUSTERS] == 0;
	}
	check("65535 cuts, generation 0 again: the frames written under the old 0 are silence", none);
	// the same frame written again under the new generation: its own sample
	loopback_cut(&a, 0);
	put_as(&a, 0, x, 6, sample2_of);
	a.tap.read(&a.tap, x + DELAY, out, FPP);
	int again = 1;
	for (unsigned j = 0; j < FPP; ++j) {
		again = again && out[j * LOOPBACK_CLUSTERS] == sample2_of(x + (int64_t)j, 0);
	}
	check("and the same frames written again after one more cut: the new write's samples, not the old",
	      again);
	loopback_close(&a);

	// the talker's read floor belongs to the cut count, not to the generation
	// the tags carry: 65535 cuts after a read, the same generation number is
	// another source, whose frames below the old floor play
	struct loopback b;
	(void)loopback_init(&b, 103);
	const int64_t y = BASE + 40000;
	put(&b, 0, y, 6);
	fresh_talker(&b);
	b.tap.read(&b.tap, y + DELAY, out, FPP);    // the talker sends y .. y + 5: its floor y + 6
	for (unsigned i = 0; i < 0xFFFFu; ++i) {
		loopback_cut(&b, 0);
	}
	put_as(&b, 0, y, 6, sample2_of);            // the new source on the same frames
	b.tap.read(&b.tap, y + DELAY, out, FPP);    // the same talker, no reset of its floor
	int fresh = 1;
	for (unsigned j = 0; j < FPP; ++j) {
		fresh = fresh && out[j * LOOPBACK_CLUSTERS] == sample2_of(y + (int64_t)j, 0);
	}
	check("65535 cuts after a read, the same generation number: the new source's frames play, the old floor "
	      "does not hold them back", fresh);
	loopback_close(&b);
}

// The talker's timeline put back before the listener writes again, as
// talker.c rebases its next slot on a gPTP step back (1 ms here: from slot F
// the next is F + 6 - 48 + 12 = F - 30, its arithmetic). The line still holds
// the frames the talker sent: none goes out again. The frames past what it
// sent play when it gets there, 96 late; the listener's own step back (its
// input relocked on the new timeline) cuts, and its new frames play 96 late.
static void step_checks(void)
{
	struct loopback l;
	(void)loopback_init(&l, 103);
	int32_t out[FPP * LOOPBACK_CLUSTERS];
	const int64_t F = BASE + 40000;     // the talker's last slot before the step
	// the listener 2 ms ahead of the talker, as on the board: line frames up to F + 6
	put(&l, 0, F - DELAY - 300, 300 + DELAY + 6);
	put(&l, 1, F - DELAY - 300, 300 + DELAY + 6);
	int ok = 1;
	for (int64_t s = F - 300; s <= F; s += FPP) {
		l.tap.read(&l.tap, s, out, FPP);
		for (unsigned j = 0; j < FPP; ++j) {
			ok = ok && out[j * LOOPBACK_CLUSTERS] == sample_of(s + (int64_t)j - DELAY, 0);
		}
	}
	check("the talker up to slot F: every frame 96 late", ok);
	// the step: slot F - 30, its line frames F - 126 .. F - 121 sent at slot F - 30 + 36 before
	const int64_t back = F + FPP - 48 + 12;
	l.tap.read(&l.tap, back, out, FPP);
	unsigned again = 0;
	for (unsigned j = 0; j < FPP; ++j) {
		for (unsigned k = 0; k < LOOPBACK_CLUSTERS; ++k) {
			again += out[j * LOOPBACK_CLUSTERS + k] != 0;
		}
	}
	char d[160];
	snprintf(d, sizeof d, "1 ms back, the first slot after it: %u frames sent a second time, first %d", again,
		 (int)out[0]);
	check(d, again == 0u);
	// on through the gap, no write: silence up to what was sent, then the
	// frames the talker had not reached, 96 late, each once
	unsigned twice = 0, ahead = 0, wrong = 0;
	for (int64_t s = back + FPP; s < F + 60; s += FPP) {
		l.tap.read(&l.tap, s, out, FPP);
		for (unsigned j = 0; j < FPP; ++j) {
			const int64_t g = s + (int64_t)j - DELAY;
			const int32_t v = out[j * LOOPBACK_CLUSTERS];
			const int sent = g < F + FPP - DELAY;
			const int held = g >= F + FPP - DELAY && g < F + FPP;
			twice += sent && v != 0;
			ahead += held && v == sample_of(g, 0);
			wrong += !sent && v != (held ? sample_of(g, 0) : 0);
		}
	}
	snprintf(d, sizeof d, "through the gap: %u frames sent again, %u frames not yet sent played 96 late, %u else",
		 twice, ahead, wrong);
	check(d, twice == 0u && wrong == 0u && ahead > 0u);
	// the listener's input relocks on the new timeline and writes from 40
	// frames before the slot frame: a step back, a cut; its new frames, 96 late
	const int64_t r0 = F - 40, S = F + 60;
	put_as(&l, 0, r0, 120, sample2_of);
	struct loopback_counts n;
	loopback_report(&l, &n);
	ok = n.cuts[0] == 1 && n.cuts[1] == 0;
	for (int64_t s = S; s < r0 + 120 + DELAY; s += FPP) {
		l.tap.read(&l.tap, s, out, FPP);
		for (unsigned j = 0; j < FPP; ++j) {
			const int64_t g = s + (int64_t)j - DELAY;
			ok = ok && out[j * LOOPBACK_CLUSTERS] == (g >= r0 && g < r0 + 120 ? sample2_of(g, 0) : 0);
			// channel 1, not stepped: what it holds past what was sent, once
			ok = ok && out[j * LOOPBACK_CLUSTERS + 1] == (g < F + FPP ? sample_of(g, 1) : 0);
		}
	}
	check("the listener steps back too: one cut, its new frames bit for bit 96 late, none of the old; channel 1 "
	      "plays on", ok);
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

// The listener moving Loopback In 01 from source A to source B and back, a cut
// and its selection each time, as routes() does; the talker on maps that name
// B, as when it took a changed map first. It reads B's frames, or silence:
// never one of A's, also when the move lands between its loads.
struct sel_race {
	struct loopback l;
	atomic_bool stop;
	_Atomic int64_t at;
	unsigned long long reads, b, a, wrong, moves;
};

#define SEL_A LOOPBACK_SEL(0u, 1u)
#define SEL_B LOOPBACK_SEL(0u, 2u)

static void *sel_writer(void *arg)
{
	struct sel_race *r = arg;
	int64_t f = BASE;
	bool on_b = false;
	for (unsigned long n = 0; !atomic_load(&r->stop); ++n) {
		if (n % 3u == 0u) {
			on_b = !on_b;
			const unsigned sel[LOOPBACK_CLUSTERS] = {on_b ? SEL_B : SEL_A, LOOPBACK_NONE};
			loopback_cut(&r->l, 0);
			loopback_applied(&r->l, sel);
			r->moves++;
		}
		put_as(&r->l, 0, f, FPP, on_b ? sample2_of : sample_of);
		f += FPP;
		atomic_store(&r->at, f);
	}
	return NULL;
}

static void *sel_reader(void *arg)
{
	struct sel_race *r = arg;
	r->l.ch[0].wanted = SEL_B;
	for (unsigned long n = 0; !atomic_load(&r->stop); ++n) {
		// the last PDU written, or the one being written (the listener ahead)
		const int64_t F = atomic_load(&r->at) - (n % 2u == 0u ? (int64_t)FPP : 0) + DELAY;
		int32_t out[FPP * LOOPBACK_CLUSTERS];
		fresh_talker(&r->l);
		r->l.tap.read(&r->l.tap, F, out, FPP);
		for (unsigned j = 0; j < FPP; ++j) {
			const int64_t g = F - DELAY + (int64_t)j;
			const int32_t s = out[j * LOOPBACK_CLUSTERS];
			r->reads++;
			r->b += s != 0 && s == sample2_of(g, 0);
			r->a += s != 0 && s == sample_of(g, 0);
			r->wrong += s != 0 && s != sample2_of(g, 0) && s != sample_of(g, 0);
		}
	}
	return NULL;
}

static void selection_checks(void)
{
	static struct sel_race r;
	(void)loopback_init(&r.l, 103);
	atomic_store(&r.at, BASE);
	pthread_t w, rd;
	pthread_create(&w, NULL, sel_writer, &r);
	pthread_create(&rd, NULL, sel_reader, &r);
	struct timespec ts = {0, 700000000};
	nanosleep(&ts, NULL);
	atomic_store(&r.stop, true);
	pthread_join(w, NULL);
	pthread_join(rd, NULL);
	printf("      source moved against the talker: %llu moves, %llu samples read, %llu of B, %llu of A, %llu wrong\n",
	       r.moves, r.reads, r.b, r.a, r.wrong);
	check("the listener moving the source A to B and back against a talker on B: never a sample of A",
	      r.a == 0 && r.wrong == 0);
	check("and the talker did read B's frames", r.b > 1000);
	loopback_close(&r.l);
}

// The same move forced at the worst moment: the talker, on maps that name B,
// has loaded the selection (B, agreed) and not yet the generation when the
// listener cuts, applies A and writes A's frames where the talker reads. Then
// the same, and the listener back on B (a cut, B applied) before the talker
// checks: the selection agrees again, only the generation tells. Either way
// the talker's slot is silence on that channel, never A's frames.
static struct {
	struct loopback *l;
	int64_t y;
	bool back;
	int stage;
} tp;

static void test_point(struct loopback *l, unsigned k, int at)
{
	if (tp.l != l || k != 0u) {
		return;
	}
	if (at == 0 && tp.stage == 0) {
		const unsigned a[LOOPBACK_CLUSTERS] = {SEL_A, LOOPBACK_NONE};
		loopback_cut(l, 0);
		loopback_applied(l, a);
		put_as(l, 0, tp.y, FPP, sample_of);
		tp.stage = 1;
	} else if (at == 1 && tp.stage == 1 && tp.back) {
		const unsigned b[LOOPBACK_CLUSTERS] = {SEL_B, LOOPBACK_NONE};
		loopback_cut(l, 0);
		loopback_applied(l, b);
		tp.stage = 2;
	}
}

static void interleave_checks(void)
{
	static struct loopback l;
	for (int back = 0; back < 2; ++back) {
		(void)loopback_init(&l, 103);
		const unsigned b[LOOPBACK_CLUSTERS] = {SEL_B, LOOPBACK_NONE};
		loopback_applied(&l, b);
		l.ch[0].wanted = SEL_B;
		const int64_t y = BASE + 50000;
		put_as(&l, 0, y - (int64_t)FPP, FPP, sample2_of);
		int32_t out[FPP * LOOPBACK_CLUSTERS];
		l.tap.read(&l.tap, y - (int64_t)FPP + DELAY, out, FPP);
		int b_plays = 1;
		for (unsigned j = 0; j < FPP; ++j) {
			b_plays = b_plays && out[j * LOOPBACK_CLUSTERS] == sample2_of(y - (int64_t)FPP + (int64_t)j, 0);
		}
		tp.l = &l;
		tp.y = y;
		tp.back = back != 0;
		tp.stage = 0;
		l.tap.read(&l.tap, y + DELAY, out, FPP);
		const int forced = tp.stage == (back ? 2 : 1);
		tp.l = NULL;
		unsigned of_a = 0, other = 0;
		for (unsigned j = 0; j < FPP; ++j) {
			const int32_t v = out[j * LOOPBACK_CLUSTERS];
			of_a += v != 0 && v == sample_of(y + (int64_t)j, 0) ? 1u : 0u;
			other += v != 0 && v != sample_of(y + (int64_t)j, 0) ? 1u : 0u;
		}
		printf("      the move inside the talker's read%s: %u samples of A, %u else\n",
		       back ? ", and back to B" : "", of_a, other);
		check(back ? "the listener moves B to A, writes A's frames and moves back to B, all inside the talker's read "
			     "of B: silence, never A's frames"
			   : "the listener moves B to A and writes A's frames between the talker's two loads: silence, never "
			     "A's frames",
		      b_plays && forced && of_a == 0u && other == 0u);
		loopback_close(&l);
	}
}

// What a slot costs each thread: the listener's write of a PDU's 6 frames into
// both channels, the talker's read of a slot that finds them (a hit: three
// loads a sample), and of one the line does not hold (a miss: two). The hits
// are counted (sent) and checked: the read figure is a hit's. Not a check of
// the time: the build host's figure, for the report.
static double ns(const struct timespec *a, const struct timespec *b)
{
	return (double)(b->tv_sec - a->tv_sec) * 1e9 + (double)(b->tv_nsec - a->tv_nsec);
}

static void cost(void)
{
	struct loopback l;
	(void)loopback_init(&l, 103);
	enum { SLOTS = 2000000, RUN = 128 };    // RUN slots written, then read: 768 frames, inside the line
	int32_t pdu[FPP * 8], out[FPP * LOOPBACK_CLUSTERS];
	for (unsigned i = 0; i < FPP * 8; ++i) {
		pdu[i] = (int32_t)(i | 1u);
	}
	double w = 0, r = 0, m = 0;
	uint64_t nonzero = 0;
	struct timespec a, b, c;
	for (int64_t s0 = 0; s0 < SLOTS; s0 += RUN) {
		clock_gettime(CLOCK_MONOTONIC, &a);
		for (int64_t s = s0; s < s0 + RUN; ++s) {
			loopback_write(&l, 0, BASE + s * FPP, &pdu[0], 8, FPP);
			loopback_write(&l, 1, BASE + s * FPP, &pdu[1], 8, FPP);
		}
		clock_gettime(CLOCK_MONOTONIC, &b);
		for (int64_t s = s0; s < s0 + RUN; ++s) {
			l.tap.read(&l.tap, BASE + s * FPP + DELAY, out, FPP);
			nonzero += out[0] != 0;
		}
		clock_gettime(CLOCK_MONOTONIC, &c);
		w += ns(&a, &b);
		r += ns(&b, &c);
	}
	struct loopback_counts n;
	loopback_report(&l, &n);
	check("the read benchmark's slots all hit: every frame of both channels sent, with its sample",
	      n.sent[0] == (uint64_t)SLOTS * FPP && n.sent[1] == (uint64_t)SLOTS * FPP && nonzero == SLOTS);
	// misses: slots of frames nobody wrote, far past the writes
	const int64_t past = BASE + (int64_t)SLOTS * FPP + 100000;
	clock_gettime(CLOCK_MONOTONIC, &a);
	for (int64_t s = 0; s < SLOTS; ++s) {
		l.tap.read(&l.tap, past + s * FPP, out, FPP);
		nonzero += out[0] != 0;
	}
	clock_gettime(CLOCK_MONOTONIC, &b);
	m = ns(&a, &b);
	loopback_report(&l, &n);
	check("the miss benchmark's slots all miss", n.sent[0] == (uint64_t)SLOTS * FPP && nonzero == SLOTS);
	printf("      cost on this host: write %.1f ns a PDU (2 channels), read %.1f ns a slot that hits, %.1f ns one "
	       "that misses; %.3f %% of a 125 us slot in all\n", w / SLOTS, r / SLOTS, m / SLOTS,
	       (w + r) / SLOTS / 125000.0 * 100.0);
	loopback_close(&l);
}

int main(void)
{
	delay_checks();
	cut_checks();
	step_checks();
	race_checks();
	selection_checks();
	interleave_checks();
	cost();
	printf("test_loopback: %s\n", failures ? "FAIL" : "PASS");
	return failures ? 1 : 0;
}
