// SPDX-License-Identifier: Apache-2.0
#include "../src/playout.c"
#include <assert.h>
#include <stdio.h>
int main(void)
{
	media_diagnostics = true;
	struct playout p = {0};
	p.cfg.channels = 2;
	p.cfg.guard_frames = 12; // the lateness and overrun counts below assume a 12-frame guard
	p.ring_frames = 32;
	p.ring = calloc(64, sizeof *p.ring);
	p.diag_tags = calloc(32 * MILAN_MEDIA_MAX_AAF, sizeof *p.diag_tags);
	assert(p.ring && p.diag_tags);
	for (unsigned i = 0; i < 32 * MILAN_MEDIA_MAX_AAF; ++i)
		atomic_init(&p.diag_tags[i], INT64_MIN);
	for (unsigned i = 0; i < MILAN_MEDIA_MAX_AAF; ++i)
		playout_diag_bind(&p, i);
	atomic_store(&p.running, true);
	int32_t samples[] = {10, 20, 30, 40, 50, 60};
	struct playout_route r0 = {0, 0}, r1 = {0, 1};
	assert(playout_write_path(&p, 0, 12, &r0, 1, 1, samples, 6) == 6);
	assert(playout_write_path(&p, 1, 12, &r1, 1, 1, samples, 3) == 3);
	for (unsigned i = 0; i < 6; ++i)
		assert(p.ring[(12 + i) * 2] == samples[i]);
	struct milan_media_playout rep = {0};
	assert(take(&p, p.cfg.snk, 12, 18, &rep));
	assert(media_diag_read(0, MEDIA_RX_RING_UNDER).count == 0);
	assert(media_diag_read(1, MEDIA_RX_RING_UNDER).count == 3);
	assert(media_diag_read(2, MEDIA_RX_RING_UNDER).count == 0); // never primed
	assert(playout_write_path(&p, 0, 28, &r0, 1, 1, samples, 6) == 4);
	assert(media_diag_read(0, MEDIA_RX_LATE_DROP).count == 2);
	assert(playout_write_path(&p, 1, 48, &r1, 1, 1, samples, 6) == 2);
	assert(media_diag_read(1, MEDIA_RX_RING_OVER).count == 4);
	// Stop/rebind suppresses expected silence, never resets lifetime counts.
	playout_diag_bind(&p, 1);
	uint64_t count = media_diag_read(1, MEDIA_RX_RING_UNDER).count;
	assert(take(&p, p.cfg.snk, 50, 56, &rep));
	assert(media_diag_read(1, MEDIA_RX_RING_UNDER).count == count);
	assert(media_diag_read(1, MEDIA_RX_RING_OVER).last_ns > 0);
	free(p.diag_tags);
	free(p.ring);
	puts("playout real ring: per-path gaps, late/early rejection, rebind, unchanged samples PASS");
}
