// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// binding_log.h - each STREAM_INPUT's binding, saved by milan-ctrld after it
// answers the BIND_RX or UNBIND_RX that changed it, on a writer thread of its
// own (write-behind): the answer never waits for the medium.
//
// ACMP hands a changed binding to the persist port before it offers the
// response (tsn-c-stack ACMP-14). The saved-state store (nvm_store.h) keeps
// the binding too, but it writes its whole container, an erase and 29 synced
// page programs, a second after a change. So the binding alone goes to this
// log first. Its write is one synced write of 64 octets, and a medium can
// still hold that write for long: on the desk farm a shared disk held one for
// 669 ms, where IEEE 1722.1-2021 Table 8.1 gives a controller 500 ms for
// DISCONNECT_RX (UNBIND_RX). So the port only posts the record
// (binding_log_post), the response leaves at once, and the writer thread
// writes the record behind it.
//
// THE WINDOW. A binding is durable after its burst's fdatasync returns.
// The writer snapshots all ready sinks, writes each older 64-octet slot, and
// calls fdatasync once. Thus n waiting sinks cost one sync stall, not n.
// There is no collection delay. A post arriving during a sync joins the next
// burst: its window can include the current stall plus the next one.
// BINDING_LOG_BEHIND_MS (100 ms) bounds dispatch on an idle writer, not the
// time a stalled medium takes. A power cut inside the window may lose the
// latest change; CRC and alternating slots preserve the previous binding.
//
// The fixed-size file is zeroed and synced when made. Each sink has two
// BINDING_LOG_SLOT slots. A burst writes only the slot opposite the last
// successfully synced one. After a failed sync, retries reuse that slot,
// even if the page cache contains a valid newer record. A sink's old durable
// slot is never overwritten until a successful sync commits the newer one.
// Records carry the model, sink, sequence, binding and CRC-32. No transaction
// across sinks is promised: a power cut can preserve only part of a burst.
//
// Every change of a binding goes through this log, so at boot the newer
// valid slot of a sink is the binding saved last: milan-ctrld applies it over
// the store's (milan_ctrld.c restore_bindings) and marks the store's record
// changed. The store's own copy, saved a second or more after the change, is
// older than the log's or the same, but for a change still inside its window
// when the power went: the log's older binding then stands, as the window
// allows.

#ifndef MILAN_BINDING_LOG_H
#define MILAN_BINDING_LOG_H

#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>

#include "thread_end.h"

#define BINDING_LOG_SLOT 64u            // octets a record's slot takes in the file
#define BINDING_LOG_PAYLOAD 20u         // ACMP_BINDING_BYTES
#define BINDING_LOG_MAX_SINKS 32u       // a bit a sink of the writer's masks
#define BINDING_LOG_BEHIND_MS 100u      // the bound on the writer taking a posted record
#define BINDING_LOG_RETRY_MS 1000u      // a failed write is made again after this

// What the writer reports of each write it made, on its own thread: the sink,
// 0 or -errno, the write's own time, and the time since the record was posted.
typedef void (*binding_log_report_fn)(void *ctx, unsigned sink, int rc, int64_t write_ns, int64_t posted_ns);

struct binding_log {
	int fd;                         // -1: no log (a journal in memory)
	uint64_t model_id;              // records of another model are not this entity's
	unsigned n_sinks;
	int durable_slot[BINDING_LOG_MAX_SINKS]; // changed only after a successful sync
	uint32_t seq;                   // the newest record's
	uint64_t writes;
	uint64_t write_errors;
	int64_t worst_ns;               // the longest durable write
	// the writer (binding_log_start): the records posted and not yet written, a sink's newest only
	bool diagnostics;
	bool started;
	bool stop;
	bool writing;                   // the writer holds a record it has not written
	pthread_t writer;
	struct thread_end writer_end;   // the writer has ended (binding_log_close_within)
	pthread_mutex_t mu;             // priority inheritance: the loop never waits behind a preempted writer
	pthread_cond_t cv;
	uint32_t posted;                // a bit a sink with a record waiting
	uint8_t record[BINDING_LOG_MAX_SINKS][BINDING_LOG_PAYLOAD];
	int64_t posted_at[BINDING_LOG_MAX_SINKS];
	int64_t retry_at[BINDING_LOG_MAX_SINKS]; // a failed write's next try, 0 for none
	uint64_t posts;
	uint64_t replaced;              // records a newer one of their sink replaced before their write
	int64_t worst_behind_ns;        // the longest from a post to its record on the medium
	binding_log_report_fn report;
	void *ctx;
};

// Open (making it, zeroed and synced, if absent or of another size) the log at
// path for n_sinks sinks, at most BINDING_LOG_MAX_SINKS; path NULL is no log.
// 0, or -errno.
int binding_log_open(struct binding_log *l, const char *path, uint64_t model_id, unsigned n_sinks);
// Stop the writer, if it runs, once it has written every record posted; then
// close the file.
void binding_log_close(struct binding_log *l);
// The same, waiting at most budget_ms for the writer: 0 when it ended and the
// file is closed; -ETIMEDOUT when it did not (a sync the medium holds), and
// the writer goes on with the file until the process exits (milan-ctrld's
// exit: a record it has not synced is lost as a power cut would lose it).
// Either way the writer is detached, so l must outlive the process (static;
// thread_end.h) and is not opened again.
int binding_log_close_within(struct binding_log *l, unsigned budget_ms);

// The binding of sink, on the medium when this returns 0; -errno otherwise.
// It blocks for the medium's write, however long that is: the writer's, and
// the caller's only before binding_log_start.
int binding_log_write(struct binding_log *l, unsigned sink, const uint8_t payload[BINDING_LOG_PAYLOAD]);

// The newest valid record of sink under the log's model: true with its binding.
// Read before binding_log_start: the writer owns the file after it.
bool binding_log_latest(const struct binding_log *l, unsigned sink, uint8_t payload[BINDING_LOG_PAYLOAD]);

// Start the writer thread; report, if not NULL, is called on it after each
// write. 0, or -errno.
int binding_log_start(struct binding_log *l, binding_log_report_fn report, void *ctx);

// The binding of sink to the writer, replacing a record of sink it has not
// yet taken. It never waits for the medium: only for the writer's lock, which
// the writer holds to copy a record, never across a write. Without a log
// (fd -1) nothing is written.
void binding_log_post(struct binding_log *l, unsigned sink, const uint8_t payload[BINDING_LOG_PAYLOAD]);

// True when no record is waiting and none is being written.
bool binding_log_idle(struct binding_log *l);

#endif // MILAN_BINDING_LOG_H
