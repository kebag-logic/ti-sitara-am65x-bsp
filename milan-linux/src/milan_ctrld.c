// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// milan_ctrld.c - the Milan control plane of the PocketBeagle 2 USB-to-Milan
// bridge: milan-fpga's Mark II control-plane firmware, unchanged, on the soft
// fabric (softfab.h), with the integrator's ports wired to Linux.
//
// THE BOOT is the split platform's (sw/firmware/ctrl/plat/ctrl_plat.c,
// ctrl_plat_boot), in its order, with the steps that program fabric CSRs left
// to the soft fabric:
//   4    the generated AEM image (config/aecp_entity_gen.h) is verified
//        against the CRC its generator emitted (aecp_image_load). Its
//        identity is the config's; this board's is eth0's MAC, so a copy of
//        the verified image takes eth0's in the three mac-derived fields
//        (ENTITY entity_id, AVB_INTERFACE mac_address and clock_identity) and
//        is loaded against its own CRC: that copy is the host AEM store;
//   5    the application (ADP, ACMP, MAAP), AECP and contract 2.3's face are
//        composed (ctrl_app_compose, ctrl_app_compose_aecp,
//        ctrl_app_aecp_attach_face). The face's windows and commits are
//        answered by the datapath behind it here (aecp_far.h);
//   6-7  the saved state is read and applied through AECP's owner
//        (aecp_nvm_init, acmp_nvm_init on its port, nvm_store_boot), the
//        store's tick and step joining the loop;
//   8    the mailbox opens with ADP held (ctrl_app_open_held), and AECP is
//        released at the store's accepted terminal with the face
//        acknowledged (ctrl_app_open_aecp);
//   9    Ethernet ADP starts when AECP and ACMP accept requests. MAAP assigns
//        media destinations independently.
// Two of the platform's parts have no counterpart: SRP is not attached (the
// bridge has no SRP yet, #14), and the receive monitor's per-input format
// contexts (#946) are fabric registers for AAF inputs above 0, of which this
// entity has none. A stage that refuses ends the program, as the platform's
// leaves its entity disabled.
//
// The integrator's ports land here (the AECP bridge wraps ACMP's, so the lock
// is AECP's and the bindings are persisted through the store's state port):
//
//   port                          here
//   ----------------------------  --------------------------------------------
//   acmp_env.locked               never locked here: the bridge answers with
//                                 AECP's lock
//   acmp_env.source               the talker's stream: the entity MAC and the
//                                 source index as stream_id, MAAP's address
//   acmp_env.srp                  the listener's settled stream, published for
//                                 the media plane; with -n (no SRP domain: a
//                                 direct link, no MSRP bridge), its talker also
//                                 counts as registered, so the sink holds
//                                 SETTLED_RSV_OK instead of re-probing every
//                                 TMR_NO_TK
//   acmp_env.persist              the binding's record posted to the binding
//                                 log's writer, which writes it, synced,
//                                 behind the response: on the medium within
//                                 its window (env_persist, binding_log.h)
//   acmp_env.changed              logged: the bridge notifies AECP's
//                                 controllers
//   maap_allocation               the MAAP range, published for the media
//                                 plane and read back by acmp_env.source
//   aecp_ports.random             the loop's millisecond clock, the platform's
//
// What the media plane needs is in the datapath block (datapath.h).

#define _GNU_SOURCE
#include "diagnostics.h"
#include <errno.h>
#include <getopt.h>
#include <inttypes.h>
#include <signal.h>
#include <stdarg.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <syslog.h>
#include <sys/timex.h>
#include <time.h>
#include <unistd.h>

#include "acmp_nvm.h"
#include "binding_log.h"
#include "cluster_names.h"
#include "maap_store.h"
#include "crc32.h"
#include "aecp_entity_gen.h"
#include "aecp_far.h"
#include "aecp_image.h"
#include "cbs_qdisc.h"
#include "ctrl_app_aecp.h"
#include "datapath.h"
#include "entity_conf.h"
#include "identify.h"
#include "media.h"
#include "model_update.h"
#include "nvm_file.h"
#include "nvm_store.h"
#include "softfab.h"
#include "usb_control.h"
#include "srp_mbx.h"
#include "wire.h"

#define DEFAULT_VLAN 2u                 // Milan v1.2 4.2.7: the SR class default VID
#define CLASS_A_PCP 3u                  // the talker's PCP, SR class A (avb.env AVB_CLASS_A_PRIO)
#define SHUTDOWN_MS 200u                // service time left for ENTITY_DEPARTING
// At the exit, the longest wait for the journal's writer to put the last save
// on the card (nvm_file_drain); on the board under load a sync takes up to
// 140 ms. Every wait of the exit after the departure (the binding log's and
// MAAP's writers, that drain, the identify and USB link workers' joins) ends
// no later than EXIT_DEADLINE_MS after the SIGTERM: a worker not done by then
// is left running, the process exiting. The departure summary follows, a few
// lines: the exit ends about EXIT_DEADLINE_MS after the SIGTERM at the latest,
// inside milan-bridge.sh's grace before SIGKILL (30 polls of 0.1 s, 3 s or more).
#define NVM_DRAIN_MS 1500u
#define EXIT_DEADLINE_MS 2300u
// The most store steps the exit takes to finish a save (settle_store): a save
// is a few hundred, each a few microseconds on the file port.
#define SETTLE_STEPS 20000u
#define STREAM_PORT_INPUT 0x000Eu       // IEEE 1722.1-2021 Table 7-1, the maps' port types
#define STREAM_PORT_OUTPUT 0x000Fu

static struct {
	const char *ifname;
	const char *identify_input;
	const struct identify_source *identify_source; // -b
	const char *identify_led;
	const char *entity_path;
	const char *gptp_shm;           // flexptpd's status block, NULL for none
	const char *dp_name;
	const char *media_name;         // milan-mediad's block, for AECP's counters
	const char *journal;            // the saved-state journal file, NULL for one in memory
	const char *cluster_names;      // the AUDIO_CLUSTERs' names for the USB gadget, NULL for none
	uint16_t vlan;
	unsigned link_mbps;             // -L: the link rate SRP admits against, 0 for sysfs' speed
	unsigned gptp_poll_ms;
	unsigned aecp_burst;            // -R: the AECP ingress bucket
	unsigned aecp_refill_ms;
	uint32_t cbs_parent;            // -Q: the class A cbs qdisc's parent class, 0 for none
	const char *firmware_version;   // -F: the ENTITY's firmware_version, NULL or "" for the generated one
	const char *serial_number;      // -S: the ENTITY's serial_number, NULL or "" for the generated one
	bool use_syslog;
	bool no_srp;
	bool adp_link_up;
	int verbose;
} opt = {
	.ifname = "eth0",
	.identify_led = "auto",
	.identify_source = NULL,        // pb2-identify unless -b says otherwise
	.entity_path = "/etc/milan/entity.conf",
	.gptp_shm = NULL,               // "flexptpd.<interface>" unless -g says otherwise
	.dp_name = MILAN_DP_NAME,
	.media_name = MILAN_MEDIA_NAME,
	.journal = "/var/lib/milan/journal.bin",
	.vlan = DEFAULT_VLAN,
	.gptp_poll_ms = 100u,
	.aecp_burst = 255u,
	.aecp_refill_ms = 1u,
};

static bool gptp_none;                  // -g none: no gPTP plane
static char gptp_default[64];

// sinks whose talker attribute the no-SRP mode owes the ACMP core, delivered
// from the main loop: a port never calls back into a core (milan-fpga #678)
static bool tk_owed[ACMP_MAX_SINKS];

static volatile sig_atomic_t stop_requested;
static volatile sig_atomic_t dump_requested;
// when the first SIGTERM or SIGINT came (CLOCK_MONOTONIC, us), for the exit's
// timing line and deadline; lock-free, so safe in the handler, on 64-bit targets
// (the PocketBeagle 2's arm64; check atomic_is_lock_free on a 32-bit one)
static _Atomic int64_t stop_at_us;

static struct softfab fab;
static struct ctrl_app app;
static struct cbs_qdisc cbs = {.fd = -1};
static struct ctrl_app_config app_cfg;
static struct entity_conf econf;
static struct acmp_config acmp_cfg;
static struct milan_dp *dp;
static struct nvm_flash journal_port;
static struct binding_log blog;         // each binding, durable within its window after its answer
static struct maap_store maap_saved;
_Static_assert(BINDING_LOG_PAYLOAD == ACMP_BINDING_BYTES, "a binding log record holds ACMP's binding record");
static struct aecp_far far;

// The application's pool, carved by the composition for lwSRP's port: the
// entity-sized classes srp_mbx.c defines, in the arena it sizes (plus the
// allocator's own bytes, checked at start), as the split platform carves it.
static max_align_t pool_arena[(SRP_POOL_ARENA_BYTES + 4096u) / sizeof(max_align_t)];

// SRP (milan-fpga's F4 adapter over lwSRP), unless -n: every source declared
// from the AEM's STREAM_OUTPUT formats, its licence published for the media
// plane (the datapath block's `licensed`)
static struct srp_mbx srp;
static struct srp_mbx_config srp_cfg;
static struct srp_source srp_sources[MBX_N_IF][CTRL_SRP_SOURCES];
static struct mbx_model_pub srp_pub;    // the publication block as last published
static uint32_t far_settings;           // the far side's committed settings as last published
static uint32_t far_map_edits;          // the far side's finished map edits as last published

// ---- the host AEM store and AECP's state: the platform's storage, sized by the generated image ----

static struct aecp_model model;
static struct aecp_descriptor descriptors[AECP_ENTITY_DESCRIPTORS];
static uint8_t values[AECP_ENTITY_VALUE_BYTES];
static struct aecp_event events[AECP_ENTITY_DESCRIPTORS];
static uint32_t latency[AECP_ENTITY_OUTPUTS];
#if AECP_MBX_OWED_SLOTS != 0u
static struct aecp_owed owed[AECP_MBX_OWED_SLOTS];
#endif
static struct aecp_mapping map_rows[AECP_ENTITY_MAP_ROWS];
static struct aecp_mapping map_scratch[AECP_ENTITY_MAP_MAX];
static struct aecp_map maps[AECP_ENTITY_MAPS] = AECP_ENTITY_MAPS_INIT(map_rows);
static const struct aecp_name_run names[AECP_ENTITY_NAME_RUNS] = AECP_ENTITY_NAME_RUNS_INIT;
// the verified image with this board's identity: the descriptors' defaults point into it
static uint8_t board_image[sizeof aecp_entity_image];

static struct aecp_mbx aecp;
static struct aecp_config aecp_cfg;
static struct aecp_ports aecp_platform;
static struct aecp_face face;
static struct ctrl_app_aecp bridge;
static struct aecp_nvm state;
static struct acmp_nvm binding;
// binding's port as the restore sees it: a saved entity_name that is a former
// factory default is refused, so the model's default stands (model_update.h)
static struct nvm_state restore_port;
static bool former_name;

