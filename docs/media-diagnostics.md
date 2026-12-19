# USB discontinuity diagnostics

Enable qualification mode and reboot before collecting a trace. [Runtime diagnostics](runtime-diagnostics.md)

Read `milan-dp` for `MEDIA_DIAG v=1` rows and `DIAG_CLOCK`.

SIGUSR1 also asks mediad to log its counters from the housekeeping thread.

Check [MILAN_MEDIA_VERSION](../milan-linux/src/media.h) for the block version. Install milan-ctrld, milan-mediad and milan-dp together.

Older readers reject the new layout.

No Milan observation-interval counter is changed.

Counts persist across binds, stops, format and clock changes; they restart with mediad.

Identify the epoch by boot ID, PID and start_ns.

mono_ns marks the start of sampling (normally every 100 ms); last_ns is the last
event's CLOCK_MONOTONIC time, zero if none.

Each count/timestamp pair is coherent; the complete set is not one atomic snapshot.

No audio sample, servo or reset decision depends on them.

| Event | Unit and meaning |
|---|---|
| rx_ring_under | Frames absent when consuming a primed input path. Initial silence and stopped/unbound inputs excluded. |
| rx_ring_over | Frames rejected beyond the ring's far edge. |
| rx_seq_gap | PDUs with a nonconsecutive sequence number, including duplicates/reordering; not inferred packet loss. |
| rx_late_drop | Frames rejected behind the playout guard, actually discarded. |
| tx_ring_under | Running/repriming FIFO dry frames, including a host stop's tail; intentional idle silence excluded. |
| tx_ring_over | Capture frames discarded beyond the cushion maximum. |
| capture_xrun | Negative capture availability results, per active output. |
| playback_xrun | PCM EPIPE/ESTRPIPE results, per primed input. |

Path k is STREAM_INPUT k for rx/playback, STREAM_OUTPUT k for tx/capture.

The CRF input follows the configured AAF inputs (default index 4); it publishes
rx_seq_gap only, with ring and late-drop fields unused.

Default 8/8/8/8 channels are 0–7, 8–15, 16–23, 24–31.

Retain milan-dp mapping rows for dynamic maps: counters follow logical streams,
including fanout.

Shared capture/PCM incidents repeat on affected paths and are not independent physical
faults.

Frame tags are diagnostic only; audio never depends on them.

Read `/sys/kernel/debug/uac2-card*/completions` on a [developer kernel](build/config-map.md#kernel-configuration) with debugfs mounted. A release kernel has no debugfs.

It has an epoch start_ns, monotonic sample time and sparse error bins for USB IN, OUT
and feedback.

Negative errno statuses 1–4095 each have independent counts and last timestamps.

Status zero rows mark coverage, not successful packet counts.

Invalid statuses are explicitly aggregated with the last invalid status.

ESHUTDOWN/ECONNRESET and disabled-endpoint callbacks are counted before early returns:
interpret expected teardown errors with gadget lifecycle evidence.

Counts survive altsettings and reset on card recreation.

Missing debugfs is missing evidence.

Successful completions add a branch, no clock read or lock.

Only errors take a short diagnostic lock; no callback allocates.

Three tables use about 192 KiB.

Media ring tags add 32 KiB at 1024 frames; atomics must be lock-free.

Audio threads never format or emit diagnostic logs.

Host fixtures cover status indexing, actual callback prefixes through their early
returns, listener dispatch, actual ring writes/consumption, path isolation and
concurrent snapshots.

Host tests cannot qualify UAC2/DWC3 or physical USB.

Each diagnostic COUNTER_SAMPLE includes the producer’s monotonic time in nanoseconds, stream identity, counter validity and generation.
