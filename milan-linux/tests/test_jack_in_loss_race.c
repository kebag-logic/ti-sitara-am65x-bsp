// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_jack_in_loss_race.c - a capture that loses its device, handed back from
// the talker's thread to the housekeeping thread (jack_in.h), on real threads,
// under ThreadSanitizer.
//
// One thread reads the tap slot after slot, as the talker does. The main
// thread, as milan-mediad's housekeeping loop, reclaims what the talker let go
// and hands over a new capture each time, LOSSES times. Each fake capture
// loses its device after a few hundred to a few thousand of its avail calls;
// every fifth already as it is handed over (refused there, -ENODEV). Each is
// freed by its close. Required:
//   - no data race and no use after free (ThreadSanitizer, halt_on_error);
//   - every loss once running is reclaimed, every capture opened is closed
//     once, the last by jack_in_close.
//
// Built with -fsanitize=thread and run by make check (skipped where the
// compiler has none). Exit 0 = pass, 1 = fail, 66 = a ThreadSanitizer report.

#include "jack_in.h"

#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define LOSSES 40u
#define TARGET 96u
#define FPP 6u

struct fake {
	struct audio_src src;
	long gone_in;                   // avail calls before its device goes
	uint64_t n;                     // frames read
};

static atomic_uint opened, closed;

static long fake_avail(struct audio_src *s)
{
	struct fake *f = (struct fake *)s;
	if (f->gone_in-- <= 0) {
		s->gone = true;
	}
	return s->gone ? 0 : 64;
}

static long fake_read(struct audio_src *s, int32_t *buf, unsigned frames)
{
	struct fake *f = (struct fake *)s;
	if (s->gone) {
		return -ENODEV;
	}
	for (unsigned k = 0; k < frames; ++k, ++f->n) {
		buf[2 * k] = buf[2 * k + 1] = (int32_t)f->n;
	}
	return frames;
}

static int fake_pitch(struct audio_src *s, long pitch)
{
	(void)s;
	(void)pitch;
	return 0;
}

static void fake_close(struct audio_src *s)
{
	memset(s, 0x5a, sizeof(struct fake));
	free(s);
	atomic_fetch_add(&closed, 1u);
}

static struct audio_src *fake_open(long gone_in)
{
	struct fake *f = calloc(1, sizeof *f);
	if (f == NULL) {
		return NULL;
	}
	f->src = (struct audio_src){.avail = fake_avail, .read = fake_read, .set_pitch = fake_pitch,
				    .close = fake_close, .channels = 2, .pitch_min = 1000000,
				    .pitch_max = 1000000};
	f->gone_in = gone_in;
	atomic_fetch_add(&opened, 1u);
	return &f->src;
}

static atomic_bool stop;

static void *talker(void *arg)
{
	struct jack_in *j = arg;
	int32_t buf[FPP];
	int64_t f = 0;
	j->tap.restart(&j->tap);
	while (!atomic_load(&stop)) {
		j->tap.read(&j->tap, f, buf, FPP);
		f += FPP;
		if ((f / FPP) % 64 == 0) {
			sched_yield();
		}
	}
	return NULL;
}

static void nap(void)
{
	struct timespec ts = {0, 100000};
	nanosleep(&ts, NULL);
}

int main(void)
{
	struct jack_in *j = jack_in_detached(TARGET, 2u * TARGET);
	pthread_t t;
	if (j == NULL || pthread_create(&t, NULL, talker, j) != 0) {
		printf("[FAIL] set-up\n");
		return 1;
	}
	unsigned attached = 0, refused = 0, reclaimed = 0, tries = 0;
	time_t until = time(NULL) + 60;
	while (reclaimed < LOSSES && time(NULL) < until) {
		if (jack_in_reclaim(j)) {
			reclaimed++;
		}
		if (attached == reclaimed && !jack_in_attached(j)) {
			// every fifth lost already as it is handed over
			long gone_in = ++tries % 5u == 0 ? 0 : 200 + (long)(tries * 97u % 3000u);
			int rc = jack_in_attach(j, fake_open(gone_in));
			attached += rc == 0;
			refused += rc == -ENODEV;
		}
		nap();
	}
	// one more, kept: closed by jack_in_close
	int last = -1;
	while (last != 0 && time(NULL) < until) {
		(void)jack_in_reclaim(j);
		last = jack_in_attach(j, fake_open(1L << 40));
		nap();
	}
	for (unsigned k = 0; k < 1000u; ++k) {
		nap();
	}
	atomic_store(&stop, true);
	pthread_join(t, NULL);
	jack_in_close(j);
	unsigned o = atomic_load(&opened), c = atomic_load(&closed);
	int ok = reclaimed == LOSSES && attached == LOSSES && refused > 0 && last == 0 && o == c;
	printf("[%s] %u losses once running reclaimed of %u attached, %u refused as handed over; %u captures opened, "
	       "%u closed\n", ok ? "PASS" : "FAIL", reclaimed, attached, refused, o, c);
	printf("test_jack_in_loss_race: %s\n", ok ? "all passed" : "FAIL");
	return ok ? 0 : 1;
}
