// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// identify.c - the USER button's Identify (IDENTIFY.md): a worker thread on
// CPU 0, SCHED_OTHER, reads the board's identify key (-b: pb2-identify or
// tps65219-pwrbutton, identify_source_find; none with -B none) and drives one LED;
// the control loop alone toggles CONTROL_IDENTIFY (identify_service), and the
// AECP core notifies every registered controller (IEEE 1722.1-2021 7.3.4,
// 7.5.2; Milan v1.2 5.3.12, 5.4.5.2). The LED blinks at five times the
// heartbeat's idle rate while IDENTIFY is on, and gets its trigger back after.

#define _GNU_SOURCE
#include "identify.h"

#include <errno.h>
#include <fcntl.h>
#include <glob.h>
#include <limits.h>
#include <poll.h>
#include <pthread.h>
#include <sched.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <syslog.h>
#include <time.h>
#include <unistd.h>

#include "aecp.h"
#include "thread_end.h"

// The heartbeat trigger's idle period (ledtrig-heartbeat.c: 300 + 6720 / 7 =
// 1260 ms) over five, in equal halves: 126 ms on, 126 ms off
#define BLINK_HALF_MS "126"
#define RETRY_MS 1000u                  // a missing input or a failed LED write is tried again after this
#define POLL_MS 10                      // the worker's longest wait for a key event

static pthread_t worker;
static struct thread_end worker_end;    // the worker has ended (identify_stop_within)
static bool started;
static const char *input_path;          // -B: "auto", an evdev path (a glob pattern), or "none": no key
static const struct identify_source *source; // -b: the evdev device's name and its key
static const char *led_path;            // -I: "auto" or an LED's sysfs directory
static atomic_bool stopping;
static atomic_bool desired;             // the control loop's IDENTIFY, for the worker's LED
static atomic_uint presses;             // the worker's presses the control loop has not toggled yet

static uint64_t now_ms(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return (uint64_t)t.tv_sec * 1000u + (uint64_t)t.tv_nsec / 1000000u;
}

// Read dir/name's first line into buf (write_it false), or write buf to it.
// Return 0 on success or -1 on failure. System calls preserve errno;
// path truncation and short writes leave errno unspecified.
static int attribute(const char *dir, const char *name, char *buf, size_t size, bool write_it)
{
	char path[PATH_MAX];
	if (snprintf(path, sizeof path, "%s/%s", dir, name) >= (int)sizeof path) {
		return -1;
	}
	int fd = open(path, (write_it ? O_WRONLY | O_TRUNC : O_RDONLY) | O_CLOEXEC);
	if (fd < 0) {
		return -1;
	}
	ssize_t n = write_it ? write(fd, buf, strlen(buf)) : read(fd, buf, size - 1);
	int saved = errno;
	close(fd);
	errno = saved;
	if (n < 0 || (write_it && (size_t)n != strlen(buf))) {
		return -1;
	}
	if (!write_it) {
		buf[n] = 0;
		buf[strcspn(buf, "\n")] = 0;
	}
	return 0;
}

static int put(const char *dir, const char *name, const char *s)
{
	return attribute(dir, name, (char *)s, 0, true);
}

// The LED's settings from before the blink, to give back
struct led_state {
	char path[PATH_MAX];
	char trigger[128];
	char brightness[32];
	char on[32];                    // the timer trigger's delay_on and delay_off
	char off[32];
	char invert[32];                // the heartbeat trigger's invert
	bool saved;
};

// The LED: led_path, or with "auto" the one of device-tree node leds/led-3
// (schematic LED3), whatever number sysfs gave it
static int led_find(struct led_state *l)
{
	if (strcmp(led_path, "auto") != 0) {
		if (strlen(led_path) >= sizeof l->path) {
			return -1;
		}
		strcpy(l->path, led_path);
		return 0;
	}
	glob_t g = {0};
	int result = -1;
	char target[PATH_MAX];
	bool have_target = realpath("/sys/firmware/devicetree/base/leds/led-3", target) != NULL;
	if (glob("/sys/class/leds/*", 0, NULL, &g) == 0) {
		for (size_t k = 0; k < g.gl_pathc; ++k) {
			char node[PATH_MAX];
			char resolved[PATH_MAX];
			const char *name = strrchr(g.gl_pathv[k], '/') + 1;
			bool match = strcmp(name, "kl:identify") == 0;
			if (!match && have_target &&
			    snprintf(node, sizeof node, "%s/of_node", g.gl_pathv[k]) < (int)sizeof node) {
				match = realpath(node, resolved) != NULL && strcmp(resolved, target) == 0;
			}
			if (match) {
				snprintf(l->path, sizeof l->path, "%s", g.gl_pathv[k]);
				result = 0;
				break;
			}
		}
	}
	globfree(&g);
	if (result != 0) {
		errno = ENOENT;
	}
	return result;
}

