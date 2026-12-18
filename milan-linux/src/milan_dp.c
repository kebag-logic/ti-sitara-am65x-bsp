// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// milan_dp.c - print the datapath block (datapath.h) as key=value lines, so
// a shell, a test or a person can see what the control plane told the media
// plane; or, with -g, flexptpd's gPTP status block (gptp_shm.h).
//
// usage: milan-dp [datapath block] [media block]
//        milan-dp -g [gPTP status block, flexptpd.eth0]

#define _GNU_SOURCE
#include <stdio.h>
#include <string.h>

#include "datapath.h"
#include "gptp_shm.h"
#include "media.h"

static const char *const PORT_STATES[] = {
	"INITIALIZING", "LISTENING", "PRE_MASTER", "MASTER", "SLAVE",
	"PASSIVE", "UNCALIBRATED", "FAULTY", "DISABLED",
};

// One port's dynamic map: "<key><k>=count:N" then each row as
// "stream.channel>cluster.cluster_channel"
static void print_map(const char *key, unsigned k, unsigned count, const struct milan_dp_mapping *rows,
		      unsigned room)
{
	printf("%s%u=count:%u", key, k, count);
	for (unsigned n = 0; n < count && n < room; ++n) {
		printf(" %u.%u>%u.%u", rows[n].stream, rows[n].channel, rows[n].cluster, rows[n].cluster_channel);
	}
	printf("\n");
}

static int print_gptp(const char *name)
{
	struct gptp_shm g;
	if (gptp_shm_open(&g, name) != 0) {
		fprintf(stderr, "milan-dp: bad status block name %s\n", name);
		return 1;
	}

	struct gptp_status s;
	if (!gptp_shm_read(&g, &s)) {
		fprintf(stderr, "milan-dp: no gPTP status block %s (is flexptpd running?)\n", name);
		return 1;
	}

	const char *state = s.port_state < sizeof PORT_STATES / sizeof PORT_STATES[0] ? PORT_STATES[s.port_state] : "?";

	printf("port_state=%s\nlink_up=%u\nas_capable=%u\nis_measuring_delay=%u\ndomain=%u\n",
	       state, s.link_up, s.as_capable, s.is_measuring_delay, s.domain);
	printf("gm_present=%u\nlocked=%u\nown_identity=%016llx\ngm_identity=%016llx\n",
	       s.gm_present, s.locked, (unsigned long long)s.own_identity, (unsigned long long)s.gm_identity);
	printf("gm_priority1=%u\ngm_clock_class=%u\ngm_clock_accuracy=0x%02x\ngm_variance=0x%04x\ngm_priority2=%u\n",
	       s.gm_priority1, s.gm_clock_class, s.gm_clock_accuracy, s.gm_variance, s.gm_priority2);
	printf("steps_removed=%u\ngm_time_base_indicator=%u\ngm_changes=%u\n",
	       s.steps_removed, s.gm_time_base_indicator, s.gm_changes);
	// the path trace (layouts 2 and 3), the grandmaster first: "path_trace=" with no entry when none is published
	printf("path_trace=");
	for (unsigned k = 0; k < s.path_trace_n && k < GPTP_PATH_MAX; ++k) {
		printf("%s%016llx", k == 0u ? "" : " ", (unsigned long long)s.path_trace[k]);
	}
	printf("\n");
	printf("mean_link_delay_ns=%lld\nneighbor_rate_ratio=%.9f\nrate_ratio=%.9f\ntime_error_ns=%lld\ntuning_ppb=%.3f\n",
	       (long long)s.mean_link_delay_ns, s.neighbor_rate_ratio, s.rate_ratio, (long long)s.time_error_ns,
	       s.tuning_ppb);
	printf("log_sync_interval=%d\nlog_pdelay_interval=%d\nlog_announce_interval=%d\n",
	       s.log_sync_interval, s.log_pdelay_interval, s.log_announce_interval);
	printf("sync_rx=%u\nsync_timeouts=%u\nannounce_rx=%u\nannounce_timeouts=%u\npdelay_lost=%u\n"
	       "pdelay_multiple=%u\nsignaling_rx=%u\ntx_timestamps_lost=%u\n",
	       s.sync_rx, s.sync_timeouts, s.announce_rx, s.announce_timeouts, s.pdelay_lost, s.pdelay_multiple,
	       s.signaling_rx, s.tx_timestamps_lost);
	printf("rsync_enabled=%u\nrsync_domain=%u\nrsync_interval_us=%u\nrsync_sent=%u\nupdates=%u\n",
	       s.rsync_enabled, s.rsync_domain, s.rsync_interval_us, s.rsync_sent, s.updates);

	gptp_shm_close(&g);
	return 0;
}

