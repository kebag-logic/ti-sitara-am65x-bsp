// SPDX-License-Identifier: Apache-2.0
#ifndef MILAN_USB_CONTROL_H
#define MILAN_USB_CONTROL_H

#include "softfab.h"
#include "adp.h"
#include "thread_end.h"
#include <pthread.h>
#include <stdatomic.h>

// USB is a control projection of the entity, not another AVB media interface.
// Its advertisement lifetime follows USB carrier, not eth0 carrier. The
// existing ADP machine supplies cadence, DISCOVER handling and available_index.
struct usb_control {
	struct softfab *fab;
	struct adp adp;
	struct adp_ports ports;
	int fd, ifindex;
	bool up, armed;
	uint64_t deadline, refresh, gm;
	uint8_t domain;
	uint64_t tx_errors;
	pthread_t link_thread;
	struct thread_end link_end;     // the link worker has ended (usb_control_close_within)
	atomic_bool link_stop;
	_Atomic uint64_t link_state;
	int link_fd; // rtnetlink, owned by the link worker after start
	uint32_t link_seq;
	bool link_started;
};

int usb_control_open(struct usb_control *u, struct softfab *sf, const struct adp_entity *entity);
void usb_control_pump(struct usb_control *u);
void usb_control_close(struct usb_control *u);
// Tell the link worker to stop, without waiting: it ends within its 250 ms
// round, or as soon as CPU 0 runs it, while the caller goes on (the exit's
// departure)
void usb_control_stop(struct usb_control *u);
// usb_control_close, waiting at most budget_ms for the link worker: 0 when it
// ended; -ETIMEDOUT when it did not, and it goes on with its rtnetlink socket
// until the process exits. Either way USB's ADP is disabled and its socket closed,
// and the worker is detached, so u must outlive the process (static; thread_end.h).
int usb_control_close_within(struct usb_control *u, unsigned budget_ms);
#endif