// Give the LED back the trigger and settings it had before the blink
static int led_restore(struct led_state *l)
{
	if (!l->saved) {
		return 0;
	}
	if (put(l->path, "trigger", l->trigger) != 0) {
		return -1;
	}
	if (strcmp(l->trigger, "none") == 0 && put(l->path, "brightness", l->brightness) != 0) {
		return -1;
	}
	if (strcmp(l->trigger, "timer") == 0 &&
	    (put(l->path, "delay_on", l->on) != 0 || put(l->path, "delay_off", l->off) != 0)) {
		return -1;
	}
	if (l->invert[0] != 0 && put(l->path, "invert", l->invert) != 0) {
		return -1;
	}
	l->saved = false;
	return 0;
}

// Save the LED's trigger and settings, then blink it
static int led_on(struct led_state *l)
{
	char triggers[4096];
	if (attribute(l->path, "trigger", triggers, sizeof triggers, false) != 0) {
		return -1;
	}
	// the trigger in use is the bracketed one: "none [heartbeat] timer"
	char *start = strchr(triggers, '[');
	char *end = strchr(triggers, ']');
	if (start == NULL || end == NULL || end <= start || (size_t)(end - start) >= sizeof l->trigger) {
		return -1;
	}
	*end = 0;
	strcpy(l->trigger, start + 1);
	if (attribute(l->path, "brightness", l->brightness, sizeof l->brightness, false) != 0) {
		return -1;
	}
	l->invert[0] = 0;
	if (strcmp(l->trigger, "timer") == 0 &&
	    (attribute(l->path, "delay_on", l->on, sizeof l->on, false) != 0 ||
	     attribute(l->path, "delay_off", l->off, sizeof l->off, false) != 0)) {
		return -1;
	}
	if (strcmp(l->trigger, "heartbeat") == 0 &&
	    attribute(l->path, "invert", l->invert, sizeof l->invert, false) != 0) {
		return -1;
	}
	l->saved = true;
	if (put(l->path, "trigger", "timer") != 0 || put(l->path, "delay_on", BLINK_HALF_MS) != 0 ||
	    put(l->path, "delay_off", BLINK_HALF_MS) != 0) {
		return -1;
	}
	return 0;
}

// Take the key's state now as both its raw and its stable state: a key held
// at the open or at a resync is no new press
static bool key_state(int fd, struct identify_button *b)
{
	unsigned char keys[(KEY_MAX + 8) / 8] = {0};
	if (ioctl(fd, EVIOCGKEY(sizeof keys), keys) < 0) {
		return false;
	}
	b->raw = (keys[b->code / 8] & (1u << (b->code % 8))) != 0;
	b->stable = b->raw;
	b->since = now_ms();
	b->dropping = false;
	return true;
}

// The source's evdev device among input_path's matches, its records
// stamped on CLOCK_MONOTONIC; -1 for none
static int input_open(struct identify_button *b)
{
	glob_t g = {0};
	int fd = -1;
	const char *pattern = strcmp(input_path, "auto") == 0 ? "/dev/input/event*" : input_path;
	if (glob(pattern, 0, NULL, &g) == 0) {
		for (size_t k = 0; k < g.gl_pathc; ++k) {
			fd = open(g.gl_pathv[k], O_RDONLY | O_NONBLOCK | O_CLOEXEC);
			if (fd < 0) {
				continue;
			}
			char name[128] = {0};
			int clock_id = CLOCK_MONOTONIC;
			if (ioctl(fd, EVIOCGNAME(sizeof name), name) >= 0 && strcmp(name, source->name) == 0 &&
			    ioctl(fd, EVIOCSCLOCKID, &clock_id) == 0 && key_state(fd, b)) {
				break;
			}
			close(fd);
			fd = -1;
		}
	}
	globfree(&g);
	return fd;
}

