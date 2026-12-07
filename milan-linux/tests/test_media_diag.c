// SPDX-License-Identifier: Apache-2.0
#include "media.h"
#include <assert.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
static atomic_bool done;
static void *writer(void *arg)
{
	(void)arg;
	for (unsigned i = 0; i < 100000; ++i)
		media_diag_note(2, MEDIA_RX_SEQ_GAP, 1);
	atomic_store(&done, true);
	return NULL;
}
int main(void)
{
	media_diag_note(0, MEDIA_RX_SEQ_GAP, 1);
	assert(media_diag_read(0, MEDIA_RX_SEQ_GAP).count == 0);
	media_diagnostics = true;
	uint64_t before = milan_mono_ns();
	media_diag_note(1, MEDIA_RX_LATE_DROP, 6);
	struct media_diag_value v = media_diag_read(1, MEDIA_RX_LATE_DROP);
	assert(v.count == 6 && v.last_ns >= before && v.last_ns <= (uint64_t)milan_mono_ns());
	media_diag_note(1, MEDIA_RX_LATE_DROP, 0);
	assert(media_diag_read(1, MEDIA_RX_LATE_DROP).last_ns == v.last_ns);
	assert(media_diag_read(0, MEDIA_RX_LATE_DROP).count == 0);
	assert(media_diag_read(1, MEDIA_RX_SEQ_GAP).count == 0);
	pthread_t t;
	assert(!pthread_create(&t, NULL, writer, NULL));
	uint64_t count = 0, stamp = 0;
	while (!atomic_load(&done)) {
		v = media_diag_read(2, MEDIA_RX_SEQ_GAP);
		assert(v.count >= count && v.last_ns >= stamp);
		assert((v.count == 0) == (v.last_ns == 0));
		count = v.count;
		stamp = v.last_ns;
	}
	pthread_join(t, NULL);
	assert(media_diag_read(2, MEDIA_RX_SEQ_GAP).count == 100000);
	puts("media diagnostic counts, path isolation, monotonic timestamps and concurrent snapshots: PASS");
}
