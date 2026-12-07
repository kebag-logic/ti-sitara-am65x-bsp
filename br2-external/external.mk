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