static void *run(void *unused)
{
	(void)unused;
	pthread_setname_np(pthread_self(), "milan-identify");
	struct identify_button button = {.code = source->code};
	struct led_state led = {0};
	int fd = -1;
	uint64_t retry_input = 0;
	uint64_t retry_led = 0;
	bool lit = false;
	bool missing = false;
	bool led_error = false;
	char trigger[4096];
	bool have_led = led_find(&led) == 0 &&
		attribute(led.path, "trigger", trigger, sizeof trigger, false) == 0;
	if (!have_led) {
		syslog(LOG_ERR, "identify: LED3 unavailable (%s; expected kl:identify or DT /leds/led-3): %s",
		       led_path, strerror(errno));
	}

	while (!atomic_load(&stopping)) {
		uint64_t now = now_ms();
		if (fd < 0 && now >= retry_input && strcmp(input_path, "none") != 0) {
			fd = input_open(&button);
			retry_input = now + RETRY_MS;
			if (fd < 0 && !missing) {
				syslog(LOG_WARNING, "identify: waiting for %s evdev device", source->name);
			}
			if (fd >= 0) {
				syslog(LOG_INFO, "identify: %s evdev reader on CPU 0, SCHED_OTHER", source->name);
			}
			missing = fd < 0;
		}

		bool want = atomic_load(&desired);
		if (have_led && (want != lit || (!want && led.saved)) && now >= retry_led) {
			int rc = led_restore(&led);
			if (rc == 0 && want) {
				rc = led_on(&led);
			}
			if (rc == 0) {
				lit = want;
				led_error = false;
			} else {
				if (!led_error) {
					syslog(LOG_ERR, "identify: LED3 update failed (%s), retrying silently: %s", led.path, strerror(errno));
					led_error = true;
				}
				retry_led = now + RETRY_MS;
			}
		}

		struct pollfd p = {.fd = fd, .events = POLLIN};
		int rc = poll(&p, 1, POLL_MS);
		if (rc > 0 && (p.revents & (POLLERR | POLLHUP | POLLNVAL)) != 0) {
			close(fd);
			fd = -1;
			button.dropping = true;
		} else if (rc > 0 && (p.revents & POLLIN) != 0) {
			struct input_event e[32];
			ssize_t n = read(fd, e, sizeof e);
			if (n <= 0 || n % (ssize_t)sizeof e[0] != 0) {
				if (n < 0 && (errno == EAGAIN || errno == EINTR)) {
					continue;
				}
				close(fd);
				fd = -1;
				button.dropping = true;
			} else {
				for (size_t k = 0; k < (size_t)n / sizeof e[0]; ++k) {
					if (button.dropping && e[k].type == EV_SYN && e[k].code == SYN_REPORT) {
						// after SYN_DROPPED: the key's state now, and the
						// records still queued from before it dropped
						if (!key_state(fd, &button)) {
							close(fd);
							fd = -1;
						}
						break;
					}
					// the kernel's stamps, not the read's time: a press and
					// its release read late in one batch still count once
					uint64_t at = (uint64_t)e[k].time.tv_sec * 1000u + (uint64_t)e[k].time.tv_usec / 1000u;
					if (!(e[k].type == EV_SYN && e[k].code == SYN_DROPPED) && identify_button_tick(&button, at)) {
						atomic_fetch_add(&presses, 1);
					}
					identify_button_event(&button, &e[k], at);
				}
			}
		}
		if (fd >= 0 && identify_button_tick(&button, now_ms())) {
			atomic_fetch_add(&presses, 1);
		}
	}

	if (fd >= 0) {
		close(fd);
	}
	if (led_restore(&led) != 0) {
		syslog(LOG_ERR, "identify: LED restore failed: %s", strerror(errno));
	}
	thread_end_mark(&worker_end);
	return NULL;
}

int identify_start(const char *input, const struct identify_source *src, const char *led)
{
	if (src == NULL) {
		errno = EINVAL;
		return -1;
	}
	input_path = input;
	source = src;
	led_path = led;

	// CPU 0 and SCHED_OTHER whatever the creating thread runs at: the worker
	// never runs beside the audio threads, and fails to start rather than
	// run elsewhere
	pthread_attr_t attr;
	pthread_attr_init(&attr);
	cpu_set_t cpus;
	CPU_ZERO(&cpus);
	CPU_SET(0, &cpus);
	struct sched_param normal = {.sched_priority = 0};
	int rc = pthread_attr_setaffinity_np(&attr, sizeof cpus, &cpus);
	if (rc == 0) {
		rc = pthread_attr_setschedpolicy(&attr, SCHED_OTHER);
	}
	if (rc == 0) {
		rc = pthread_attr_setschedparam(&attr, &normal);
	}
	if (rc == 0) {
		rc = pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED);
	}
	bool end_made = false;
	if (rc == 0) {
		rc = thread_end_init(&worker_end);
		end_made = rc == 0;
	}
	if (rc == 0) {
		rc = pthread_create(&worker, &attr, run, NULL);
	}
	pthread_attr_destroy(&attr);
	if (rc != 0 && end_made) {
		pthread_cond_destroy(&worker_end.cv);
		pthread_mutex_destroy(&worker_end.mu);
	}
	if (rc != 0) {
		errno = rc;
		return -1;
	}
	started = true;
	return 0;
}

void identify_service(struct aecp *a, uint16_t index)
{
	if (!started) {
		return;
	}
	// a press the AECP core cannot take now (busy) waits for the next turn
	if (atomic_load(&presses) != 0 && aecp_identify_toggle(a, index)) {
		atomic_fetch_sub(&presses, 1);
	}
	atomic_store(&desired, a->identify != 0);
}

void identify_request_stop(void)
{
	atomic_store(&stopping, true);
}

int identify_stop_within(unsigned budget_ms)
{
	if (!started) {
		return 0;
	}
	atomic_store(&stopping, true);
	started = false;
	return thread_join_within(worker, &worker_end, budget_ms);
}

void identify_stop(void)
{
	(void)identify_stop_within(THREAD_END_FOREVER);
}