_Static_assert(CTRL_SRP_SOURCES <= ACMP_MAX_SOURCES && CTRL_SRP_SINKS <= ACMP_MAX_SINKS,
	       "the generated stream counts fit ACMP");
_Static_assert(CTRL_SRP_SOURCES <= MILAN_DP_MAX_SOURCES && CTRL_SRP_SINKS <= MILAN_DP_MAX_SINKS,
	       "the generated stream counts fit the datapath block");
_Static_assert(CTRL_AEM_STREAM_INPUTS <= AECP_FAR_STREAMS && CTRL_AEM_STREAM_OUTPUTS <= AECP_FAR_STREAMS,
	       "the generated streams fit the far side's format table");

// ---- logging -----------------------------------------------------------------

// One line a call, from the loop or from the binding log's writer thread
// (binding_saved): on stderr the line and its newline are written under the
// stream's lock, so a line of the other thread never lands between them.
static void say(int level, const char *fmt, ...)
{
	if (level == LOG_DEBUG && opt.verbose < 1) {
		return;
	}
	va_list ap;
	va_start(ap, fmt);
	if (opt.use_syslog) {
		vsyslog(level, fmt, ap);
	} else {
		flockfile(stderr);
		vfprintf(stderr, fmt, ap);
		fputc('\n', stderr);
		funlockfile(stderr);
	}
	va_end(ap);
}

// shlan_printf and the firmware's debug prints
static void debug_sink(void *ctx, const char *text, size_t len)
{
	(void)ctx;
	if (opt.verbose >= 2) {
		say(LOG_DEBUG, "fw: %.*s", (int)len, text);
	}
}

// ---- the integrator's ports ---------------------------------------------------

// AECP's bridge answers the lock (ctrl_app_aecp.c); the platform holds none of its own
static bool env_locked(void *ctx, uint64_t *controller_entity_id)
{
	(void)ctx;
	*controller_entity_id = 0u;
	return false;
}

static void env_source(void *ctx, unsigned index, struct acmp_source_state *out)
{
	(void)ctx;
	memset(out, 0, sizeof *out);
	if (index < MILAN_DP_MAX_SOURCES) {
		const struct milan_dp_source *s = &dp->sources[index];
		out->dest_mac_valid = s->dest_mac_valid != 0u;
		out->stream.stream_id = s->stream_id;
		out->stream.dest_mac = s->dest_mac;
		out->stream.vlan_id = s->vlan_id;
	}
}

static void env_srp(void *ctx, unsigned sink, const struct acmp_stream *stream)
{
	(void)ctx;
	if (sink >= MILAN_DP_MAX_SINKS) {
		return;
	}
	milan_dp_begin(dp);
	struct milan_dp_sink *k = &dp->sinks[sink];
	k->listening = stream != NULL;
	k->stream_id = stream != NULL ? stream->stream_id : 0u;
	k->dest_mac = stream != NULL ? stream->dest_mac : 0u;
	k->vlan_id = stream != NULL ? stream->vlan_id : 0u;
	milan_dp_end(dp);
	if (sink < ACMP_MAX_SINKS) {
		tk_owed[sink] = opt.no_srp && stream != NULL;
	}
	if (stream != NULL) {
		say(LOG_INFO, "sink %u: listening to stream %016llx at %012llx, VLAN %u", sink,
		    (unsigned long long)stream->stream_id, (unsigned long long)stream->dest_mac, stream->vlan_id);
	} else {
		say(LOG_INFO, "sink %u: stopped", sink);
	}
}

static bool diagnostics;

static int64_t mono_us(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (int64_t)ts.tv_sec * 1000000 + ts.tv_nsec / 1000;
}

// Milan v1.2 5.5.3.5.3 and 5.5.3.5.5: a BIND_RX or UNBIND_RX saves the binding
// in non-volatile memory and responds. ACMP calls this before it offers the
// response (tsn-c-stack ACMP-14). The binding is posted to the binding log's
// writer here and the response leaves at once: the writer writes the record,
// synced, behind it (binding_log.h, THE WINDOW). The save no longer comes
// before the response, as patch 0005 reads those clauses: a medium that holds
// a synced write for 669 ms (the desk farm's) held the UNBIND_RX response past
// the controller's 500 ms (IEEE 1722.1-2021 Table 8.1), and the owner's rule
// is that the entity answers under any load of its user space, the disk's
// included. What a power cut inside the window costs is that sink's last
// change, never the log or the journal. The store saves the binding too,
// after its debounce, when the bridge marks the record at delivery
// (ctrl_app_aecp.c).
static void env_persist(void *ctx, unsigned sink)
{
	(void)ctx;
	uint8_t record[ACMP_BINDING_BYTES];
	if (acmp_binding_latch(&app.acmp.acmp, sink, record)) {
		binding_log_post(&blog, sink, record);
	}
}

// The writer's report of each record it wrote, on its thread: the write's own
// time, and the time since the record was posted, just before its response
static void binding_saved(void *ctx, unsigned sink, int rc, int64_t write_ns, int64_t posted_ns)
{
	(void)ctx;
	if (!diagnostics && rc == 0)
		return;
	if (rc == 0) {
		say(LOG_INFO, "sink %u: binding saved in %lld us, %lld us after its answer", sink,
		    (long long)(write_ns / 1000), (long long)(posted_ns / 1000));
	} else {
		say(LOG_ERR, "sink %u: binding not saved: %s (%lld us); again in %u ms unless a newer one comes", sink,
		    strerror(-rc), (long long)(write_ns / 1000), BINDING_LOG_RETRY_MS);
	}
}

// The binding log over the store's restore at boot: each sink's binding
// answered last (binding_log.h), where it differs from the store's, and the
// store's record marked so its next save takes it
static void restore_bindings(void)
{
	unsigned newer = 0;
	for (unsigned k = 0; k < acmp_cfg.n_sinks; ++k) {
		uint8_t logged[ACMP_BINDING_BYTES], stored[ACMP_BINDING_BYTES];
		if (!binding_log_latest(&blog, k, logged) || !acmp_binding_latch(&app.acmp.acmp, k, stored) ||
		    memcmp(logged, stored, sizeof logged) == 0) {
			continue;
		}
		if (acmp_restore_binding(&app.acmp.acmp, k, logged, sizeof logged) == ACMP_RESTORE_APPLIED) {
			nvm_store_changed(NVM_G_BIND, k);
			newer++;
		}
	}
	say(LOG_INFO, "binding log: %u binding%s newer than the store's", newer, newer == 1u ? "" : "s");
}

// The bound state into the datapath block, and the count of not-bound to bound
// changes that zeroes an input's Milan counters (Milan v1.2 5.3.8.10), at the
// owner's boundary: the publication's BINDING.BOUND, which ACMP writes before
// it answers BIND_RX or UNBIND_RX, and for a binding the saved state restores
// at boot (softfab.h). Each edge is seen in the write that makes it, so a
// burst that unbinds and binds again within one loop pass counts its binding,
// and the count is in the block before the response leaves or a later
// GET_COUNTERS is answered (aecp_far.c). Inside the firmware's write: no call
// back into it, and the block is never inside another update here.
static void sink_bound(void *ctx, unsigned sink, bool bound)
{
	(void)ctx;
	if (dp == NULL || sink >= MILAN_DP_MAX_SINKS) {
		return;
	}
	milan_dp_begin(dp);
	dp->sinks[sink].bound = bound;
	dp->sinks[sink].binds += bound ? 1u : 0u;
	milan_dp_end(dp);
}

// A bound sink re-patched to another talker (BIND_RX with no UNBIND_RX: the
// BOUND bit never moves) is a new binding too (Milan v1.2 5.3.8.2, 5.5.2.4):
// counted as one, so its counters start from zero (listener.c follow) and read
// zero until they do (aecp_far.c), as after a not-bound to bound change. A
// BIND_RX to the talker it is bound to is not (5.5.3.5.43 step 2). ACMP tells
// the change once it has answered, before it serves the next command.
static void env_changed(void *ctx, unsigned sink)
{
	(void)ctx;
	const struct acmp_sink *k = &app.acmp.acmp.sinks[sink];
	say(LOG_INFO, "sink %u: %s, talker %016llx/%u, acmp status %u", sink, k->bound ? "bound" : "unbound",
	    (unsigned long long)k->binding.talker_entity_id, k->binding.talker_unique_id, k->acmp_status);
	static struct {
		bool bound;
		uint64_t talker;
		uint16_t unique_id;
	} last[MILAN_DP_MAX_SINKS];
	if (sink >= MILAN_DP_MAX_SINKS) {
		return;
	}
	bool repatched = k->bound && last[sink].bound && (k->binding.talker_entity_id != last[sink].talker ||
							   k->binding.talker_unique_id != last[sink].unique_id);
	last[sink].bound = k->bound;
	last[sink].talker = k->binding.talker_entity_id;
	last[sink].unique_id = k->binding.talker_unique_id;
	if (repatched && dp != NULL) {
		say(LOG_INFO, "sink %u: re-patched to another talker, a new binding", sink);
		milan_dp_begin(dp);
		dp->sinks[sink].binds += 1u;
		milan_dp_end(dp);
	}
}

static const struct acmp_env acmp_env = {
	NULL, env_locked, env_source, env_srp, env_persist, env_changed,
};

// PAAD-AE owns its startup and link-up draws. Source destinations remain
// unavailable to ACMP and the media plane until MAAP grants them.
// -A: the caller opened the port for this start, so a link already up at
// enable is that open's link-up (IEEE 1722.1-2021 Figure 6-3), not a startup.
static void enable_ethernet_adp(bool enable)
{
	if (enable && opt.adp_link_up) {
		adp_enable_after_link_up(&app.adp.ifs[0].adp);
		return;
	}
	adp_set_enable(&app.adp.ifs[0].adp, enable);
}

static void maap_allocated(void *ctx, unsigned interface, uint64_t base, uint16_t count, bool valid)
{
	(void)ctx;
	(void)interface;
	// The next start probes this range first; only a preference (maap_store.h).
	if (valid) maap_store_allocated(&maap_saved, base, count);
	milan_dp_begin(dp);
	dp->maap_valid = valid;
	dp->maap_base = base;
	dp->maap_count = count;
	for (unsigned i = 0; i < dp->n_sources; ++i) {
		struct milan_dp_source *s = &dp->sources[i];
		s->dest_mac_valid = valid && i < count;
		s->dest_mac = s->dest_mac_valid ? base + i : 0u;
	}
	milan_dp_end(dp);
	if (valid) {
		say(LOG_INFO, "MAAP: %u addresses from %012llx", count, (unsigned long long)base);
	} else {
		say(LOG_INFO, "MAAP: no addresses");
	}
}

// the platform's random port: the loop's millisecond clock, as on the split target
static uint32_t random_value(void *ctx)
{
	(void)ctx;
	return mbx_now_ms();
}

// ---- status ------------------------------------------------------------------

