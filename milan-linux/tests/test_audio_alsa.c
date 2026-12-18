// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_audio_alsa.c - the gadget's pitch controls (audio_alsa.c), as the
// talker and the playout set them from their real-time loops: a control write
// that waits must not hold up the thread that set the pitch.
//
// On the board, writing "Capture Pitch 1000000" or "Playback Pitch 1000000"
// waits for every reader of the card's controls (an amixer or alsactl run),
// and on PREEMPT_RT those readers are not boosted. Here alsa-lib's control
// calls are replaced by ones whose write takes 30 ms, recording each value and
// the thread that wrote it; the PCMs are alsa-lib's "null" device. For the
// capture source and the playback sink alike:
//
//   - set_pitch returns at once, though the control's write takes 30 ms;
//   - the control is written, but not on the thread that set the pitch;
//   - values set while a write is under way end in the latest one;
//   - a value set while a write is under way, just before close, is written
//     before close returns.
//
// The source again as milan-mediad -Z opens it (pitch_poll_ms): the same, and
// set_pitch makes no system call (the kernel counts them, a seccomp filter on
// the thread that sets it), so it wakes no thread.

#define _GNU_SOURCE
#include <alsa/asoundlib.h>
#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "audio_src.h"
#include "syscall_trap.h"

#define WRITE_MS 30                     // how long the control's write takes
#define PITCH_MIN 750000                // the range f_uac2 gives both pitch controls
#define PITCH_MAX 1005000

static int failures;
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static unsigned writes;                 // control writes so far
static long last;                       // the value of the last one
static unsigned on_caller;              // writes made on the thread that set the pitch
static pid_t caller;                    // that thread
static int fake_ctl;

// ---- alsa-lib's control calls, as audio_alsa.c uses them ----------------------

int snd_ctl_open(snd_ctl_t **ctl, const char *name, int mode)
{
	(void)name;
	(void)mode;
	*ctl = (snd_ctl_t *)&fake_ctl;
	return 0;
}

int snd_ctl_close(snd_ctl_t *ctl)
{
	(void)ctl;
	return 0;
}

int snd_ctl_elem_info(snd_ctl_t *ctl, snd_ctl_elem_info_t *info)
{
	(void)ctl;
	(void)info;
	return 0;
}

long snd_ctl_elem_info_get_min(const snd_ctl_elem_info_t *info)
{
	(void)info;
	return PITCH_MIN;
}

long snd_ctl_elem_info_get_max(const snd_ctl_elem_info_t *info)
{
	(void)info;
	return PITCH_MAX;
}

int snd_ctl_elem_write(snd_ctl_t *ctl, snd_ctl_elem_value_t *value)
{
	(void)ctl;
	long v = snd_ctl_elem_value_get_integer(value, 0);
	struct timespec ts = {0, WRITE_MS * 1000000L};
	nanosleep(&ts, NULL);
	pthread_mutex_lock(&lock);
	writes++;
	last = v;
	on_caller += gettid() == caller;
	pthread_mutex_unlock(&lock);
	return 0;
}

// ---- the cases ----------------------------------------------------------------

static void check(const char *what, int ok, const char *detail)
{
	printf("[%s] %s: %s\n", ok ? "PASS" : "FAIL", what, detail);
	if (!ok) {
		failures++;
	}
}

static double now_ms(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return ts.tv_sec * 1e3 + ts.tv_nsec / 1e6;
}

static void sleep_ms(long ms)
{
	struct timespec ts = {ms / 1000, (ms % 1000) * 1000000L};
	nanosleep(&ts, NULL);
}

static void counts(unsigned *n, long *v, unsigned *own)
{
	pthread_mutex_lock(&lock);
	*n = writes;
	*v = last;
	*own = on_caller;
	pthread_mutex_unlock(&lock);
}

// One pitch control through its set_pitch and close, the source's or the sink's.
static void pitch_case(const char *name, void *obj, int (*set)(void *, long), void (*close_fn)(void *), long lo,
		       long hi)
{
	char d[160];
	pthread_mutex_lock(&lock);
	writes = 0;
	last = 0;
	on_caller = 0;
	caller = gettid();
	pthread_mutex_unlock(&lock);

	snprintf(d, sizeof d, "%ld..%ld", lo, hi);
	check("the control's range read", lo == PITCH_MIN && hi == PITCH_MAX, d);

	double t0 = now_ms();
	int rc = set(obj, 999990);
	double took = now_ms() - t0;
	snprintf(d, sizeof d, "%s: set_pitch took %.3f ms (rc %d), the control's write %d ms", name, took, rc, WRITE_MS);
	check("set_pitch returns before the control is written", rc == 0 && took < WRITE_MS / 3.0, d);

	// two more while that write is under way
	set(obj, 999980);
	set(obj, 999970);
	sleep_ms(4 * WRITE_MS + 100);
	unsigned n, own;
	long v;
	counts(&n, &v, &own);
	snprintf(d, sizeof d, "%s: %u writes, %u of them on the thread that set the pitch", name, n, own);
	check("the control is written, off the thread that set the pitch", n > 0 && own == 0, d);
	snprintf(d, sizeof d, "%s: the control holds %ld after %u writes (999970 last set)", name, v, n);
	check("the latest value set is the one written", v == 999970, d);

	// the last one while a write is under way, then close at once
	set(obj, 999960);
	sleep_ms(WRITE_MS / 3);
	set(obj, 1000000);
	close_fn(obj);
	counts(&n, &v, &own);
	snprintf(d, sizeof d, "%s: the control holds %ld once closed (1000000 set just before, during a write)", name, v);
	check("a value set just before close is written by then", v == 1000000, d);
}

