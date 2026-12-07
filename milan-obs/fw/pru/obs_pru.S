; SPDX-License-Identifier: Apache-2.0
; SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
;
; obs_pru.S - PRU run-length sampler of the PocketBeagle 2 outside observer.
; One source, two images: assemble with --defsym PRU_ID=0 or PRU_ID=1.
;
; Linux writes up to 8 channels {addr, mask, inv, min_cyc, long_cyc} into this
; PRU's data RAM (struct obs_prublk, include/milan_obs.h) and bumps cfg_seq.
; The PRU then sweeps the channels forever: a channel's condition is
; ((*addr & mask) != 0) ^ inv, and for every run of it being true the PRU
;   - counts it, keeps its max and sum and a histogram by bit length (data RAM);
;   - writes an END record to its DDR ring when the run lasted >= min_cyc;
;   - writes a LONG record once while the run is still open at >= long_cyc;
;     a run that closes past long_cyc + MISS_MARGIN without one (no sweep while
;     it crossed: the PRU itself was held up) ends in an END flagged PF_MISSED.
; Every anchor_cyc it restarts its cycle counter, starts a new anchor epoch and
; writes an ANCHOR record with the GTC (the counter behind CNTVCT_EL0), so the
; M4F can put every record on Linux's clock. Every record carries its epoch
; (w0 bits 24-31): one that follows a dropped ANCHOR is recognised, not
; mapped through the previous epoch. Records never block: on a full ring they
; are counted as drops. Channel addresses come only from milan-obs's vetted list: a PRU load
; from an unclocked or firewalled target can wedge it.
;
; Reads only, towards every target. Writes: its data RAM, its ring and ring
; control in DDR, its own CONTROL/CYCLE, PRUSS_CFG SYSCFG.STANDBY_INIT
; (cleared to enable the OCP master port; the found value is saved in the
; block and milan-obs restores it at stop). r30/r31 (pins) are never written.
;
; Branches: "qbXX L, A, B" jumps when B XX A.
; Registers: r1 0 (block base)  r2 cfg_seq seen  r3 channel  r4 &CYCLE
;  r5 nch  r6 ring base  r7 ring mask  r8 ring control  r9 head  r10 tail seen
;  r11 drops  r12 epoch << 24 (r12.b3)  r13 anchor period  r14 channel ptr  r15 last addr
;  r16 value  r17 now  r18 dur  r19-r27 scratch (r20-r23 record)  r28 sweeps
;  r29 return address

	.ifndef PRU_ID
	.error "assemble with --defsym PRU_ID=0 or 1"
	.endif
	.if PRU_ID == 0
	.equ CTRL, 0x22000
	.equ MAGIC, 0x3050424F		; "OBP0"
	.else
	.equ CTRL, 0x24000
	.equ MAGIC, 0x3150424F		; "OBP1"
	.endif
	.equ SYSCFG_ADDR, 0x26004

	; struct obs_prublk
	.equ B_MAGIC, 0x00
	.equ B_CFG_SEQ, 0x04
	.equ B_RUN_SEQ, 0x08
	.equ B_STOP, 0x0C
	.equ B_NCH, 0x10
	.equ B_GTC_ADDR, 0x20
	.equ B_ANCHOR_CYC, 0x24
	.equ B_SWEEPS, 0x28
	.equ B_ANCHORS, 0x2C
	.equ B_STATE, 0x30
	.equ B_HEAD, 0x34
	.equ B_DROPS, 0x38
	.equ B_SYSCFG, 0x3C
	.equ B_GTC_LO, 0x40
	.equ B_CLEAR, 0x48
	.equ B_CH0, 0x100
	.equ B_HIST, 0x400
	.equ NCH_MAX, 8
	; struct obs_pruch
	.equ C_ADDR, 0
	.equ C_MIN, 12
	.equ C_LONG, 16
	.equ C_OPEN, 32
	.equ C_START, 36
	.equ C_LONGSENT, 44
	.equ C_RUNS, 48
	.equ C_SIZE, 64
	; struct obs_ringctl
	.equ RC_HEAD, 0
	.equ RC_DROPS, 4
	.equ RC_TAIL, 8
	; record types
	.equ PT_END, 1
	.equ PT_LONG, 2
	.equ PT_ANCHOR, 3
	; END record flags (w0 bits 16+)
	.equ PF_WASLONG, 1
	.equ PF_MISSED, 2
	.equ MISS_MARGIN, 2000

	.text
	.global _start
_start:
	ldi	r1, 0
	; enable the OCP master port (SYSCFG.STANDBY_INIT = 0), keep the found value
	ldi32	r19, SYSCFG_ADDR
	lbbo	&r0, r19, 0, 4
	sbbo	&r0, r1, B_SYSCFG, 4
	clr	r0, r0, 4
	sbbo	&r0, r19, 0, 4
wait_ocp:
	lbbo	&r0, r19, 0, 4
	qbbs	wait_ocp, r0, 5
	ldi32	r4, CTRL + 0x0C
	sbbo	&r1, r1, B_STATE, 4
	ldi32	r0, MAGIC
	sbbo	&r0, r1, B_MAGIC, 4
	lbbo	&r2, r1, B_CFG_SEQ, 4