// The board has no RTC: until NTP sets the clock, syslog stamps a line in
// January 1970. The line therefore says when it was logged since boot, and
// whether the wall clock was synchronised (adjtimex), or that the read failed.
static void report_store(const char *when)
{
	if (!diagnostics)
		return;
	const struct nvm_status *s = nvm_store_status();
	struct timespec up;
	clock_gettime(CLOCK_BOOTTIME, &up);
	struct timex clock = {.modes = 0};
	int state = adjtimex(&clock);
	const char *wall = state == -1 ? "state unknown" : state == TIME_ERROR ? "not synchronised" : "synchronised";
	say(LOG_INFO,
	    "saved state %s (%s): slot %s seq %u (A %u, B %u) | bindings %s, rest %s | phase %d dirty %d pending %d "
	    "| commits %u ok, %u failed, %u skipped | unread 0x%x read faults %u legacy 0x%x "
	    "| %lld.%03ld s since boot, wall clock %s",
	    when, opt.journal != NULL ? opt.journal : "in memory", s->auth == 0 ? "A" : s->auth == 1 ? "B" : "none",
	    s->seq, s->seq_a, s->seq_b,
	    s->bind_terminal == NVM_T_COMPLETE ? "restored" : s->bind_terminal == NVM_T_BLANK ? "blank" : "other",
	    s->terminal == NVM_T_CLOSED ? "closed" : s->terminal == NVM_T_COMPLETE ? "restored"
	    : s->terminal == NVM_T_BLANK ? "blank" : "other", (int)s->phase,
	    s->dirty, s->pending, s->commits_ok, s->commits_failed, s->commits_skipped, s->unread, s->read_faults,
	    s->legacy, (long long)up.tv_sec, up.tv_nsec / 1000000L, wall);
}

// The journal's writer (nvm_file.h): what it put in the file and on the media;
// how: "drained" or "NOT drained in N ms" at the exit, "writer running" for
// SIGUSR1.
static void report_media(const char *how)
{
	struct nvm_file_stats m;
	nvm_file_stats(&m);
	// the card's own state: the store's commits count saves in RAM, not on the card
	char card[64] = "ok";
	if (m.failing != NULL) {
		snprintf(card, sizeof card, "%s failing for %u ms", m.failing, m.failing_ms);
	}
	say(LOG_INFO,
	    "saved state media: %s | %llu operations, %llu in the file, %llu synced | write errors %lu refused %lu "
	    "| longest pwrite %u ms fdatasync %u ms | card: %s",
	    how, (unsigned long long)m.issued,
	    (unsigned long long)m.written, (unsigned long long)m.synced, m.write_errors, m.refused,
	    (m.write_max_us + 999u) / 1000u, (m.sync_max_us + 999u) / 1000u, card);
}

// Where the exit's time went, from the SIGTERM: the instants the exit passed,
// in its order (exit_mark), each phase in whole milliseconds. With the
// departure summary after it, a receipt of the exit's last four lines accounts
// for the whole of milan-bridge.sh's grace.
enum { EXIT_SIGNAL, EXIT_LOOP, EXIT_IDENTIFY, EXIT_DEPART, EXIT_SAVE, EXIT_LOGS, EXIT_MEDIA, EXIT_WORKERS, EXIT_MARKS };
static int64_t exit_at_us[EXIT_MARKS];

static void exit_mark(int which)
{
	if (diagnostics || which == EXIT_LOOP)
		exit_at_us[which] = mono_us();
}

// The exit's deadline (CLOCK_MONOTONIC, us): EXIT_DEADLINE_MS after the SIGTERM
static int64_t exit_deadline_us;

// What is left of it, in ms
static unsigned exit_left_ms(void)
{
	int64_t left = (exit_deadline_us - mono_us()) / 1000;
	return left <= 0 ? 0u : (unsigned)left;
}

// The exit's timing line; workers left running at the deadline are named
static void report_exit(const char *const *left, unsigned n_left)
{
	if (!diagnostics) {
		for (unsigned k = 0; k < n_left; ++k)
			say(LOG_WARNING, "worker still running: %s", left[k]);
		return;
	}
	exit_at_us[EXIT_SIGNAL] = atomic_load(&stop_at_us);
	if (exit_at_us[EXIT_SIGNAL] == 0) {
		exit_at_us[EXIT_SIGNAL] = exit_at_us[EXIT_LOOP];
	}
	unsigned ms[EXIT_MARKS];
	for (int k = 1; k < EXIT_MARKS; ++k) {
		ms[k] = (unsigned)((exit_at_us[k] - exit_at_us[k - 1] + 500) / 1000);
	}
	char running[64] = "";
	for (unsigned k = 0; k < n_left; ++k) {
		size_t at = strlen(running);
		snprintf(running + at, sizeof running - at, "%s%s", k == 0 ? " | left running: " : ", ", left[k]);
	}
	say(LOG_INFO,
	    "exit timing: %u ms from the SIGTERM | loop %u identify %u departing %u save %u logs %u media %u "
	    "workers %u%s",
	    (unsigned)((exit_at_us[EXIT_WORKERS] - exit_at_us[EXIT_SIGNAL] + 500) / 1000), ms[EXIT_LOOP],
	    ms[EXIT_IDENTIFY], ms[EXIT_DEPART], ms[EXIT_SAVE], ms[EXIT_LOGS], ms[EXIT_MEDIA], ms[EXIT_WORKERS],
	    running);
}

// The saved state at the exit. A change still inside the store's debounce
// (DR2a), or a save the loop had under way, is saved now, the store's steps
// taken back to back: on the file port every flash operation ends in the RAM
// image (src/nvm_file.h), so a whole save is a few hundred bounded steps,
// about a millisecond, and the card is then the writer's (nvm_file_drain).
// Nothing else is served meanwhile, so no change joins. The store keeps its
// rules: one forced attempt, refused inside a failed one's backoff or for an
// abandoned work set (nvm_store_commit_now), and report_store says what is
// left. A writer HELD at boot (an unread slot) writes nothing.
static void settle_store(void)
{
	const struct nvm_status *s = nvm_store_status();
	bool forced = false;
	for (unsigned k = 0; k < SETTLE_STEPS; ++k) {
		if (s->phase == NVM_P_OFF || s->phase == NVM_P_HELD) {
			return;
		}
		if (s->phase == NVM_P_IDLE) {
			if ((!s->dirty && !s->pending) || forced || !nvm_store_commit_now()) {
				return;
			}
			forced = true;
		}
		nvm_store_service();
	}
}

// A lower idle slope waits this long. A withdrawn stream's frames go on until
// the media plane next reads the datapath block (talker.c, every 10 ms), and
// they must leave at the slope that reserved them, not queue behind a lower
// one: at a slope of 0 the class would hold them until a new reservation.
#define SHAPER_DECREASE_HOLD_MS 1000u

static struct {
	uint32_t set_bps;       // the slope on the qdisc
	uint32_t want_bps;      // SRP's latest
	int64_t lower_at_us;    // when want_bps, lower, may be set (mono_us); 0 for none owed
	int last_err;
} shaper;

// A refusal leaves set_bps at the slope the qdisc has: the next SRP slope is
// weighed against it, and a link-rate change sets it again. A refusal is logged
// when its error differs from the last one.
static void shaper_set(uint32_t bps)
{
	int err = cbs_qdisc_set(&cbs, bps, srp_cfg.link_rate_bps);
	if (err == 0) {
		shaper.set_bps = bps;
		say(LOG_INFO, "shaper: class A idle slope %u b/s on the cbs qdisc at %x:%x", bps, cbs.parent >> 16,
		    cbs.parent & 0xFFFFu);
	} else if (err != shaper.last_err) {
		say(LOG_WARNING, "shaper: the cbs qdisc at %x:%x refused the idle slope %u b/s: %s", cbs.parent >> 16,
		    cbs.parent & 0xFFFFu, bps, strerror(-err));
	}
	shaper.last_err = err;
}

// The class A shaper's idle slope, the admitted bandwidth SRP published
// (802.1Q-2018 34.3, Milan v1.2 4.3.3.2), on the cbs qdisc -Q names. A higher
// slope is set at once, before the licence it carries opens (srp_licence). A
// lower one is set SHAPER_DECREASE_HOLD_MS after the last fall (shaper_poll),
// once the streams it no longer carries have stopped and their frames left.
static void shaper_follow(uint32_t idle_slope_bps)
{
	if (cbs.fd < 0) {
		return;
	}
	shaper.want_bps = idle_slope_bps;
	if (idle_slope_bps >= shaper.set_bps) {
		shaper.lower_at_us = 0;
		if (idle_slope_bps > shaper.set_bps) {
			shaper_set(idle_slope_bps);
		}
	} else {
		shaper.lower_at_us = mono_us() + (int64_t)SHAPER_DECREASE_HOLD_MS * 1000;
	}
}

// Each loop pass: a lower slope whose hold is over
static void shaper_poll(void)
{
	if (shaper.lower_at_us != 0 && mono_us() >= shaper.lower_at_us) {
		shaper.lower_at_us = 0;
		shaper_set(shaper.want_bps);
	}
}

// The publication block's SRP words into the datapath block, when they change:
// each source's declaration, the admitted idle slope and the Domain. An adopted
// Domain's VID is the one SRP declares the Talkers on (srp_mbx.c change_domain),
// so the streams and ACMP's answers (env_source) carry it too.
static void publish_srp(void)
{
	struct mbx_model_pub p;
	mbx_model_pub_view(&fab.model, 0, &p);
	if (p.talker_decl == srp_pub.talker_decl && p.idle_slope_bps == srp_pub.idle_slope_bps &&
	    p.vid == srp_pub.vid && p.priority == srp_pub.priority && p.adopted == srp_pub.adopted) {
		return;
	}
	uint16_t vid = p.adopted && p.vid != 0u ? p.vid : opt.vlan;
	milan_dp_begin(dp);
	for (unsigned n = 0; n < dp->n_sources && n < MILAN_DP_MAX_SOURCES; ++n) {
		dp->sources[n].declared = (p.talker_decl >> n) & 1u;
		dp->sources[n].vlan_id = vid;
	}
	dp->idle_slope_bps = p.idle_slope_bps;
	dp->sr_vid = p.vid;
	dp->sr_priority = p.priority;
	dp->sr_adopted = p.adopted;
	milan_dp_end(dp);
	if (p.idle_slope_bps != srp_pub.idle_slope_bps || p.vid != srp_pub.vid || p.adopted != srp_pub.adopted) {
		say(LOG_INFO, "SRP: Domain VID %u priority %u%s, idle slope %u b/s, talkers declared 0x%x", p.vid,
		    p.priority, p.adopted ? " (adopted)" : "", p.idle_slope_bps, p.talker_decl);
	}
	if (p.idle_slope_bps != srp_pub.idle_slope_bps) {
		shaper_follow(p.idle_slope_bps);
	}
	srp_pub = p;
}

static uint32_t started_pub;            // the sinks' BINDING.STARTED last published, a bit each
static bool started_published;

