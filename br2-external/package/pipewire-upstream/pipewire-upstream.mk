################################################################################
#
# pipewire-upstream
#
################################################################################

# Official upstream PipeWire master (post-1.6.6), pinned for a reproducible build — bump to re-track master
PIPEWIRE_UPSTREAM_VERSION = bdf5b5a2a7f7acbf55241b5ecb74971daea3113f
PIPEWIRE_UPSTREAM_SITE = https://gitlab.freedesktop.org/pipewire/pipewire.git
PIPEWIRE_UPSTREAM_SITE_METHOD = git
PIPEWIRE_UPSTREAM_LICENSE = MIT
PIPEWIRE_UPSTREAM_LICENSE_FILES = COPYING
PIPEWIRE_UPSTREAM_INSTALL_STAGING = YES
PIPEWIRE_UPSTREAM_DEPENDENCIES = host-pkgconf alsa-lib dbus

# Same AVB/Milan-relevant options as the fork build; trim desktop bits for an embedded image
PIPEWIRE_UPSTREAM_CONF_OPTS = \
	-Davb=enabled \
	-Dalsa=enabled \
	-Dpipewire-alsa=enabled \
	-Ddbus=enabled \
	-Dudev=enabled \
	-Dlibsystemd=disabled \
	-Dsystemd-system-service=disabled \
	-Dsystemd-user-service=disabled \
	-Dflatpak=disabled \
	-Dgsettings=disabled \
	-Dgstreamer=disabled \
	-Dman=disabled \
	-Dtests=disabled \
	-Dexamples=disabled \
	-Dsession-managers=[] \
	-Dpipewire-jack=disabled \
	-Dpipewire-v4l2=disabled \
	-Dbluez5=disabled

# What meson finds besides the dependencies above, declared: with per-package
# directories a package sees only what it declares, and without them whatever
# happened to build first. libudev for -Dudev=enabled; readline (pw-cli) and
# OpenSSL (raop-sink) are auto features that link when found; GLib and libusb
# are auto features found today and linked by nothing this build enables.
ifeq ($(BR2_PACKAGE_HAS_UDEV),y)
PIPEWIRE_UPSTREAM_DEPENDENCIES += udev
endif
ifeq ($(BR2_PACKAGE_READLINE),y)
PIPEWIRE_UPSTREAM_DEPENDENCIES += readline
endif
ifeq ($(BR2_PACKAGE_OPENSSL),y)
PIPEWIRE_UPSTREAM_DEPENDENCIES += openssl
endif
ifeq ($(BR2_PACKAGE_LIBGLIB2),y)
PIPEWIRE_UPSTREAM_DEPENDENCIES += libglib2
endif
ifeq ($(BR2_PACKAGE_LIBUSB),y)
PIPEWIRE_UPSTREAM_DEPENDENCIES += libusb
endif

$(eval $(meson-package))