int main(int argc, char **argv)
{
	if (argc > 1 && strcmp(argv[1], "-g") == 0) {
		return print_gptp(argc > 2 ? argv[2] : "flexptpd.eth0");
	}

	const char *name = argc > 1 ? argv[1] : MILAN_DP_NAME;
	const struct milan_dp *dp = milan_dp_open(name);
	if (dp == NULL) {
		fprintf(stderr, "milan-dp: no datapath block %s\n", name);
		return 1;
	}
	struct milan_dp s;
	if (!milan_dp_snapshot(dp, &s)) {
		fprintf(stderr, "milan-dp: %s is being written without end\n", name);
		return 1;
	}
	printf("writer_pid=%u\nentity_id=%016llx\nmac=%012llx\nlink_up=%u\ngm_id=%016llx\ngm_domain=%u\n",
	       s.writer_pid, (unsigned long long)s.entity_id, (unsigned long long)s.mac, s.link_up,
	       (unsigned long long)s.gm_id, s.gm_domain);
	printf("maap_valid=%u\nmaap_base=%012llx\nmaap_count=%u\n", s.maap_valid, (unsigned long long)s.maap_base,
	       s.maap_count);
	for (unsigned i = 0; i < s.n_sources && i < MILAN_DP_MAX_SOURCES; ++i) {
		const struct milan_dp_source *x = &s.sources[i];
		printf("source%u=stream_id:%016llx dest_mac:%012llx vlan:%u dest_mac_valid:%u licensed:%u declared:%u", i,
		       (unsigned long long)x->stream_id, (unsigned long long)x->dest_mac, x->vlan_id,
		       x->dest_mac_valid, x->licensed, x->declared);
		// the presentation time offset a controller set, or the talker's default
		if (x->pto_set) {
			printf(" pto:%u\n", x->pto_ns);
		} else {
			printf(" pto:default\n");
		}
	}
	for (unsigned i = 0; i < s.n_sinks && i < MILAN_DP_MAX_SINKS; ++i) {
		const struct milan_dp_sink *x = &s.sinks[i];
		printf("sink%u=stream_id:%016llx dest_mac:%012llx vlan:%u listening:%u bound:%u binds:%u started:%u "
		       "format:%016llx\n", i, (unsigned long long)x->stream_id, (unsigned long long)x->dest_mac, x->vlan_id,
		       x->listening, x->bound, x->binds, x->started, (unsigned long long)x->format);
	}
	printf("srp=%u\nsr_vid=%u\nsr_priority=%u\nsr_adopted=%u\nidle_slope_bps=%u\nclock_source_set=%u\nclock_source_changes=%u\n",
	       s.srp, s.sr_vid, s.sr_priority, s.sr_adopted, s.idle_slope_bps, s.clock_source, s.clock_changes);
	printf("map_seq=%u\n", s.map_seq);
	for (unsigned k = 0; k < s.n_ports && k < MILAN_DP_MAX_PORTS; ++k) {
		const struct milan_dp_map *m = &s.input_maps[k];
		print_map("input_map", k, m->count, m->rows, MILAN_DP_MAP_ROWS);
		printf("input_clusters%u=%u\n", k, m->clusters);
	}
	for (unsigned k = 0; k < s.n_output_ports && k < MILAN_DP_MAX_PORTS; ++k) {
		const struct milan_dp_out_map *m = &s.output_maps[k];
		print_map("output_map", k, m->count, m->rows, MILAN_DP_OUT_MAP_ROWS);
		printf("output_clusters%u=%u\n", k, m->clusters);
	}

	// milan-mediad's block, when it runs
	const struct milan_media *mb = milan_media_open(argc > 2 ? argv[2] : MILAN_MEDIA_NAME);
	struct milan_media m;
	if (mb == NULL || !milan_media_snapshot(mb, &m)) {
		return 0;
	}
	if (m.diag_start_ns) {
		for (unsigned dir = 0; dir < 2; ++dir) {
			unsigned n = dir ? m.n_talkers : m.n_listeners;
			unsigned k = dir ? MILAN_SO_FRAMES_TX : MILAN_SI_FRAMES_RX;
			if (n > MILAN_MEDIA_MAX_AAF)
				continue;
			for (unsigned i = 0; i <= n; ++i) {
				const struct milan_counters *c;
				uint64_t id;
				if (dir) {
					c = i == n ? &m.crf_tx.milan : &m.talker[i].milan;
					id = i == n ? m.crf_tx.stream_id : m.talker[i].stream_id;
				} else {
					c = i == n ? &m.crf.milan : &m.listener[i].milan;
					id = i == n ? m.crf.stream_id : m.listener[i].stream_id;
				}
				printf("COUNTER_SAMPLE %s %u %u %llu %016llx %u %u %u %llu %u\n",
				       dir ? "out" : "in", i, m.writer_pid, (unsigned long long)m.diag_start_ns,
				       (unsigned long long)id, dir ? c->value[MILAN_SO_STREAM_START] : c->binds,
				       c->valid, k, (unsigned long long)c->sample_ns, c->value[k]);
			}
		}
		printf("DIAG_CLOCK mono_ns=%llu\n", (unsigned long long)milan_mono_ns());
		for (unsigned path = 0; path < MILAN_MEDIA_DIAG_PATHS; ++path) {
			for (unsigned k = 0; k < MEDIA_DIAG_KINDS; ++k) {
				const struct media_diag_value *v = &m.diag[path][k];
				printf("MEDIA_DIAG v=1 pid=%u start_ns=%llu mono_ns=%llu path=%u event=%s count=%llu "
				       "last_ns=%llu\n",
				       m.writer_pid, (unsigned long long)m.diag_start_ns,
				       (unsigned long long)m.diag_snapshot_ns, path, media_diag_names[k],
				       (unsigned long long)v->count, (unsigned long long)v->last_ns);
			}
		}
	}
	printf("maps_supported=%u\nmedia_map_seq=%u\n", m.maps_supported, m.map_seq);
	printf("talker_maps_supported=%u\ntalker_map_seq=%u\ncrftx_pto_ns=%u\n", m.talker_maps_supported,
	       m.talker_map_seq, m.crf_tx_pto_ns);
	printf("gptp_rate_ppb=%lld\ngptp_residual_ns=%lld\ngptp_calibrated=%u\n", (long long)m.gptp_rate_ppb,
	       (long long)m.gptp_residual_ns, m.gptp_calibrated);
	printf("n_talkers=%u\nn_listeners=%u\nclock_source=%u\nclock_locked=%u\nclock_rate_ppb=%lld\nclock_restarts=%llu\n",
	       m.n_talkers, m.n_listeners, m.clock.source, m.clock.locked, (long long)m.clock.rate_ppb,
	       (unsigned long long)m.clock.restarts);
	// stream 0's keys are talker_*, listener_*; stream k's talker<k>_*, listener<k>_*
	for (unsigned i = 0; i < m.n_talkers && i < MILAN_MEDIA_MAX_AAF; ++i) {
		char p[16];
		snprintf(p, sizeof p, i == 0 ? "talker" : "talker%u", i);
		const struct milan_media_talker *t = &m.talker[i];
		printf("%s_active=%u\n%s_locked=%u\n%s_pitch=%u\n%s_stream_id=%016llx\n%s_dest_mac=%012llx\n"
		       "%s_frames_tx=%llu\n%s_underruns=%llu\n%s_overruns=%llu\n%s_late=%llu\n"
		       "%s_send_errors=%llu\n%s_starts=%llu\n%s_stops=%llu\n%s_level_target=%d\n"
		       "%s_level_min=%d\n%s_level_max=%d\n%s_level_avg=%.3f\n%s_late_max_ns=%d\n%s_pto_ns=%u\n"
		       "%s_transport=%u\n%s_huge=%u\n%s_late_worst_ns=%d\n%s_late_worst_wake_ns=%d\n%s_late_last_ns=%llu\n"
		       "%s_skipped=%llu\n",
		       p, t->active, p, t->locked, p, t->pitch, p, (unsigned long long)t->stream_id, p,
		       (unsigned long long)t->dest_mac, p, (unsigned long long)t->frames_tx, p,
		       (unsigned long long)t->underruns, p, (unsigned long long)t->overruns, p,
		       (unsigned long long)t->late, p, (unsigned long long)t->send_errors, p,
		       (unsigned long long)t->stream_starts, p, (unsigned long long)t->stream_stops, p, t->level_target,
		       p, t->level_min, p, t->level_max, p, t->level_avg_milli / 1000.0, p, t->late_max_ns, p, t->pto_ns,
		       p, t->transport, p, t->huge, p, t->late_worst_ns, p, t->late_worst_wake_ns, p,
		       (unsigned long long)t->late_last_ns, p, (unsigned long long)t->skipped);
	}
	for (unsigned i = 0; i < m.n_listeners && i < MILAN_MEDIA_MAX_AAF; ++i) {
		char p[16];
		snprintf(p, sizeof p, i == 0 ? "listener" : "listener%u", i);
		const struct milan_media_listener *l = &m.listener[i];
		printf("%s_active=%u\n%s_locked=%u\n%s_pitch=%u\n%s_stream_id=%016llx\n"
		       "%s_frames_rx=%llu\n%s_seq_mismatch=%llu\n%s_late_timestamp=%llu\n"
		       "%s_early_timestamp=%llu\n%s_unsupported_format=%llu\n%s_media_locked=%llu\n"
		       "%s_media_unlocked=%llu\n%s_jumps=%llu\n%s_stream_interrupted=%llu\n"
		       "%s_timestamp_uncertain=%llu\n%s_media_restarts=%llu\n"
		       "%s_underruns=%llu\n%s_align_min_ns=%d\n%s_align_max_ns=%d\n"
		       "%s_align_avg_ns=%d\n%s_margin_min_ns=%d\n%s_in_flight_ns=%lld\n"
		       "%s_transport=%u\n%s_huge=%u\n%s_xsk_drops=%llu\n",
		       p, l->active, p, l->locked, p, l->pitch, p, (unsigned long long)l->stream_id, p,
		       (unsigned long long)l->frames_rx, p, (unsigned long long)l->seq_mismatch, p,
		       (unsigned long long)l->late_timestamp, p, (unsigned long long)l->early_timestamp, p,
		       (unsigned long long)l->unsupported_format, p, (unsigned long long)l->media_locked, p,
		       (unsigned long long)l->media_unlocked, p, (unsigned long long)l->jumps, p,
		       (unsigned long long)l->stream_interrupted, p, (unsigned long long)l->timestamp_uncertain, p,
		       (unsigned long long)l->media_restarts, p, (unsigned long long)(l->underruns + m.playout.underruns),
		       p, l->align_min_ns, p, l->align_max_ns, p, l->align_avg_ns, p, l->margin_min_ns, p,
		       (long long)l->in_flight_ns, p, l->transport, p, l->huge, p, (unsigned long long)l->xsk_drops);
	}
	const struct milan_media_playout *po = &m.playout;
	printf("playout_active=%u\nplayout_locked=%u\nplayout_pitch=%u\nplayout_frames=%llu\nplayout_underruns=%llu\n"
	       "playout_placements=%llu\nplayout_jumps=%llu\nplayout_err_min_ns=%d\nplayout_err_max_ns=%d\n"
	       "playout_err_avg_ns=%d\nplayout_queue_frames=%d\nplayout_usb_latency_ns=%lld\n",
	       po->active, po->locked, po->pitch, (unsigned long long)po->frames, (unsigned long long)po->underruns,
	       (unsigned long long)po->placements, (unsigned long long)po->jumps, po->err_min_ns, po->err_max_ns,
	       po->err_avg_ns, po->queue_frames, (long long)po->post_ns);
	const struct milan_media_crf *x = &m.crf;
	printf("crf_active=%u\ncrf_locked=%u\ncrf_stream_id=%016llx\ncrf_pdus=%llu\ncrf_seq_mismatch=%llu\n"
	       "crf_late_timestamp=%llu\ncrf_early_timestamp=%llu\ncrf_unsupported_format=%llu\n"
	       "crf_timestamp_uncertain=%llu\ncrf_media_restarts=%llu\ncrf_media_locked=%llu\n"
	       "crf_media_unlocked=%llu\ncrf_stream_interrupted=%llu\ncrf_grid_breaks=%llu\ncrf_rate_ppb=%lld\n"
	       "crf_step_err_max_ns=%d\ncrf_margin_min_ns=%d\n",
	       x->active, x->locked, (unsigned long long)x->stream_id, (unsigned long long)x->pdus,
	       (unsigned long long)x->seq_mismatch, (unsigned long long)x->late_timestamp,
	       (unsigned long long)x->early_timestamp, (unsigned long long)x->unsupported_format,
	       (unsigned long long)x->timestamp_uncertain, (unsigned long long)x->media_restarts,
	       (unsigned long long)x->media_locked, (unsigned long long)x->media_unlocked,
	       (unsigned long long)x->stream_interrupted, (unsigned long long)x->grid_breaks,
	       (long long)x->rate_ppb, x->step_err_max_ns, x->margin_min_ns);
	const struct milan_media_crf_tx *y = &m.crf_tx;
	printf("crftx_active=%u\ncrftx_stream_id=%016llx\ncrftx_dest_mac=%012llx\ncrftx_pdus=%llu\n"
	       "crftx_send_errors=%llu\ncrftx_starts=%llu\ncrftx_stops=%llu\n",
	       y->active, (unsigned long long)y->stream_id, (unsigned long long)y->dest_mac,
	       (unsigned long long)y->pdus, (unsigned long long)y->send_errors, (unsigned long long)y->stream_starts,
	       (unsigned long long)y->stream_stops);
	// what GET_COUNTERS serves for each stream (media.h): valid mask, bind count,
	// quadlets; the CRF streams follow the AAF ones
	struct {
		char name[32];
		const struct milan_counters *c;
	} served[2 * MILAN_MEDIA_MAX_AAF + 2];
	unsigned ns = 0;
	for (unsigned i = 0; i < m.n_talkers && i < MILAN_MEDIA_MAX_AAF; ++i, ++ns) {
		snprintf(served[ns].name, sizeof served[ns].name, "milan_stream_output%u", i);
		served[ns].c = &m.talker[i].milan;
	}
	snprintf(served[ns].name, sizeof served[ns].name, "milan_stream_output%u", m.n_talkers);
	served[ns++].c = &y->milan;
	for (unsigned i = 0; i < m.n_listeners && i < MILAN_MEDIA_MAX_AAF; ++i, ++ns) {
		snprintf(served[ns].name, sizeof served[ns].name, "milan_stream_input%u", i);
		served[ns].c = &m.listener[i].milan;
	}
	snprintf(served[ns].name, sizeof served[ns].name, "milan_stream_input%u", m.n_listeners);
	served[ns++].c = &x->milan;
	for (unsigned k = 0; k < ns; ++k) {
		const struct milan_counters *c = served[k].c;
		printf("%s=valid:%03x binds:%u", served[k].name, c->valid, c->binds);
		for (unsigned q = 0; q < MILAN_COUNTERS; ++q) {
			printf(" %u", c->value[q]);
		}
		printf("\n");
	}
	return 0;
}