// The publication's BINDING.STARTED into the datapath block, when it changes:
// STOP_STREAMING and START_STREAMING on a STREAM_INPUT (Milan v1.2 5.4.2.19,
// 5.4.2.20), and a BIND_RX with STREAMING_WAIT, which binds it stopped. The
// fabric's datapath discards the AVTPDUs of a sink that is bound and not
// started (mbx_contract.h); milan-mediad's inputs do here (datapath.h,
// milan_dp_sink_receives). Read at each loop pass, before the pump can wait,
// so a stop takes hold in the pass that answers it or the next.
static void publish_started(void)
{
	struct mbx_model_pub p;
	mbx_model_pub_view(&fab.model, 0, &p);
	uint32_t now = 0;
	for (unsigned k = 0; k < MILAN_DP_MAX_SINKS && k < MBX_N_PUB_SINKS; ++k) {
		now |= (p.started[k] ? 1u : 0u) << k;
	}
	if (started_published && now == started_pub) {
		return;
	}
	milan_dp_begin(dp);
	for (unsigned k = 0; k < MILAN_DP_MAX_SINKS && k < MBX_N_PUB_SINKS; ++k) {
		dp->sinks[k].started = (uint8_t)((now >> k) & 1u);
	}
	milan_dp_end(dp);
	uint32_t moved = now ^ started_pub;
	for (unsigned k = 0; k < MILAN_DP_MAX_SINKS && k < MBX_N_PUB_SINKS; ++k) {
		if ((moved >> k) & 1u) {
			say(LOG_INFO, "sink %u: %s", k, (now >> k) & 1u ? "started" : "not started, its stream discarded");
		}
	}
	started_pub = now;
	started_published = true;
}

// One port's rows into the datapath block's, at most `room` of them; returns how many
static uint16_t copy_rows(const struct aecp_map *m, struct milan_dp_mapping *rows, size_t room)
{
	size_t n = 0;
	for (; n < m->count && n < room; ++n) {
		rows[n] = (struct milan_dp_mapping){m->rows[n].stream, m->rows[n].channel, m->rows[n].cluster,
						    m->rows[n].cluster_channel};
	}
	return (uint16_t)n;
}

// A STREAM_PORT_INPUT's or STREAM_PORT_OUTPUT's number_of_clusters in the
// current configuration (IEEE 1722.1-2021 7.2.13), 0 for none: where the
// clusters past its stream's run sit (the jack's, the talker's taps, and the
// loopback's two, each port's last)
static uint16_t port_clusters(uint16_t type, unsigned index)
{
	for (size_t k = 0; k < AECP_ENTITY_DESCRIPTORS; ++k) {
		const struct aecp_descriptor *d = &descriptors[k];
		if (d->configuration == aecp.core.configuration && d->type == type && d->index == index &&
		    d->length >= 14u) {
			return (uint16_t)(d->value[12] << 8 | d->value[13]);
		}
	}
	return 0;
}

// Its base_cluster, the AUDIO_CLUSTER index of its first cluster
static uint16_t port_base_cluster(uint16_t type, unsigned index)
{
	for (size_t k = 0; k < AECP_ENTITY_DESCRIPTORS; ++k) {
		const struct aecp_descriptor *d = &descriptors[k];
		if (d->configuration == aecp.core.configuration && d->type == type && d->index == index &&
		    d->length >= 16u) {
			return (uint16_t)(d->value[14] << 8 | d->value[15]);
		}
	}
	return 0;
}

// Which of the loopback's channels cluster offset `cluster` of an input
// port's map is, "Loopback In 01" 0 and "Loopback In 02" 1: the port's last
// two clusters, past its stream's run (the map's reset set); -1 for another
static int loop_in(const struct aecp_map *m, unsigned cluster)
{
	const unsigned n = port_clusters(STREAM_PORT_INPUT, m->index);
	if (n < m->default_count + MILAN_DP_LOOPBACK_CLUSTERS || cluster >= n || cluster < n - MILAN_DP_LOOPBACK_CLUSTERS) {
		return -1;
	}
	return (int)(cluster - (n - MILAN_DP_LOOPBACK_CLUSTERS));
}

// The loopback's channel has one source (loopback.h): every STREAM_PORT_INPUT
// has a "Loopback In 01" and a "Loopback In 02", and all of them feed the one
// pair. A mapping onto one whose channel another input port's map already
// feeds is refused, as the core refuses a second source for a cluster channel
// of one port (aecp_maps.c: BAD_ARGUMENTS, no map changed; Milan v1.2
// 5.4.2.27). The other port's row is removed first, or that port's cluster
// used. Asked for each mapping of an ADD_AUDIO_MAPPINGS as it is validated
// (aecp_far.h add_allowed), and only then: the saved maps are restored by the
// core (aecp_map_restore) without it. This milan-ctrld never saves two ports
// on one Loopback In; should a journal hold them anyway, the listener takes
// the first in port order (listener.c routes) and the other plays nothing.
static bool loop_in_free(uint16_t type, uint16_t index, const struct milan_dp_mapping *row)
{
	if (type != STREAM_PORT_INPUT) {
		return true;
	}
	int k = -1;
	for (unsigned n = 0; n < AECP_ENTITY_MAPS; ++n) {
		const struct aecp_map *m = &maps[n];
		if (m->type == type && m->index == index && m->configuration == aecp.core.configuration) {
			k = loop_in(m, row->cluster);
		}
	}
	if (k < 0) {
		return true;
	}
	for (unsigned n = 0; n < AECP_ENTITY_MAPS; ++n) {
		const struct aecp_map *m = &maps[n];
		if (m->type != type || m->index == index || m->configuration != aecp.core.configuration) {
			continue;
		}
		for (size_t r = 0; r < m->count; ++r) {
			if (loop_in(m, m->rows[r].cluster) == k) {
				say(LOG_INFO, "STREAM_PORT_INPUT %u: a mapping onto Loopback In %02d refused, STREAM_PORT_INPUT %u "
				    "feeds it (stream %u channel %u)", index, k + 1, m->index, m->rows[r].stream,
				    m->rows[r].channel);
				return false;
			}
		}
	}
	return true;
}

// AECP's dynamic maps (the core's own rows) into the datapath block, each
// STREAM_PORT_INPUT's and STREAM_PORT_OUTPUT's at its index: at start, after
// the saved state is applied, and after each finished edit
static void copy_maps(void)
{
	dp->n_ports = 0;
	dp->n_output_ports = 0;
	for (unsigned k = 0; k < AECP_ENTITY_MAPS; ++k) {
		const struct aecp_map *m = &maps[k];
		if (m->index >= MILAN_DP_MAX_PORTS) {
			continue;
		}
		if (m->type == STREAM_PORT_INPUT) {
			struct milan_dp_map *out = &dp->input_maps[m->index];
			memset(out, 0, sizeof *out);
			out->count = copy_rows(m, out->rows, MILAN_DP_MAP_ROWS);
			out->clusters = port_clusters(STREAM_PORT_INPUT, m->index);
			dp->n_ports = m->index + 1u > dp->n_ports ? m->index + 1u : dp->n_ports;
		} else if (m->type == STREAM_PORT_OUTPUT) {
			struct milan_dp_out_map *out = &dp->output_maps[m->index];
			memset(out, 0, sizeof *out);
			out->count = copy_rows(m, out->rows, MILAN_DP_OUT_MAP_ROWS);
			out->clusters = port_clusters(STREAM_PORT_OUTPUT, m->index);
			dp->n_output_ports = m->index + 1u > dp->n_output_ports ? m->index + 1u : dp->n_output_ports;
		}
	}
	dp->map_seq++;
}

// Two ports grew from four to eight clusters in the 32-channel model. When
// the controller widens a four-channel stream, extend its old identity map
// only if it still matches the complete four-channel factory routing.
static bool widen_input_map(unsigned port, uint64_t before, uint64_t after)
{
	if ((port != 2u && port != 3u) || before != UINT64_C(0x0205022001006000) ||
	    after != UINT64_C(0x0205022002006000)) return false;
	for (unsigned k = 0; k < AECP_ENTITY_MAPS; ++k) {
		struct aecp_map *m = &maps[k];
		if (m->type != STREAM_PORT_INPUT || m->index != port ||
		    m->configuration != aecp.core.configuration) continue;
		if (m->default_count != 8u || m->capacity < 8u || m->count != 4u) return false;
		unsigned present = 0;
		for (size_t r = 0; r < m->count; ++r) {
			const struct aecp_mapping *row = &m->rows[r];
			if (row->stream != port || row->channel >= 4u || row->cluster != row->channel ||
			    row->cluster_channel != 0u) return false;
			present |= 1u << row->channel;
		}
		if (present != 15u) return false;
		for (unsigned ch = 4; ch < 8; ++ch)
			m->rows[m->count++] = (struct aecp_mapping){port, ch, ch, 0};
		aecp_nvm_changed(&state, AECP_CHANGE_MAP, m->type, m->index);
		return true;
	}
	return false;
}

// The face's committed settings (aecp_far.c commit) for the media plane: the
// clock source, each input's format and each output's presentation time offset
static void publish_settings(void)
{
	if (far.settings == far_settings) {
		return;
	}
	far_settings = far.settings;
	bool clock = dp->clock_source != far.clock_source;
	milan_dp_begin(dp);
	dp->clock_source = far.clock_source;
	dp->clock_changes += clock ? 1u : 0u;
	bool widened = false;
	for (unsigned k = 0; k < dp->n_sinks && k < MILAN_DP_MAX_SINKS && k < AECP_FAR_STREAMS; ++k) {
		widened |= widen_input_map(k, dp->sinks[k].format, far.input_format[k]);
		dp->sinks[k].format = far.input_format[k];
	}
	for (unsigned k = 0; k < dp->n_sources && k < MILAN_DP_MAX_SOURCES && k < AECP_FAR_STREAMS; ++k) {
		dp->sources[k].pto_set = far.pto_set[k] ? 1u : 0u;
		dp->sources[k].pto_ns = far.pto_ns[k];
	}
	if (widened) copy_maps();
	milan_dp_end(dp);
	if (clock) {
		say(LOG_INFO, "CLOCK_DOMAIN 0: clock source %u", far.clock_source);
	}
}

static void publish_gptp(void)
{
	if (dp->gm_id != fab.gm_id || dp->gm_domain != fab.gm_domain || dp->link_up != fab.link_up) {
		milan_dp_begin(dp);
		dp->gm_id = fab.gm_id;
		dp->gm_domain = fab.gm_domain;
		dp->link_up = fab.link_up;
		milan_dp_end(dp);
		say(LOG_INFO, "link %s, grandmaster %016llx domain %u", fab.link_up ? "up" : "down",
		    (unsigned long long)fab.gm_id, fab.gm_domain);
	}
}

