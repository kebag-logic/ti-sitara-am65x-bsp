// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// playout.c - see playout.h.

#define _GNU_SOURCE
#include "playout.h"

#include <errno.h>
#include <sched.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "servo.h"

#define FS 48000
#define TICK_NS MEDIA_TICK_NS           // the writer wakes every 125 us, at PLAYOUT_TICK_PHASE_NS (playout.h)
#define SERVO_NS 50000000               // a servo update every 50 ms
#define RESET_NS 1000000                // a presentation error past 1 ms is placed again
// after a jump or an underrun, the next placement waits this long: a host that
// does not take the IN packets (its capture not open) keeps the error growing,
// and would otherwise have the playout placed afresh every tick
#define BACKOFF_NS 100000000
#define CHUNK 64u                       // frames written to the PCM at once

static void live_update(struct playout *p, const struct milan_media_playout *r)
{
	shmblk_begin(&p->live);
	p->live.p = *r;
	shmblk_end(&p->live);
}

void playout_report(const struct playout *p, struct milan_media_playout *out)
{
	struct playout_live copy;
	if (shmblk_snapshot(&p->live, &copy, sizeof copy)) {
		*out = copy.p;
	}
}

void playout_want(struct playout *p, int delta)
{
	atomic_fetch_add(&p->want, delta);
}

int playout_attach(struct playout *p, struct audio_sink *snk)
{
	struct audio_sink *none = NULL;
	if (p->cfg.snk != NULL || snk == NULL ||
	    !atomic_compare_exchange_strong_explicit(&p->attach, &none, snk, memory_order_release, memory_order_relaxed)) {
		return EBUSY;
	}
	return 0;
}

bool playout_has_sink(struct playout *p)
{
	return p->cfg.snk != NULL || atomic_load_explicit(&p->attach, memory_order_acquire) != NULL;
}

void playout_drained(struct playout *p, int64_t t)
{
	atomic_store_explicit(&p->drained, t, memory_order_release);
}

// The presentation time up to which the writer takes frames at now: now, but
// not past the listener's last drain (playout_drained), and that held back at
// most PLAYOUT_HOLD_MAX_NS, or half the queue if that is less, so the queue
// always keeps the other half
static int64_t take_until(struct playout *p, int64_t now)
{
	int64_t d = atomic_load_explicit(&p->drained, memory_order_acquire);
	if (d == 0 || d >= now) {
		return now;
	}
	int64_t hold = p->cfg.queue_ns / 2 < PLAYOUT_HOLD_MAX_NS ? p->cfg.queue_ns / 2 : PLAYOUT_HOLD_MAX_NS;
	return d > now - hold ? d : now - hold;
}

long playout_write(struct playout *p, int64_t f, unsigned off, unsigned n, unsigned stride, const int32_t *samples,
		   unsigned frames)
{
	int64_t from;
	return playout_write_span(p, f, off, n, stride, samples, frames, &from);
}

long playout_write_span(struct playout *p, int64_t f, unsigned off, unsigned n, unsigned stride,
			const int32_t *samples, unsigned frames, int64_t *from)
{
	*from = f;
	if (!atomic_load_explicit(&p->running, memory_order_acquire)) {
		return -1;
	}
	const unsigned ch = p->cfg.channels;
	int64_t next = atomic_load_explicit(&p->next, memory_order_acquire);
	long written = 0;
	for (unsigned j = 0; j < frames; ++j) {
		int64_t g = f + (int64_t)j;
		// taken, or about to be; or too far ahead for the ring
		if (g < next + (int64_t)playout_guard(&p->cfg) || g >= next + (int64_t)p->ring_frames) {
			continue;
		}
		memcpy(&p->ring[(size_t)((uint64_t)g & (p->ring_frames - 1u)) * ch + off], &samples[(size_t)j * stride],
		       sizeof(int32_t) * n);
		written++;
	}
	atomic_thread_fence(memory_order_seq_cst);
	int64_t after = atomic_load_explicit(&p->next, memory_order_seq_cst);
	for (int64_t g = f > next + (int64_t)playout_guard(&p->cfg) ? f : next + (int64_t)playout_guard(&p->cfg);
	     g < after && g < f + (int64_t)frames; ++g) {
		memset(&p->ring[(size_t)((uint64_t)g & (p->ring_frames - 1u)) * ch + off], 0, sizeof(int32_t) * n);
		written--;
	}
	// the frames written are one run: past the writer's guard (and past any
	// frame it took meanwhile, wiped above), up to the ring's end or the last
	const int64_t end = f + (int64_t)frames < next + (int64_t)p->ring_frames ? f + (int64_t)frames
										   : next + (int64_t)p->ring_frames;
	*from = written > 0 ? end - written : end;
	return written;
}

