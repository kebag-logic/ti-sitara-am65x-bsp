// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// media.h - the media plane's status block, /dev/shm/milan-media: what
// milan-mediad reports about its streams (the Milan counters milan-ctrld will
// serve over AECP, and the numbers the validation reads). One writer
// (milan-mediad's main thread), the same sequence counter as datapath.h.

#ifndef MILAN_MEDIA_H
#define MILAN_MEDIA_H

#include <stdbool.h>
#include <stdint.h>

// Set once before creating media workers.
extern bool media_diagnostics;

#define MILAN_MEDIA_NAME "/milan-media"
#define MILAN_MEDIA_MAGIC 0x3144454Du           // "MED1"
#define MILAN_MEDIA_VERSION 11u
// AAF streams each way the block reports: the 24 USB channels as 8 + 8 + 4 + 4
#define MILAN_MEDIA_MAX_AAF 4u
#define MILAN_MEDIA_DIAG_PATHS (MILAN_MEDIA_MAX_AAF + 1u) // includes the CRF input

// ---- the Milan counters, as GET_COUNTERS serves them ----------------------------
//
// One stream's counters, each in the quadlet GET_COUNTERS puts it in (Milan
// v1.2 5.4.2.25: Table 5.16 for a STREAM_INPUT, Table 5.17 for a
// STREAM_OUTPUT), 32 bits that wrap. `valid` has bit k set for each quadlet k
// a media program counts; a stream no program receives or sends has none.
//
// Each counter's rule:
//   - FRAMES_RX and FRAMES_TX add one for each Stream Data AVTPDU received or
//     sent (milan_count_pdu): IEEE 1722.1-2021 Tables 7-157 and 7-159, by the
//     owner's ruling (milan-fpga #726, and 11-30), where Milan v1.2 Tables 5.4
//     and 5.6 word them per observation interval. So about 8000 a second at
//     class A, published with the program's report (every 50 to 100 ms).
//   - SEQ_NUM_MISMATCH, MEDIA_RESET, TIMESTAMP_UNCERTAIN, UNSUPPORTED_FORMAT,
//     LATE_TIMESTAMP and EARLY_TIMESTAMP add one for every observation
//     interval during which their event happened at least once (milan_obs_note;
//     Milan v1.2 Table 5.4 for an output, Table 5.6 for an input). The interval
//     is the stream's class measurement interval, by the owner's definition
//     (11-30 11:31): 125 us for class A, 250 us for class B (IEEE 802.1Q-2018
//     34.4, NOTE 1). At class A, a PDU every 125 us, an event in every PDU so
//     counts about 8000 a second. Each event is placed in its interval by its
//     PDU's time, with no clock read of its own: on the receive side the PDU's
//     AVTP timestamp (the receive time when tv is clear), so a stream's PDUs
//     stay a class interval apart however the receive batches them; on the
//     talker its slot time. An event in a later interval closes the open one,
//     and each program's report closes it too, so the counts go out with the
//     report (every 50 to 100 ms).
//   - MEDIA_LOCKED, MEDIA_UNLOCKED, STREAM_INTERRUPTED, STREAM_START and
//     STREAM_STOP add one for each event (Tables 5.4 and 5.6).
//
// A STREAM_INPUT's are all zeroed each time the input goes from not bound to
// bound (Milan v1.2 5.3.8.10): `binds` is the datapath block's count of those
// for the sink (datapath.h) that the counters belong to. A STREAM_OUTPUT's
// MEDIA_RESET, TIMESTAMP_UNCERTAIN and FRAMES_TX are zeroed each time the
// talker starts streaming (Table 5.4).