static int src_set(void *o, long p)
{
	struct audio_src *s = o;
	return s->set_pitch(s, p);
}

static void src_close(void *o)
{
	struct audio_src *s = o;
	s->close(s);
}

static int snk_set(void *o, long p)
{
	struct audio_sink *s = o;
	return s->set_pitch(s, p);
}

static void snk_close(void *o)
{
	struct audio_sink *s = o;
	s->close(s);
}

// The PCM can enter XRUN between delay() and a deliberate backoff stop.
// A stop must account for that once, before prepare() clears the state.
static int forced_state = -1;
extern snd_pcm_state_t __real_snd_pcm_state(snd_pcm_t *pcm);
extern int __real_snd_pcm_prepare(snd_pcm_t *pcm);
snd_pcm_state_t __wrap_snd_pcm_state(snd_pcm_t *pcm)
{
    return forced_state < 0 ? __real_snd_pcm_state(pcm) : (snd_pcm_state_t)forced_state;
}
int __wrap_snd_pcm_prepare(snd_pcm_t *pcm)
{
    if (forced_state >= 0) forced_state = SND_PCM_STATE_PREPARED;
    return __real_snd_pcm_prepare(pcm);
}
static void stop_case(struct audio_sink *snk)
{
    forced_state = SND_PCM_STATE_RUNNING;
    snk->stop(snk);
    check("intentional stop of a running PCM: no underrun", snk->underruns == 0, "");
    forced_state = SND_PCM_STATE_XRUN;
    snk->stop(snk);
    check("real XRUN before backoff: counted", snk->underruns == 1, "");
    snk->stop(snk);
    check("repeated stop: the same XRUN is not counted twice", snk->underruns == 1, "");
    forced_state = SND_PCM_STATE_SUSPENDED;
    snk->stop(snk);
    check("suspended PCM before backoff: counted as the write path does", snk->underruns == 2, "");
    forced_state = -1;
}

// the talker's loop sets the pitch, with every system call of its thread trapped
#define POLL_MS 50u
static void *quiet_set(void *arg)
{
	struct audio_src *s = arg;
	trap_syscalls(NULL, 0);
	trap_calls = 0;
	for (long p = 999900; p <= 999990; ++p) {
		s->set_pitch(s, p);
	}
	static unsigned n;
	n = trap_calls;
	return &n;
}

static void polled_case(void)
{
	char d[160];
	struct audio_src *s = audio_alsa_open("null", "fake", 24, 48000, POLL_MS);
	if (s == NULL) {
		check("the source opens with pitch_poll_ms", 0, "");
		return;
	}
	pthread_mutex_lock(&lock);
	writes = 0;
	pthread_mutex_unlock(&lock);
	pthread_t t;
	void *calls = NULL;
	if (pthread_create(&t, NULL, quiet_set, s) != 0 || pthread_join(t, &calls) != 0) {
		check("the thread that sets the pitch", 0, "");
		return;
	}
	snprintf(d, sizeof d, "91 values set with %u system calls", *(unsigned *)calls);
	check("pitch_poll_ms: set_pitch makes no system call", *(unsigned *)calls == 0, d);
	sleep_ms(POLL_MS + 2 * WRITE_MS + 100);
	unsigned n, own;
	long v;
	counts(&n, &v, &own);
	snprintf(d, sizeof d, "the control holds %ld after %u writes (999990 last set)", v, n);
	check("pitch_poll_ms: the writer finds the latest value by itself", v == 999990 && n >= 1, d);
	double t0 = now_ms();
	s->close(s);
	snprintf(d, sizeof d, "%.1f ms", now_ms() - t0);
	check("pitch_poll_ms: an idle writer ends at once", now_ms() - t0 < POLL_MS / 2.0, d);
}

int main(void)
{
	struct audio_src *src = audio_alsa_open("null", "fake", 24, 48000, 0);
	struct audio_sink *snk = audio_alsa_sink_open("null", "fake", 24, 48000);
	if (src == NULL || snk == NULL) {
		fprintf(stderr, "test_audio_alsa: alsa-lib's null PCM did not open\n");
		return 2;
	}
	stop_case(snk);
	pitch_case("Capture Pitch 1000000", src, src_set, src_close, src->pitch_min, src->pitch_max);
	struct audio_src *polled = audio_alsa_open("null", "fake", 24, 48000, POLL_MS);
	if (polled != NULL) {
		pitch_case("Capture Pitch 1000000, pitch_poll_ms", polled, src_set, src_close, polled->pitch_min,
			   polled->pitch_max);
	}
	polled_case();
	pitch_case("Playback Pitch 1000000", snk, snk_set, snk_close, snk->pitch_min, snk->pitch_max);
	printf("test_audio_alsa: %s\n", failures == 0 ? "PASS" : "FAIL");
	return failures == 0 ? 0 : 1;
}