wait_cfg:
	lbbo	&r0, r1, B_CFG_SEQ, 4
	qbeq	wait_cfg, r0, r2
	mov	r2, r0
	lbbo	&r5, r1, B_NCH, 16		; r5 nch, r6 ring, r7 mask, r8 ctl
	lbbo	&r13, r1, B_ANCHOR_CYC, 4	; r13 anchor period
	ldi	r12, 0				; epoch 0: the first anchor makes it 1
	qbeq	bad_cfg, r5, 0
	qblt	bad_cfg, r5, NCH_MAX		; NCH_MAX < nch
	; clear run state, statistics and histograms of all channels
	zero	&r20, 32
	ldi	r3, 0
	ldi	r14, B_CH0
clr_ch:
	sbbo	&r20, r14, C_OPEN, 32
	add	r14, r14, C_SIZE
	add	r3, r3, 1
	qbne	clr_ch, r3, NCH_MAX
	ldi	r3, 0
	ldi	r14, B_HIST
clr_hist:
	sbbo	&r20, r14, 0, 32
	add	r14, r14, 32
	add	r3, r3, 1
	qbne	clr_hist, r3, 32
	; enable the cycle counter (the anchor restarts it)
	sub	r0, r4, 0x0C
	lbbo	&r24, r0, 0, 4
	set	r24, r24, 3
	sbbo	&r24, r0, 0, 4
	ldi	r9, 0
	ldi	r10, 0
	ldi	r11, 0
	ldi	r28, 0
	sbbo	&r1, r1, B_HEAD, 4
	sbbo	&r1, r1, B_DROPS, 4
	sbbo	&r1, r1, B_SWEEPS, 4
	sbbo	&r1, r1, B_ANCHORS, 4
	ldi	r0, 1
	sbbo	&r0, r1, B_STATE, 4
	sbbo	&r2, r1, B_RUN_SEQ, 4
	jmp	anchor				; the first record is an anchor

bad_cfg:
	ldi	r0, 2
	sbbo	&r0, r1, B_STATE, 4
	sbbo	&r2, r1, B_RUN_SEQ, 4
	jmp	wait_cfg

; ---- one sweep over the channels ------------------------------------------
sweep:
	ldi	r3, 0
	ldi	r14, B_CH0
	fill	&r15, 4				; no address read yet
ch_loop:
	lbbo	&r24, r14, C_ADDR, 12		; r24 addr, r25 mask, r26 inv
	qbeq	have_value, r24, r15		; same register as the channel before
	lbbo	&r16, r24, 0, 4
	mov	r15, r24
have_value:
	lbbo	&r17, r4, 0, 4			; now
	and	r0, r16, r25
	qbeq	cond_raw, r0, 0
	ldi	r0, 1
cond_raw:
	xor	r0, r0, r26
	lbbo	&r20, r14, C_OPEN, 16		; r20 open, r21 start, r22 value, r23 longsent
	qbeq	cond_false, r0, 0

	; condition true: open a run, or send LONG once when it has lasted long_cyc
	qbne	still_open, r20, 0
	ldi	r20, 1
	mov	r21, r17
	mov	r22, r16
	ldi	r23, 0
	sbbo	&r20, r14, C_OPEN, 16
	jmp	next_ch
still_open:
	qbne	next_ch, r23, 0
	lbbo	&r0, r14, C_LONG, 4
	qbeq	next_ch, r0, 0
	sub	r18, r17, r21
	qblt	next_ch, r0, r18		; dur < long_cyc
	ldi	r23, 1
	sbbo	&r23, r14, C_LONGSENT, 4
	mov	r23, r22			; w3 value at the start
	mov	r22, r18			; w2 duration so far
	mov	r21, r17			; w1 now
	lsl	r20, r3, 8
	or	r20, r20, PT_LONG
	jal	r29.w0, emit
	jmp	next_ch

	; condition false: close the open run
cond_false:
	qbeq	next_ch, r20, 0
	sbbo	&r1, r14, C_OPEN, 4
	sub	r18, r17, r21
	lbbo	&r24, r14, C_RUNS, 16		; r24 runs, r25 max, r26/r27 sum
	add	r24, r24, 1
	max	r25, r25, r18
	add	r26, r26, r18
	adc	r27, r27, 0
	sbbo	&r24, r14, C_RUNS, 16
	lmbd	r0, r18, 1			; histogram bucket = bit length - 1
	min	r0, r0, 31
	lsl	r0, r0, 2
	lsl	r19, r3, 7
	add	r0, r0, r19
	ldi	r19, B_HIST
	add	r0, r0, r19
	lbbo	&r19, r0, 0, 4
	add	r19, r19, 1
	sbbo	&r19, r0, 0, 4
	qbne	emit_end, r23, 0		; a run that sent LONG always ends in END
	lbbo	&r0, r14, C_LONG, 4
	qbeq	short_run, r0, 0
	ldi	r19, MISS_MARGIN
	add	r0, r0, r19
	qblt	short_run, r0, r18		; dur < long_cyc + MISS_MARGIN
	ldi	r23, PF_MISSED			; past long_cyc, yet no sweep saw it there
	jmp	emit_end
