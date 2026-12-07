#!/bin/sh
# Usage: setup_gadgets.sh
# Requires root, configfs, a UDC and provisioned TDM8_SERIAL, TDM8_USB0_IP,
# TDM8_ECM_DEV_ADDR and TDM8_ECM_HOST_ADDR. Creates UAC2/ECM and prints diagnostics.

: "${TDM8_SERIAL:?set the private device serial}"
: "${TDM8_USB0_IP:?set the private USB address/prefix}"
: "${TDM8_ECM_DEV_ADDR:?set the private device MAC}"
: "${TDM8_ECM_HOST_ADDR:?set the private host MAC}"

# Composite USB gadget = UAC2 audio + ECM ethernet (usb0 uses TDM8_USB0_IP, the mgmt/ssh link); mirrors the proven board setup
mount -t configfs none /sys/kernel/config/ 2>/dev/null || true

modprobe libcomposite
mkdir -p /sys/kernel/config/usb_gadget/g
echo 0x1d6b > /sys/kernel/config/usb_gadget/g/idVendor  # Linux Foundation
echo 0x0104 > /sys/kernel/config/usb_gadget/g/idProduct # Multifunction Composite Gadget
/usr/sbin/usb-bcd-device /etc/os-release > /sys/kernel/config/usb_gadget/g/bcdDevice || exit 1
echo 0x0300 > /sys/kernel/config/usb_gadget/g/bcdUSB    # USB 3.0
echo 0x01 > /sys/kernel/config/usb_gadget/g/bDeviceClass
echo 0x02 > /sys/kernel/config/usb_gadget/g/bDeviceSubClass
echo 0x01 > /sys/kernel/config/usb_gadget/g/bDeviceProtocol

mkdir -p  /sys/kernel/config/usb_gadget/g/strings/0x409
echo "${TDM8_SERIAL:?set the private device serial}" > /sys/kernel/config/usb_gadget/g/strings/0x409/serialnumber
echo "" > /sys/kernel/config/usb_gadget/g/strings/0x409/manufacturer
echo "Bosphorus" > /sys/kernel/config/usb_gadget/g/strings/0x409/product

# Audio (UAC2)
mkdir -p /sys/kernel/config/usb_gadget/g/functions/uac2.usb0
# Select completion recording before binding the audio function.
if [ -w /sys/module/u_audio/parameters/diagnostics ]; then
	enabled=N
	[ ! -x /usr/sbin/avb-diag ] || ! /usr/sbin/avb-diag enabled || enabled=Y
	echo "$enabled" > /sys/module/u_audio/parameters/diagnostics || exit 1
fi
echo 0xff > /sys/kernel/config/usb_gadget/g/functions/uac2.usb0/c_chmask
echo 96000 > /sys/kernel/config/usb_gadget/g/functions/uac2.usb0/c_srate
echo 3 > /sys/kernel/config/usb_gadget/g/functions/uac2.usb0/c_ssize
echo 0xff > /sys/kernel/config/usb_gadget/g/functions/uac2.usb0/p_chmask
echo 96000 > /sys/kernel/config/usb_gadget/g/functions/uac2.usb0/p_srate
echo 3 > /sys/kernel/config/usb_gadget/g/functions/uac2.usb0/p_ssize

# Ethernet (ECM) — first byte of the address must be even
mkdir -p /sys/kernel/config/usb_gadget/g/functions/ecm.usb0
echo "${TDM8_ECM_DEV_ADDR:?set the private device MAC}" > /sys/kernel/config/usb_gadget/g/functions/ecm.usb0/dev_addr
echo "${TDM8_ECM_HOST_ADDR:?set the private host MAC}" > /sys/kernel/config/usb_gadget/g/functions/ecm.usb0/host_addr

mkdir -p /sys/kernel/config/usb_gadget/g/configs/c.1
echo 250 > /sys/kernel/config/usb_gadget/g/configs/c.1/MaxPower
ln -s /sys/kernel/config/usb_gadget/g/functions/ecm.usb0  /sys/kernel/config/usb_gadget/g/configs/c.1/
ln -s /sys/kernel/config/usb_gadget/g/functions/uac2.usb0  /sys/kernel/config/usb_gadget/g/configs/c.1/
udevadm settle -t 5 || :
echo 31000000.usb > /sys/kernel/config/usb_gadget/g/UDC

ip addr add "${TDM8_USB0_IP:?set the private USB address/prefix}" dev usb0
ip link set usb0 down
ip link set usb0 up
