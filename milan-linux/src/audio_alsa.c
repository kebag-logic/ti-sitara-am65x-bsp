// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// audio_alsa.c - the UAC2 gadget's capture PCM (see audio_src.h).
//
// f_uac2 moves the PCM's hardware pointer at every completed USB request, so
// snd_pcm_avail() seen every 125 us shows each packet as it lands, whatever the
// ALSA period. The PCM is non-blocking and started at once: while the host
// sends nothing, it simply has nothing available.
//
// Each pitch control is written by a thread of its own. The talker and the
// playout set their pitch from their real-time loops, and writing an ALSA
// control takes the card's controls_rwsem for writing (sound/core/control.c,
// snd_ctl_elem_write). On PREEMPT_RT a writer waits for every reader to leave
// a rw_semaphore, and readers are not boosted (kernel/locking/rwbase_rt.c), so
// any ordinary process reading one of the card's controls, an amixer or
// alsactl run, would hold a SCHED_FIFO thread off its slots for as long as
// that process is off its CPU. set_pitch only posts the value: an atomic store
// and an eventfd write, whose lock the writer thread holds only to take the
// count, under priority inheritance. The writer, an ordinary thread on the
// housekeeping CPUs, writes the latest value posted.

#define _GNU_SOURCE
#include <alsa/asoundlib.h>
#include <errno.h>
#include <limits.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdlib.h>
#include <sys/eventfd.h>
#include <unistd.h>

#include "audio_src.h"

#define BUFFER_FRAMES 1024u
#define PERIOD_FRAMES 48u
#define PITCH_STACK (64u * 1024u)       // the writer's stack, locked whole under mlockall()
#define NO_PITCH LONG_MIN               // none posted, or none written yet

// A pitch control and the thread that writes it.
struct pitch_ctl {
	snd_ctl_t *ctl;
	snd_ctl_elem_value_t *value;
	_Atomic long want;              // the latest value posted
	_Atomic bool stop;
	int efd;                        // each post counts one; the writer waits on it
	pthread_t writer;
	bool running;
	long min, max;
};

static void *pitch_writer(void *arg)
{
	struct pitch_ctl *p = arg;
	(void)pthread_setname_np(pthread_self(), "milan-pitch");
	long written = NO_PITCH;
	for (;;) {
		// the stop before the value: a value posted before the stop is written before the thread ends
		bool stop = atomic_load(&p->stop);
		long want = atomic_load(&p->want);
		if (want != written) {
			snd_ctl_elem_value_set_integer(p->value, 0, want);
			(void)snd_ctl_elem_write(p->ctl, p->value);
			written = want;
			continue;
		}
		if (stop) {
			return NULL;
		}
		// asleep until the next post: only that one came counts, not how many
		eventfd_t posts;
		(void)eventfd_read(p->efd, &posts);
	}
}

// No control yet: what pitch_close() may be given whether pitch_open() ran or not.
static void pitch_init(struct pitch_ctl *p)
{
	p->ctl = NULL;
	p->value = NULL;
	atomic_init(&p->want, NO_PITCH);
	atomic_init(&p->stop, false);
	p->efd = -1;
	p->running = false;
}

static void pitch_close(struct pitch_ctl *p)
{
	if (p->running) {
		atomic_store(&p->stop, true);
		(void)eventfd_write(p->efd, 1);
		pthread_join(p->writer, NULL);
		p->running = false;
	}
	if (p->efd >= 0) {
		close(p->efd);
	}
	if (p->ctl != NULL) {
		snd_ctl_close(p->ctl);
	}
	if (p->value != NULL) {
		snd_ctl_elem_value_free(p->value);
	}
}

