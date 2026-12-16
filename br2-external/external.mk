# Include every package .mk under this external tree
include $(sort $(wildcard $(BR2_EXTERNAL_KL_AM62X_PATH)/package/*/*.mk))

# rauc 1.15.2 + OpenSSL 3.6 force OPENSSL_NO_ENGINE; we sign with a PEM key so drop the deprecated PKCS#11 engine path
RAUC_CONF_OPTS += -Dpkcs11_engine=false
HOST_RAUC_CONF_OPTS += -Dpkcs11_engine=false

# Use generic display names for network capture equipment in the board's hardware catalogue.
ifeq ($(BR2_PACKAGE_MILAN_BRIDGE),y)
define KL_USB_CATALOGUE_NAMES
	sed -i -f $(BR2_EXTERNAL_KL_AM62X_PATH)/board/bb-pocketbeagle2/usb-catalogue.sed $(@D)/hwdb/20-usb-vendor-model.hwdb
endef
EUDEV_POST_PATCH_HOOKS += KL_USB_CATALOGUE_NAMES
endif

# stress-ng uses libcrypt, libkmod, zlib and libcap's header when its build
# finds them (the crypt, module and zlib stressors, capability checks), and
# Buildroot's recipe declares none: with per-package directories it would find
# none. Declared here, so the image keeps them. This file comes after
# stress-ng.mk, whose configure step already holds its dependencies: the step
# gets these too.
ifeq ($(BR2_PACKAGE_STRESS_NG),y)
KL_STRESS_NG_LIBS = $(if $(BR2_PACKAGE_LIBXCRYPT),libxcrypt) $(if $(BR2_PACKAGE_KMOD),kmod) \
	$(if $(BR2_PACKAGE_ZLIB),zlib) $(if $(BR2_PACKAGE_LIBCAP),libcap)
STRESS_NG_DEPENDENCIES += $(KL_STRESS_NG_LIBS)
$(STRESS_NG_TARGET_CONFIGURE): | $(KL_STRESS_NG_LIBS)
endif

# Two packages install libblkid, libfdisk, libmount, libsmartcols and libuuid:
# util-linux-libs, and util-linux, which builds them again for its programs and
# installs after it. Without per-package directories the later install wins:
# util-linux's copies, the ones its programs were built with and every image
# carried. With them, Buildroot merges the target folders in name order, and
# util-linux-libs' copies would win. The files both list are copied from
# util-linux's folder again, all of them, before the target is stripped.
ifeq ($(BR2_PER_PACKAGE_DIRECTORIES)$(BR2_PACKAGE_UTIL_LINUX)$(BR2_PACKAGE_UTIL_LINUX_LIBS),yyy)
define KL_UTIL_LINUX_LIBS_FROM_UTIL_LINUX
	sed -n 's/^util-linux,//p' $(UTIL_LINUX_DIR)/.files-list.txt | sort -u > $(BUILD_DIR)/kl-util-linux-files.txt
	set -o pipefail; sed -n 's/^util-linux-libs,//p' $(UTIL_LINUX_LIBS_DIR)/.files-list.txt | sort -u \
		| comm -12 - $(BUILD_DIR)/kl-util-linux-files.txt \
		| rsync -a --ignore-times --files-from=- $(PER_PACKAGE_DIR)/util-linux/target/ $(TARGET_DIR)/
endef
TARGET_FINALIZE_HOOKS += KL_UTIL_LINUX_LIBS_FROM_UTIL_LINUX
endif

# Reproducible build (BR2_REPRODUCIBLE, bb_pocketbeagle2_avb_defconfig): the same
# BSP commit gives the same root file system, byte for byte, in any directory.
ifeq ($(BR2_REPRODUCIBLE),y)
# Only with the Buildroot the BSP pins (buildroot.pin), unmodified.
KL_BUILDROOT_REV := $(shell sed -n 's/^BUILDROOT_REV=//p' $(BR2_EXTERNAL_KL_AM62X_PATH)/../buildroot.pin)
KL_BUILDROOT_HEAD := $(shell git -C $(TOPDIR) rev-parse -q --verify HEAD 2>/dev/null)
ifneq ($(KL_BUILDROOT_HEAD),$(KL_BUILDROOT_REV))
$(error Buildroot in $(TOPDIR) is at "$(KL_BUILDROOT_HEAD)", not at $(KL_BUILDROOT_REV) as buildroot.pin requires)
endif
ifneq ($(shell git -C $(TOPDIR) status --porcelain --untracked-files=no),)
$(error Buildroot in $(TOPDIR) has local changes: the build would not be the pinned one)
endif
# Every date in the image is the BSP commit's, as the kernel's
# KBUILD_BUILD_TIMESTAMP is (build-tdm8-uac2-pb2.sh), rather than Buildroot's
# own commit date. One set in the environment wins.
ifneq ($(origin SOURCE_DATE_EPOCH),environment)
SOURCE_DATE_EPOCH := $(or $(shell python3 $(BR2_EXTERNAL_KL_AM62X_PATH)/../tools/version.py epoch),$(SOURCE_DATE_EPOCH))
endif
# No directory of the output tree in the RPATH libtool links into a target
# binary: fix-rpath would blank it, but its length would stay in the binary
# (board/common/libtool-no-build-rpath.py). Every target autotools package.
define KL_LIBTOOL_NO_BUILD_RPATH
	python3 $(BR2_EXTERNAL_KL_AM62X_PATH)/board/common/libtool-no-build-rpath.py $(@D) $(BASE_DIR)
endef
$(foreach p,$(PACKAGES),$(if $(and $(filter target,$($(call UPPERCASE,$(p))_TYPE)),$(filter YES NO,$($(call UPPERCASE,$(p))_LIBTOOL_PATCH))),\
	$(eval $(call UPPERCASE,$(p))_POST_CONFIGURE_HOOKS += KL_LIBTOOL_NO_BUILD_RPATH)))
# The same with CMake: it links with the build tree's RPATH and empties it at
# install, but the old string's bytes stay in the binary (fw_printenv). Linked
# with the installed RPATH from the start instead.
$(foreach p,$(PACKAGES),$(if $(and $(filter target,$($(call UPPERCASE,$(p))_TYPE)),$($(call UPPERCASE,$(p))_GENERATOR)),\
	$(eval $(call UPPERCASE,$(p))_CONF_OPTS += -DCMAKE_BUILD_WITH_INSTALL_RPATH=ON)))
endif
