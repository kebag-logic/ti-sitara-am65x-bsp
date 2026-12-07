// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// nvm_file.h - the flash port of the Mark II saved-state store (milan-fpga
// sw/firmware/ctrl_nvm/nvm_flash.h) on a file, for the PocketBeagle 2 (#13).
//
// On the RISC-V end station the journal is erase blocks of QSPI flash: the
// KLJ3 journal the split placement writes (two slots of whole 64 KiB blocks,
// nvm_shape.h NVM_JOURNAL_OFFSET/SIZE), and the all-fabric placement's KLJ2
// journal, whose headers the store only reads. Here the KLJ3 journal is a file
// of its size on the microSD, with flash semantics kept exactly: an erase sets
// a block to 0xFF and a program can only clear bits. A file of the KLJ2
// journal's size at the path (the earlier image's) is moved to <path>.klj2
// and read back, never written, as the legacy range.
//
// Each operation changes a RAM image of the journal and ends there: busy() is
// 0 once program() or erase() returns, and the store's reads (blank check,
// verify) read that image. The flash part's timings the store waits on
// (MILAN_NVM_PROGRAM_TIMEOUT_MS, 50 ms; MILAN_NVM_ERASE_TIMEOUT_MS) are so
// never spent on the card, the file system or the scheduler: on the board
// under load a pwrite alone can take longer than a page program (the board's
// es-5.1 failure, 3.96.10), and a save whose every attempt timed out was
// abandoned after three.
//
// The operation, with the bytes it leaves, is queued for a writer thread. The
// writer takes the operations in the order they were issued, as many as it can
// up to the next erase, and puts the range they changed in the file in one
// pwrite, the bytes the flash would then hold. Before an erase it syncs
// (fdatasync) everything earlier, and it syncs whenever it has caught up. The
// store erases only the slot that is not authoritative, so the slot it sealed
// last is on the media before any byte of the other slot changes, and a power
// cut at any point leaves one accepted slot. Between two syncs the media keeps
// no order of its own (the kernel writes dirty pages back as it likes), so
// that sync is the order that matters, and a save's 29 programs cost one write.
// A save is on the media one write and one sync after its last program, behind
// the store; that is the window a power cut may take a change in after its
// save's verify. A process killed (SIGKILL) keeps a save once the writer's
// pwrite has returned, one write after the verify (3.96.10's file port kept it
// at the verify, its pwrite inside the program).
//
// A pwrite or fdatasync that fails is never taken as done. The writer does it
// again, backing off from 10 ms to 1 s, for as long as it fails, and writes
// nothing after it meanwhile. After a failed fdatasync (the kernel may have
// dropped the failed writeback's pages as clean) it first puts every byte it
// wrote since its last good sync in the file again. So no erase ever runs on a
// sync that failed, and a power cut still finds the slot sealed last. A medium
// that keeps failing fills the queue (below): the store's attempts then fail,
// and its account says so. Each failure is told when it happens, rate-limited,
// and again when the call works: the writer posts it, and the store's caller
// logs it on its own thread (nvm_file_report), never the writer, so the
// caller never waits on a preempted writer holding a log call's lock.
//
// The writer is a best-effort thread (thread_best_effort.h): nothing waits for
// it but the exit's drain (nvm_file_drain), which is bounded. The lock it shares
// with the store's caller inherits that caller's priority.
//
// The queue holds NVM_FILE_QUEUE operations, about seventeen saves. Only a
// medium that writes nothing for that long fills it: program() or erase()
// then fails, and the store fails that attempt as it would a flash fault.

#ifndef MILAN_NVM_FILE_H
#define MILAN_NVM_FILE_H

#include <stdint.h>

#include "nvm_flash.h"

#define NVM_FILE_QUEUE 512u

// The identity the store binds a container to (nvm_shape_gen.h): set from the
// entity before nvm_store_boot().
extern uint32_t milan_nvm_entity_id_lo, milan_nvm_entity_id_hi;
extern uint32_t milan_nvm_model_id_lo, milan_nvm_model_id_hi;

// What the writer did, for the departure summary and the tests.
// The writer idle, issued, written and synced are equal; synced below issued
// is what the card has not taken yet. The store's account of its saves
// (nvm_store) counts them in RAM: on a card that fails every sync it counts
// commits that are not on the card, until the queue fills. failing says so.
struct nvm_file_stats {
	uint64_t issued;                // operations the queue took (the refused are not)
	uint64_t written;               // of them, in the file
	uint64_t synced;                // of those, on the media
	unsigned long write_errors;     // pwrites and fdatasyncs that failed (each done again)
	unsigned long refused;          // operations refused, the queue full
	uint32_t write_max_us;          // the longest pwrite
	uint32_t sync_max_us;           // the longest fdatasync
	const char *failing;            // "pwrite" or "fdatasync" failing now, NULL while they work
	uint32_t failing_ms;            // for how long, every try since failing
};

// Open (creating, erased, if absent) the journal file and start its writer;
// with path NULL, an erased journal in memory that lasts as long as the process
// (milan-ctrld -N none). The port it fills stays valid until nvm_file_close().
// 0, or -errno.
int nvm_file_open(const char *path, struct nvm_flash *port);
// Wait at most budget_ms for the writer to put every operation in the file and
// sync it, then stop it: 0 when it did, and the file is closed; -ETIMEDOUT when
// it did not, and the writer goes on (the process is exiting: what it has not
// written is lost as a power cut would lose it, a prefix kept). The writer is
// detached either way, never joined: the port is not opened again after it.
int nvm_file_drain(unsigned budget_ms);
// Drain with no bound, then stop the writer: on a medium that keeps failing,
// that is forever (milan-ctrld uses nvm_file_drain).
void nvm_file_close(void);
void nvm_file_stats(struct nvm_file_stats *out);
// Where nvm_file_report tells the writer's failed pwrites and fdatasyncs (a
// syslog-like level and format); stderr when unset.
void nvm_file_set_log(void (*say)(int level, const char *fmt, ...));
// Tell, on the calling thread, what the writer posted since the last call:
// each failure as it happened, and the call working again. The store's caller
// calls it each turn of its loop; with nothing posted it costs an atomic load.
void nvm_file_report(void);

#endif // MILAN_NVM_FILE_H