long playout_write_record(struct playout *p, unsigned path, int64_t f, const struct playout_route *routes,
			unsigned n_routes, unsigned n, const int32_t *samples, unsigned frames, struct media_trace_record *trace)
{
	if (!atomic_load_explicit(&p->running, memory_order_acquire)) {
		if (trace) {
			trace->word[6] = MEDIA_TRACE_IDLE;
			trace->word[8] = (uint64_t)-1;
			media_trace_note(path, trace);
		}
		return -1;
	}
	const unsigned ch = p->cfg.channels;
	int64_t next = atomic_load_explicit(&p->next, memory_order_acquire);
	long written = 0;
	unsigned late = 0, over = 0;
	/* Validate the whole mapping once so reordered and duplicate routes
	 * retain the individual assignment order below. */
	bool adjacent = n == 8 && n_routes == 8 && ch >= 8 && routes[0].out <= ch - 8;
	for (unsigned r = 0; adjacent && r < 8; ++r)
		adjacent = routes[r].channel == r && routes[r].out == routes[0].out + r;

	for (unsigned j = 0; j < frames; ++j) {
		int64_t g = f + (int64_t)j;
		if (g < next + (int64_t)playout_guard(&p->cfg)) {
			late++;
			continue;
		}
		if (g >= next + (int64_t)p->ring_frames) {
			over++;
			continue;
		}
		int32_t *cell = &p->ring[(size_t)((uint64_t)g & (p->ring_frames - 1u)) * ch];
		const int32_t *in = &samples[(size_t)j * n];
		if (adjacent) {
			memcpy(cell + routes[0].out, in, 8 * sizeof(*in));
		} else {
			for (unsigned r = 0; r < n_routes; ++r) {
				if (routes[r].channel < n && routes[r].out < ch) {
					cell[routes[r].out] = in[routes[r].channel];
				}
			}
		}
		if (p->diag_tags && path < MILAN_MEDIA_MAX_AAF && n_routes) {
			size_t slot = (size_t)((uint64_t)g & (p->ring_frames - 1u));
			atomic_store_explicit(&p->diag_tags[path * p->ring_frames + slot], g, memory_order_release);
			if (atomic_load_explicit(&p->diag_first[path], memory_order_relaxed) == INT64_MAX)
				atomic_store_explicit(&p->diag_first[path], g, memory_order_release);
		}
		written++;
	}
	// PTO401 R4: the writer may have claimed frames while they were copied:
	// those count late (whether or not it read them in time), and their cells
	// are cleared so that nothing stale comes round with the ring
	atomic_thread_fence(memory_order_seq_cst);
	int64_t after = atomic_load_explicit(&p->next, memory_order_seq_cst);
	for (int64_t g = f > next + (int64_t)playout_guard(&p->cfg) ? f : next + (int64_t)playout_guard(&p->cfg);
	     g < after && g < f + (int64_t)frames; ++g) {
		int32_t *cell = &p->ring[(size_t)((uint64_t)g & (p->ring_frames - 1u)) * ch];
		for (unsigned r = 0; r < n_routes; ++r)
			if (routes[r].channel < n && routes[r].out < ch)
				cell[routes[r].out] = 0;
		late++;
		written--;
	}
	if (media_diagnostics) {
		media_diag_note(path, MEDIA_RX_LATE_DROP, late);
		media_diag_note(path, MEDIA_RX_RING_OVER, over);
	}
	if (trace) {
		trace->word[4] = (uint64_t)f;
		trace->word[5] = (uint64_t)next;
		trace->word[6] = written == (long)frames ? MEDIA_TRACE_WRITE : MEDIA_TRACE_REJECT;
		trace->word[8] = (uint64_t)written;
		trace->word[10] = late;
		trace->word[11] = over;
		media_trace_note(path, trace);
	}
	return written;
}

