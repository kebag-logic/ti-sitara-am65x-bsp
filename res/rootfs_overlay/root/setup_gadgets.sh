#!/bin/bash
# TDM8_SERIAL comes from private provisioning; reject missing identity first.
: "${TDM8_SERIAL:?set the private device serial}"
: "${TDM8_USB0_IP:?}" "${TDM8_ECM_DEV_ADDR:?}" "${TDM8_ECM_HOST_ADDR:?}"
# Create the legacy UAC2/ECM gadget for audio and control.
# Usage: setup_gadgets.sh (root, configfs and a USB controller required).
# Inputs: private TDM8_SERIAL, TDM8_USB0_IP and TDM8_ECM_{DEV,HOST}_ADDR.
# Output: gadget and management interface; diagnostics on stderr.

mount -t configfs none /sys/kernel/config/

modprobe libcomposite
mkdir -p /sys/kernel/config/usb_gadget/g
echo 0x1d6b > /sys/kernel/config/usb_gadget/g/idVendor  # Linux Foundation
echo 0x0104 > /sys/kernel/config/usb_gadget/g/idProduct # Multifunction Composite Gadget
echo 0x0100 > /sys/kernel/config/usb_gadget/g/bcdDevice # v1.0.0
echo 0x0300 > /sys/kernel/config/usb_gadget/g/bcdUSB    # USB 3.0
echo 0x01 > /sys/kernel/config/usb_gadget/g/bDeviceClass    # USB 3.0
echo 0x02 > /sys/kernel/config/usb_gadget/g/bDeviceSubClass # USB 3.0
echo 0x01 > /sys/kernel/config/usb_gadget/g/bDeviceProtocol # USB 3.0

mkdir -p  /sys/kernel/config/usb_gadget/g/strings/0x409
echo "${TDM8_SERIAL:?set the private device serial}" > /sys/kernel/config/usb_gadget/g/strings/0x409/serialnumber
echo "" > /sys/kernel/config/usb_gadget/g/strings/0x409/manufacturer
echo "Bosphorus" > /sys/kernel/config/usb_gadget/g/strings/0x409/product

# Audio
mkdir -p /sys/kernel/config/usb_gadget/g/functions/uac2.usb0

## Consumer / Capture
echo 0xff > /sys/kernel/config/usb_gadget/g/functions/uac2.usb0/c_chmask
echo 96000 > /sys/kernel/config/usb_gadget/g/functions/uac2.usb0/c_srate
echo 3 > /sys/kernel/config/usb_gadget/g/functions/uac2.usb0/c_ssize

## Producer / Playback
echo 0xff > /sys/kernel/config/usb_gadget/g/functions/uac2.usb0/p_chmask
echo 96000 > /sys/kernel/config/usb_gadget/g/functions/uac2.usb0/p_srate
echo 3 > /sys/kernel/config/usb_gadget/g/functions/uac2.usb0/p_ssize

# Ethernet
mkdir -p /sys/kernel/config/usb_gadget/g/functions/ecm.usb0

## first byte of address must be even
echo "${TDM8_ECM_DEV_ADDR:?set the private device MAC}" > /sys/kernel/config/usb_gadget/g/functions/ecm.usb0/dev_addr
echo "${TDM8_ECM_HOST_ADDR:?set the private host MAC}" > /sys/kernel/config/usb_gadget/g/functions/ecm.usb0/host_addr

mkdir -p /sys/kernel/config/usb_gadget/g/configs/c.1
echo 250 > /sys/kernel/config/usb_gadget/g/configs/c.1/MaxPower

#mkdir -p /sys/kernel/config/usb_gadget/g/functions/hid.usb0   # hid
#cd /sys/kernel/config/usb_gadget/g
#echo 1 > functions/hid.usb0/protocol
#echo 1 > functions/hid.usb0/subclass
#echo 8 > functions/hid.usb0/report_length
#echo -ne \\x05\\x01\\x09\\x06\\xa1\\x01\\x05\\x07\\x19\\xe0\\x29\\xe7\\x15\\x00\\x25\\x01\\x75\\x01\\x95\\x08\\x81\\x02\\x95\\x01\\x75\\x08\\x81\\x03\\x95\\x05\\x75\\x01\\x05\\x08\\x19\\x01\\x29\\x05\\x91\\x02\\x95\\x01\\x75\\x03\\x91\\x03\\x95\\x06\\x75\\x08\\x15\\x00\\x25\\x65\\x05\\x07\\x19\\x00\\x29\\x65\\x81\\x00\\xc0 > functions/hid.usb0/report_desc

ln -s /sys/kernel/config/usb_gadget/g/functions/ecm.usb0  /sys/kernel/config/usb_gadget/g/configs/c.1/
ln -s /sys/kernel/config/usb_gadget/g/functions/uac2.usb0  /sys/kernel/config/usb_gadget/g/configs/c.1/
#ln -s /sys/kernel/config/usb_gadget/g/functions/acm.usb0  /sys/kernel/config/usb_gadget/g/configs/c.1/
#ln -s /sys/kernel/config/usb_gadget/g/functions/hid.usb0  /sys/kernel/config/usb_gadget/g/configs/c.1/
udevadm settle -t 5 || :
echo 31000000.usb > /sys/kernel/config/usb_gadget/g/UDC

ip addr add "${TDM8_USB0_IP:?set the private USB address/prefix}" dev usb0
ip link set usb0 down
ip link set usb0 up