// STREAM_INPUT quadlets (Milan v1.2 Table 5.16; IEEE 1722.1-2021 Table 7-157)
enum {
	MILAN_SI_MEDIA_LOCKED = 0, MILAN_SI_MEDIA_UNLOCKED = 1, MILAN_SI_STREAM_INTERRUPTED = 2,
	MILAN_SI_SEQ_NUM_MISMATCH = 3, MILAN_SI_MEDIA_RESET = 4, MILAN_SI_TIMESTAMP_UNCERTAIN = 5,
	MILAN_SI_UNSUPPORTED_FORMAT = 8, MILAN_SI_LATE_TIMESTAMP = 9, MILAN_SI_EARLY_TIMESTAMP = 10,
	MILAN_SI_FRAMES_RX = 11,
};
#define MILAN_SI_VALID 0xF3Fu                   // the ten of Table 5.16

// STREAM_OUTPUT quadlets (Milan v1.2 Table 5.17, which orders them unlike 1722.1)
enum {
	MILAN_SO_STREAM_START = 0, MILAN_SO_STREAM_STOP = 1, MILAN_SO_MEDIA_RESET = 2,
	MILAN_SO_TIMESTAMP_UNCERTAIN = 3, MILAN_SO_FRAMES_TX = 4,
};
#define MILAN_SO_VALID 0x1Fu                    // the five of Table 5.17

#define MILAN_COUNTERS 12u

struct milan_counters {
	uint32_t valid;
	uint32_t binds;                 // STREAM_INPUT: the sink's bind count these belong to
	uint32_t value[MILAN_COUNTERS];
	uint64_t sample_ns;             // diagnostic CLOCK_MONOTONIC time of the producer report
};

// The class measurement intervals (IEEE 802.1Q-2018 34.4, NOTE 1), Milan's
// observation interval by the owner's definition. Every stream of the board
// is class A (its STREAM descriptors' CLASS_A flag, Milan v1.2 5.3.3.4).
#define MILAN_OBS_CLASS_A_NS 125000LL
#define MILAN_OBS_CLASS_B_NS 250000LL

// The counting side's open interval, kept by the thread that counts (not
// shared): the one that holds the time of the last event noted (gPTP ns).
struct milan_obs {
	uint32_t hits;                  // bit k: quadlet k's event happened in the open interval
	int64_t open;                   // the open interval's number: time / interval_ns
	int64_t interval_ns;            // the stream's class measurement interval
};

// Lifetime diagnostics, separate from the resettable Milan counters. Each
// (path,event) has one writer. Counts are frames except sequence gaps and
// PCM xruns (events); timestamps are CLOCK_MONOTONIC, never gPTP.
enum media_diag_kind {
	MEDIA_RX_RING_UNDER,
	MEDIA_RX_RING_OVER,
	MEDIA_RX_SEQ_GAP,
	MEDIA_RX_LATE_DROP,
	MEDIA_TX_RING_UNDER,
	MEDIA_TX_RING_OVER,
	MEDIA_CAPTURE_XRUN,
	MEDIA_PLAYBACK_XRUN,
	MEDIA_DIAG_KINDS
};
struct media_diag_value {
	uint64_t count, last_ns;
};
void media_diag_note(unsigned path, enum media_diag_kind kind, uint64_t count);
struct media_diag_value media_diag_read(unsigned path, enum media_diag_kind kind);
extern const char *const media_diag_names[MEDIA_DIAG_KINDS];

int64_t milan_mono_ns(void);
// Start counting afresh: every value zeroed except `keep` (a mask of
// quadlets), no interval open, intervals of interval_ns from now on.
void milan_counters_zero(struct milan_counters *c, struct milan_obs *o, uint32_t keep, int64_t interval_ns);
// Close the open interval if now_ns (the thread's clock) lies in another one,
// or at once with now_ns < 0: one more in each counter whose event it saw.
// True if a counter moved.
bool milan_obs_close(struct milan_obs *o, struct milan_counters *c, int64_t now_ns);
// The per-interval rule: quadlet's event happened at now_ns. An interval the
// event is past is closed first, so each interval with an event counts once.
static inline void milan_obs_note(struct milan_obs *o, struct milan_counters *c, unsigned quadlet, int64_t now_ns)
{
	milan_obs_close(o, c, now_ns);
	o->hits |= 1u << quadlet;
}
// The per-AVTPDU rule of FRAMES_RX and FRAMES_TX: one more now, 32 bits that
// wrap (Milan v1.2 5.3.7.7, 5.3.8.10).
static inline void milan_count_pdu(struct milan_counters *c, unsigned quadlet)
{
	c->value[quadlet]++;
}

