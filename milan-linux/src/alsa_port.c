// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// alsa_port.c - see alsa_port.h.

#define _GNU_SOURCE
#include "alsa_port.h"

#include <alsa/asoundlib.h>
#include <errno.h>
#include <limits.h>
#include <poll.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <sys/eventfd.h>
#include <unistd.h>

struct alsa_port {
	snd_pcm_t *pcm;
	enum alsa_dir dir;
	unsigned long buffer;           // granted
	unsigned long asked;            // the buffer asked
	unsigned long xruns;
};

static int set_hw(snd_pcm_t *pcm, const struct alsa_port_cfg *cfg, snd_pcm_uframes_t *buffer)
{
	snd_pcm_hw_params_t *hw;
	snd_pcm_hw_params_alloca(&hw);
	snd_pcm_uframes_t period = cfg->period_frames;
	*buffer = cfg->buffer_frames;
	int rc;
	if ((rc = snd_pcm_hw_params_any(pcm, hw)) < 0 ||
	    (rc = snd_pcm_hw_params_set_access(pcm, hw, SND_PCM_ACCESS_RW_INTERLEAVED)) < 0 ||
	    (rc = snd_pcm_hw_params_set_format(pcm, hw, SND_PCM_FORMAT_S32_LE)) < 0 ||
	    (rc = snd_pcm_hw_params_set_channels(pcm, hw, cfg->channels)) < 0 ||
	    (rc = snd_pcm_hw_params_set_rate(pcm, hw, cfg->rate, 0)) < 0 ||
	    (rc = snd_pcm_hw_params_set_period_size_near(pcm, hw, &period, NULL)) < 0 ||
	    (rc = snd_pcm_hw_params_set_buffer_size_near(pcm, hw, buffer)) < 0) {
		return rc;
	}
	return snd_pcm_hw_params(pcm, hw);
}

// Playback starts only on alsa_port_start(): a threshold past the buffer.
static int set_sw_playback(snd_pcm_t *pcm, snd_pcm_uframes_t threshold)
{
	snd_pcm_sw_params_t *sw;
	snd_pcm_sw_params_alloca(&sw);
	int rc;
	if ((rc = snd_pcm_sw_params_current(pcm, sw)) < 0 ||
	    (rc = snd_pcm_sw_params_set_start_threshold(pcm, sw, threshold)) < 0) {
		return rc;
	}
	return snd_pcm_sw_params(pcm, sw);
}

int alsa_port_open(struct alsa_port **out, const struct alsa_port_cfg *cfg, const char **what)
{
	*out = NULL;
	*what = "open";
	struct alsa_port *p = calloc(1, sizeof *p);
	if (p == NULL) {
		return -ENOMEM;
	}
	p->dir = cfg->dir;
	p->asked = cfg->buffer_frames;
	snd_pcm_stream_t stream = cfg->dir == ALSA_CAPTURE ? SND_PCM_STREAM_CAPTURE : SND_PCM_STREAM_PLAYBACK;
	int rc = snd_pcm_open(&p->pcm, cfg->name, stream, SND_PCM_NONBLOCK);
	if (rc >= 0) {
		*what = "hw params";
		snd_pcm_uframes_t buffer;
		rc = set_hw(p->pcm, cfg, &buffer);
		// what it got, not what was asked: u_audio caps it at 64 KiB
		p->buffer = buffer;
	}
	if (rc >= 0 && cfg->dir == ALSA_PLAYBACK) {
		*what = "sw params";
		rc = set_sw_playback(p->pcm, (snd_pcm_uframes_t)cfg->buffer_frames * 2u);
	}
	if (rc >= 0 && cfg->dir == ALSA_CAPTURE) {
		*what = "start";
		rc = snd_pcm_start(p->pcm);
	}
	if (rc < 0) {
		alsa_port_close(p);
		return rc;
	}
	*out = p;
	return 0;
}

void alsa_port_close(struct alsa_port *p)
{
	if (p == NULL) {
		return;
	}
	if (p->pcm != NULL) {
		snd_pcm_close(p->pcm);
	}
	free(p);
}

// After an xrun or a suspend: resume if the driver can, else prepare; a
// capture port runs on at once.
static void recover(struct alsa_port *p, long err)
{
	p->xruns++;
	if (err == -ESTRPIPE && snd_pcm_resume(p->pcm) == 0) {
		return;
	}
	snd_pcm_prepare(p->pcm);
	if (p->dir == ALSA_CAPTURE) {
		snd_pcm_start(p->pcm);
	}
}

static bool is_xrun(long n)
{
	return n == -EPIPE || n == -ESTRPIPE;
}

long alsa_port_avail(struct alsa_port *p)
{
	snd_pcm_sframes_t n = snd_pcm_avail(p->pcm);
	if (is_xrun(n)) {
		recover(p, n);
		return -EPIPE;
	}
	return (long)n;
}

long alsa_port_read(struct alsa_port *p, int32_t *buf, unsigned frames)
{
	snd_pcm_sframes_t n = snd_pcm_readi(p->pcm, buf, frames);
	if (is_xrun(n)) {
		recover(p, n);
		return -EPIPE;
	}
	return (long)n;
}

long alsa_port_write(struct alsa_port *p, const int32_t *buf, unsigned frames)
{
	snd_pcm_sframes_t n = snd_pcm_writei(p->pcm, buf, frames);
	if (is_xrun(n)) {
		recover(p, n);
		return -EPIPE;
	}
	return (long)n;
}

long alsa_port_delay(struct alsa_port *p)
{
	if (!alsa_port_running(p)) {
		snd_pcm_sframes_t room = snd_pcm_avail(p->pcm);
		return p->dir == ALSA_PLAYBACK && room >= 0 ? (long)p->asked - (long)room : 0;
	}
	snd_pcm_sframes_t d = 0;
	if (snd_pcm_delay(p->pcm, &d) < 0) {
		return 0;
	}
	return d < 0 ? 0 : (long)d;
}