// The PCM control `name` of the card `ctl`, its range, and its writer started. 0, or a negative errno.
static int pitch_open(struct pitch_ctl *p, const char *ctl, const char *name)
{
	int rc = snd_ctl_open(&p->ctl, ctl, 0);
	if (rc < 0) {
		return rc;
	}
	snd_ctl_elem_id_t *id;
	snd_ctl_elem_info_t *info;
	snd_ctl_elem_id_alloca(&id);
	snd_ctl_elem_info_alloca(&info);
	snd_ctl_elem_id_set_interface(id, SND_CTL_ELEM_IFACE_PCM);
	snd_ctl_elem_id_set_name(id, name);
	snd_ctl_elem_info_set_id(info, id);
	rc = snd_ctl_elem_info(p->ctl, info);
	if (rc < 0) {
		return rc;
	}
	p->min = snd_ctl_elem_info_get_min(info);
	p->max = snd_ctl_elem_info_get_max(info);
	rc = snd_ctl_elem_value_malloc(&p->value);
	if (rc < 0) {
		return rc;
	}
	snd_ctl_elem_value_set_id(p->value, id);
	p->efd = eventfd(0, EFD_CLOEXEC);
	if (p->efd < 0) {
		return -errno;
	}
	// an ordinary thread: the creator's policy and CPUs, milan-mediad's main thread's
	pthread_attr_t attr;
	pthread_attr_init(&attr);
	pthread_attr_setstacksize(&attr, PITCH_STACK);
	rc = pthread_create(&p->writer, &attr, pitch_writer, p);
	pthread_attr_destroy(&attr);
	if (rc != 0) {
		return -rc;
	}
	p->running = true;
	return 0;
}

// Post a value for the writer: never waits for it.
static int pitch_post(struct pitch_ctl *p, long pitch)
{
	if (!p->running) {
		return -ENODEV;
	}
	atomic_store(&p->want, pitch);
	return eventfd_write(p->efd, 1) == 0 ? 0 : -errno;
}

struct alsa_src {
	struct audio_src src;
	snd_pcm_t *pcm;
	struct pitch_ctl pitch;
};

static int restart(struct alsa_src *a)
{
	a->src.overruns++;
	int rc = snd_pcm_prepare(a->pcm);
	return rc < 0 ? rc : snd_pcm_start(a->pcm);
}

static long alsa_avail(struct audio_src *src)
{
	struct alsa_src *a = (struct alsa_src *)src;
	snd_pcm_sframes_t n = snd_pcm_avail(a->pcm);
	if (n == -EPIPE || n == -ESTRPIPE) {
		restart(a);
		return -1;
	}
	return n < 0 ? 0 : (long)n;
}

static long alsa_read(struct audio_src *src, int32_t *buf, unsigned frames)
{
	struct alsa_src *a = (struct alsa_src *)src;
	snd_pcm_sframes_t n = snd_pcm_readi(a->pcm, buf, frames);
	if (n == -EPIPE || n == -ESTRPIPE) {
		restart(a);
	}
	return (long)n;
}

static int alsa_set_pitch(struct audio_src *src, long pitch)
{
	struct alsa_src *a = (struct alsa_src *)src;
	return pitch_post(&a->pitch, pitch);
}

static void alsa_close(struct audio_src *src)
{
	struct alsa_src *a = (struct alsa_src *)src;
	if (a->pcm != NULL) {
		snd_pcm_close(a->pcm);
	}
	pitch_close(&a->pitch);
	free(a);
}

// "Capture Pitch 1000000": its range, and its writer.
static int open_pitch(struct alsa_src *a, const char *ctl)
{
	int rc = pitch_open(&a->pitch, ctl, "Capture Pitch 1000000");
	if (rc >= 0) {
		a->src.pitch_min = a->pitch.min;
		a->src.pitch_max = a->pitch.max;
	}
	return rc;
}

