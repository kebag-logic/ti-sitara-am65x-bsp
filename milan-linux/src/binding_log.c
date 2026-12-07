// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// binding_log.c - see binding_log.h.

#define _GNU_SOURCE
#include "diagnostics.h"
#include "binding_log.h"

#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#include "crc32.h"

#define MAGIC 0x31474C42u               // "BLG1"
#define SLOTS_PER_SINK 2u
// A record in its slot, little-endian: magic, seq, model_id, sink, len, the
// binding, then the CRC-32 (crc32.h) of the octets before it
#define AT_SEQ 4u
#define AT_MODEL 8u
#define AT_SINK 16u
#define AT_LEN 18u
#define AT_PAYLOAD 20u
#define AT_CRC (AT_PAYLOAD + BINDING_LOG_PAYLOAD)

static void put(uint8_t *p, uint64_t v, unsigned octets)
{
	for (unsigned i = 0; i < octets; ++i) {
		p[i] = (uint8_t)(v >> (8u * i));
	}
}

static uint64_t get(const uint8_t *p, unsigned octets)
{
	uint64_t v = 0;
	for (unsigned i = 0; i < octets; ++i) {
		v |= (uint64_t)p[i] << (8u * i);
	}
	return v;
}

static uint32_t crc_of(const uint8_t *slot)
{
	return crc32(slot, AT_CRC);
}

static off_t slot_at(unsigned sink, unsigned k)
{
	return (off_t)((sink * SLOTS_PER_SINK + k) * BINDING_LOG_SLOT);
}

// Slot k of sink as written, and whether it is a valid record of the model
static bool read_slot(const struct binding_log *l, unsigned sink, unsigned k, uint8_t slot[BINDING_LOG_SLOT])
{
	if (pread(l->fd, slot, BINDING_LOG_SLOT, slot_at(sink, k)) != (ssize_t)BINDING_LOG_SLOT) {
		return false;
	}
	return get(slot, 4) == MAGIC && get(slot + AT_MODEL, 8) == l->model_id && get(slot + AT_SINK, 2) == sink &&
	       get(slot + AT_LEN, 2) == BINDING_LOG_PAYLOAD && get(slot + AT_CRC, 4) == crc_of(slot);
}

// Which of sink's slots holds its newest valid record: 0 or 1, or -1 for none.
// Sequence numbers are compared modulo 2^32.
static int newest(const struct binding_log *l, unsigned sink, uint8_t slot[BINDING_LOG_SLOT])
{
	uint8_t s[SLOTS_PER_SINK][BINDING_LOG_SLOT];
	bool ok[SLOTS_PER_SINK];
	for (unsigned k = 0; k < SLOTS_PER_SINK; ++k) {
		ok[k] = read_slot(l, sink, k, s[k]);
	}
	int pick = -1;
	if (ok[0] && ok[1]) {
		pick = (int32_t)((uint32_t)get(s[1] + AT_SEQ, 4) - (uint32_t)get(s[0] + AT_SEQ, 4)) > 0 ? 1 : 0;
	} else if (ok[0] || ok[1]) {
		pick = ok[0] ? 0 : 1;
	}
	if (pick >= 0 && slot != NULL) {
		memcpy(slot, s[pick], BINDING_LOG_SLOT);
	}
	return pick;
}

// A file of exactly the log's size, every octet written and synced: no write
// to it later allocates a block or changes its size
static int make_file(int fd, size_t bytes)
{
	static const uint8_t zeros[BINDING_LOG_SLOT];
	if (ftruncate(fd, 0) != 0) {
		return -errno;
	}
	for (size_t at = 0; at < bytes; at += sizeof zeros) {
		if (pwrite(fd, zeros, sizeof zeros, (off_t)at) != (ssize_t)sizeof zeros) {
			return -EIO;
		}
	}
	return fsync(fd) != 0 ? -errno : 0;
}

int binding_log_open(struct binding_log *l, const char *path, uint64_t model_id, unsigned n_sinks)
{
	memset(l, 0, sizeof *l);
	l->diagnostics = diagnostics_requested();
	l->fd = -1;
	l->model_id = model_id;
	l->n_sinks = n_sinks;
	pthread_mutexattr_t ma;
	pthread_mutexattr_init(&ma);
	pthread_mutexattr_setprotocol(&ma, PTHREAD_PRIO_INHERIT);
	pthread_mutex_init(&l->mu, &ma);
	pthread_mutexattr_destroy(&ma);
	pthread_condattr_t ca;
	pthread_condattr_init(&ca);
	pthread_condattr_setclock(&ca, CLOCK_MONOTONIC);
	pthread_cond_init(&l->cv, &ca);
	pthread_condattr_destroy(&ca);
	if (n_sinks > BINDING_LOG_MAX_SINKS) {
		return -EINVAL;
	}
	if (path == NULL) {
		return 0;
	}
	int fd = open(path, O_RDWR | O_CREAT | O_CLOEXEC, 0600);
	if (fd < 0) {
		return -errno;
	}
	size_t bytes = (size_t)n_sinks * SLOTS_PER_SINK * BINDING_LOG_SLOT;
	struct stat st;
	if (fstat(fd, &st) != 0 || (size_t)st.st_size != bytes) {
		int rc = make_file(fd, bytes);
		if (rc != 0) {
			close(fd);
			return rc;
		}
	}
	l->fd = fd;
	for (unsigned sink = 0; sink < n_sinks; ++sink) {
		uint8_t slot[BINDING_LOG_SLOT];
		l->durable_slot[sink] = newest(l, sink, slot);
		uint32_t seq = l->durable_slot[sink] >= 0 ? (uint32_t)get(slot + AT_SEQ, 4) : 0u;
		l->seq = (int32_t)(seq - l->seq) > 0 ? seq : l->seq;
	}
	return 0;
}

