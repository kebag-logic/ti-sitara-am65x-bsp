# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
#
# The PocketBeagle 2 USB-to-Milan bridge daemons.
#
#   make MILAN_FPGA=<milan-fpga tree at the pinned revision>     # host build
#   make MILAN_FPGA=... CC=aarch64-linux-gnu-gcc \
#        CFLAGS=-I<sysroot>/include LDFLAGS=-L<sysroot>/lib       # cross build
#   make MILAN_FPGA=... check                                     # host tests
#   make MILAN_FPGA=... LA_AVDECC_SRC=... LA_AVDECC_BUILD=... check-compat
#   make MILAN_FPGA=... check-milan-roundtrip                     # at Milan's 2 ms PTO
#   sudo make MILAN_FPGA=... check-xdp                            # AF_XDP steering, as root
#
# milan-mediad links alsa-lib: a cross build needs the target's (a sysroot
# holding alsa/asoundlib.h and libasound.so). check-compat enumerates the
# entity with la_avdecc's controller (tests/milan-compat/README.md).
#
# The Mark II control-plane firmware is compiled from the milan-fpga tree,
# unmodified, with the flags its own gate uses (sw/firmware/ctrl/test/
# ctrl_build.py: C11, -Wall -Wextra -Werror -pedantic), and the units the split
# platform's image links: the portable set (ctrl_build.py PORTABLE, with the
# TSN stack's ADP, ACMP and MAAP), AECP with its adapter, face and saved-state
# owner and its bridge (ctrl_srp_image.py aecp_inputs), and the store. Every
# unit, the firmware's and this directory's, is compiled with the board's shape
# header force-included, as srp_arms.prepared does for an image
# (config/srp_entity_gen.h), and with CTRL_HOST_PLATFORM, the define that
# selects the host platform's row of THE SHAPES (ctrl_loop.h; milan-fpga#983),
# and CTRL_LOOP_MRP_FIRST, the board's traffic order in the loop: SRP's MSRP and
# MVRP records, MRPDU builds and polls before ATDECC's (ctrl_loop.h, MRP FIRST,
# patches/milan-fpga/0016; docs/traffic-priority.md).
# The Linux side is GNU C11, since it needs the system's socket, epoll and
# netlink headers. tools/fetch-milan-fpga.sh fetches the pinned tree
# (milan-fpga.pin); tools/gen-config.sh writes config/ from the board's
# end-station config.
#
# CFG names the entity the daemons are built for: the directory of its
# generated headers and entity.conf. config/ is the PocketBeagle 2 bridge's;
# config/sk-am62b the SK-AM62B-P1's, the same plus its headphone jack's two
# clusters (make CFG=config/sk-am62b O=build/sk). The tests below run on
# config/ unless they say otherwise.

MILAN_FPGA ?= .milan-fpga
CFG ?= config
CC ?= cc
O ?= build
PREFIX ?= /usr
DESTDIR ?=

CTRL := $(MILAN_FPGA)/sw/firmware/ctrl
NVM := $(MILAN_FPGA)/sw/firmware/ctrl_nvm
STACK := $(MILAN_FPGA)/third_party/tsn-c-stack
LWSRP := $(MILAN_FPGA)/third_party/lwSRP
FW_DIRS := mbx host port loop adp maap acmp app aecp srp
# $(CFG) holds the generated headers: the AEM image, the shape, the store's shape
FW_INC := $(addprefix -I$(CTRL)/,$(FW_DIRS)) -I$(STACK)/include -I$(LWSRP)/src/include -I$(LWSRP)/src \
	-I$(NVM) -I$(CFG) -DLWSRP_MILAN=1
SHAPE := -include $(CFG)/srp_entity_gen.h -DCTRL_HOST_PLATFORM -DCTRL_LOOP_MRP_FIRST
FW_SRCS := $(addprefix $(CTRL)/,mbx/mbx.c loop/ctrl_loop.c port/ctrl_pool.c port/ctrl_debug.c port/shlan_port.c) \
	$(STACK)/src/adp.c $(CTRL)/adp/adp_mbx.c $(STACK)/src/maap.c $(CTRL)/maap/maap_mbx.c \
	$(CTRL)/maap/maap_csr.c $(STACK)/src/acmp.c $(addprefix $(CTRL)/,acmp/acmp_mbx.c acmp/acmp_nvm.c \
	app/ctrl_app.c host/mbx_model.c) \
	$(addprefix $(CTRL)/aecp/,aecp.c aecp_commands.c aecp_maps.c aecp_image.c aecp_state.c aecp_mbx.c \
	aecp_nvm.c aecp_face.c) $(CTRL)/app/ctrl_app_aecp.c \
	$(CTRL)/srp/srp_mbx.c $(CTRL)/app/ctrl_app_srp.c \
	$(addprefix $(NVM)/,nvm_klj2.c nvm_store.c)
FW_OBJS := $(addprefix $(O)/fw/,$(notdir $(FW_SRCS:.c=.o)))
# SRP's MRP machines: lwSRP at the pin, its Milan build, with its own flags
# (milan-fpga srp_arms.py LWSRP_SOURCES, twin_fw.py LWSRP_FLAGS)
LWSRP_SRCS := $(addprefix $(LWSRP)/src/,core/mrp_mad.c core/mrp_pdu.c ports/timer.c modules/msrp.c modules/mvrp.c)
LWSRP_OBJS := $(addprefix $(O)/lwsrp/,$(notdir $(LWSRP_SRCS:.c=.o)))
GEN := $(CFG)/srp_entity_gen.h $(CFG)/aecp_entity_gen.h $(CFG)/nvm_shape_gen.h

FW_CFLAGS := -std=c11 -O2 -DNDEBUG -Wall -Wextra -Werror -pedantic $(FW_INC) $(SHAPE)
LWSRP_CFLAGS := -std=c11 -O2 -Wall -Wextra -Wpedantic $(FW_INC) $(SHAPE)
OWN_CFLAGS := -std=gnu11 -O2 -Wall -Wextra -Werror -Isrc $(FW_INC) $(SHAPE) $(CFLAGS)

CTRLD_SRCS := src/identify.c src/identify_button.c src/milan_ctrld.c src/usb_control.c src/softfab.c src/gptp_shm.c src/datapath.c src/shmblk.c src/entity_conf.c \
	src/nvm_file.c src/aecp_far.c src/media.c src/cbs_qdisc.c src/binding_log.c src/crc32.c src/model_update.c src/maap_store.c \
	src/cluster_names.c
CTRLD_OBJS := $(addprefix $(O)/,$(notdir $(CTRLD_SRCS:.c=.o)))
MEDIAD_SRCS := src/milan_mediad.c src/talker.c src/listener.c src/playout.c src/xsk.c src/crf_rx.c src/rxsock.c src/aaf.c src/crf.c src/pace.c src/servo.c src/talker_fifo.c src/cushion.c \
	src/gptp_time.c src/alsa_port.c src/audio_alsa.c src/audio_sim.c src/asrc.c src/jack_in.c src/loopback.c src/datapath.c src/media.c \
	src/shmblk.c src/media_clock.c
MEDIAD_OBJS := $(addprefix $(O)/,$(notdir $(MEDIAD_SRCS:.c=.o)))
DP_OBJS := $(addprefix $(O)/,milan_dp.o datapath.o media.o shmblk.o gptp_shm.o)