long playout_write_path(struct playout *p, unsigned path, int64_t f, const struct playout_route *routes,
			unsigned n_routes, unsigned n, const int32_t *samples, unsigned frames)
{
	return playout_write_record(p, path, f, routes, n_routes, n, samples, frames, NULL);
}

long playout_write_routed(struct playout *p, int64_t f, const struct playout_route *routes, unsigned n_routes,
			  unsigned n, const int32_t *samples, unsigned frames)
{
	return playout_write_path(p, MILAN_MEDIA_MAX_AAF, f, routes, n_routes, n, samples, frames);
}

void playout_diag_bind(struct playout *p, unsigned path)
{
	if (p->diag_tags && path < MILAN_MEDIA_MAX_AAF)
		atomic_store_explicit(&p->diag_first[path], INT64_MAX, memory_order_release);
}

// Take frames [from, to) out of the ring into the PCM, leaving their cells
// silent for the frames that come round next. False on an underrun.
static bool take(struct playout *p, struct audio_sink *snk, int64_t from, int64_t to, struct milan_media_playout *rep)
{
	const unsigned ch = p->cfg.channels;
	// one per writer thread: milan-mediad runs a second playout for the jack
	static _Thread_local int32_t buf[CHUNK * PLAYOUT_MAX_CHANNELS];
	bool ok = true;
	while (from < to) {
		unsigned missing[MILAN_MEDIA_MAX_AAF] = {0};
		unsigned n = 0;
		unsigned chunk = to - from < (int64_t)CHUNK ? (unsigned)(to - from) : CHUNK;
		// PTO401 R4: claim the chunk before reading its cells. An input
		// that writes a cell and then still sees next at or below it knows
		// the writer reads that cell after its write (both sides fence):
		// no guard of a writer tick is needed between them
		atomic_store_explicit(&p->next, from + (int64_t)chunk, memory_order_seq_cst);
		atomic_thread_fence(memory_order_seq_cst);
		while (n < chunk) {
			int32_t *cell = &p->ring[(size_t)((uint64_t)(from + (int64_t)n) & (p->ring_frames - 1u)) * ch];
			if (p->diag_tags) {
				int64_t frame = from + (int64_t)n;
				size_t slot = (size_t)((uint64_t)frame & (p->ring_frames - 1u));
				for (unsigned path = 0; path < MILAN_MEDIA_MAX_AAF; ++path) {
					if (frame >= atomic_load_explicit(&p->diag_first[path], memory_order_acquire) &&
					    atomic_load_explicit(&p->diag_tags[path * p->ring_frames + slot],
								 memory_order_acquire) != frame)
						missing[path]++;
				}
			}
			memcpy(&buf[n * ch], cell, sizeof(int32_t) * ch);
			memset(cell, 0, sizeof(int32_t) * ch);
			n++;
		}
		if (p->diag_tags) {
			for (unsigned path = 0; path < MILAN_MEDIA_MAX_AAF; ++path)
				media_diag_note(path, MEDIA_RX_RING_UNDER, missing[path]);
		}
		from += n;
		if (snk != NULL && ok) {
			long w = snk->write(snk, buf, n);
			if (w == -EPIPE || w == -ESTRPIPE) {
				for (unsigned path = 0; path < MILAN_MEDIA_MAX_AAF; ++path)
					if (p->diag_tags && atomic_load(&p->diag_first[path]) != INT64_MAX)
						media_diag_note(path, MEDIA_PLAYBACK_XRUN, 1);
				ok = false;
			} else if (w > 0) {
				rep->frames += (uint64_t)w;
			}
		}
	}
	return ok;
}