int binding_log_close_within(struct binding_log *l, unsigned budget_ms)
{
	if (l->started) {
		pthread_mutex_lock(&l->mu);
		l->stop = true;
		pthread_cond_signal(&l->cv);
		pthread_mutex_unlock(&l->mu);
		l->started = false;
		if (thread_join_within(l->writer, &l->writer_end, budget_ms) != 0) {
			return -ETIMEDOUT;     // the file, the lock and the condition stay the writer's
		}
	}
	if (l->fd >= 0) {
		close(l->fd);
	}
	l->fd = -1;
	pthread_cond_destroy(&l->cv);
	pthread_mutex_destroy(&l->mu);
	return 0;
}

void binding_log_close(struct binding_log *l)
{
	(void)binding_log_close_within(l, THREAD_END_FOREVER);
}

static int64_t now_ns(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (int64_t)ts.tv_sec * 1000000000 + ts.tv_nsec;
}

static int stage(struct binding_log *l, unsigned sink, const uint8_t payload[BINDING_LOG_PAYLOAD])
{
	if (l->fd < 0) {
		return 0;
	}
	if (sink >= l->n_sinks) {
		return -EINVAL;
	}
	// over the older slot, or the empty one: the newest stays as it is
	int keep = l->durable_slot[sink];
	unsigned k = keep == 0 ? 1u : 0u;
	uint8_t slot[BINDING_LOG_SLOT];
	memset(slot, 0, sizeof slot);
	uint32_t seq = l->seq + 1u;
	put(slot, MAGIC, 4);
	put(slot + AT_SEQ, seq, 4);
	put(slot + AT_MODEL, l->model_id, 8);
	put(slot + AT_SINK, sink, 2);
	put(slot + AT_LEN, BINDING_LOG_PAYLOAD, 2);
	memcpy(slot + AT_PAYLOAD, payload, BINDING_LOG_PAYLOAD);
	put(slot + AT_CRC, crc_of(slot), 4);
	int64_t t0 = l->diagnostics ? now_ns() : 0;
	ssize_t done = pwrite(l->fd, slot, sizeof slot, slot_at(sink, k));
	int64_t took = l->diagnostics ? now_ns() - t0 : 0;
	if (done != (ssize_t)sizeof slot) {
		l->write_errors++;
		return done < 0 ? -errno : -EIO;
	}
	l->seq = seq;
	l->writes++;
	if (l->diagnostics && took > l->worst_ns)
		l->worst_ns = took;
	return 0;
}

// A failed sync must not let a retry overwrite the last durable slot.
static void committed(struct binding_log *l, unsigned sink)
{
	l->durable_slot[sink] = l->durable_slot[sink] == 0 ? 1 : 0;
}

int binding_log_write(struct binding_log *l, unsigned sink, const uint8_t payload[BINDING_LOG_PAYLOAD])
{
	int rc = stage(l, sink, payload);
	if (rc != 0 || l->fd < 0) {
		return rc;
	}
	if (fdatasync(l->fd) != 0) {
		l->write_errors++;
		return -errno;
	}
	committed(l, sink);
	return 0;
}

bool binding_log_latest(const struct binding_log *l, unsigned sink, uint8_t payload[BINDING_LOG_PAYLOAD])
{
	uint8_t slot[BINDING_LOG_SLOT];
	if (l->fd < 0 || sink >= l->n_sinks || newest(l, sink, slot) < 0) {
		return false;
	}
	memcpy(payload, slot + AT_PAYLOAD, BINDING_LOG_PAYLOAD);
	return true;
}