// The state, to syslog: on SIGUSR1 with the saved state's line (with_store);
// at the exit without it, which then comes last (main).
static void dump(bool with_store)
{
	if (!diagnostics)
		return;
	const struct ctrl_loop_stats *l = &app.loop.stats;
	const struct softfab_stats *s = &fab.stats;
	say(LOG_INFO,
	    "entity %016llx mac %012llx | link %s gm %016llx asCapable %d | loop passes %u events %u rx %u bad %u "
	    "| fabric rx %llu (MRP %llu) admitted %llu tx %llu err %llu lost %llu filter_mismatch %u",
	    (unsigned long long)econf.entity.entity_id, (unsigned long long)econf.entity.mac,
	    fab.link_up ? "up" : "down", (unsigned long long)fab.gm_id, fab.as_capable, l->passes, l->events,
	    l->rx_records, l->rx_bad, (unsigned long long)s->rx_frames, (unsigned long long)s->rx_mrp_frames,
	    (unsigned long long)s->rx_admitted,
	    (unsigned long long)s->tx_frames, (unsigned long long)s->tx_errors, (unsigned long long)s->tx_lost,
	    fab.model.filter_mismatch);
	uint64_t owner = 0;
	bool locked = aecp_locked(&aecp.core, &owner);
	say(LOG_INFO, "AECP %s, %s %016llx | face commits %u late %u unanswered %u | far answers %u silent %u "
	    "commits %u edits refused %u | media block %s",
	    aecp.core.open ? "open" : "closed", locked ? "locked by" : "unlocked", (unsigned long long)owner,
	    face.commits, face.late, face.unanswered, far.answers, far.silent, far.commits, far.refused_edits,
	    far.media_valid ? "read" : "absent");
	say(LOG_INFO, "AECP core: ready %d response_owed %d notify %d owed %u waiting %d refusing %d | busy drops %u "
	    "malformed %u ignored %u", aecp_ready(&aecp.core), aecp.core.response_owed, aecp.core.notify,
	    aecp.core.owed_count, aecp.core.waiting, aecp.core.refusing, aecp.core.busy_drops, aecp.core.malformed,
	    aecp.core.ignored);
	say(LOG_INFO, "ingress rate drops: adp %u acmp %u aecp %u maap %u srp %u | rx drops: adp %u acmp %u aecp %u maap %u "
	    "srp %u", fab.model.ch[MBX_CH_ADP].rate_drop, fab.model.ch[MBX_CH_ACMP].rate_drop,
	    fab.model.ch[MBX_CH_AECP].rate_drop, fab.model.ch[MBX_CH_MAAP].rate_drop, fab.model.ch[MBX_CH_SRP].rate_drop,
	    fab.model.ch[MBX_CH_ADP].rx_drop, fab.model.ch[MBX_CH_ACMP].rx_drop, fab.model.ch[MBX_CH_AECP].rx_drop,
	    fab.model.ch[MBX_CH_MAAP].rx_drop, fab.model.ch[MBX_CH_SRP].rx_drop);
	say(LOG_INFO, "MAAP %s base %012llx count %u", dp->maap_valid ? "valid" : "none",
	    (unsigned long long)dp->maap_base, dp->maap_count);
	if (with_store) {
		report_media("writer running");
		report_store("now");
	}
	for (unsigned k = 0; k < acmp_cfg.n_sinks; ++k) {
		const struct acmp_sink *x = &app.acmp.acmp.sinks[k];
		say(LOG_INFO, "sink %u: state %d bound %d talker %016llx/%u started %d status %u", k, (int)x->state,
		    x->bound, (unsigned long long)x->binding.talker_entity_id, x->binding.talker_unique_id, x->started,
		    x->acmp_status);
	}
}

static void on_signal(int sig)
{
	if (sig == SIGUSR1) {
		dump_requested = 1;
	} else {
		if (!stop_requested) {
			struct timespec ts;     // clock_gettime is async-signal-safe
			clock_gettime(CLOCK_MONOTONIC, &ts);
			atomic_store(&stop_at_us, (int64_t)ts.tv_sec * 1000000 + ts.tv_nsec / 1000);
		}
		stop_requested = 1;
	}
}

// ---- step 4: the host AEM store ------------------------------------------------

// IEEE 1722.1-2021 Table 7-1, and where the image carries the station identity:
// ENTITY entity_id and entity_model_id (Table 7-2), AVB_INTERFACE mac_address and
// clock_identity (Table 7-13). Each is a field the builder bakes from the
// config's MAC and the mac-derived entity_id (gen_aemi_image.py).
#define DESC_ENTITY 0x0000u
#define DESC_AVB_INTERFACE 0x0009u
#define ENTITY_ID_AT 4u
#define ENTITY_MODEL_ID_AT 12u
#define ENTITY_CAPS_AT 20u
#define ENTITY_SOURCES_AT 24u
#define ENTITY_TALKER_CAPS_AT 26u
#define ENTITY_SINKS_AT 28u
#define ENTITY_LISTENER_CAPS_AT 30u
#define ENTITY_FIRMWARE_VERSION_AT 116u
#define ENTITY_SERIAL_NUMBER_AT 244u
#define ENTITY_STRING_OCTETS 64u        // a 64-octet AEM string, NUL-padded: one of 64 octets has no NUL
#define AVB_MAC_AT 70u
#define AVB_CLOCK_ID_AT 78u
#define STREAM_FORMAT_AT 74u            // a STREAM_INPUT's or STREAM_OUTPUT's current_format (Table 7-8)

static const struct aecp_descriptor *find(uint16_t type, uint16_t index)
{
	for (size_t n = 0; n < model.count; ++n) {
		const struct aecp_descriptor *d = &model.descriptors[n];
		if (d->configuration == 0u && d->type == type && d->index == index) {
			return d;
		}
	}
	return NULL;
}

// ADP's fields (entity.conf) are the image's ENTITY's: IEEE 1722.1-2021 Table 7-2
// makes each "the same as" ADP's, and both are generated from one config
static bool image_agrees(const struct aecp_descriptor *e)
{
	const struct adp_entity *a = &econf.entity;
	const uint8_t *v = e->defaults;
	if (wire_be64(v + ENTITY_MODEL_ID_AT) != a->entity_model_id ||
	    wire_be32(v + ENTITY_CAPS_AT) != a->entity_capabilities ||
	    wire_be16(v + ENTITY_SOURCES_AT) != a->talker_stream_sources ||
	    wire_be16(v + ENTITY_TALKER_CAPS_AT) != a->talker_capabilities ||
	    wire_be16(v + ENTITY_SINKS_AT) != a->listener_stream_sinks ||
	    wire_be16(v + ENTITY_LISTENER_CAPS_AT) != a->listener_capabilities) {
		say(LOG_ERR, "%s does not describe the compiled AEM image (model %016llx, %u sources, %u sinks): "
		    "regenerate both (tools/gen-config.sh)", opt.entity_path,
		    (unsigned long long)wire_be64(v + ENTITY_MODEL_ID_AT), (unsigned)wire_be16(v + ENTITY_SOURCES_AT),
		    (unsigned)wire_be16(v + ENTITY_SINKS_AT));
		return false;
	}
	if (a->talker_stream_sources != CTRL_SRP_SOURCES || a->listener_stream_sinks != CTRL_SRP_SINKS) {
		say(LOG_ERR, "%s: %u sources and %u sinks, the firmware is compiled for %u and %u", opt.entity_path,
		    a->talker_stream_sources, a->listener_stream_sinks, CTRL_SRP_SOURCES, CTRL_SRP_SINKS);
		return false;
	}
	return true;
}

// An ENTITY string field given at run time, NUL-padded; none or "" keeps the
// generated one. A longer value is cut to the field's 64 octets, before a UTF-8
// character that would not fit whole, and said so: an identity string never
// keeps the daemon from starting.
static void put_string(uint8_t *field, const char *value, const char *what, char option)
{
	if (value == NULL || value[0] == '\0') {
		return;
	}
	size_t n = strlen(value), kept = n;
	if (n > ENTITY_STRING_OCTETS) {
		kept = ENTITY_STRING_OCTETS;
		while (kept > 0 && ((unsigned char)value[kept] & 0xC0u) == 0x80u) {
			--kept;         // value[kept] continues a character that began before it
		}
		say(LOG_WARNING, "-%c: the %s is %zu octets, the ENTITY's field %u: its first %zu kept", option, what,
		    n, ENTITY_STRING_OCTETS, kept);
	}
	memset(field, 0, ENTITY_STRING_OCTETS);
	memcpy(field, value, kept);
}

static bool load_image(void)
{
	// the generated image, as aecp_entity.py emitted it, against its generated CRC
	if (!aecp_image_load(&model, aecp_entity_image, sizeof aecp_entity_image, AECP_ENTITY_CRC, descriptors,
			     AECP_ENTITY_DESCRIPTORS, values, sizeof values)) {
		say(LOG_ERR, "the generated AEM image fails its CRC or form");
		return false;
	}
	const struct aecp_descriptor *e = find(DESC_ENTITY, 0), *avb = find(DESC_AVB_INTERFACE, 0);
	if (e == NULL || avb == NULL || e->length < ENTITY_SERIAL_NUMBER_AT + ENTITY_STRING_OCTETS ||
	    avb->length < AVB_CLOCK_ID_AT + 8u || !image_agrees(e)) {
		say(LOG_ERR, "the generated AEM image has no ENTITY or AVB_INTERFACE 0 of the expected form");
		return false;
	}
	size_t ent = (size_t)(e->defaults - aecp_entity_image), mac = (size_t)(avb->defaults - aecp_entity_image);
	// the generator baked the config's identity into exactly these three fields
	uint64_t baked_eid = wire_be64(e->defaults + ENTITY_ID_AT);
	uint64_t baked_mac = (uint64_t)wire_be32(avb->defaults + AVB_MAC_AT) << 16 | wire_be16(avb->defaults + AVB_MAC_AT + 4u);
	uint64_t baked_clock = wire_be64(avb->defaults + AVB_CLOCK_ID_AT);
	uint8_t m[6];
	wire_put_be(m, baked_mac, 6);
	if (baked_eid != entity_id_from_mac(m) || baked_clock != baked_eid) {
		say(LOG_ERR, "the generated AEM image's identity fields are not one mac-derived identity");
		return false;
	}
	const struct aecp_descriptor *identify = find(26u, econf.entity.identify_control_index);
	if (identify == NULL || identify->length < 109u ||
	    wire_be64(identify->defaults + 82u) != 0x90e0f00000000001ull) {
		say(LOG_ERR, "the generated AEM image has no configured IDENTIFY control");
		return false;
	}
	memcpy(board_image, aecp_entity_image, sizeof board_image);
	// IEEE 1722.1-2021 7.2.22: reset_time is microseconds, not milliseconds.
	size_t identify_at = (size_t)(identify->defaults - aecp_entity_image);
	wire_put_be(board_image + identify_at + 90u, econf.identify_timeout_s * 1000000u, 4);
	wire_put_be(board_image + ent + ENTITY_ID_AT, econf.entity.entity_id, 8);
	wire_put_be(board_image + mac + AVB_MAC_AT, econf.entity.mac, 6);
	wire_put_be(board_image + mac + AVB_CLOCK_ID_AT, entity_id_from_mac(fab.mac), 8);
	// the release this image is and the board's serial number, given at run time (milan-bridge.sh)
	put_string(board_image + ent + ENTITY_FIRMWARE_VERSION_AT, opt.firmware_version, "firmware_version", 'F');
	put_string(board_image + ent + ENTITY_SERIAL_NUMBER_AT, opt.serial_number, "serial_number", 'S');
	if (!aecp_image_load(&model, board_image, sizeof board_image, crc32(board_image, sizeof board_image),
			     descriptors, AECP_ENTITY_DESCRIPTORS, values, sizeof values)) {
		say(LOG_ERR, "the board's AEM image refused");
		return false;
	}
	say(LOG_INFO, "AEM image: %zu bytes, %zu descriptors, generated CRC %08x verified; this board's identity "
	    "%016llx, firmware_version \"%.64s\", serial_number \"%.64s\", CRC %08x", sizeof board_image, model.count,
	    (unsigned)AECP_ENTITY_CRC, (unsigned long long)econf.entity.entity_id,
	    (const char *)(board_image + ent + ENTITY_FIRMWARE_VERSION_AT),
	    (const char *)(board_image + ent + ENTITY_SERIAL_NUMBER_AT), (unsigned)crc32(board_image, sizeof board_image));
	return true;
}