struct audio_src *audio_alsa_open(const char *pcm, const char *ctl, unsigned channels, unsigned rate)
{
	struct alsa_src *a = calloc(1, sizeof *a);
	if (a == NULL) {
		return NULL;
	}
	pitch_init(&a->pitch);
	a->src = (struct audio_src){
		.avail = alsa_avail,
		.read = alsa_read,
		.set_pitch = alsa_set_pitch,
		.close = alsa_close,
		.channels = channels,
		.pitch_min = 1000000,
		.pitch_max = 1000000,
	};
	const char *what = "open";
	int rc = snd_pcm_open(&a->pcm, pcm, SND_PCM_STREAM_CAPTURE, SND_PCM_NONBLOCK);
	if (rc >= 0) {
		what = "hw params";
		snd_pcm_hw_params_t *hw;
		snd_pcm_hw_params_alloca(&hw);
		snd_pcm_uframes_t buffer = BUFFER_FRAMES, period = PERIOD_FRAMES;
		if ((rc = snd_pcm_hw_params_any(a->pcm, hw)) >= 0 &&
		    (rc = snd_pcm_hw_params_set_access(a->pcm, hw, SND_PCM_ACCESS_RW_INTERLEAVED)) >= 0 &&
		    (rc = snd_pcm_hw_params_set_format(a->pcm, hw, SND_PCM_FORMAT_S32_LE)) >= 0 &&
		    (rc = snd_pcm_hw_params_set_channels(a->pcm, hw, channels)) >= 0 &&
		    (rc = snd_pcm_hw_params_set_rate(a->pcm, hw, rate, 0)) >= 0 &&
		    (rc = snd_pcm_hw_params_set_period_size_near(a->pcm, hw, &period, NULL)) >= 0 &&
		    (rc = snd_pcm_hw_params_set_buffer_size_near(a->pcm, hw, &buffer)) >= 0) {
			rc = snd_pcm_hw_params(a->pcm, hw);
		}
		// the size it got, not the one asked: u_audio caps it at 64 KiB
		a->src.buffer_frames = buffer;
	}
	if (rc >= 0) {
		what = "start";
		rc = snd_pcm_start(a->pcm);
	}
	if (rc >= 0 && ctl != NULL) {
		what = "Capture Pitch 1000000";
		rc = open_pitch(a, ctl);
	}
	if (rc < 0) {
		fprintf(stderr, "audio: %s: %s: %s\n", pcm, what, snd_strerror(rc));
		alsa_close(&a->src);
		return NULL;
	}
	return &a->src;
}

// ---- the sink: the gadget's playback PCM -------------------------------------

#define SINK_BUFFER_FRAMES 2048u

struct alsa_sink {
	struct audio_sink snk;
	snd_pcm_t *pcm;
	struct pitch_ctl pitch;
};

static long sink_delay(struct audio_sink *snk)
{
	struct alsa_sink *a = (struct alsa_sink *)snk;
	snd_pcm_sframes_t d = 0;
	if (snd_pcm_state(a->pcm) != SND_PCM_STATE_RUNNING) {
		return (long)(snd_pcm_avail(a->pcm) >= 0 ? (long)SINK_BUFFER_FRAMES - snd_pcm_avail(a->pcm) : 0);
	}
	if (snd_pcm_delay(a->pcm, &d) < 0) {
		return 0;
	}
	return d < 0 ? 0 : (long)d;
}

static long sink_write(struct audio_sink *snk, const int32_t *buf, unsigned frames)
{
	struct alsa_sink *a = (struct alsa_sink *)snk;
	snd_pcm_sframes_t n = snd_pcm_writei(a->pcm, buf, frames);
	if (n == -EPIPE || n == -ESTRPIPE) {
		snk->underruns++;
		snd_pcm_prepare(a->pcm);
	}
	return (long)n;
}

static int sink_start(struct audio_sink *snk)
{
	struct alsa_sink *a = (struct alsa_sink *)snk;
	return snd_pcm_state(a->pcm) == SND_PCM_STATE_RUNNING ? 0 : snd_pcm_start(a->pcm);
}

