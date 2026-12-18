################################################################################
#
# pb2-kernel-tools: rtla and perf from the image's own kernel tree
#
################################################################################

# No download: the tools are built out of tree (O=) from the kernel tree
# `make kernel` configured and built, which they must match.
PB2_KERNEL_TOOLS_VERSION = kernel-tree
PB2_KERNEL_TOOLS_SOURCE =
PB2_KERNEL_TOOLS_KSRC = $(BR2_EXTERNAL_KL_AM62X_PATH)/../linux
PB2_KERNEL_TOOLS_LICENSE = GPL-2.0
PB2_KERNEL_TOOLS_DEPENDENCIES = host-pkgconf host-flex host-bison libtracefs libtraceevent

PB2_KERNEL_TOOLS_RTLA_OPTS = \
	ARCH=arm64 CROSS_COMPILE="$(TARGET_CROSS)" \
	CC="$(TARGET_CC)" LD="$(TARGET_LD)" \
	EXTRA_CFLAGS="-D_GNU_SOURCE" LDFLAGS="$(TARGET_LDFLAGS)" \
	PKG_CONFIG_PATH=$(STAGING_DIR)/usr/lib/pkgconfig \
	BUILD_BPF_SKEL=0

# perf as Buildroot's linux-tools builds it, minus what the image has no library for
PB2_KERNEL_TOOLS_PERF_OPTS = \
	ARCH=arm64 CROSS_COMPILE="$(TARGET_CROSS)" \
	JOBS=$(PARALLEL_JOBS) \
	PKG_CONFIG_LIBDIR="$(STAGING_DIR)/usr/lib/pkgconfig" \
	prefix=/usr DESTDIR=$(TARGET_DIR) \
	NO_GTK2=1 NO_LIBPERL=1 NO_LIBPYTHON=1 NO_LIBBIONIC=1 NO_SHELLCHECK=1 \
	NO_NEWT=1 NO_SLANG=1 NO_LIBAUDIT=1 NO_LIBUNWIND=1 NO_LIBNUMA=1 \
	NO_LIBELF=1 NO_DWARF=1 NO_DEMANGLE=1 NO_LIBCRYPTO=1 NO_LZMA=1 NO_ZLIB=1 \
	NO_JEVENTS=1 NO_LIBCAP=1 NO_LIBBPF=1 BUILD_BPF_SKEL=0 NO_LIBTRACEEVENT=0

# The tree must be the configured and built one (make kernel first), with
# the timerlat tracer the trace kernel turns on (res/kl-pb2-trace.config).
define PB2_KERNEL_TOOLS_BUILD_CMDS
	test -s $(PB2_KERNEL_TOOLS_KSRC)/include/config/kernel.release || \
		{ echo "pb2-kernel-tools: $(PB2_KERNEL_TOOLS_KSRC) is not a built kernel tree: run make kernel first" >&2; exit 1; }
	grep -q '^CONFIG_TIMERLAT_TRACER=y' $(PB2_KERNEL_TOOLS_KSRC)/.config || \
		{ echo "pb2-kernel-tools: the kernel has no timerlat tracer (PB2_KERNEL_TRACE=1)" >&2; exit 1; }
	test -f $(PB2_KERNEL_TOOLS_KSRC)/tools/tracing/rtla/src/timerlat.c
	mkdir -p $(@D)/rtla $(@D)/perf
	$(TARGET_MAKE_ENV) $(MAKE) $(PB2_KERNEL_TOOLS_RTLA_OPTS) \
		-C $(PB2_KERNEL_TOOLS_KSRC)/tools/tracing/rtla O=$(@D)/rtla
	$(TARGET_MAKE_ENV) $(MAKE1) $(PB2_KERNEL_TOOLS_PERF_OPTS) \
		-C $(PB2_KERNEL_TOOLS_KSRC)/tools/perf O=$(@D)/perf
	{ echo "kernel.release $$(cat $(PB2_KERNEL_TOOLS_KSRC)/include/config/kernel.release)"; \
	  echo "kernel.tree $$(git -C $(PB2_KERNEL_TOOLS_KSRC) rev-parse --short=12 HEAD 2>/dev/null || echo unknown)"; \
	} > $(@D)/built-against
endef

define PB2_KERNEL_TOOLS_INSTALL_TARGET_CMDS
	$(INSTALL) -m 0755 -D $(@D)/rtla/rtla $(TARGET_DIR)/usr/bin/rtla
	ln -sf rtla $(TARGET_DIR)/usr/bin/timerlat
	ln -sf rtla $(TARGET_DIR)/usr/bin/osnoise
	$(INSTALL) -m 0755 -D $(@D)/perf/perf $(TARGET_DIR)/usr/bin/perf
	$(INSTALL) -m 0644 -D $(@D)/built-against $(TARGET_DIR)/usr/share/pb2-kernel-tools/built-against
endef

$(eval $(generic-package))
