// SPDX-License-Identifier: Apache-2.0
#ifndef MILAN_MAAP_STORE_H
#define MILAN_MAAP_STORE_H
#include "binding_log.h"
struct maap_store {
	struct binding_log log;
	uint64_t mac, base;
	uint16_t count;
};
// Separate two-slot CRC journal beside the model journal (on /data).
// A restored range is a preference, never a licence to transmit.
int maap_store_open(struct maap_store *s, const char *journal, uint64_t model,
		    uint64_t mac, uint16_t count, uint64_t *preferred);
void maap_store_allocated(struct maap_store *s, uint64_t base, uint16_t count);
void maap_store_close(struct maap_store *s);
// binding_log_close_within for its log: 0, or -ETIMEDOUT
int maap_store_close_within(struct maap_store *s, unsigned budget_ms);
#endif