all: $(O)/milan-ctrld $(O)/milan-mediad $(O)/milan-dp $(O)/milan-gptp-watch $(O)/milan-napi $(O)/milan-phyreg

$(CTRL)/mbx/mbx.c:
	@echo "no milan-fpga tree at MILAN_FPGA=$(MILAN_FPGA): run tools/fetch-milan-fpga.sh" >&2; exit 1

$(O)/fw/%.o: $(GEN) | $(CTRL)/mbx/mbx.c
	@mkdir -p $(dir $@)
	$(CC) $(FW_CFLAGS) -c $(filter %/$(notdir $(@:.o=.c)),$(FW_SRCS)) -o $@

$(O)/lwsrp/%.o: $(GEN) | $(CTRL)/mbx/mbx.c
	@mkdir -p $(dir $@)
	$(CC) $(LWSRP_CFLAGS) -c $(filter %/$(notdir $(@:.o=.c)),$(LWSRP_SRCS)) -o $@

$(O)/%.o: src/%.c src/*.h $(GEN) | $(CTRL)/mbx/mbx.c
	@mkdir -p $(dir $@)
	$(CC) $(OWN_CFLAGS) -c $< -o $@

$(O)/milan-ctrld: $(CTRLD_OBJS) $(FW_OBJS) $(LWSRP_OBJS)
	$(CC) $(LDFLAGS) -o $@ $^ -lpthread -lrt

$(O)/milan-mediad: $(MEDIAD_OBJS)
	$(CC) $(LDFLAGS) -o $@ $^ -lasound -lpthread -lm -lrt

$(O)/milan-dp: $(DP_OBJS)
	$(CC) $(LDFLAGS) -o $@ $^ -lrt

# which kernel thread serves each queue (avb-irq.sh pins them): stands alone
$(O)/milan-napi: src/napi_list.c
	@mkdir -p $(O)
	$(CC) -std=gnu11 -O2 -Wall -Wextra -Werror $(CFLAGS) $(LDFLAGS) -o $@ $<

# the PHY's registers (avb-link.sh reads the link policy with it): stands alone
$(O)/milan-phyreg: src/phy_reg.c
	@mkdir -p $(O)
	$(CC) -std=gnu11 -O2 -Wall -Wextra -Werror $(CFLAGS) $(LDFLAGS) -o $@ $<

# its reads against a modelled PHY, phylib's accesses coming between the steps
$(O)/test_phy_reg: tests/test_phy_reg.c src/phy_reg.c
	@mkdir -p $(O)
	$(CC) -std=gnu11 -O2 -Wall -Wextra -Werror -o $@ tests/test_phy_reg.c

check-phyreg: $(O)/test_phy_reg
	$(O)/test_phy_reg

# the cluster names milan-ctrld leaves for the USB gadget (docs/usb-names.md)
$(O)/test_cluster_names: tests/test_cluster_names.c src/cluster_names.c src/cluster_names.h
	@mkdir -p $(O)
	$(CC) -std=gnu11 -O2 -Wall -Wextra -Werror -Isrc -o $@ tests/test_cluster_names.c src/cluster_names.c -lpthread

check-cluster-names: $(O)/test_cluster_names
	$(O)/test_cluster_names
check: check-cluster-names

# the gPTP judge stands alone: it needs neither the firmware nor the daemons
$(O)/milan-gptp-watch: src/gptp_watch.c
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) $(LDFLAGS) -o $@ $<

# config/ and config/sk-am62b are what each board's end-station config
# generates at the pinned milan-fpga (tools/gen-config.sh); the generators need
# the tree's protocol-processor and gptp-processor (tools/fetch-milan-fpga.sh
# --with-submodules)
check-config:
	tools/gen-config.sh --check $(MILAN_FPGA)
	tools/gen-config.sh --check $(MILAN_FPGA) config/sk-am62b/endstation_sk_am62b_bridge.yaml

# the entity as a la_avdecc 4.3.x controller sees it: a source tree and its
# CMake build of la_avdecc_controller_static (tests/milan-compat/build.sh)
check-compat: all
	tests/milan-compat/build.sh $(LA_AVDECC_SRC) $(LA_AVDECC_BUILD) $(O)/milan-compat
	tests/milan-compat/run-netns-compat.sh $(O) $(O)/milan-compat config/entity.conf 15
	tests/milan-compat/run-netns-compat.sh $(O) $(O)/milan-compat config/entity.conf 15 streams

# the round trip at Milan's 2 ms PTO and 0.5 ms playout queues, as the boards
# run it, through a looping peer with its own 20 ms delay
# (tests/run-netns-roundtrip.sh). A playout stall longer than its 0.5 ms queue
# fails it, and a host without real-time scheduling has such stalls, so it is
# not in check: a run whose failures all follow a playout's underrun (an
# input's lost frames on A, the peer's playout check on B) is the host's
check-milan-roundtrip: all
	tests/run-netns-roundtrip.sh $(O) 10 milan

# Scope diagnostic evidence to the lifetime of the qualification processes.
check check-journal check-process-exit check-wallclock: export AVB_DIAGNOSTICS = 1

check: all check-playout-sampling check-backpressure check-phyreg check-journal check-config check-identify check-identify2 check-identify-integration $(O)/test_media $(O)/test_gptp $(O)/test_clock $(O)/test_xsk $(O)/test_pace $(O)/test_talker_fifo $(O)/test_cushion $(O)/test_binding_log \
		$(O)/test_audio_sim $(O)/test_audio_alsa $(O)/test_listener_lock $(O)/rxfail.so $(O)/slowsync.so \
		$(O)/exitcheck.so $(O)/test_softfab_order $(O)/test_loop_order $(O)/test_loop_order_plant
	$(O)/test_loop_order
	@if $(O)/test_loop_order_plant; then echo "test_loop_order: the plant passed: the test does not see THE TIERS' order" >&2; \
		exit 1; else echo "test_loop_order: the plant (THE TIERS' order) fails it, as it must"; fi
	$(O)/test_media
	$(O)/test_gptp
	$(O)/test_clock
	$(O)/test_listener_lock
	$(O)/test_xsk
	$(O)/test_pace
	$(O)/test_talker_fifo
	$(O)/test_cushion
	$(O)/test_binding_log
	$(O)/test_audio_sim
	$(O)/test_audio_alsa
	$(O)/test_listener_rx
	tests/run-netns.sh $(O)/milan-ctrld $(O)/milan-dp config/entity.conf
	tests/run-netns-aecp.sh $(O)/milan-ctrld $(O)/milan-dp config/entity.conf
# a new entity model beside the previous one's journal: defaults, saved, the old file untouched,
# and the previous image's milan-ctrld falling back onto what this one leaves
	tests/run-netns-model-change.sh $(O)/milan-ctrld config/entity.conf $(PREVIOUS)/build/milan-ctrld \
		$(PREVIOUS)/config/entity.conf
	tests/run-netns-entity-strings.sh $(O)/milan-ctrld config/entity.conf
	tests/run-netns-srp.sh $(O)/milan-ctrld $(O)/milan-dp config/entity.conf
	tests/run-netns-srp-unbound.sh $(O)/milan-ctrld $(O)/milan-dp config/entity.conf
	tests/run-netns-srp-redeclare.sh $(O)/milan-ctrld $(O)/milan-dp config/entity.conf
	tests/run-netns-maap-reprobe.sh $(O)/milan-ctrld $(O)/milan-dp config/entity.conf
	tests/run-netns-srp-leaveall.sh $(O)/milan-ctrld $(O)/milan-dp config/entity.conf
	tests/run-netns-acmp-bind-probe.sh $(O)/milan-ctrld config/entity.conf
	tests/run-netns-shaper.sh $(O)/milan-ctrld $(O)/milan-dp config/entity.conf
	tests/run-netns-counters.sh $(O) config/entity.conf
	tests/run-netns-medialock.sh $(O) config/entity.conf
	tests/run-netns-rxfail.sh $(O) config/entity.conf
	tests/run-netns-softfab.sh $(O)/test_softfab_order
	tests/run-netns-talker.sh $(O)
	tests/run-netns-talker-stop.sh $(O)
	tests/run-netns-talker-ring.sh $(O)
	tests/run-netns-listener.sh $(O)
	tests/run-netns-nvm.sh $(O)
	tests/run-netns-nvm-slow.sh $(O)
	tests/run-netns-nvm-board.sh $(O)
	tests/run-netns-cluster-names.sh $(O)
	tests/run-netns-acmp-stall.sh $(O)
	tests/run-netns-maap-stall.sh $(O)
	tests/run-netns-4x4.sh $(O)
	tests/run-netns-maps.sh $(O)
	tests/run-netns-tu.sh $(O)
	tests/run-netns-clock.sh $(O)
	tests/run-netns-loop.sh $(O)
	tests/run-netns-usb-loopback.sh $(O)
	tests/run-netns-loopback-map.sh $(O) pb2
	tests/run-netns-loopback-map.sh $(O) pb2-mic
	tests/run-netns-roundtrip.sh $(O)
	tests/run-netns-aecp-storm.sh $(O)/milan-ctrld config/entity.conf
	tests/run-netns-aecp-mrp-storm.sh $(O)/milan-ctrld $(O)/milan-dp config/entity.conf
	tests/run-netns-inventory.sh $(O)
	$(MAKE) check-sk-jack

$(O)/test_gptp: tests/test_gptp.c src/gptp_time.c src/gptp_shm.c src/gptp_time.h src/gptp_shm.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -Wl,--wrap=ioctl -o $@ tests/test_gptp.c src/gptp_time.c src/gptp_shm.c -lpthread -lrt

$(O)/test_xsk: tests/test_xsk.c src/xsk.c src/xsk.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_xsk.c

$(O)/test_pace: tests/test_pace.c src/pace.c src/pace.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_pace.c

$(O)/test_talker_fifo: tests/test_talker_fifo.c src/talker_fifo.c src/talker_fifo.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_talker_fifo.c src/talker_fifo.c

# the AF_XDP steering program run by the kernel: needs root (tests/run-netns-xdp.sh)
$(O)/test_xdp_steer: tests/test_xdp_steer.c src/xsk.c src/xsk.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_xdp_steer.c

check-xdp: $(O)/test_xdp_steer
	tests/run-netns-xdp.sh $(O)/test_xdp_steer

$(O)/test_binding_log: config/nvm_shape_gen.h tests/test_binding_log.c src/binding_log.c src/binding_log.h src/crc32.c src/crc32.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_binding_log.c src/binding_log.c src/crc32.c -lpthread

$(O)/test_cushion: tests/test_cushion.c src/cushion.c src/cushion.h src/servo.c src/servo.h src/talker_fifo.c src/talker_fifo.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_cushion.c src/cushion.c src/servo.c src/talker_fifo.c -lm

# the SK-AM62B-P1's headphone jack (config/sk-am62b): its model built into
# $(O)/sk, its cluster names, maps and drift on two bridges (run-netns-jack.sh),
# and its microphone mapped into a stream, a crystal fast and slow
# (run-netns-jack-in.sh). The codec registering after milan-mediad, as on the
# board: the streams run without it and the jack is attached when it appears,
# with a map that survived a reboot (run-netns-jack-late.sh, both orders), and
# the microphone's capture the same way (run-netns-jack-in.sh JAPPEAR). Their
# drift is timed against the host clock, so check
# runs them last, from the end of its recipe, with no other test beside them.
# The USB loopback's clusters mapped onto a stream on this model too, with and
# without the microphone: they stay the port's last two (run-netns-loopback-map.sh).
# The image these models replace (models 0x024B4C4250420202 and
# 0x024B4C534B000102, before the USB loopback's clusters changed them), whose
# milan-ctrld the model-change tests start after this one, as a fallback to
# the other slot would: this directory at PREVIOUS_REV, from this clone's
# history, built with the same milan-fpga tree, which its pin and patches
# must match (checked). PREVIOUS_DROPPED names the patches dropped since,
# each gone from this directory and used by none of PREVIOUS_REV's sources:
# 0019, the ADP link-up repeats, changed only tsn-c-stack's ADP timing.
# PREVIOUS_ADDED names the patches added since, each absent at PREVIOUS_REV:
# they change no interface PREVIOUS_REV's sources use. 0023 changes which
# source addresses MAAP accepts, 0024 only tests.
PREVIOUS_REV ?= fc9bb492e5b2a56194aa34537bb360451f008d5f
PREVIOUS_DROPPED := 0019-adp-announce-at-link-up.patch
PREVIOUS_ADDED := 0023-maap-accept-zero-source.patch 0024-aecp-tests-four-stream-ports.patch
PREVIOUS := $(O)/previous-$(PREVIOUS_REV)
$(PREVIOUS)/config/entity.conf:
	@git cat-file -e $(PREVIOUS_REV)^{commit} || \
		{ echo "PREVIOUS_REV $(PREVIOUS_REV) is not in this clone's history: fetch it" >&2; exit 1; }
	@git diff --quiet $(PREVIOUS_REV) -- milan-fpga.pin patches/milan-fpga \
		$(patsubst %,':!patches/milan-fpga/%',$(PREVIOUS_DROPPED) $(PREVIOUS_ADDED)) || \
		{ echo "the milan-fpga pin or patches differ from PREVIOUS_REV's" >&2; exit 1; }
	@for p in $(PREVIOUS_DROPPED); do \
		test ! -e patches/milan-fpga/$$p && git cat-file -e $(PREVIOUS_REV):milan-linux/patches/milan-fpga/$$p || \
		{ echo "PREVIOUS_DROPPED: $$p is not a patch dropped since PREVIOUS_REV" >&2; exit 1; }; \
	done
	@for p in $(PREVIOUS_ADDED); do \
		test -e patches/milan-fpga/$$p && ! git cat-file -e $(PREVIOUS_REV):milan-linux/patches/milan-fpga/$$p 2>/dev/null || \
		{ echo "PREVIOUS_ADDED: $$p is not a patch added since PREVIOUS_REV" >&2; exit 1; }; \
	done
	mkdir -p $(PREVIOUS)
	git -C "$$(git rev-parse --show-toplevel)" archive $(PREVIOUS_REV):milan-linux | tar -x -C $(PREVIOUS)
	test -f $@
$(PREVIOUS)/build/milan-ctrld: $(PREVIOUS)/config/entity.conf
	$(MAKE) -C $(PREVIOUS) MILAN_FPGA=$(abspath $(MILAN_FPGA)) build/milan-ctrld
$(PREVIOUS)/build/sk/milan-ctrld: $(PREVIOUS)/config/entity.conf
	$(MAKE) -C $(PREVIOUS) MILAN_FPGA=$(abspath $(MILAN_FPGA)) CFG=config/sk-am62b O=build/sk build/sk/milan-ctrld
check: $(PREVIOUS)/build/milan-ctrld

.PHONY: check-sk-jack
check-sk-jack: $(PREVIOUS)/build/sk/milan-ctrld
	$(MAKE) CFG=config/sk-am62b O=$(O)/sk all
	tests/run-netns-jack.sh $(O)/sk
	JAPPEAR=0 tests/run-netns-jack-late.sh $(O)/sk
	JAPPEAR=20000 tests/run-netns-jack-late.sh $(O)/sk
	JPPM=150 tests/run-netns-jack-in.sh $(O)/sk
	JPPM=-150 tests/run-netns-jack-in.sh $(O)/sk
	JPPM=150 JAPPEAR=5000 tests/run-netns-jack-in.sh $(O)/sk
	tests/run-netns-jack-retry.sh $(O)/sk
	tests/run-netns-loopback-map.sh $(O)/sk sk
	tests/run-netns-loopback-map.sh $(O)/sk sk-mic
	tests/run-netns-model-change.sh $(O)/sk/milan-ctrld config/sk-am62b/entity.conf \
		$(PREVIOUS)/build/sk/milan-ctrld $(PREVIOUS)/config/sk-am62b/entity.conf

# the ALSA glue (alsa_port.h) on alsa-lib's null PCM, its xruns and suspends
# injected; and no ALSA call outside it
.PHONY: check-alsa-port
check: check-alsa-port
check-alsa-port: $(O)/test_alsa_port
	$(O)/test_alsa_port
	tests/check-alsa-glue.sh src
$(O)/test_alsa_port: tests/test_alsa_port.c src/alsa_port.c src/alsa_port.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_alsa_port.c src/alsa_port.c \
		-Wl,--wrap=snd_pcm_avail,--wrap=snd_pcm_readi,--wrap=snd_pcm_writei,--wrap=snd_pcm_start \
		-Wl,--wrap=snd_pcm_prepare,--wrap=snd_pcm_resume,--wrap=snd_pcm_state -lasound -lpthread

# the microphone tap (jack_in.h) on a fake codec, slot by slot: priming, drift, xruns
.PHONY: check-jack-in
check: check-jack-in
# milan-mediad's retry of each direction of the jack's codec (jack_retry.h).
$(O)/test_jack_retry: tests/test_jack_retry.c src/jack_retry.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_jack_retry.c

check-jack-retry: $(O)/test_jack_retry
	$(O)/test_jack_retry

check: check-jack-retry

check-jack-in: $(O)/test_jack_in
	$(O)/test_jack_in
$(O)/test_jack_in: tests/test_jack_in.c src/jack_in.c src/jack_in.h src/asrc.c src/asrc.h src/servo.c src/shmblk.c
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_jack_in.c src/jack_in.c src/asrc.c src/servo.c src/shmblk.c -lm

# the USB loopback (loopback.h) into a playout ring placed by hand
.PHONY: check-loopback
check: check-loopback
check-loopback: $(O)/test_loopback
	$(O)/test_loopback
	python3 tests/loopback_map.py --selftest
$(O)/test_loopback: tests/test_loopback.c src/loopback.c src/loopback.h src/playout.c src/playout.h src/talker.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_loopback.c src/loopback.c src/playout.c src/media.c src/media_clock.c src/shmblk.c src/servo.c -lpthread -lm

# the headphone jack's rate converter (asrc.h) on a fake codec: its rate, response, delay and errors
.PHONY: check-asrc
check: check-asrc
check-asrc: $(O)/test_asrc
	$(O)/test_asrc
$(O)/test_asrc: tests/test_asrc.c src/asrc.c src/asrc.h src/audio_src.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_asrc.c src/asrc.c -lm

$(O)/test_audio_sim: tests/test_audio_sim.c src/audio_sim.c src/audio_src.h src/gptp_time.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_audio_sim.c src/audio_sim.c -lm -lpthread

# the gadget's pitch controls on alsa-lib's null PCM, their writes replaced by slow ones (the test's own)
$(O)/test_audio_alsa: tests/test_audio_alsa.c src/audio_alsa.c src/alsa_port.c src/alsa_port.h src/audio_src.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_audio_alsa.c src/audio_alsa.c src/alsa_port.c -Wl,--wrap=snd_pcm_state,--wrap=snd_pcm_prepare -lasound -lpthread

$(O)/test_clock: tests/test_clock.c src/media_clock.c src/shmblk.c src/media_clock.h src/shmblk.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_clock.c src/media_clock.c src/shmblk.c -lm -lrt

# the AAF inputs' MEDIA_LOCKED and MEDIA_UNLOCKED: listener.c itself, included by the test, with what it links
LISTENER_LOCK_SRCS := src/aaf.c src/playout.c src/servo.c src/media_clock.c src/datapath.c src/media.c src/shmblk.c \
	src/crf_rx.c src/crf.c src/rxsock.c src/xsk.c src/gptp_time.c
$(O)/test_listener_lock: tests/test_listener_lock.c src/listener.c $(LISTENER_LOCK_SRCS) src/*.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_listener_lock.c $(LISTENER_LOCK_SRCS) -lm -lpthread -lrt

# a medium slow to sync, for the saved state's step 5 (tests/run-netns-nvm.sh), ACMP's answers and MAAP's PROBEs
# while it stalls (tests/run-netns-acmp-stall.sh, tests/run-netns-maap-stall.sh)
$(O)/slowsync.so: tests/slowsync.c
	@mkdir -p $(O)
	$(CC) -std=gnu11 -O2 -Wall -Wextra -Werror -shared -fPIC -o $@ $< -ldl
$(O)/exitcheck.so: tests/exitcheck.c
	@mkdir -p $(O)
	$(CC) -std=gnu11 -O2 -Wall -Wextra -Werror -shared -fPIC -o $@ $< -ldl -lpthread

# adjtimex refused (EPERM): the boot summary's wall clock state unknown (tests/run-netns-wallclock.sh)
$(O)/adjtimex_fail.so: tests/adjtimex_fail.c
	@mkdir -p $(O)
	$(CC) -std=gnu11 -O2 -Wall -Wextra -Werror -shared -fPIC -o $@ $<
.PHONY: check-wallclock
check: check-wallclock
check-wallclock: $(O)/milan-ctrld $(O)/adjtimex_fail.so
	tests/run-netns-wallclock.sh $(O)/milan-ctrld $(O)/adjtimex_fail.so config/entity.conf

# the soft fabric reads MRP before ATDECC (the traffic order; tests/run-netns-softfab.sh)
$(O)/test_softfab_order: tests/test_softfab_order.c $(O)/softfab.o $(O)/gptp_shm.o $(O)/fw/mbx_model.o
	$(CC) $(OWN_CFLAGS) $(LDFLAGS) -o $@ $^ -lrt

# the firmware's loop serves MRP before ATDECC (the traffic order; patches/milan-fpga/0016): the loop as
# milan-ctrld links it, and THE TIERS' loop, built without CTRL_LOOP_MRP_FIRST, which must fail it (the plant)
LOOP_ORDER_FW := $(O)/fw/mbx.o $(O)/fw/mbx_model.o
$(O)/test_loop_order: tests/test_loop_order.c $(O)/fw/ctrl_loop.o $(LOOP_ORDER_FW)
	$(CC) $(OWN_CFLAGS) $(LDFLAGS) -o $@ $^

$(O)/plant/ctrl_loop.o: $(GEN) | $(CTRL)/mbx/mbx.c
	@mkdir -p $(dir $@)
	$(CC) $(filter-out -DCTRL_LOOP_MRP_FIRST,$(FW_CFLAGS)) -c $(CTRL)/loop/ctrl_loop.c -o $@

$(O)/test_loop_order_plant: tests/test_loop_order.c $(O)/plant/ctrl_loop.o $(LOOP_ORDER_FW)
	$(CC) $(filter-out -DCTRL_LOOP_MRP_FIRST,$(OWN_CFLAGS)) $(LDFLAGS) -o $@ $^

# a media input's receive socket setup made to fail, one step in one thread (tests/rxfail.py)
$(O)/rxfail.so: tests/rxfail.c
	@mkdir -p $(O)
	$(CC) -std=gnu11 -O2 -Wall -Wextra -Werror -shared -fPIC -o $@ $< -ldl

$(O)/test_media: tests/test_media.c src/aaf.c src/crf.c src/servo.c src/media.c src/shmblk.c src/aaf.h src/crf.h \
		src/servo.h src/media.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_media.c src/aaf.c src/crf.c src/servo.c src/media.c src/shmblk.c -lm -lrt

# the AAF inputs' receive path, listener.c itself included by the test, fed
# replays of the REFERENCE's stream (receiver regression), with what it links
LISTENER_RX_SRCS := src/aaf.c src/playout.c src/servo.c src/media_clock.c src/datapath.c src/media.c src/shmblk.c \
	src/crf_rx.c src/crf.c src/rxsock.c src/xsk.c src/gptp_time.c
check: $(O)/test_listener_rx
$(O)/test_listener_rx: tests/test_listener_rx.c src/listener.c $(LISTENER_RX_SRCS) src/*.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_listener_rx.c $(LISTENER_RX_SRCS) -lm -lpthread -lrt

install: all
	install -D -m 0755 $(O)/milan-ctrld $(DESTDIR)$(PREFIX)/sbin/milan-ctrld
	install -D -m 0755 $(O)/milan-mediad $(DESTDIR)$(PREFIX)/sbin/milan-mediad
	install -D -m 0755 $(O)/milan-dp $(DESTDIR)$(PREFIX)/sbin/milan-dp
	install -D -m 0755 $(O)/milan-gptp-watch $(DESTDIR)$(PREFIX)/bin/milan-gptp-watch
	install -D -m 0755 $(O)/milan-napi $(DESTDIR)$(PREFIX)/sbin/milan-napi
	install -D -m 0755 $(O)/milan-phyreg $(DESTDIR)$(PREFIX)/sbin/milan-phyreg

clean:
	rm -rf $(O)

.PHONY: all check check-phyreg check-cluster-names check-compat check-config check-milan-roundtrip check-xdp install clean

IDENTIFY_TEST_FW = $(addprefix $(O)/fw/,aecp.o aecp_commands.o aecp_maps.o aecp_image.o aecp_state.o)
$(O)/test_identify: tests/test_identify.c src/identify_button.c $(IDENTIFY_TEST_FW)
	$(CC) $(OWN_CFLAGS) $(LDFLAGS) -o $@ tests/test_identify.c src/identify_button.c $(IDENTIFY_TEST_FW) -lpthread

check-identify: $(O)/test_identify
	$(O)/test_identify

$(O)/identify_evdev.so: tests/identify_evdev.c
	@mkdir -p $(O)
	$(CC) -std=gnu11 -Wall -Wextra -Werror -shared -fPIC -o $@ $< -ldl

# A refreshed firmware tree must not leave objects of the old one: the fetch
# script writes the tree's .pin last (Buildroot's tree has none, its builds are
# clean).
$(FW_OBJS) $(LWSRP_OBJS) $(CTRLD_OBJS) $(MEDIAD_OBJS) $(DP_OBJS): $(wildcard $(MILAN_FPGA)/.pin)
$(FW_OBJS) $(CTRLD_OBJS): $(CTRL)/aecp/aecp.h $(STACK)/include/adp.h $(STACK)/include/maap.h
$(O)/fw/adp.o: $(STACK)/src/adp.c
$(O)/fw/maap.o: $(STACK)/src/maap.c
$(O)/fw/aecp.o: $(CTRL)/aecp/aecp.c

check-identify-integration: $(O)/milan-ctrld $(O)/identify_evdev.so
	tests/run-netns-identify.sh $(O)/milan-ctrld $(O)/identify_evdev.so config/entity.conf

.PHONY: check-identify check-identify-integration

$(O)/test_identify_timeout: tests/test_identify_timeout.c tests/test_identify.c src/identify_button.c $(IDENTIFY_TEST_FW)
	$(CC) $(OWN_CFLAGS) $(LDFLAGS) -o $@ tests/test_identify_timeout.c src/identify_button.c $(IDENTIFY_TEST_FW) -lpthread

$(O)/test_identify_led: tests/test_identify_led.c src/identify.c src/identify_button.c $(IDENTIFY_TEST_FW)
	$(CC) $(OWN_CFLAGS) $(LDFLAGS) -o $@ tests/test_identify_led.c src/identify_button.c $(IDENTIFY_TEST_FW) -lpthread

check-identify2: $(O)/test_identify_timeout $(O)/test_identify_led $(O)/test_identify_config
	$(O)/test_identify_config config/entity.conf
	$(O)/test_identify_timeout
	python3 tests/identify_led_fixture.py $(O)/test_identify_led

.PHONY: check-identify2

$(O)/test_identify_config: tests/test_identify_config.c src/entity_conf.c
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) $(LDFLAGS) -o $@ $^

$(O)/journal_driver: tests/journal_driver.c src/model_update.c src/binding_log.c src/crc32.c $(NVM)/nvm_klj2.c src/model_update.h src/binding_log.h $(GEN)
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) $(LDFLAGS) -o $@ $(filter %.c,$^) -lpthread

$(O)/journal-removed/nvm_shape_gen.h: config/nvm_shape_gen.h
	@mkdir -p $(dir $@)
	sed 's/MILAN_NVM3_N_STREAM_IN 0x5u/MILAN_NVM3_N_STREAM_IN 0x4u/' $< > $@

$(O)/journal_driver_removed: tests/journal_driver.c src/model_update.c src/binding_log.c src/crc32.c $(NVM)/nvm_klj2.c src/model_update.h src/binding_log.h $(GEN) $(O)/journal-removed/nvm_shape_gen.h
	$(CC) -I$(O)/journal-removed $(OWN_CFLAGS) $(LDFLAGS) -o $@ $(filter %.c,$^) -lpthread

check-journal: $(O)/journal_driver $(O)/journal_driver_removed
	python3 tests/journal_migration.py $(O)/journal_driver $(O)/journal_driver_removed
	python3 tests/journal_init.py

.PHONY: check-journal

$(O)/test_binding_burst: tests/test_binding_burst.c src/binding_log.c src/binding_log.h src/crc32.c src/crc32.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_binding_burst.c src/binding_log.c src/crc32.c -lpthread -Wl,--wrap=fdatasync

check-binding-burst: $(O)/test_binding_burst
	@d=$$(mktemp -d) || exit 1; $(O)/test_binding_burst "$$d/bindings"

check: check-binding-burst

$(O)/test_talker_recovery: tests/test_talker_recovery.c src/talker.c src/talker.h $(addprefix src/,aaf.c crf.c pace.c servo.c talker_fifo.c media_clock.c media.c datapath.c shmblk.c gptp_time.c gptp_shm.c xsk.c)
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -ffunction-sections -fdata-sections -Wl,--gc-sections -o $@ $(filter-out src/talker.c src/talker.h,$^) -lpthread -lm -lrt

check-talker-recovery: $(O)/test_talker_recovery
	$(O)/test_talker_recovery

# the talker across steps of gPTP time, on the time model and a simulated PHC
$(O)/test_talker_step: tests/test_talker_step.c src/talker.c src/talker.h $(addprefix src/,aaf.c crf.c pace.c servo.c talker_fifo.c media_clock.c media.c datapath.c shmblk.c gptp_time.c gptp_shm.c xsk.c)
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -ffunction-sections -fdata-sections -Wl,--gc-sections,--wrap=clock_gettime,--wrap=clock_nanosleep -o $@ $(filter-out src/talker.c src/talker.h,$^) -lpthread -lm -lrt

.PHONY: check-talker-step
check-talker-step: $(O)/test_talker_step
	$(O)/test_talker_step

check: check-talker-step

# which cluster each tap takes on both models, with and without the loopback (talker.c cluster_source)
$(O)/test_talker_taps: tests/test_talker_taps.c src/talker.c src/talker.h $(addprefix src/,aaf.c crf.c pace.c servo.c talker_fifo.c media_clock.c media.c datapath.c shmblk.c gptp_time.c gptp_shm.c xsk.c)
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -ffunction-sections -fdata-sections -Wl,--gc-sections -o $@ $(filter-out src/talker.c src/talker.h,$^) -lpthread -lm -lrt

.PHONY: check-talker-taps
check-talker-taps: $(O)/test_talker_taps
	$(O)/test_talker_taps

check: check-talker-taps

check: check-talker-recovery
check: check-crf-handoff
.PHONY: check-crf-handoff
check-crf-handoff: $(O)/test_crf_handoff
	$(O)/test_crf_handoff
$(O)/test_crf_handoff: tests/test_crf_handoff.c src/crf_rx.c src/crf.c src/aaf.c src/media.c src/shmblk.c src/media_clock.c src/datapath.c src/gptp_time.c src/*.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_crf_handoff.c src/crf.c src/aaf.c src/media.c src/shmblk.c src/media_clock.c src/datapath.c src/gptp_time.c -lm -lpthread -lrt

# Shared receive queues must preserve the samples of unchanged bindings.
check: check-listener-isolation
.PHONY: check-listener-isolation
check-listener-isolation: $(O)/test_listener_isolation
	$(O)/test_listener_isolation
$(O)/test_listener_isolation: tests/test_listener_isolation.c src/listener.c $(LISTENER_RX_SRCS) src/*.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_listener_isolation.c $(LISTENER_RX_SRCS) -lm -lpthread -lrt
$(O)/test_softfab_backpressure: tests/test_softfab_backpressure.c $(O)/softfab.o $(O)/usb_control.o $(O)/gptp_shm.o $(O)/fw/mbx_model.o $(O)/fw/mbx.o $(O)/fw/adp.o
	$(CC) $(OWN_CFLAGS) -o $@ $^ -lpthread -lrt

check: check-usb-absent
.PHONY: check-usb-absent
check-usb-absent: $(O)/test_usb_absent $(O)/test_usb_refresh $(O)/test_usb_fds
	$(O)/test_usb_absent
	$(O)/test_usb_refresh
	$(O)/test_usb_fds
$(O)/test_usb_absent: tests/test_usb_absent.c $(O)/softfab.o $(O)/usb_control.o $(O)/gptp_shm.o $(O)/fw/mbx_model.o $(O)/fw/mbx.o $(O)/fw/adp.o
	$(CC) $(OWN_CFLAGS) -o $@ $^ -Wl,--wrap=if_nametoindex -lpthread -lrt
$(O)/test_usb_refresh: tests/test_usb_refresh.c $(O)/softfab.o $(O)/usb_control.o $(O)/gptp_shm.o $(O)/fw/mbx_model.o $(O)/fw/mbx.o $(O)/fw/adp.o
	$(CC) $(OWN_CFLAGS) -o $@ $^ -Wl,--wrap=recvmsg -lpthread -lrt
$(O)/test_usb_fds: tests/test_usb_fds.c $(O)/softfab.o $(O)/usb_control.o $(O)/gptp_shm.o $(O)/fw/mbx_model.o $(O)/fw/mbx.o $(O)/fw/adp.o
	$(CC) $(OWN_CFLAGS) -o $@ $^ -Wl,--wrap=usleep -lpthread -lrt

# the saved state's flash port on a file: a slow write or sync fails no page
# program, an erase follows a sync of everything before it, a power cut at any
# write or sync leaves a whole save, a failed write or sync is done again before
# anything after it, the file only ever holds a state the flash held, the
# exit's drain keeps its budget, and the writer's failures are told on the
# caller's thread only (src/nvm_file.h)
check: check-nvm-file
.PHONY: check-nvm-file
check-nvm-file: $(O)/test_nvm_file $(O)/test_nvm_file_order $(O)/test_nvm_file_report $(O)/test_nvm_file_reopen
	$(O)/test_nvm_file
	$(O)/test_nvm_file_order
	$(O)/test_nvm_file_report
	$(O)/test_nvm_file_reopen
$(O)/test_nvm_file: tests/test_nvm_file.c $(O)/nvm_file.o
	$(CC) $(OWN_CFLAGS) -o $@ $^ -Wl,--wrap=pwrite,--wrap=fdatasync -lpthread
$(O)/test_nvm_file_order: tests/test_nvm_file_order.c $(O)/nvm_file.o
	$(CC) $(OWN_CFLAGS) -o $@ $^ -Wl,--wrap=pwrite,--wrap=fdatasync -lpthread
$(O)/test_nvm_file_report: tests/test_nvm_file_report.c $(O)/nvm_file.o
	$(CC) $(OWN_CFLAGS) -o $@ $^ -Wl,--wrap=pwrite,--wrap=fdatasync -lpthread
$(O)/test_nvm_file_reopen: tests/test_nvm_file_reopen.c $(O)/nvm_file.o
	$(CC) $(OWN_CFLAGS) -o $@ $^ -Wl,--wrap=pthread_mutex_init,--wrap=pthread_mutex_destroy \
		-Wl,--wrap=pthread_cond_init,--wrap=pthread_cond_destroy -lpthread

check-backpressure: $(O)/test_softfab_backpressure
	tests/run-netns-backpressure.sh $(O)/test_softfab_backpressure

$(O)/test_playout_sampling: tests/test_playout_sampling.c src/playout.c src/media.c src/media_clock.c src/shmblk.c src/servo.c
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_playout_sampling.c src/media.c src/media_clock.c src/shmblk.c src/servo.c -lpthread -lm

check-playout-sampling: $(O)/test_playout_sampling
	$(O)/test_playout_sampling

# the playout takes no frame of a PDU the listener's 125 us drain still holds:
# on-time PDUs at every phase of its wake, and the playout's (playout_drained)
.PHONY: check-playout-drain
check: check-playout-drain
$(O)/test_playout_drain: tests/test_playout_drain.c src/playout.c src/media.c src/media_clock.c src/shmblk.c src/servo.c src/*.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_playout_drain.c src/media.c src/media_clock.c src/shmblk.c src/servo.c -lpthread -lm
check-playout-drain: $(O)/test_playout_drain
	$(O)/test_playout_drain

.PHONY: check-media-diag
check: check-media-diag
check-media-diag: $(O)/test_media_diag $(O)/test_playout_diag
	$(O)/test_media_diag
	$(O)/test_playout_diag
$(O)/test_media_diag: tests/test_media_diag.c src/media.c src/shmblk.c src/media.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_media_diag.c src/media.c src/shmblk.c -pthread -lrt

$(O)/test_playout_diag: tests/test_playout_diag.c src/playout.c src/*.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_playout_diag.c src/media.c src/shmblk.c src/media_clock.c src/gptp_time.c src/servo.c -pthread -lm -lrt

.PHONY: check-process-exit
check: check-process-exit
check-process-exit:
	python3 tests/test_process_exit.py

# the daemons' command lines milan-bridge.sh builds
.PHONY: check-bridge-args
check: check-bridge-args
check-bridge-args:
	tests/run-bridge-args.sh

# Exercise the real media seqlock, face poller and mailbox event publisher.
$(O)/test_aecp_snapshot: tests/test_aecp_snapshot.c $(filter-out $(O)/milan_ctrld.o,$(CTRLD_OBJS)) $(FW_OBJS) $(LWSRP_OBJS)
	$(CC) $(OWN_CFLAGS) $(LDFLAGS) -o $@ $^ -lpthread -lrt

check-aecp-snapshot: $(O)/test_aecp_snapshot
	$(O)/test_aecp_snapshot

check: check-aecp-snapshot
.PHONY: check-aecp-snapshot

# GPTP_GM_CHANGED through the real gPTP status reader (softfab.c poll_gptp)
$(O)/test_gm_changed: tests/test_gm_changed.c $(filter-out $(O)/milan_ctrld.o,$(CTRLD_OBJS)) $(FW_OBJS) $(LWSRP_OBJS)
	$(CC) $(OWN_CFLAGS) $(LDFLAGS) -o $@ $^ -lpthread -lrt

check-gm-changed: $(O)/test_gm_changed
	$(O)/test_gm_changed

check: check-gm-changed
.PHONY: check-gm-changed

# Expiry must revalidate a binding changed during the receive wait.
check: check-crf-unbind
.PHONY: check-crf-unbind
check-crf-unbind: $(O)/test_crf_unbind
	$(O)/test_crf_unbind
$(O)/test_crf_unbind: tests/test_crf_unbind.c src/crf_rx.c src/crf.c src/aaf.c src/media.c src/shmblk.c src/media_clock.c src/datapath.c src/gptp_time.c src/rxsock.c src/*.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_crf_unbind.c src/crf.c src/aaf.c src/media.c src/shmblk.c src/media_clock.c src/datapath.c src/gptp_time.c src/rxsock.c -lm -lpthread -lrt

.PHONY: check-clock-snapshot
check: check-clock-snapshot
check-clock-snapshot: $(O)/test_clock_snapshot
	$(O)/test_clock_snapshot
$(O)/test_clock_snapshot: tests/test_clock_snapshot.c src/milan_mediad.c src/listener.c src/media_clock.c src/shmblk.c src/datapath.c src/*.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -ffunction-sections -fdata-sections -Wl,--gc-sections -o $@ tests/test_clock_snapshot.c src/media_clock.c src/shmblk.c src/datapath.c -lm -pthread -lrt

.PHONY: check-crf-bind-setup
check: check-crf-bind-setup
check-crf-bind-setup: $(O)/test_crf_bind_setup
	unshare -rn sh -c 'ip link set lo up; ip link add veth0 type veth peer name veth1; ip link set veth0 up; ip link set veth1 up; "$$1"' _ $(abspath $(O))/test_crf_bind_setup
$(O)/test_crf_bind_setup: tests/test_crf_bind_setup.c src/crf_rx.c src/crf.c src/aaf.c src/media.c src/shmblk.c src/media_clock.c src/datapath.c src/gptp_time.c src/rxsock.c src/*.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_crf_bind_setup.c src/crf.c src/aaf.c src/media.c src/shmblk.c src/media_clock.c src/datapath.c src/gptp_time.c src/rxsock.c -lm -lpthread -lrt

# Fixture replacement must preserve any inode still mapped by a daemon.
check: check-fake-media
.PHONY: check-fake-media
check-fake-media:
	python3 tests/test_fake_media.py

# A deliberate backoff stops the PCM; USB microframes still quantize pitch.
$(O)/test_playout_backoff: tests/test_playout_backoff.c src/playout.c src/audio_sim.c src/media.c src/media_clock.c src/shmblk.c src/servo.c
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_playout_backoff.c src/media.c src/media_clock.c src/shmblk.c src/servo.c -lpthread -lm

check-playout-backoff: $(O)/test_playout_backoff
	$(O)/test_playout_backoff

check: check-playout-backoff

# A sinkless playout is not placed and refuses writes until its sink is attached.
$(O)/test_playout_attach: tests/test_playout_attach.c src/playout.c src/audio_sim.c src/media.c src/media_clock.c src/shmblk.c src/servo.c
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_playout_attach.c src/media.c src/media_clock.c src/shmblk.c src/servo.c -lpthread -lm

check-playout-attach: $(O)/test_playout_attach
	$(O)/test_playout_attach

check: check-playout-attach

# The same handover on real threads under ThreadSanitizer: no input write may
# overlap the writer's clear of the ring at the first placement. Skipped where
# the compiler has no ThreadSanitizer runtime.
TSAN_OK = $(shell printf 'int main(void){return 0;}' | $(CC) -fsanitize=thread -x c -o /dev/null - 2>/dev/null && echo 1)
# GCC warns that ThreadSanitizer does not model atomic_thread_fence (-Wtsan);
# a compiler without that warning (Clang) is not given its option
TSAN_FLAGS = -O1 -g -fsanitize=thread $(shell printf 'int x;' | $(CC) -Werror -Wno-tsan -x c -c -o /dev/null - 2>/dev/null && echo -Wno-tsan)
$(O)/test_playout_attach_race: tests/test_playout_attach_race.c src/playout.c src/audio_sim.c src/media.c src/media_clock.c src/shmblk.c src/servo.c
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) $(TSAN_FLAGS) -o $@ tests/test_playout_attach_race.c src/playout.c src/audio_sim.c src/media.c src/media_clock.c src/shmblk.c src/servo.c -lpthread -lm

# A capture that loses its device, handed back from the talker's thread to the
# housekeeping thread (jack_in.h), on real threads: no race, nothing freed
# while the talker may read it
$(O)/test_jack_in_loss_race: tests/test_jack_in_loss_race.c src/jack_in.c src/jack_in.h src/asrc.c src/servo.c src/shmblk.c
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) $(TSAN_FLAGS) -o $@ tests/test_jack_in_loss_race.c src/jack_in.c src/asrc.c src/servo.c src/shmblk.c -lpthread -lm

.PHONY: check-playout-attach-race check-jack-in-loss-race
ifeq ($(TSAN_OK),1)
check-playout-attach-race: $(O)/test_playout_attach_race
	TSAN_OPTIONS=halt_on_error=1 $(O)/test_playout_attach_race
check-jack-in-loss-race: $(O)/test_jack_in_loss_race
	TSAN_OPTIONS=halt_on_error=1 $(O)/test_jack_in_loss_race
else
check-playout-attach-race:
	@echo "check-playout-attach-race: SKIP, $(CC) has no ThreadSanitizer"
check-jack-in-loss-race:
	@echo "check-jack-in-loss-race: SKIP, $(CC) has no ThreadSanitizer"
endif

check: check-playout-attach-race check-jack-in-loss-race

# A codec path's fixed latency is measured at placement; a 3 ms step still jumps.
$(O)/test_playout_latency: tests/test_playout_latency.c src/playout.c src/audio_sim.c src/media.c src/media_clock.c src/shmblk.c src/servo.c
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ tests/test_playout_latency.c src/media.c src/media_clock.c src/shmblk.c src/servo.c -lpthread -lm

check-playout-latency: $(O)/test_playout_latency
	$(O)/test_playout_latency

check: check-playout-latency

.PHONY: check-playout-pitch
check: check-playout-pitch
check-playout-pitch:
	python3 tests/test_playout_pitch.py

# milan-mediad -P against the spellings avb-irq.sh takes for AVB_MEDIAD_PRIO
# (validation/pb2-tsn/test-irq-napi.sh reads the same table).
.PHONY: check-fifo-prio
check: check-fifo-prio
check-fifo-prio: $(O)/test_fifo_prio
	$(O)/test_fifo_prio tests/fifo-prio.txt

$(O)/test_fifo_prio: tests/test_fifo_prio.c src/milan_mediad.c src/*.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -ffunction-sections -fdata-sections -Wl,--gc-sections -o $@ $< -lpthread

# Loaded-failure regressions exercise the production receive and publication paths.
.PHONY: check-load3967
check: check-load3967
check-load3967: $(O)/test_crf_stop_start $(O)/test_link_poll $(O)/test_receive_trace $(O)/test_report_names $(O)/test_trace_ring
	unshare -rn sh -c 'ip link set lo up; ip link add veth0 type veth peer name veth1; ip link set veth0 up; ip link set veth1 up; "$$1"' _ $(O)/test_crf_stop_start
	$(O)/test_link_poll
	$(O)/test_receive_trace
	$(O)/test_report_names
	$(O)/test_trace_ring

$(O)/test_crf_stop_start: tests/test_crf_stop_start.c src/crf_rx.c src/crf.c src/aaf.c src/media.c src/shmblk.c src/media_clock.c src/datapath.c src/gptp_time.c src/rxsock.c src/*.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ $< src/crf.c src/aaf.c src/media.c src/shmblk.c src/media_clock.c src/datapath.c src/gptp_time.c src/rxsock.c -lm -lpthread -lrt

$(O)/test_receive_trace: $(O)/%: tests/%.c src/listener.c $(LISTENER_RX_SRCS) src/*.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ $< $(LISTENER_RX_SRCS) -lm -lpthread -lrt

$(O)/test_link_poll: tests/test_link_poll.c src/milan_mediad.c src/*.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -ffunction-sections -fdata-sections -Wl,--gc-sections -o $@ $< -lpthread

$(O)/test_report_names: tests/test_report_names.c src/milan_mediad.c src/media.c src/shmblk.c src/gptp_time.c src/audio_sim.c src/*.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -ffunction-sections -fdata-sections -Wl,--gc-sections -o $@ $< src/media.c src/shmblk.c src/gptp_time.c src/audio_sim.c -lm -lpthread -lrt

$(O)/test_trace_ring: tests/test_trace_ring.c src/media.c src/shmblk.c src/*.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -o $@ $< src/media.c src/shmblk.c -lpthread -lrt
check: check-maap-store
.PHONY: check-maap-store
check-maap-store: $(O)/test_maap_store
	$(O)/test_maap_store
$(O)/test_maap_store: tests/test_maap_store.c src/maap_store.c src/binding_log.c src/crc32.c | $(O)
	$(CC) $(OWN_CFLAGS) -o $@ $^ -lpthread

# Verify the actual worker entry points, including inherited FIFO scheduling.
.PHONY: check-worker-scheduling
check: check-worker-scheduling
check-worker-scheduling: $(O)/test_worker_scheduling_1 $(O)/test_worker_scheduling_2 $(O)/test_worker_scheduling_3 \
	$(O)/test_worker_scheduling_4
	$(O)/test_worker_scheduling_1
	$(O)/test_worker_scheduling_2
	$(O)/test_worker_scheduling_3
	$(O)/test_worker_scheduling_4

$(O)/test_worker_scheduling_%: tests/test_worker_scheduling.c src/media.c src/crf_rx.c src/milan_mediad.c src/listener.c \
	src/datapath.c src/shmblk.c src/*.h
	@mkdir -p $(O)
	$(CC) $(OWN_CFLAGS) -DWORKER=$* -ffunction-sections -fdata-sections -Wl,--gc-sections -o $@ $< src/datapath.c src/shmblk.c -lpthread

.PHONY: check-adp-ready
.PHONY: check-ethernet-adp
check: check-ethernet-adp
check-ethernet-adp: $(O)/test_ethernet_adp
	$(O)/test_ethernet_adp

$(O)/test_ethernet_adp: tests/test_ethernet_adp.c src/milan_ctrld.c $(O)/fw/adp.o
	$(CC) $(OWN_CFLAGS) -ffunction-sections -fdata-sections -Wl,--gc-sections -o $@ $< $(O)/fw/adp.o

# the ENTITY_AVAILABLEs a far side sees when it passes frames seconds after
# the local carrier returns, and after one ENTITY_DISCOVER (Milan v1.2 5.6.3.5.3, 5.6.3.5.4)
.PHONY: check-adp-link-return
check: check-adp-link-return
check-adp-link-return: $(O)/test_adp_link_return
	$(O)/test_adp_link_return

$(O)/test_adp_link_return: tests/test_adp_link_return.c $(O)/fw/adp.o
	$(CC) $(OWN_CFLAGS) -o $@ $< $(O)/fw/adp.o
check-adp-ready: $(O)/milan-ctrld
	tests/run-netns-adp.sh $(O)/milan-ctrld config/entity.conf
