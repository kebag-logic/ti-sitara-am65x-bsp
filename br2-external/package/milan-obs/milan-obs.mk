################################################################################
#
# milan-obs
#
################################################################################

MILAN_OBS_SITE = $(BR2_EXTERNAL_KL_AM62X_PATH)/../milan-obs
MILAN_OBS_SITE_METHOD = local
MILAN_OBS_LICENSE = Apache-2.0
MILAN_OBS_DEPENDENCIES = host-pru-binutils host-arm-gnu-toolchain
MILAN_OBS_OVERRIDE_SRCDIR_RSYNC_EXCLUSIONS = --exclude build

MILAN_OBS_MAKE_OPTS = \
	CC="$(TARGET_CC)" \
	CFLAGS="$(TARGET_CFLAGS)" \
	LDFLAGS="$(TARGET_LDFLAGS)" \
	PRU_PREFIX=$(HOST_DIR)/bin/pru-elf- \
	M4_PREFIX=$(HOST_DIR)/bin/arm-none-eabi- \
	DTC=$(HOST_DIR)/bin/dtc \
	O=$(@D)/build

ifeq ($(BR2_PACKAGE_MILAN_OBS_DTBO),y)
MILAN_OBS_DEPENDENCIES += host-dtc
MILAN_OBS_BUILD_TARGETS = all dtbo
define MILAN_OBS_INSTALL_DTBO
	$(INSTALL) -D -m 0644 $(@D)/build/k3-am62-pocketbeagle2-milan-obs.dtbo \
		$(BINARIES_DIR)/milan-obs/k3-am62-pocketbeagle2-milan-obs.dtbo
	$(INSTALL) -D -m 0644 $(@D)/build/k3-am62-pocketbeagle2-milan-obs.dtbo \
		$(TARGET_DIR)/usr/share/milan-obs/k3-am62-pocketbeagle2-milan-obs.dtbo
endef
else
MILAN_OBS_BUILD_TARGETS = all
endif

define MILAN_OBS_BUILD_CMDS
	$(TARGET_MAKE_ENV) $(MAKE) -C $(@D) $(MILAN_OBS_MAKE_OPTS) $(MILAN_OBS_BUILD_TARGETS)
endef

define MILAN_OBS_INSTALL_TARGET_CMDS
	$(TARGET_MAKE_ENV) $(MAKE) -C $(@D) $(MILAN_OBS_MAKE_OPTS) DESTDIR=$(TARGET_DIR) install
	$(MILAN_OBS_INSTALL_DTBO)
endef

$(eval $(generic-package))