// ---- step 5: the composition ----------------------------------------------------

static void far_formats(struct aecp_far_config *fc)
{
	for (unsigned k = 0; k < CTRL_AEM_STREAM_INPUTS; ++k) {
		const struct aecp_descriptor *d = find(5u, (uint16_t)k);
		fc->input_format[k] = d != NULL && d->length >= STREAM_FORMAT_AT + 8u ? wire_be64(d->defaults + STREAM_FORMAT_AT) : 0u;
	}
	for (unsigned k = 0; k < CTRL_AEM_STREAM_OUTPUTS; ++k) {
		const struct aecp_descriptor *d = find(6u, (uint16_t)k);
		fc->output_format[k] = d != NULL && d->length >= STREAM_FORMAT_AT + 8u ? wire_be64(d->defaults + STREAM_FORMAT_AT) : 0u;
	}
	fc->n_inputs = CTRL_AEM_STREAM_INPUTS;
	fc->n_outputs = CTRL_AEM_STREAM_OUTPUTS;
}

static bool compose(void)
{
	const struct adp_entity *e = &econf.entity;
	acmp_cfg = (struct acmp_config){.entity_id = e->entity_id, .n_interfaces = MBX_N_IF,
		.n_sinks = CTRL_SRP_SINKS, .n_sources = CTRL_SRP_SOURCES};
	acmp_cfg.mac[0] = e->mac;

	milan_dp_begin(dp);
	dp->entity_id = e->entity_id;
	dp->mac = e->mac;
	dp->n_sources = CTRL_SRP_SOURCES;
	dp->n_sinks = CTRL_SRP_SINKS;
	for (unsigned i = 0; i < dp->n_sources; ++i) {
		// IEEE 1722.1-2021 7.2.3: the talker's MAC, then the STREAM_OUTPUT's unique ID
		dp->sources[i].stream_id = (e->mac << 16) | i;
		dp->sources[i].vlan_id = opt.vlan;
	}
	milan_dp_end(dp);

	size_t need = ctrl_pool_arena_bytes(srp_pool_classes, SRP_POOL_N_CLASSES);
	if (need > sizeof pool_arena) {
		say(LOG_ERR, "the pool needs %zu arena bytes, this build has %zu", need, sizeof pool_arena);
		return false;
	}
	app_cfg = (struct ctrl_app_config){
		.entity = e, .arena = pool_arena, .arena_bytes = sizeof pool_arena, .classes = srp_pool_classes,
		.n_classes = SRP_POOL_N_CLASSES, .sink = debug_sink, .acmp = &acmp_cfg, .acmp_env = &acmp_env,
		.maap_allocation = maap_allocated,
	};
	// milan-mediad's talker takes an output map edit while it streams (talker.c routes), so GET_MILAN_INFO sets
	// TALKER_DYNAMIC_MAPPINGS_WHILE_RUNNING (Milan v1.2 5.3.9.1); an edit waits for its opt-in (aecp_far.c)
	aecp_cfg = (struct aecp_config){.entity_id = e->entity_id, .interfaces = MBX_N_IF, .model = &model,
		.maps = maps, .map_count = AECP_ENTITY_MAPS, .events = events, .latency = latency, .reboot = false,
		.maps_while_running = true};
	aecp_cfg.mac[0] = e->mac;
#if AECP_MBX_OWED_SLOTS != 0u
	aecp_cfg.owed = owed;
	aecp_cfg.owed_slots = AECP_MBX_OWED_SLOTS;
	aecp_cfg.queue = &aecp_owed_queue;
#endif
	aecp_platform = (struct aecp_ports){.random = random_value};
	aecp_face_init(&face, &aecp_platform);
	if (!ctrl_app_compose(&app, &app_cfg) ||
	    !ctrl_app_compose_aecp(&app, &bridge, &aecp, &aecp_cfg, &face.ports, &state) ||
	    !ctrl_app_aecp_attach_face(&bridge, &face)) {
		say(LOG_ERR, "the firmware refused its composition");
		return false;
	}
	struct aecp_far_config fc = {.media_name = opt.media_name, .vlan = opt.vlan, .class_a_priority = CLASS_A_PCP};
	far_formats(&fc);
	aecp_far_init(&far, &fab, dp, &fc);
	far.add_allowed = loop_in_free;
	// the model's formats until the face's first commit (publish_settings)
	milan_dp_begin(dp);
	for (unsigned k = 0; k < dp->n_sinks && k < MILAN_DP_MAX_SINKS && k < AECP_FAR_STREAMS; ++k) {
		dp->sinks[k].format = far.input_format[k];
	}
	milan_dp_end(dp);
	return true;
}

// ---- SRP -------------------------------------------------------------------------

// A source's licence: SRP made its reservation for a registered Listener
static void srp_licence(void *ctx, unsigned interface, unsigned source, bool active)
{
	(void)ctx;
	(void)interface;
	if (source >= MILAN_DP_MAX_SOURCES) {
		return;
	}
	// A licence opens only once the shaper carries its bandwidth: the source's
	// declaration published it first (srp_mbx.c declare_sources), and
	// publish_srp sets it now, not at the loop's next pass. A closing licence
	// is published first, the lower slope after it.
	if (active) {
		publish_srp();
	}
	milan_dp_begin(dp);
	dp->sources[source].licensed = active;
	milan_dp_end(dp);
	say(LOG_INFO, "source %u: %s", source, active ? "licensed (a Listener registered, reserved)" : "licence withdrawn");
}

// Read the negotiated rate once per link transition. A delayed or unplugged
// PHY must not block the USB endpoint. Use the lowest supported rate while
// sysfs has no speed, and retry a transient 10 Mb/s startup reading.
static bool rate_link_up;
static uint64_t rate_next_ms;

static uint32_t link_rate_bps(void)
{
	char path[96];
	long mbps = 0;
	snprintf(path, sizeof path, "/sys/class/net/%s/speed", opt.ifname);
	FILE *f = fopen(path, "r");
	if (f == NULL && errno == ENOENT)
		return 1000000000u; // synthetic interface without a sysfs view
	if (f != NULL) {
		if (fscanf(f, "%ld", &mbps) != 1)
			mbps = 0;
		fclose(f);
	}
	return mbps <= 0 ? 10000000u : mbps > 4000 ? 4000000000u : (uint32_t)mbps * 1000000u;
}

static void refresh_link_rate(void)
{
	if (opt.no_srp || opt.link_mbps)
		return;
	uint64_t now = fab.model.now_ms;
	if (rate_link_up == fab.link_up &&
	    (!fab.link_up || srp_cfg.link_rate_bps > 10000000u || now < rate_next_ms))
		return;

	rate_link_up = fab.link_up;
	rate_next_ms = now + 1000;
	uint32_t rate = fab.link_up ? link_rate_bps() : 10000000u;
	if (rate != srp_cfg.link_rate_bps) {
		srp.config.link_rate_bps = srp_cfg.link_rate_bps = rate;
		if (cbs.fd >= 0 && fab.link_up)
			shaper_set(shaper.set_bps);
	}
}

// Every source's Talker attribute from its STREAM_OUTPUT's current format, as
// Milan v1.2 Table 4.4 sizes it: AAF PCM32 48 kHz N channels 24 N + 24 + 1
// octets, CRF 28 + 1, one frame per class A interval, PCP 3, rank 1
static void srp_configure(void)
{
	const struct adp_entity *e = &econf.entity;
	for (unsigned i = 0; i < MBX_N_IF; ++i) {
		srp_cfg.mac[i] = e->mac;
		srp_cfg.sources[i] = srp_sources[i];
		for (unsigned n = 0; n < CTRL_SRP_SOURCES; ++n) {
			const struct aecp_descriptor *d = find(6u, (uint16_t)n);
			uint64_t fmt = d != NULL && d->length >= STREAM_FORMAT_AT + 8u ? wire_be64(d->defaults + STREAM_FORMAT_AT) : 0u;
			unsigned subtype = (unsigned)(fmt >> 56);
			unsigned channels = (unsigned)(fmt >> 22) & 0x3FFu;
			struct msrp_talker_adv *v = &srp_sources[i][n].value;
			wire_put_be(v->stream_id.bytes, (e->mac << 16) | n, 8);
			v->vlan_id = opt.vlan;
			v->max_frame_size = (uint16_t)(subtype == 0x04u ? 28u + 1u : 24u * channels + 24u + 1u);
			v->max_interval_frames = 1u;
			v->priority_and_rank = (uint8_t)(CLASS_A_PCP << 5 | 1u << 4);
		}
	}
	srp_cfg.link_rate_bps = opt.link_mbps != 0u ? opt.link_mbps * 1000000u : link_rate_bps();
	srp_cfg.licence = srp_licence;
	srp_cfg.ctx = NULL;
}

// The cbs qdisc -Q names, its idle slope then SRP's (nothing declared yet: 0,
// a fall from avb-shaper.sh's budget, so after the hold). Without it the
// shaper keeps the rate avb-shaper.sh gave it, and SRP runs on. Without SRP
// (-n) none is opened: every source with a destination then streams, admitted
// by no one, at that rate.
static void shaper_open(void)
{
	if (opt.cbs_parent == 0u) {
		return;
	}
	int err = cbs_qdisc_open(&cbs, opt.ifname, opt.cbs_parent);
	if (err != 0) {
		say(LOG_ERR, "shaper: no cbs qdisc at %x:%x on %s (%s): the class A shaper keeps its rate",
		    opt.cbs_parent >> 16, opt.cbs_parent & 0xFFFFu, opt.ifname, strerror(-err));
		return;
	}
	say(LOG_INFO, "shaper: the cbs qdisc at %x:%x on %s (offload %u, %u b/s) follows SRP's idle slope",
	    opt.cbs_parent >> 16, opt.cbs_parent & 0xFFFFu, opt.ifname, cbs.offload, cbs.idle_bps);
	shaper.set_bps = cbs.idle_bps;
	shaper_follow(srp_pub.idle_slope_bps);
}

