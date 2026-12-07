// SPDX-License-Identifier: Apache-2.0
#include "maap_store.h"
#include "maap.h"
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <syslog.h>
#include <unistd.h>

static uint64_t get(const uint8_t *p, unsigned n)
{
	uint64_t v = 0;
	while (n--) v = (v << 8) | *p++;
	return v;
}
static void put(uint8_t *p, uint64_t v, unsigned n)
{
	while (n) { p[--n] = (uint8_t)v; v >>= 8; }
}
static bool range_ok(uint64_t base, uint16_t count)
{
	return count && count <= MAAP_POOL_SIZE && base >= MAAP_POOL_BASE &&
	       base <= MAAP_POOL_BASE + MAAP_POOL_SIZE - count;
}
static void saved(void *ctx, unsigned slot, int rc, int64_t write_ns, int64_t posted_ns)
{
	(void)ctx; (void)slot; (void)write_ns; (void)posted_ns;
	syslog(rc ? LOG_WARNING : LOG_INFO, "MAAP persistence: %s", rc ? strerror(-rc) : "durable");
}
int maap_store_open(struct maap_store *s, const char *journal, uint64_t model,
		    uint64_t mac, uint16_t count, uint64_t *preferred)
{
	*s = (struct maap_store){.mac = mac, .count = count};
	*preferred = 0;
	char path[4096];
	if (journal && (size_t)snprintf(path, sizeof path, "%s.maap", journal) >= sizeof path)
		return -ENAMETOOLONG;
	int rc = binding_log_open(&s->log, journal ? path : NULL, model, 1);
	if (rc) return rc;
	if (journal) {
		// fsync of the file alone does not make its new directory entry durable.
		char *slash = strrchr(path, '/');
		if (slash) slash[slash == path ? 1 : 0] = '\0';
		int dir = open(slash ? path : ".", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
		if (dir < 0) rc = -errno;
		else { if (fsync(dir)) rc = -errno; close(dir); }
		if (rc) { binding_log_close(&s->log); return rc; }
	}
	uint8_t p[BINDING_LOG_PAYLOAD];
	if (binding_log_latest(&s->log, 0, p) && p[0] == 1 && get(p + 1, 6) == mac &&
	    get(p + 13, 2) == count && range_ok(get(p + 7, 6), count))
		*preferred = s->base = get(p + 7, 6);
	rc = binding_log_start(&s->log, saved, NULL);
	if (!rc && s->log.started) {
		struct sched_param normal = {.sched_priority = 0};
		rc = -pthread_setschedparam(s->log.writer, SCHED_OTHER, &normal);
	}
	if (rc) binding_log_close(&s->log);
	return rc;
}
void maap_store_allocated(struct maap_store *s, uint64_t base, uint16_t count)
{
	if (count != s->count || !range_ok(base, count) || base == s->base) return;
	uint8_t p[BINDING_LOG_PAYLOAD] = {1};
	put(p + 1, s->mac, 6); put(p + 7, base, 6); put(p + 13, count, 2);
	binding_log_post(&s->log, 0, p);
	s->base = base;
}
void maap_store_close(struct maap_store *s) { binding_log_close(&s->log); }
int maap_store_close_within(struct maap_store *s, unsigned budget_ms)
{
	return binding_log_close_within(&s->log, budget_ms);
}