bool alsa_port_running(struct alsa_port *p)
{
	return snd_pcm_state(p->pcm) == SND_PCM_STATE_RUNNING;
}

int alsa_port_start(struct alsa_port *p)
{
	return alsa_port_running(p) ? 0 : snd_pcm_start(p->pcm);
}

void alsa_port_stop(struct alsa_port *p)
{
	// a stop can come before the next call meets the error: count a real xrun
	// before prepare clears it; a prepared PCM adds none
	snd_pcm_state_t state = snd_pcm_state(p->pcm);
	if (state == SND_PCM_STATE_XRUN || state == SND_PCM_STATE_SUSPENDED) {
		p->xruns++;
	}
	snd_pcm_drop(p->pcm);
	snd_pcm_prepare(p->pcm);
}

unsigned long alsa_port_buffer(const struct alsa_port *p)
{
	return p->buffer;
}

unsigned long alsa_port_xruns(const struct alsa_port *p)
{
	return p->xruns;
}

const char *alsa_port_strerror(int err)
{
	return snd_strerror(err);
}

// ---- pitch controls -------------------------------------------------------------

#define PITCH_STACK (64u * 1024u)       // the writer's stack, locked whole under mlockall()
#define NO_PITCH LONG_MIN               // none posted, or none written yet

struct alsa_pitch {
	snd_ctl_t *ctl;
	snd_ctl_elem_value_t *value;
	_Atomic long want;              // the latest value posted
	_Atomic bool stop;
	int efd;                        // the writer waits on it: each post counts one (poll_ms 0), and the close
	unsigned poll_ms;               // not 0: a post only stores; the writer looks at `want` this often
	pthread_t writer;
	bool running;
	long min, max;
};

static void *pitch_writer(void *arg)
{
	struct alsa_pitch *p = arg;
	(void)pthread_setname_np(pthread_self(), "milan-pitch");
	long written = NO_PITCH;
	for (;;) {
		// the stop before the value: a value posted before the stop is written before the thread ends
		bool stop = atomic_load(&p->stop);
		long want = atomic_load_explicit(&p->want, memory_order_acquire);
		if (want != written) {
			snd_ctl_elem_value_set_integer(p->value, 0, want);
			(void)snd_ctl_elem_write(p->ctl, p->value);
			written = want;
			continue;
		}
		if (stop) {
			return NULL;
		}
		// asleep until the next post, or the writer's own timer: only that one came counts, not how many
		struct pollfd w = {.fd = p->efd, .events = POLLIN};
		eventfd_t posts;
		if (poll(&w, 1, p->poll_ms != 0u ? (int)p->poll_ms : -1) > 0) {
			(void)eventfd_read(p->efd, &posts);
		}
	}
}

void alsa_pitch_close(struct alsa_pitch *p)
{
	if (p == NULL) {
		return;
	}
	if (p->running) {
		atomic_store(&p->stop, true);
		(void)eventfd_write(p->efd, 1);
		pthread_join(p->writer, NULL);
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
	free(p);
}

// The control's id and range, into p.
static int pitch_find(struct alsa_pitch *p, const char *name)
{
	snd_ctl_elem_id_t *id;
	snd_ctl_elem_info_t *info;
	snd_ctl_elem_id_alloca(&id);
	snd_ctl_elem_info_alloca(&info);
	snd_ctl_elem_id_set_interface(id, SND_CTL_ELEM_IFACE_PCM);
	snd_ctl_elem_id_set_name(id, name);
	snd_ctl_elem_info_set_id(info, id);
	int rc = snd_ctl_elem_info(p->ctl, info);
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
	return 0;
}

// An ordinary thread: the creator's policy and CPUs, milan-mediad's main thread's.
static int pitch_spawn(struct alsa_pitch *p)
{
	p->efd = eventfd(0, EFD_CLOEXEC);
	if (p->efd < 0) {
		return -errno;
	}
	pthread_attr_t attr;
	pthread_attr_init(&attr);
	pthread_attr_setstacksize(&attr, PITCH_STACK);
	int rc = pthread_create(&p->writer, &attr, pitch_writer, p);
	pthread_attr_destroy(&attr);
	if (rc != 0) {
		return -rc;
	}
	p->running = true;
	return 0;
}

int alsa_pitch_open(struct alsa_pitch **out, const char *ctl, const char *name, unsigned poll_ms)
{
	*out = NULL;
	struct alsa_pitch *p = calloc(1, sizeof *p);
	if (p == NULL) {
		return -ENOMEM;
	}
	atomic_init(&p->want, NO_PITCH);
	atomic_init(&p->stop, false);
	p->efd = -1;
	p->poll_ms = poll_ms;
	int rc = snd_ctl_open(&p->ctl, ctl, 0);
	if (rc >= 0) {
		rc = pitch_find(p, name);
	}
	if (rc >= 0) {
		rc = pitch_spawn(p);
	}
	if (rc < 0) {
		alsa_pitch_close(p);
		return rc;
	}
	*out = p;
	return 0;
}

int alsa_pitch_post(struct alsa_pitch *p, long pitch)
{
	if (p == NULL || !p->running) {
		return -ENODEV;
	}
	atomic_store_explicit(&p->want, pitch, memory_order_release);
	if (p->poll_ms != 0u) {
		return 0;               // no system call and no wake: the writer looks for itself
	}
	return eventfd_write(p->efd, 1) == 0 ? 0 : -errno;
}

void alsa_pitch_range(const struct alsa_pitch *p, long *min, long *max)
{
	*min = p->min;
	*max = p->max;
}