// ---- steps 6 to 9 ---------------------------------------------------------------

// What the saved state's import did, once, on the first boot of a model: a
// warning, since it says when a model change left settings behind
static void migration_log(const char *message)
{
	say(LOG_WARNING, "%s", message);
}

// The ENTITY's entity_name: its record's index in the store's name group.
static unsigned entity_name_ordinal(void)
{
	for (size_t k = 0; k < AECP_ENTITY_NAME_RUNS; ++k) {
		if (names[k].type == 0u && names[k].index == 0u && names[k].name == 0u) {
			return names[k].ordinal;
		}
	}
	return UINT32_MAX;
}

static enum nvm_apply restore_apply(void *ctx, unsigned group, unsigned index, const uint8_t *p, unsigned len)
{
	if (group == NVM_G_NAME && index == entity_name_ordinal() && model_update_former_name(p, len)) {
		former_name = true;
		return NVM_REFUSED;
	}
	return binding.port.apply(ctx, group, index, p, len);
}

// The AUDIO_CLUSTERs' object_names as AECP serves them, saved names restored,
// to the file the USB gadget names its channels from (cluster_names.h).
// Every writable name fitting, every AUDIO_CLUSTER's does: none is cut.
_Static_assert(AECP_ENTITY_NAMES <= CLUSTER_NAMES_MAX, "the cluster-names file would cut this model's clusters");
static void post_cluster_names(void)
{
	static uint8_t now[CLUSTER_NAMES_MAX][CLUSTER_NAME_BYTES];
	unsigned n = 0;
	for (size_t k = 0; k < AECP_ENTITY_DESCRIPTORS && n < CLUSTER_NAMES_MAX; ++k) {
		const struct aecp_descriptor *d = &descriptors[k];
		if (d->configuration == 0u && d->type == 20u && d->index == n && d->length >= 4u + CLUSTER_NAME_BYTES) {
			memcpy(now[n++], d->value + 4u, CLUSTER_NAME_BYTES);   // object_name (7.2.16)
		}
	}
	cluster_names_post((const uint8_t (*)[CLUSTER_NAME_BYTES])now, n);
}

// A name record saved: the next tick posts the clusters' names again.
static atomic_bool names_saved;

static int latch_names(void *ctx, unsigned group, unsigned index, uint8_t *p, unsigned len)
{
	if (group == NVM_G_NAME) atomic_store(&names_saved, true);
	return binding.port.latch(ctx, group, index, p, len);
}

static void cluster_names_tick(void)
{
	if (atomic_exchange(&names_saved, false)) post_cluster_names();
}

static bool boot(void)
{
	if (!load_image() || !compose()) {
		return false;
	}
	// steps 6-7: the saved state, bindings first, through AECP's owner, before anything opens
	const struct adp_entity *e = &econf.entity;
	milan_nvm_entity_id_lo = (uint32_t)e->entity_id;
	milan_nvm_entity_id_hi = (uint32_t)(e->entity_id >> 32);
	milan_nvm_model_id_lo = (uint32_t)e->entity_model_id;
	milan_nvm_model_id_hi = (uint32_t)(e->entity_model_id >> 32);
	if (e->entity_model_id != (((uint64_t)MILAN_NVM_SHAPE_MODEL_ID_HI << 32) | MILAN_NVM_SHAPE_MODEL_ID_LO)) {
		say(LOG_ERR, "the store's shape (config/nvm_shape_gen.h) is another model's: regenerate it");
		return false;
	}
	aecp_nvm_init(&state, &aecp.core, names, AECP_ENTITY_NAME_RUNS, map_scratch, AECP_ENTITY_MAP_MAX);
	acmp_nvm_init(&binding, &app.acmp.acmp, NVM_G_BIND, &state.port);
	// where a 24-channel model's cluster names go: its four ports each way, in this model
	uint16_t port_base[2u * 4u];
	for (unsigned p = 0; p < 4u; ++p) {
		port_base[p] = port_base_cluster(STREAM_PORT_INPUT, p);
		port_base[4u + p] = port_base_cluster(STREAM_PORT_OUTPUT, p);
	}
	const struct model_update_target target = {&binding.port, names, AECP_ENTITY_NAME_RUNS, migration_log,
						   port_base, 4u};
	int rc = model_update_import(opt.journal, e->entity_model_id, &target);
	if (rc < 0) {
		// Never a reason not to start: the entity comes up on this model's
		// defaults, or on its own journal's settings, and saves as usual.
		// The import changed no file of another model, and rolled back any
		// state it restored; what it could not carry stays where it was.
		say(LOG_ERR, "saved state: import into %s failed: %s; starting on this model's own journal", opt.journal,
		    strerror(-rc));
	}

	rc = model_update_input_maps(opt.journal, e->entity_model_id);
	if (rc < 0) {
		say(LOG_ERR, "input map upgrade: %s", strerror(-rc));
		return false;
	}
	if (rc > 0) say(LOG_INFO, "upgraded legacy identity routes on eight-channel inputs");

	nvm_file_set_log(say);
	rc = nvm_file_open(opt.journal, &journal_port);
	if (rc != 0) {
		say(LOG_ERR, "saved state %s: %s", opt.journal, strerror(-rc));
		return false;
	}
	rc = maap_store_open(&maap_saved, opt.journal, e->entity_model_id, e->mac,
			     e->talker_stream_sources, &app_cfg.maap_preferred);
	if (rc != 0) {
		say(LOG_ERR, "MAAP persistence: %s", strerror(-rc));
		return false;
	}
	restore_port = binding.port;
	restore_port.apply = restore_apply;
	restore_port.latch = latch_names;
	nvm_store_boot(&journal_port, &restore_port);
	// a naming aid for the gadget's next build: without it the bridge still runs
	rc = cluster_names_start(opt.cluster_names, say);
	if (rc != 0) say(LOG_WARNING, "cluster names %s: %s; not written", opt.cluster_names, strerror(-rc));
	post_cluster_names();
	if (former_name) {
		// saved again under this model, as a controller's SET_NAME is
		say(LOG_INFO, "saved state: the entity_name saved was a former default; the model's own stands");
		aecp_nvm_changed(&state, AECP_CHANGE_NAME, 0u, 0u);
	}
	static char log_path[4096];
	bool logged = opt.journal != NULL &&
		      (size_t)snprintf(log_path, sizeof log_path, "%s.bindings", opt.journal) < sizeof log_path;
	rc = binding_log_open(&blog, logged ? log_path : NULL, e->entity_model_id, acmp_cfg.n_sinks);
	if (rc != 0) {
		say(LOG_ERR, "binding log %s: %s", log_path, strerror(-rc));
		return false;
	}
	restore_bindings();
	// the log read: from here its writer owns it, and ACMP's answers no longer wait for the medium
	rc = binding_log_start(&blog, binding_saved, NULL);
	if (rc != 0) {
		say(LOG_ERR, "binding log: no writer: %s", strerror(-rc));
		return false;
	}
	if (!ctrl_loop_add_tick(&app.loop, nvm_store_tick) || !ctrl_loop_add_tick(&app.loop, cluster_names_tick) ||
	    !ctrl_loop_set_step(&app.loop, nvm_store_step, NULL, nvm_store_clock, NULL)) {
		say(LOG_ERR, "no room for the store's tick and step");
		return false;
	}
	report_store("at boot");
	// The model's clock stood still while the storage above was read and
	// written (softfab_sync_clock): seconds on a slow medium. MAAP, started
	// next, arms its probe timer from NOW_MS as it sends its first PROBE; on a
	// stale clock the timer expires early by as much as the clock is behind,
	// at the next pump once that is the whole interval, and the second PROBE
	// follows the first early or at once, where IEEE 1722-2016 B.3.4 and Table B.7
	// space them MAAP_PROBE_INTERVAL_BASE (500 ms) plus up to
	// MAAP_PROBE_INTERVAL_VARIATION (100 ms). So the clock is brought to now.
	softfab_sync_clock(&fab);
	// step 8: the mailbox with ADP held, then AECP at the accepted terminal, its face acknowledged
	if (!ctrl_app_open_held(&app, &app_cfg)) {
		say(LOG_ERR, "the soft fabric does not carry this firmware's contract");
		return false;
	}
	// SRP after the mailbox, before AECP, as the split platform attaches it
	if (!opt.no_srp) {
		srp_configure();
		if (!srp_mbx_init(&srp, &srp_cfg) || !ctrl_app_attach_srp(&app, &srp)) {
			say(LOG_ERR, "SRP refused its composition");
			return false;
		}
		milan_dp_begin(dp);
		dp->srp = 1;
		milan_dp_end(dp);
		say(LOG_INFO, "SRP: MSRP and MVRP on %s, link %u Mb/s", opt.ifname, srp_cfg.link_rate_bps / 1000000u);
		shaper_open();
	}
	if (!ctrl_app_open_aecp(&bridge)) {
		say(LOG_ERR, "AECP not released: the saved state's terminal was not accepted, or the face not acknowledged");
		return false;
	}
	aecp_far_open(&far);
	// the maps in force, the saved state's or the model's, before any stream is bound
	milan_dp_begin(dp);
	copy_maps();
	milan_dp_end(dp);
	// step 9: ADP last, once AECP and ACMP accept requests (Milan v1.2 5.6.1)
	enable_ethernet_adp(true);
	return true;
}

// ---- main ----------------------------------------------------------------------

