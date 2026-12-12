// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_alsa_port.c - the ALSA glue's policy (alsa_port.h) on alsa-lib's "null"
// PCM, with the calls that report xruns and suspends replaced by ones that
// inject them on demand (-Wl,--wrap) and count the recovery calls:
//
//   - a capture port starts at open; a playback port only on alsa_port_start,
//     never twice while it runs;
//   - an xrun met by avail, read or write is recovered (prepare; a capture
//     port started again), counted, and reported once as -EPIPE;
//   - a suspend is resumed when the driver can, else prepared;
//   - a playback port not running reports the buffer asked less its room as
//     its delay, a capture port 0;
//   - stop counts an xrun still pending, not a prepared PCM;
//   - a PCM that does not open names the step.

#include <alsa/asoundlib.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>

#include "alsa_port.h"

static int failures;

static void check(const char *what, int ok)
{
	printf("[%s] %s\n", ok ? "PASS" : "FAIL", what);
	failures += !ok;
}

static long inject;                     // the next avail/read/write returns this, when nonzero
static int resume_rc = -ENOSYS;
static snd_pcm_state_t state_forced;
static int state_force;
static long room_forced = -1;
static unsigned starts, prepares, resumes;

snd_pcm_sframes_t __real_snd_pcm_avail(snd_pcm_t *pcm);
snd_pcm_sframes_t __real_snd_pcm_readi(snd_pcm_t *pcm, void *buf, snd_pcm_uframes_t n);
snd_pcm_sframes_t __real_snd_pcm_writei(snd_pcm_t *pcm, const void *buf, snd_pcm_uframes_t n);
int __real_snd_pcm_start(snd_pcm_t *pcm);
int __real_snd_pcm_prepare(snd_pcm_t *pcm);
snd_pcm_state_t __real_snd_pcm_state(snd_pcm_t *pcm);

static long take(void)
{
	long n = inject;
	inject = 0;
	return n;
}

snd_pcm_sframes_t __wrap_snd_pcm_avail(snd_pcm_t *pcm)
{
	long n = take();
	if (n != 0) {
		return n;
	}
	return room_forced >= 0 ? room_forced : __real_snd_pcm_avail(pcm);
}

snd_pcm_sframes_t __wrap_snd_pcm_readi(snd_pcm_t *pcm, void *buf, snd_pcm_uframes_t n)
{
	long e = take();
	return e != 0 ? e : __real_snd_pcm_readi(pcm, buf, n);
}

snd_pcm_sframes_t __wrap_snd_pcm_writei(snd_pcm_t *pcm, const void *buf, snd_pcm_uframes_t n)
{
	long e = take();
	return e != 0 ? e : __real_snd_pcm_writei(pcm, buf, n);
}

int __wrap_snd_pcm_start(snd_pcm_t *pcm)
{
	starts++;
	return __real_snd_pcm_start(pcm);
}

int __wrap_snd_pcm_prepare(snd_pcm_t *pcm)
{
	prepares++;
	return __real_snd_pcm_prepare(pcm);
}

int __wrap_snd_pcm_resume(snd_pcm_t *pcm)
{
	(void)pcm;
	resumes++;
	return resume_rc;
}

snd_pcm_state_t __wrap_snd_pcm_state(snd_pcm_t *pcm)
{
	return state_force ? state_forced : __real_snd_pcm_state(pcm);
}

static void zero(void)
{
	starts = prepares = resumes = 0;
}

static void capture_cases(void)
{
	struct alsa_port_cfg cfg = {"null", ALSA_CAPTURE, 2, 48000, 48, 1024};
	struct alsa_port *p;
	const char *what;
	zero();
	check("capture opens on the null PCM", alsa_port_open(&p, &cfg, &what) == 0 && p != NULL);
	if (p == NULL) {
		return;
	}
	check("capture: started at open", starts == 1);
	check("capture: running", alsa_port_running(p));

	zero();
	inject = -EPIPE;
	check("capture xrun in avail: -EPIPE", alsa_port_avail(p) == -EPIPE);
	check("  prepared and started again, counted", prepares == 1 && starts == 1 && alsa_port_xruns(p) == 1);
	check("  the next avail is no error", alsa_port_avail(p) >= 0);

	int32_t buf[2 * 48];
	zero();
	inject = -ESTRPIPE;
	resume_rc = 0;
	check("capture suspend in read, driver resumes: -EPIPE", alsa_port_read(p, buf, 48) == -EPIPE);
	check("  resumed, not prepared", resumes == 1 && prepares == 0 && starts == 0 && alsa_port_xruns(p) == 2);

	zero();
	inject = -ESTRPIPE;
	resume_rc = -ENOSYS;
	check("capture suspend, no resume: -EPIPE", alsa_port_read(p, buf, 48) == -EPIPE);
	check("  resume tried, then prepared and started", resumes == 1 && prepares == 1 && starts == 1);

	inject = -EAGAIN;
	check("no frames is not an xrun", alsa_port_read(p, buf, 48) == -EAGAIN && alsa_port_xruns(p) == 3);
	check("capture delay: never negative", alsa_port_delay(p) >= 0);
	alsa_port_close(p);
}

static void playback_cases(void)
{
	struct alsa_port_cfg cfg = {"null", ALSA_PLAYBACK, 2, 48000, 48, 2048};
	struct alsa_port *p;
	const char *what;
	zero();
	check("playback opens on the null PCM", alsa_port_open(&p, &cfg, &what) == 0 && p != NULL);
	if (p == NULL) {
		return;
	}
	check("playback: not started at open", starts == 0 && !alsa_port_running(p));
	int32_t buf[2 * 64] = {0};
	check("playback: written frames do not start it", alsa_port_write(p, buf, 64) == 64 && !alsa_port_running(p));

	room_forced = 512;
	check("playback not running: delay = asked buffer - room", alsa_port_delay(p) == 2048 - 512);
	room_forced = -1;

	zero();
	check("alsa_port_start starts it", alsa_port_start(p) == 0 && starts == 1 && alsa_port_running(p));
	check("and not twice", alsa_port_start(p) == 0 && starts == 1);

	zero();
	inject = -EPIPE;
	check("playback underrun in write: -EPIPE", alsa_port_write(p, buf, 64) == -EPIPE);
	check("  prepared, not started again, counted", prepares == 1 && starts == 0 && alsa_port_xruns(p) == 1);

	state_force = 1;
	state_forced = SND_PCM_STATE_XRUN;
	alsa_port_stop(p);
	check("stop with an xrun pending counts it", alsa_port_xruns(p) == 2);
	state_forced = SND_PCM_STATE_PREPARED;
	alsa_port_stop(p);
	check("stop of a prepared PCM counts none", alsa_port_xruns(p) == 2);
	state_force = 0;
	alsa_port_close(p);
}

int main(void)
{
	capture_cases();
	playback_cases();
	struct alsa_port_cfg bad = {"milan-no-such-pcm", ALSA_CAPTURE, 2, 48000, 48, 1024};
	struct alsa_port *p = (struct alsa_port *)&bad;
	const char *what = "";
	int rc = alsa_port_open(&p, &bad, &what);
	check("a PCM that does not exist: an error, the step named, no port", rc < 0 && p == NULL && strcmp(what, "open") == 0);
	printf("test_alsa_port: %s\n", failures ? "FAIL" : "all passed");
	return failures ? 1 : 0;
}