short_run:
	lbbo	&r0, r14, C_MIN, 4
	qblt	next_ch, r0, r18		; dur < min_cyc
emit_end:
	lsl	r0, r23, 16			; r23: PF_WASLONG or PF_MISSED
	mov	r23, r22
	mov	r22, r18
	mov	r21, r17
	lsl	r20, r3, 8
	or	r20, r20, r0
	or	r20, r20, PT_END
	jal	r29.w0, emit

next_ch:
	add	r3, r3, 1
	add	r14, r14, C_SIZE
	qbne	ch_loop, r3, r5
	add	r28, r28, 1
	sbbo	&r28, r1, B_SWEEPS, 4
	lbbo	&r17, r4, 0, 4
	qblt	check_stop, r13, r17		; now < anchor period

; ---- anchor: restart the cycle counter, stamp it with the GTC -------------
anchor:
	lbbo	&r19, r4, 0, 4			; cycles since the last anchor
	sub	r0, r4, 0x0C			; CONTROL
	lbbo	&r24, r0, 0, 4
	clr	r24, r24, 3
	sbbo	&r24, r0, 0, 4
	sbbo	&r1, r4, 0, 4			; CYCLE = 0 (only while disabled)
	set	r24, r24, 3
	sbbo	&r24, r0, 0, 4
	add	r12.b3, r12.b3, 1		; a new epoch, from this ANCHOR on
	; open runs keep their start relative to the new count (mod 2^32)
	ldi	r3, 0
	ldi	r14, B_CH0
shift_loop:
	lbbo	&r20, r14, C_OPEN, 8
	qbeq	shift_next, r20, 0
	sub	r21, r21, r19
	sbbo	&r21, r14, C_START, 4
shift_next:
	add	r3, r3, 1
	add	r14, r14, C_SIZE
	qbne	shift_loop, r3, r5
	; GTC hi, lo, hi bracketed by the cycle counter
	lbbo	&r27, r1, B_GTC_ADDR, 4
	lbbo	&r24, r27, 4, 4			; hi before
	lbbo	&r25, r4, 0, 4			; c0
	lbbo	&r22, r27, 0, 4			; lo
	lbbo	&r26, r4, 0, 4			; c1
	lbbo	&r23, r27, 4, 4			; hi after
	qbeq	gtc_ok, r23, r24
	qbbc	gtc_ok, r22, 31			; lo read after the carry: hi after
	mov	r23, r24			; lo read before the carry: hi before
gtc_ok:
	add	r21, r25, r26
	lsr	r21, r21, 1			; w1 cycle count at the GTC read
	sbbo	&r22, r1, B_GTC_LO, 8
	ldi	r20, PT_ANCHOR
	jal	r29.w0, emit
	lbbo	&r0, r1, B_ANCHORS, 4
	add	r0, r0, 1
	sbbo	&r0, r1, B_ANCHORS, 4
	sbbo	&r9, r1, B_HEAD, 4
	; statistics zeroed on request (open runs are kept)
	lbbo	&r0, r1, B_CLEAR, 4
	qbeq	check_stop, r0, 0
	zero	&r20, 16
	ldi	r3, 0
	ldi	r14, B_CH0
zero_st:
	sbbo	&r20, r14, C_RUNS, 16
	add	r14, r14, C_SIZE
	add	r3, r3, 1
	qbne	zero_st, r3, NCH_MAX
	ldi	r3, 0
	ldi	r14, B_HIST
zero_hist:
	sbbo	&r20, r14, 0, 16
	add	r14, r14, 16
	add	r3, r3, 1
	qbne	zero_hist, r3, 64
	sbbo	&r1, r1, B_CLEAR, 4

check_stop:
	lbbo	&r0, r1, B_STOP, 4
	qbeq	sweep, r0, 0
	sbbo	&r1, r1, B_STATE, 4
	sbbo	&r2, r1, B_RUN_SEQ, 4
	jmp	wait_cfg

; ---- emit r20..r23 into the ring; never blocks ----------------------------
emit:
	sub	r0, r9, r10
	qble	room, r7, r0			; used <= mask: room
	lbbo	&r10, r8, RC_TAIL, 4		; refresh the consumer's tail
	sub	r0, r9, r10
	qble	room, r7, r0
	add	r11, r11, 1
	sbbo	&r11, r8, RC_DROPS, 4
	sbbo	&r11, r1, B_DROPS, 4
	jmp	r29.w0
room:
	or	r20, r20, r12			; the record's epoch
	and	r0, r9, r7
	lsl	r0, r0, 4
	add	r0, r0, r6
	sbbo	&r20, r0, 0, 16
	add	r9, r9, 1
	sbbo	&r9, r8, RC_HEAD, 4		; after the record: same master, in order
	jmp	r29.w0