// ---- each media program's own report ----------------------------------------------

// One AAF output. The USB side (level, pitch, underruns, overruns, locked) is
// the talker thread's, shared by every output, and repeated in each.
// How a stream's PDUs travel: a raw packet socket, or AF_XDP (xsk.h)
enum { MILAN_TRANSPORT_PACKET = 0, MILAN_TRANSPORT_XDP_COPY = 1, MILAN_TRANSPORT_XDP_ZERO_COPY = 2 };

struct milan_media_talker {
	uint8_t active;                 // a stream is being sent
	uint8_t locked;                 // the media clock servo is locked
	uint8_t transport;              // MILAN_TRANSPORT_*
	uint8_t huge;                   // its AF_XDP umem is in 2 MiB pages
	uint32_t pitch;                 // the last Capture Pitch written (1000000 = nominal)
	uint64_t stream_id;
	uint64_t dest_mac;
	uint64_t t0;                    // gPTP ns of PDU 0 of this stream
	uint64_t frames_tx;             // PDUs sent (Milan FRAMES_TX)
	uint64_t stream_starts;
	uint64_t stream_stops;
	uint64_t underruns;             // silent PDUs of a running stream: a gap in the host's frames (talker_fifo.h)
	uint64_t overruns;              // frames dropped: the buffer ran past its maximum
	uint64_t late;                  // PDUs sent more than the late bound after their slot
	uint64_t send_errors;
	int32_t level_target;           // frames
	int32_t level_min;              // frames, over the last report interval
	int32_t level_max;
	int32_t level_avg_milli;        // frames x 1000
	int32_t late_max_ns;            // the largest send delay after a slot, last interval
	uint32_t pto_ns;                // the presentation time offset it stamps (Milan v1.2 5.3.7.6)
	int32_t late_worst_ns;          // the largest send delay after a slot since the talker started
	int32_t late_worst_wake_ns;     // that slot's wake, after its planned wake (the slot's time less lead_ns)
	uint64_t late_last_ns;          // CLOCK_MONOTONIC when the last late slot's PDUs were sent (0: none)
	uint64_t skipped;               // slots not sent: owed after a wake too late for them to be played (talker.c)
	struct milan_counters milan;    // its STREAM_OUTPUT
};

// The raw event counts below count every event (64 bits, never zeroed); the
// Milan counters in `milan` are what GET_COUNTERS serves.
struct milan_media_listener {
	uint8_t active;                 // a stream is bound and arriving
	uint8_t locked;                 // MEDIA_LOCKED: its stream synchronized on the media clock (listener.h)
	uint8_t transport;              // MILAN_TRANSPORT_*
	uint8_t huge;
	uint32_t pitch;                 // the last Playback Pitch written
	uint64_t stream_id;
	uint64_t frames_rx;             // PDUs taken
	uint64_t seq_mismatch;          // PDUs with a non-sequential sequence_num
	uint64_t late_timestamp;        // PDUs after their presentation time
	uint64_t early_timestamp;       // PDUs more than 4 x PTO ahead
	uint64_t unsupported_format;    // PDUs of another format than the input's
	uint64_t media_locked;          // MEDIA_LOCKED transitions
	uint64_t media_unlocked;        // MEDIA_UNLOCKED transitions
	uint64_t jumps;                 // the listener's own: a jump to put the stream back on time
	uint64_t stream_interrupted;    // STREAM_INTERRUPTED: no PDU for 10 ms, or a jump
	uint64_t timestamp_uncertain;   // PDUs with tu set
	uint64_t media_restarts;        // toggles of the mr bit
	uint64_t underruns;             // the gadget ran dry
	int32_t align_min_ns;           // presentation error, last report interval:
	int32_t align_max_ns;           // when a frame will reach USB minus its presentation time
	int32_t align_avg_ns;
	int32_t margin_min_ns;          // presentation time minus arrival, the least of the interval
	int64_t in_flight_ns;           // the USB IN pipeline the alignment accounts for
	uint64_t xsk_drops;             // AF_XDP: frames the kernel could not put on the socket's ring
	struct milan_counters milan;    // its STREAM_INPUT
};