static void usage(FILE *to)
{
	fprintf(to,
		"usage: milan-ctrld [options]\n"
		"  -i IFACE   AVB interface (eth0)\n"
		"  -B INPUT   the USER button toggles Identify (IDENTIFY.md): its evdev device, \"auto\" for\n"
		"             the one -b names, read on CPU 0 at SCHED_OTHER\n"
		"  -b NAME    the identify key's evdev device: pb2-identify (KEY_PROG1, PocketBeagle 2 USER,\n"
		"             the default) or tps65219-pwrbutton (KEY_POWER, the PMIC's push button: SK-AM62B-P1 SW5)\n"
		"  -I LED     the LED Identify blinks, a sysfs directory (auto: the device tree's leds/led-3)\n"
		"  -e FILE    entity description (/etc/milan/entity.conf), the compiled AEM image's\n"
		"  -g NAME    flexptpd's gPTP status block, a shm_open() name (flexptpd.IFACE), \"none\" for no gPTP\n"
		"  -d NAME    datapath block, a shm_open() name (" MILAN_DP_NAME ")\n"
		"  -m NAME    milan-mediad's media block, for AECP's stream counters (" MILAN_MEDIA_NAME ")\n"
		"  -N FILE    saved-state journal (/var/lib/milan/journal.bin), \"none\" for one in memory\n"
		"  -C FILE    the AUDIO_CLUSTERs' names, one a line, for the USB gadget's channel names at its\n"
		"             next build (milan-bridge.sh: /var/lib/milan/cluster-names-MODEL); none without it\n"
		"  -V VID     VLAN of the talker's streams (2)\n"
		"  -R B,MS    the AECP ingress bucket: B tokens (1..255), one more every MS ms (255,1: 1000\n"
		"             commands/s after a burst of 255; 16,5 is the FPGA's, sized to its service budget)\n"
		"  -L MBPS    the link rate SRP admits the talkers against (Milan v1.2 4.3.3.2), 1 to 4000,\n"
		"             instead of the interface's speed in sysfs\n"
		"  -Q MAJ:MIN the class A cbs qdisc on IFACE, by its parent class (avb-shaper.sh's 100:2): its\n"
		"             idle slope follows the bandwidth SRP admits (802.1Q-2018 34.3), not with -n\n"
		"  -n         no SRP (a direct link to a peer without MSRP): a settled sink's talker counts as\n"
		"             registered, and every source with a destination streams\n"
		"  -F VERSION the ENTITY's firmware_version (IEEE 1722.1-2021 7.2.1) instead of the generated\n"
		"             image's: milan-bridge.sh gives the release, /etc/bsp-version\n"
		"  -S SERIAL  the ENTITY's serial_number: milan-bridge.sh gives the USB gadget's serial\n"
		"             number, TDM8_SERIAL. Each field holds 64 octets; a longer value is cut\n"
		"             there, at a UTF-8 character's boundary, with a warning\n"
		"  -A         the port was opened for this start: a link up when ADP is enabled is announced\n"
		"             as a link-up (at once, then the burst), not after the 0 to 2 s startup draw\n"
		"  -s         log to syslog\n"
		"  -v         more logging (twice: the firmware's own prints)\n"
		"SIGUSR1 logs the state; SIGTERM or SIGINT departs (ENTITY_DEPARTING) and exits.\n");
}

static int parse(int argc, char **argv)
{
	int c;
	while ((c = getopt(argc, argv, "i:e:g:d:m:N:C:V:R:L:Q:B:b:I:F:S:Ansvh")) != -1) {
		switch (c) {
		case 'i': opt.ifname = optarg; break;
		case 'B': opt.identify_input = optarg; break;
		case 'b':
			opt.identify_source = identify_source_find(optarg);
			if (opt.identify_source == NULL) {
				fprintf(stderr, "milan-ctrld: -b %s: pb2-identify or tps65219-pwrbutton\n", optarg);
				return -1;
			}
			break;
		case 'I': opt.identify_led = optarg; break;
		case 'e': opt.entity_path = optarg; break;
		case 'g':
			gptp_none = strcmp(optarg, "none") == 0;
			opt.gptp_shm = gptp_none ? NULL : optarg;
			break;
		case 'd': opt.dp_name = optarg; break;
		case 'm': opt.media_name = optarg; break;
		case 'N': opt.journal = strcmp(optarg, "none") == 0 ? NULL : optarg; break;
		case 'C': opt.cluster_names = strcmp(optarg, "none") == 0 ? NULL : optarg; break;
		case 'V': opt.vlan = (uint16_t)strtoul(optarg, NULL, 0); break;
		case 'R':
			if (sscanf(optarg, "%u,%u", &opt.aecp_burst, &opt.aecp_refill_ms) != 2 || opt.aecp_burst == 0u ||
			    opt.aecp_burst > 255u || opt.aecp_refill_ms == 0u) {
				usage(stderr);
				return -1;
			}
			break;
		case 'L':
			opt.link_mbps = (unsigned)strtoul(optarg, NULL, 0);
			if (opt.link_mbps == 0u || opt.link_mbps > 4000u) {
				fprintf(stderr, "milan-ctrld: -L %s: a link rate from 1 to 4000 Mb/s\n", optarg);
				return -1;
			}
			break;
		case 'Q':
			if (!cbs_qdisc_parse_parent(optarg, &opt.cbs_parent)) {
				fprintf(stderr, "milan-ctrld: -Q %s: a qdisc class, MAJ:MIN in hex (100:2)\n", optarg);
				return -1;
			}
			break;
		case 'F':
		case 'S':
			*(c == 'F' ? &opt.firmware_version : &opt.serial_number) = optarg;
			break;
		case 's': opt.use_syslog = true; break;
		case 'A': opt.adp_link_up = true; break;
		case 'n': opt.no_srp = true; break;
		case 'v': opt.verbose++; break;
		case 'h': usage(stdout); exit(0);
		default: usage(stderr); return -1;
		}
	}
	if (opt.identify_source == NULL) {
		opt.identify_source = identify_source_find("pb2-identify");
	}
	return optind == argc ? 0 : -1;
}

int main(int argc, char **argv)
{
	diagnostics = diagnostics_requested();
	if (parse(argc, argv) != 0) {
		return 2;
	}
	if (opt.use_syslog) {
		openlog("milan-ctrld", LOG_PID, LOG_DAEMON);
	}
	if (entity_conf_load(&econf, opt.entity_path) != 0) {
		return 1;
	}
	// flexptpd's block is named after the interface it runs on
	if (opt.gptp_shm == NULL && !gptp_none) {
		snprintf(gptp_default, sizeof gptp_default, "flexptpd.%s", opt.ifname);
		opt.gptp_shm = gptp_default;
	}

	struct softfab_config fcfg = {
		.ifname = opt.ifname,
		.gptp_shm = opt.gptp_shm,
		.gptp_poll_ms = opt.gptp_poll_ms,
		.aecp_burst = opt.aecp_burst,
		.aecp_refill_ms = opt.aecp_refill_ms,
		.bound_changed = sink_bound,
	};
	if (softfab_open(&fab, &fcfg) != 0) {
		return 1;
	}
	entity_conf_finish(&econf, fab.mac);
	dp = milan_dp_create(opt.dp_name);
	if (dp == NULL) {
		say(LOG_ERR, "datapath block %s: %s", opt.dp_name, strerror(errno));
		return 1;
	}
	if (!boot()) {
		return 1;
	}
	say(LOG_INFO, "entity %016llx on %s (mac %012llx, model %016llx, %u sources, %u sinks%s): AECP open",
	    (unsigned long long)econf.entity.entity_id, opt.ifname, (unsigned long long)econf.entity.mac,
	    (unsigned long long)econf.entity.entity_model_id, econf.entity.talker_stream_sources,
	    econf.entity.listener_stream_sinks, opt.no_srp ? ", no SRP domain" : "");
	say(LOG_INFO, "AECP ingress: %u commands at once, then one per %u ms", opt.aecp_burst, opt.aecp_refill_ms);

	// static: the exit may leave its link worker running (usb_control_close_within),
	// and that worker must not hold a pointer into main's frame, which exit() reuses
	static struct usb_control usb;
	int usb_rc = usb_control_open(&usb, &fab, &econf.entity);
	if (usb_rc) {
		say(LOG_ERR, "USB link monitor: %s", strerror(usb_rc));
		return 1;
	}

	struct sigaction sa = {.sa_handler = on_signal};
	sigemptyset(&sa.sa_mask);
	sigaction(SIGTERM, &sa, NULL);
	sigaction(SIGINT, &sa, NULL);
	sigaction(SIGUSR1, &sa, NULL);

	if (opt.identify_input && identify_start(opt.identify_input, opt.identify_source, opt.identify_led) != 0) {
		say(LOG_ERR, "identify worker: %s", strerror(errno));
		stop_requested = 1;
	}
	while (!stop_requested) {
		refresh_link_rate();
		unsigned handled = ctrl_loop_service(&app.loop);
		for (unsigned k = 0; k < acmp_cfg.n_sinks && k < ACMP_MAX_SINKS; ++k) {
			if (tk_owed[k]) {
				tk_owed[k] = false;
				acmp_tk_registered(&app.acmp.acmp, k, false);
				handled++;
			}
		}
		publish_started();
		softfab_pump(&fab, handled == 0u);
		usb_control_pump(&usb);
		publish_gptp();
		aecp_far_poll(&far);
		publish_settings();
		identify_service(&aecp.core, econf.entity.identify_control_index);
		if (far.map_edits != far_map_edits) {
			far_map_edits = far.map_edits;
			milan_dp_begin(dp);
			copy_maps();
			milan_dp_end(dp);
		}
		if (!opt.no_srp) {
			publish_srp();
			shaper_poll();
		}
		// the journal writer's failures, told here: it never logs itself
		nvm_file_report();
		if (dump_requested) {
			dump_requested = 0;
			dump(true);
		}
	}

	exit_mark(EXIT_LOOP);
	// the workers wind down during the departure; their joins below wait at
	// most to the exit's deadline
	identify_request_stop();
	usb_control_stop(&usb);
	exit_mark(EXIT_IDENTIFY);

	// shut ADP down and serve the loop long enough for ENTITY_DEPARTING
	enable_ethernet_adp(false);
	uint64_t until = softfab_now_ms(&fab) + SHUTDOWN_MS;
	while (softfab_now_ms(&fab) < until) {
		unsigned handled = ctrl_loop_service(&app.loop);
		softfab_pump(&fab, false);
		if (handled == 0u) {
			usleep(1000);
		}
	}
	exit_mark(EXIT_DEPART);
	// a change still inside the store's debounce, or a save under way, is saved
	// now; then the card gets it, within NVM_DRAIN_MS and EXIT_DEADLINE_MS
	settle_store();
	exit_mark(EXIT_SAVE);
	exit_deadline_us = (atomic_load(&stop_at_us) != 0 ? atomic_load(&stop_at_us) : exit_at_us[EXIT_LOOP]) +
			   (int64_t)EXIT_DEADLINE_MS * 1000;
	const char *left[5];
	unsigned n_left = 0;
	if (binding_log_close_within(&blog, exit_left_ms()) != 0) {
		left[n_left++] = "binding log";
	}
	if (maap_store_close_within(&maap_saved, exit_left_ms()) != 0) {
		left[n_left++] = "MAAP log";
	}
	cluster_names_tick();   // a name saved since the loop's last pass
	if (cluster_names_close_within(exit_left_ms()) != 0) {
		left[n_left++] = "cluster names";
	}
	exit_mark(EXIT_LOGS);
	unsigned budget_ms = exit_left_ms() < NVM_DRAIN_MS ? exit_left_ms() : NVM_DRAIN_MS;
	int drained = nvm_file_drain(budget_ms);
	exit_mark(EXIT_MEDIA);
	char how[40] = "drained";
	if (drained != 0) {
		snprintf(how, sizeof how, "NOT drained in %u ms", budget_ms);
	}
	nvm_file_report();      // what the writer posted until now; nothing after the summary
	dump(false);
	if (identify_stop_within(exit_left_ms()) != 0) {
		left[n_left++] = "identify";
	}
	if (usb_control_close_within(&usb, exit_left_ms()) != 0) {
		left[n_left++] = "USB link";
	}
	softfab_close(&fab);
	exit_mark(EXIT_WORKERS);
	// the departure summary last, where a receipt of the exit's last lines reads it
	report_exit(left, n_left);
	report_media(how);
	report_store("now");
	say(LOG_INFO, "departed");
	return 0;
}
