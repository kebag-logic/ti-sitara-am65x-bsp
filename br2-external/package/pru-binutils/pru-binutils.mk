################################################################################
#
# pru-binutils
#
################################################################################

# GNU binutils for the PRU (pru-elf), for milan-obs's PRU firmware: the
# release Buildroot's own binutils package uses, configured for another target
PRU_BINUTILS_VERSION = 2.45.1
PRU_BINUTILS_SITE = $(BR2_GNU_MIRROR)/binutils
PRU_BINUTILS_SOURCE = binutils-$(PRU_BINUTILS_VERSION).tar.xz
PRU_BINUTILS_LICENSE = GPL-3.0+, GPL-2.0+, LGPL-2.1+
PRU_BINUTILS_LICENSE_FILES = COPYING COPYING3 COPYING.LIB
HOST_PRU_BINUTILS_DEPENDENCIES = host-flex host-bison
HOST_PRU_BINUTILS_CONF_ENV = MAKEINFO=true
HOST_PRU_BINUTILS_CONF_OPTS = \
	--target=pru-elf \
	--disable-nls \
	--disable-werror \
	--disable-multilib \
	--disable-shared \
	--disable-gdb \
	--disable-gprofng \
	--disable-sim

$(eval $(host-autotools-package))