// The CRF input's receive path (crf_rx.h): it counts the CRF stream bound to
// the CRF STREAM_INPUT (the one after the AAF inputs) and tracks its media
// clock, which the media clock follows when the clock domain's source is CRF.
struct milan_media_crf {
	uint8_t active;                 // a CRF stream is bound and arriving
	uint8_t locked;                 // its timestamps hold the nominal grid (MEDIA_LOCKED)
	uint8_t pad[6];
	uint64_t stream_id;
	uint64_t pdus;                  // PDUs of the stream received
	uint64_t seq_mismatch;
	uint64_t late_timestamp;
	uint64_t early_timestamp;
	uint64_t unsupported_format;
	uint64_t timestamp_uncertain;
	uint64_t media_restarts;        // toggles of the mr bit
	uint64_t media_locked;
	uint64_t media_unlocked;
	uint64_t stream_interrupted;
	uint64_t grid_breaks;           // timestamp steps off the nominal grid
	int64_t rate_ppb;               // its media clock against gPTP, over the current locked run
	int32_t step_err_max_ns;        // the largest step error of the last report interval
	int32_t margin_min_ns;          // timestamp minus arrival, the least of the interval
	struct milan_counters milan;    // the CRF STREAM_INPUT
};

// The CRF output (the STREAM_OUTPUT after the AAF outputs): the media clock,
// one timestamp every 96 frames (Milan v1.2 7.3.2), sent by the talker thread.
struct milan_media_crf_tx {
	uint8_t active;
	uint8_t pad[7];
	uint64_t stream_id;
	uint64_t dest_mac;
	uint64_t pdus;                  // PDUs sent
	uint64_t send_errors;
	uint64_t stream_starts;
	uint64_t stream_stops;
	struct milan_counters milan;    // the CRF STREAM_OUTPUT
};

// The media clock every stream runs on, and the USB host's capture side (the
// listeners' playout to the gadget, playout.h): the board's timeline
// (media_clock.h), as milan-mediad follows CLOCK_SOURCE.
struct milan_media_clock {
	uint8_t source;                 // the CLOCK_SOURCE set: 0 INTERNAL, 1 CRF, 2 + k AAF input k
	uint8_t locked;                 // following it: always for INTERNAL, an input while its clock holds,
					// and an AAF input lost while held over for it (milan_mediad.c)
	uint8_t pad[6];
	int64_t rate_ppb;               // the media clock against gPTP, a faster one positive
	uint64_t restarts;              // media clock restarts: a new CLOCK_SOURCE, a new run of an input
};

struct milan_media_playout {
	uint8_t active;                 // frames go to the gadget's playback PCM
	uint8_t locked;                 // its servo holds the presentation error
	uint8_t pad[2];
	uint32_t pitch;                 // the last Playback Pitch written
	uint64_t frames;                // frames written to the gadget
	uint64_t underruns;             // the gadget ran dry
	uint64_t placements;            // the playout placed afresh on the media clock
	uint64_t jumps;                 // a presentation error past 1 ms, jumped
	int32_t err_min_ns;             // presentation error, last report interval
	int32_t err_max_ns;
	int32_t err_avg_ns;
	int32_t queue_frames;           // frames queued in the gadget, last report
	int64_t in_flight_ns;           // the USB IN pipeline the alignment accounts for
	int64_t post_ns;                // PTO401 R4: the constant latency from the presentation
					// time to the USB host (the IN requests and the queue)
};