// Drop frames [from, to) unplayed: claimed and left silent as take() leaves them
static void skip(struct playout *p, int64_t from, int64_t to)
{
	const unsigned ch = p->cfg.channels;
	atomic_store_explicit(&p->next, to, memory_order_seq_cst);
	atomic_thread_fence(memory_order_seq_cst);
	for (int64_t g = from; g < to; ++g) {
		memset(&p->ring[(size_t)((uint64_t)g & (p->ring_frames - 1u)) * ch], 0, sizeof(int32_t) * ch);
	}
}

static void *playout_main(void *arg)
{
	struct playout *p = arg;
	const struct playout_cfg *c = &p->cfg;
	struct audio_sink *snk = c->snk;
	struct milan_media_playout rep;
	memset(&rep, 0, sizeof rep);
	rep.pitch = 1000000;
	rep.in_flight_ns = c->in_flight_ns;
	rep.post_ns = c->post_ns;
	rep.err_min_ns = INT32_MAX;
	rep.err_max_ns = INT32_MIN;
	live_update(p, &rep);
	(void)pthread_setname_np(pthread_self(), "milan-playout");

	struct servo servo;
	double lo = snk != NULL ? (double)snk->pitch_min - 1e6 : 0.0;
	double hi = snk != NULL ? (double)snk->pitch_max - 1e6 : 0.0;
	servo_init(&servo, 0.0, lo, hi);
	bool running = false;
	int64_t w = 0;                  // the next frame to take
	double err_sum = 0;
	unsigned err_n = 0;
	int64_t next_servo = 0;
	int64_t hold_until = 0;         // no placement before this gPTP time
	bool measure = false;           // the next measurement takes the sink's latency

	struct timespec tick;
	media_tick_align(&tick, PLAYOUT_TICK_PHASE_NS);
	struct media_clock clock;       // this thread's view of the board's media clock
	media_clock_init(&clock);
	while (!atomic_load(&p->stop)) {
		if (c->mc != NULL) {
			media_clock_read(c->mc, &clock);
		}
		tick.tv_nsec += TICK_NS;
		if (tick.tv_nsec >= 1000000000) {
			tick.tv_nsec -= 1000000000;
			tick.tv_sec++;
		}
		clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &tick, NULL);
		struct timespec m;
		clock_gettime(CLOCK_MONOTONIC, &m);
		if (ts_ns(&m) - ts_ns(&tick) > 10 * (int64_t)TICK_NS) {
			// held off its core: do not catch up tick by tick
			media_tick_align(&tick, PLAYOUT_TICK_PHASE_NS);
		}

		if (snk == NULL) {
			// No sink yet: never placed, so running stays false and every
			// input's write is refused; nothing but this thread touches the
			// ring. A sink handed over (playout_attach) is taken up here:
			// its pitch range, then the first placement below, which clears
			// the ring before running is published (no input writes it
			// before), starts the sink and measures its latency.
			snk = atomic_load_explicit(&p->attach, memory_order_acquire);
			if (snk == NULL) {
				continue;
			}
			lo = (double)snk->pitch_min - 1e6;
			hi = (double)snk->pitch_max - 1e6;
		}

		int64_t now = gptp_now(c->clk);
		if (atomic_load(&p->want) <= 0) {
			if (running) {
				atomic_store_explicit(&p->running, false, memory_order_release);
				running = false;
				if (snk != NULL) {
					snk->stop(snk);
					snk->set_pitch(snk, 1000000);
				}
				memset(p->ring, 0, sizeof(int32_t) * p->ring_frames * c->channels);
				rep.active = 0;
				rep.locked = 0;
				rep.pitch = 1000000;
				live_update(p, &rep);
			}
			continue;
		}

		if (!running && now < hold_until) {
			continue;
		}
		if (!running) {
			// placed: the first frame the gadget can still present on time
			if (snk != NULL) {
				snk->stop(snk);
				snk->set_pitch(snk, 1000000);
			}
			servo_init(&servo, 0.0, lo, hi);
			rep.pitch = 1000000;
			memset(p->ring, 0, sizeof(int32_t) * p->ring_frames * c->channels);
			// PTO401 R4 (option B): frame f is taken at its presentation
			// time; the USB IN requests and the queue lie after it, a
			// constant post_ns (= in_flight_ns + queue_ns) the servo holds
			w = media_clock_frame_at(&clock, now + c->in_flight_ns - c->post_ns) + 1;
			atomic_store_explicit(&p->next, w, memory_order_release);
			int64_t end = media_clock_frame_at(&clock, now + c->in_flight_ns + c->queue_ns - c->post_ns);
			(void)take(p, snk, w, end, &rep);
			w = end > w ? end : w;
			if (snk != NULL) {
				snk->start(snk);
			}
			atomic_store_explicit(&p->running, true, memory_order_release);
			running = true;
			rep.placements++;
			rep.active = 1;
			measure = c->measure_latency && snk != NULL;
			next_servo = now + SERVO_NS;
			err_sum = 0;
			err_n = 0;
			continue;
		}

		// when the next frame will reach the host, against its presentation time
		// PCM delay and gPTP time are separate reads. A preemption between
		// them must not manufacture a clock jump while the PCM still has
		// frames queued. Bound the sample's time by both clock reads.
		int64_t sample_start = gptp_now(c->clk);
		long d = snk != NULL ? snk->delay(snk) : 0;
		now = gptp_now(c->clk);
		int64_t offset = (int64_t)d * 1000000000 / FS + c->in_flight_ns - media_clock_time_of(&clock, w) - c->post_ns;
		int64_t err_lo = snk != NULL ? sample_start + offset : 0;
		int64_t err_hi = snk != NULL ? now + offset : 0;
		int64_t err = err_lo + (err_hi - err_lo) / 2;
		if (measure) {
			// the sink's own latency (playout.h): as many frames as it
			// is surely late are skipped, up to half the queue, which
			// the PCM keeps. The next measurement is against 1 ms again
			measure = false;
			int64_t late = now < sample_start ? 0 : err_lo * FS / 1000000000;
			int64_t most = c->queue_ns * FS / 2000000000;
			late = late < 0 ? 0 : late < most ? late : most;
			atomic_store_explicit(&p->latency_ns, err_lo, memory_order_relaxed);
			atomic_store_explicit(&p->latency_skipped, (unsigned)late, memory_order_relaxed);
			atomic_fetch_add_explicit(&p->latency_n, 1, memory_order_release);
			if (late > 0) {
				skip(p, w, w + late);
				w += late;
				continue;
			}
		}
		if (now < sample_start || err_lo > RESET_NS || err_hi < -RESET_NS) {
			rep.jumps++;
			// No more frames are written during backoff. Stop the PCM now:
			// leaving it running manufactures underruns after its queue drains.
			// stop() first accounts for any real underrun before this decision.
			if (snk != NULL) {
				snk->stop(snk);
				rep.underruns = snk->underruns;
			}
			hold_until = now + BACKOFF_NS;
			running = false;
			atomic_store_explicit(&p->running, false, memory_order_release);
			rep.locked = 0;
			continue;
		}
		// A wide interval is not a useful servo measurement. Still refill
		// the PCM below, and retain its ordinary underrun/error checks.
		if (now - sample_start <= TICK_NS) {
			err_sum += (double)err;
			err_n++;
			if (media_diagnostics) {
				rep.err_min_ns = err < rep.err_min_ns ? (int32_t)err : rep.err_min_ns;
				rep.err_max_ns = err > rep.err_max_ns ? (int32_t)err : rep.err_max_ns;
			}
		}
		rep.queue_frames = (int32_t)d;

		int64_t end = media_clock_frame_at(&clock, take_until(p, now) + c->in_flight_ns + c->queue_ns - c->post_ns);
		if (end > w) {
			if (!take(p, snk, w, end, &rep)) {
				rep.underruns++;
				if (snk != NULL) {
					snk->stop(snk);
				}
				hold_until = now + BACKOFF_NS;
				running = false;
				atomic_store_explicit(&p->running, false, memory_order_release);
				rep.locked = 0;
				continue;
			}
			w = end;
		}

		if (now >= next_servo || next_servo - now > SERVO_NS) {
			next_servo = now + SERVO_NS;
			if (err_n > 0) {
				double avg = err_sum / err_n;
				// late (positive) is too much queued: the gadget must send faster
				double out = servo_step(&servo, avg * FS / 1e9, SERVO_NS * 1e-9);
				long pitch = 1000000 - (long)(out >= 0 ? out + 0.5 : out - 0.5);
				if (snk != NULL && pitch != (long)rep.pitch) {
					snk->set_pitch(snk, pitch);
					rep.pitch = (uint32_t)pitch;
				}
				rep.err_avg_ns = (int32_t)avg;
				if (media_diagnostics)
					atomic_store(&p->err_ns, (int)avg);
			}
			rep.locked = servo.locked;
			if (snk != NULL) {
				rep.underruns = snk->underruns;
			}
			live_update(p, &rep);
			err_sum = 0;
			err_n = 0;
			rep.err_min_ns = INT32_MAX;
			rep.err_max_ns = INT32_MIN;
		}
	}
	if (snk != NULL) {
		snk->stop(snk);
	}
	return NULL;
}