static void sink_stop(struct audio_sink *snk)
{
	struct alsa_sink *a = (struct alsa_sink *)snk;
	// Backoff can stop before the next write observes the error. Preserve
	// that real underrun before prepare clears it; a prepared PCM adds none.
	snd_pcm_state_t state = snd_pcm_state(a->pcm);
	if (state == SND_PCM_STATE_XRUN || state == SND_PCM_STATE_SUSPENDED) {
		snk->underruns++;
	}
	snd_pcm_drop(a->pcm);
	snd_pcm_prepare(a->pcm);
}

static int sink_set_pitch(struct audio_sink *snk, long pitch)
{
	struct alsa_sink *a = (struct alsa_sink *)snk;
	return pitch_post(&a->pitch, pitch);
}

static void sink_close(struct audio_sink *snk)
{
	struct alsa_sink *a = (struct alsa_sink *)snk;
	if (a->pcm != NULL) {
		snd_pcm_close(a->pcm);
	}
	pitch_close(&a->pitch);
	free(a);
}

struct audio_sink *audio_alsa_sink_open(const char *pcm, const char *ctl, unsigned channels, unsigned rate)
{
	struct alsa_sink *a = calloc(1, sizeof *a);
	if (a == NULL) {
		return NULL;
	}
	pitch_init(&a->pitch);
	a->snk = (struct audio_sink){
		.delay = sink_delay,
		.write = sink_write,
		.start = sink_start,
		.stop = sink_stop,
		.set_pitch = sink_set_pitch,
		.close = sink_close,
		.channels = channels,
		.pitch_min = 1000000,
		.pitch_max = 1000000,
	};
	const char *what = "open";
	int rc = snd_pcm_open(&a->pcm, pcm, SND_PCM_STREAM_PLAYBACK, SND_PCM_NONBLOCK);
	if (rc >= 0) {
		what = "hw params";
		snd_pcm_hw_params_t *hw;
		snd_pcm_hw_params_alloca(&hw);
		snd_pcm_uframes_t buffer = SINK_BUFFER_FRAMES, period = PERIOD_FRAMES;
		if ((rc = snd_pcm_hw_params_any(a->pcm, hw)) >= 0 &&
		    (rc = snd_pcm_hw_params_set_access(a->pcm, hw, SND_PCM_ACCESS_RW_INTERLEAVED)) >= 0 &&
		    (rc = snd_pcm_hw_params_set_format(a->pcm, hw, SND_PCM_FORMAT_S32_LE)) >= 0 &&
		    (rc = snd_pcm_hw_params_set_channels(a->pcm, hw, channels)) >= 0 &&
		    (rc = snd_pcm_hw_params_set_rate(a->pcm, hw, rate, 0)) >= 0 &&
		    (rc = snd_pcm_hw_params_set_period_size_near(a->pcm, hw, &period, NULL)) >= 0 &&
		    (rc = snd_pcm_hw_params_set_buffer_size_near(a->pcm, hw, &buffer)) >= 0) {
			rc = snd_pcm_hw_params(a->pcm, hw);
		}
	}
	if (rc >= 0) {
		// started by the listener, after it has queued the first PDU at its time
		what = "sw params";
		snd_pcm_sw_params_t *sw;
		snd_pcm_sw_params_alloca(&sw);
		if ((rc = snd_pcm_sw_params_current(a->pcm, sw)) >= 0 &&
		    (rc = snd_pcm_sw_params_set_start_threshold(a->pcm, sw, SINK_BUFFER_FRAMES * 2u)) >= 0) {
			rc = snd_pcm_sw_params(a->pcm, sw);
		}
	}
	if (rc >= 0 && ctl != NULL) {
		what = "Playback Pitch 1000000";
		rc = pitch_open(&a->pitch, ctl, "Playback Pitch 1000000");
		if (rc >= 0) {
			a->snk.pitch_min = a->pitch.min;
			a->snk.pitch_max = a->pitch.max;
		}
	}
	if (rc < 0) {
		fprintf(stderr, "audio: %s: %s: %s\n", pcm, what, snd_strerror(rc));
		sink_close(&a->snk);
		return NULL;
	}
	return &a->snk;
}