// Snapshot every ready sink under the lock, write its older slot, then sync
// once for the whole burst. Posts remain nonblocking during writes and sync.
// A failed sink retries later without holding others; a failed sync retries
// every staged sink in the same slot, preserving each last durable binding.
// New posts during a sync join the next burst; no collection delay is added.
static void *writer(void *arg)
{
	struct binding_log *l = arg;
	unsigned next = 0;
	pthread_mutex_lock(&l->mu);
	for (;;) {
		// the records that may be written now (on stop, all), and the earliest retry ahead
		uint32_t ready = 0;
		int64_t wake = 0;
		int64_t now = now_ns();
		for (unsigned k = 0; k < l->n_sinks; ++k) {
			if ((l->posted & (1u << k)) == 0) {
				continue;
			}
			if (l->stop || l->retry_at[k] <= now) {
				ready |= 1u << k;
			} else if (wake == 0 || l->retry_at[k] < wake) {
				wake = l->retry_at[k];
			}
		}
		if (ready == 0) {
			if (l->stop) {
				break;
			}
			if (wake == 0) {
				pthread_cond_wait(&l->cv, &l->mu);
			} else {
				struct timespec until = {.tv_sec = wake / 1000000000, .tv_nsec = wake % 1000000000};
				pthread_cond_timedwait(&l->cv, &l->mu, &until);
			}
			continue;
		}
		uint8_t rec[BINDING_LOG_MAX_SINKS][BINDING_LOG_PAYLOAD];
		int64_t posted_at[BINDING_LOG_MAX_SINKS];
		int result[BINDING_LOG_MAX_SINKS];
		for (unsigned sink = 0; sink < l->n_sinks; ++sink) {
			if (ready & (1u << sink)) {
				memcpy(rec[sink], l->record[sink], BINDING_LOG_PAYLOAD);
				posted_at[sink] = l->posted_at[sink];
			}
		}
		l->posted &= ~ready;
		l->writing = true;
		pthread_mutex_unlock(&l->mu);

		int64_t t0 = l->diagnostics ? now_ns() : 0;
		uint32_t staged = 0;
		for (unsigned k = 0; k < l->n_sinks; ++k) {
			unsigned sink = (next + k) % l->n_sinks;
			if (ready & (1u << sink)) {
				result[sink] = stage(l, sink, rec[sink]);
				if (result[sink] == 0) {
					staged |= 1u << sink;
				}
			}
		}
		next = (next + 1u) % l->n_sinks;
		int synced = staged != 0 && fdatasync(l->fd) != 0 ? -errno : 0;
		int64_t t1 = l->diagnostics || synced || staged != ready ? now_ns() : 0;
		for (unsigned sink = 0; sink < l->n_sinks; ++sink) {
			if (staged & (1u << sink)) {
				result[sink] = synced;
				if (synced == 0) {
					committed(l, sink);
				} else {
					l->write_errors++;
				}
			}
			if ((ready & (1u << sink)) && l->report != NULL) {
				l->report(l->ctx, sink, result[sink], t1 - t0, t1 - posted_at[sink]);
			}
		}

		pthread_mutex_lock(&l->mu);
		l->writing = false;
		for (unsigned sink = 0; sink < l->n_sinks; ++sink) {
			if ((ready & (1u << sink)) == 0) {
				continue;
			}
			if (result[sink] == 0) {
				l->retry_at[sink] = 0;
				if (l->diagnostics && t1 - posted_at[sink] > l->worst_behind_ns) {
					l->worst_behind_ns = t1 - posted_at[sink];
				}
			} else if ((l->posted & (1u << sink)) == 0 && !l->stop) {
				memcpy(l->record[sink], rec[sink], BINDING_LOG_PAYLOAD);
				l->posted_at[sink] = posted_at[sink];
				l->retry_at[sink] = t1 + (int64_t)BINDING_LOG_RETRY_MS * 1000000;
				l->posted |= 1u << sink;
			}
		}
	}
	pthread_mutex_unlock(&l->mu);
	thread_end_mark(&l->writer_end);
	return NULL;
}

int binding_log_start(struct binding_log *l, binding_log_report_fn report, void *ctx)
{
	if (l->fd < 0 || l->started) {
		return 0;
	}
	l->report = report;
	l->ctx = ctx;
	l->stop = false;
	int rc = thread_end_init(&l->writer_end);
	if (rc != 0) {
		return -rc;
	}
	// the writer takes no signal: they reach the caller's loop
	sigset_t all, was;
	sigfillset(&all);
	pthread_sigmask(SIG_SETMASK, &all, &was);
	rc = pthread_create(&l->writer, NULL, writer, l);
	pthread_sigmask(SIG_SETMASK, &was, NULL);
	if (rc != 0) {
		pthread_cond_destroy(&l->writer_end.cv);
		pthread_mutex_destroy(&l->writer_end.mu);
		return -rc;
	}
	l->started = true;
	return 0;
}

void binding_log_post(struct binding_log *l, unsigned sink, const uint8_t payload[BINDING_LOG_PAYLOAD])
{
	if (l->fd < 0 || sink >= l->n_sinks) {
		return;
	}
	if (!l->started) {
		// no writer yet: the caller's own write
		(void)binding_log_write(l, sink, payload);
		return;
	}
	pthread_mutex_lock(&l->mu);
	if (l->posted & (1u << sink)) {
		l->replaced++;
	}
	memcpy(l->record[sink], payload, BINDING_LOG_PAYLOAD);
	l->posted_at[sink] = l->diagnostics ? now_ns() : 0;
	l->retry_at[sink] = 0;
	l->posted |= 1u << sink;
	l->posts++;
	pthread_cond_signal(&l->cv);
	pthread_mutex_unlock(&l->mu);
}

bool binding_log_idle(struct binding_log *l)
{
	if (!l->started) {
		return true;
	}
	pthread_mutex_lock(&l->mu);
	bool idle = l->posted == 0 && !l->writing;
	pthread_mutex_unlock(&l->mu);
	return idle;
}