int playout_start(struct playout *p, const struct playout_cfg *cfg)
{
	memset(p, 0, sizeof *p);
	p->cfg = *cfg;
	if (cfg->channels == 0 || cfg->channels > PLAYOUT_MAX_CHANNELS) {
		return EINVAL;
	}
	p->cfg.guard_frames = playout_guard(cfg);
	// PTO401 R4 (option B): the playout hands frame f to the media interface
	// at its presentation time; what the gadget holds (its IN requests and the
	// queue) is a constant latency after it, the same at every placement
	p->cfg.post_ns = cfg->in_flight_ns + cfg->queue_ns;
	if (playout_guard(&p->cfg) < PLAYOUT_GUARD_MIN) {
		return EINVAL;
	}
	// the frames that may be written ahead of the writer: what may arrive
	// ahead_ns early, what it keeps queued, the guard, and room
	int64_t need = (cfg->ahead_ns + cfg->queue_ns + cfg->in_flight_ns) * 48 / 1000000 + 2 * (int64_t)playout_guard(&p->cfg) + 64;
	p->ring_frames = PLAYOUT_MIN_RING;
	while ((int64_t)p->ring_frames < need && p->ring_frames < (1u << 20)) {
		p->ring_frames <<= 1;
	}
	if (media_diagnostics) {
		p->diag_tags = calloc((size_t)p->ring_frames * MILAN_MEDIA_MAX_AAF, sizeof *p->diag_tags);
		if (!p->diag_tags)
			return ENOMEM;
		for (unsigned i = 0; i < p->ring_frames * MILAN_MEDIA_MAX_AAF; ++i)
			atomic_init(&p->diag_tags[i], INT64_MIN);
		for (unsigned i = 0; i < MILAN_MEDIA_MAX_AAF; ++i)
			playout_diag_bind(p, i);
	}
	p->ring = calloc((size_t)p->ring_frames * cfg->channels, sizeof(int32_t));
	if (p->ring == NULL) {
		free(p->diag_tags);
		p->diag_tags = NULL;
		return ENOMEM;
	}
	pthread_attr_t attr;
	pthread_attr_init(&attr);
	pthread_attr_setstacksize(&attr, 256u * 1024u);
	if (cfg->rt_priority > 0) {
		struct sched_param sp = {.sched_priority = cfg->rt_priority};
		pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED);
		pthread_attr_setschedpolicy(&attr, SCHED_FIFO);
		pthread_attr_setschedparam(&attr, &sp);
	}
	if (cfg->cpu >= 0) {
		cpu_set_t set;
		CPU_ZERO(&set);
		CPU_SET(cfg->cpu, &set);
		pthread_attr_setaffinity_np(&attr, sizeof set, &set);
	}
	int rc = pthread_create(&p->thread, &attr, playout_main, p);
	pthread_attr_destroy(&attr);
	if (rc) {
		free(p->ring);
		free(p->diag_tags);
		p->ring = NULL;
		p->diag_tags = NULL;
	}
	return rc;
}

void playout_stop(struct playout *p)
{
	atomic_store(&p->stop, true);
	pthread_join(p->thread, NULL);
	free(p->ring);
	free(p->diag_tags);
	p->diag_tags = NULL;
	p->ring = NULL;
}