struct milan_media {
	uint32_t magic;
	uint32_t version;
	uint32_t seq;
	uint32_t writer_pid;
	uint64_t diag_start_ns, diag_snapshot_ns;
	struct media_diag_value diag[MILAN_MEDIA_DIAG_PATHS][MEDIA_DIAG_KINDS];
	int64_t gptp_rate_ppb;          // the PHC's rate against CLOCK_MONOTONIC_RAW, less 1, in ppb
	int64_t gptp_residual_ns;       // the model's miss at the last measurement
	uint8_t gptp_calibrated;
	uint8_t pad[7];
	uint32_t n_talkers;             // AAF outputs reported (STREAM_OUTPUT 0..n-1)
	uint32_t n_listeners;           // AAF inputs reported (STREAM_INPUT 0..n-1)
	struct milan_media_talker talker[MILAN_MEDIA_MAX_AAF];
	struct milan_media_listener listener[MILAN_MEDIA_MAX_AAF];
	struct milan_media_crf crf;             // STREAM_INPUT n_listeners
	struct milan_media_crf_tx crf_tx;       // STREAM_OUTPUT n_talkers
	struct milan_media_clock clock;
	struct milan_media_playout playout;
	// The input maps (datapath.h input_maps): 1 once milan-mediad routes every
	// AAF input's channels by them. Until then milan-ctrld refuses every
	// ADD_AUDIO_MAPPINGS and REMOVE_AUDIO_MAPPINGS (Milan v1.2 5.4.2.27, 5.4.2.28),
	// as a map it accepts must be the one the host hears. `map_seq` is the
	// datapath block's map_seq of the maps it routes by.
	uint8_t maps_supported;
	uint8_t pad_maps[3];
	uint32_t map_seq;
	// The output maps (datapath.h output_maps), the same way: 1 once the talker
	// sends every AAF output's channels by them, applied while it streams
	// (Milan v1.2 5.3.9.1), and the map_seq of the maps it sends by.
	uint8_t talker_maps_supported;
	uint8_t pad_talker_maps[3];
	uint32_t talker_map_seq;
	// The CRF output's presentation time offset in use (talker[k].pto_ns for
	// the AAF outputs; Milan v1.2 5.3.7.6)
	uint32_t crf_tx_pto_ns;
	uint32_t pad_end;
};

struct milan_media *milan_media_create(const char *name);
const struct milan_media *milan_media_open(const char *name);
void milan_media_begin(struct milan_media *m);
void milan_media_end(struct milan_media *m);
bool milan_media_read(const char *name, struct milan_media *out);
bool milan_media_snapshot(const struct milan_media *m, struct milan_media *out);

// Recent packet evidence, independent of the Milan shared-block ABI/counters.
// One writer per input, bounded reads, and only lock-free 64-bit atomics.
#define MEDIA_TRACE_SLOTS 32768u
#define MEDIA_TRACE_WORDS 12u
#define MEDIA_TRACE_FAULTS 1024u
enum media_trace_decision { MEDIA_TRACE_WRITE, MEDIA_TRACE_FORMAT, MEDIA_TRACE_EARLY,
	MEDIA_TRACE_WAIT, MEDIA_TRACE_CRF, MEDIA_TRACE_REJECT, MEDIA_TRACE_IDLE };
struct media_trace_record { uint64_t word[MEDIA_TRACE_WORDS]; };
// Words: stream ID, seq, AVTP timestamp, arrival (gPTP ns), target frame,
// read cursor, decision, flags (tv=1, tu=2, mr=4), written frames, binding,
// late rejected frames, beyond-ring rejected frames.
void media_trace_note(unsigned path, const struct media_trace_record *r);
uint64_t media_trace_head(unsigned path);
bool media_trace_read(unsigned path, uint64_t index, struct media_trace_record *r);
uint64_t media_trace_fault_head(unsigned path);
bool media_trace_fault_read(unsigned path, uint64_t index, struct media_trace_record *r);
int media_trace_start(const char *media_name);
void media_trace_request(void);
void media_trace_stop(void);

#endif // MILAN_MEDIA_H
