#!/bin/bash
# Start an interactive PipeWire AVB session on the legacy image.
# Usage: setup-pipewire.sh (root and eth0 required).
# Inputs: PipeWire AVB and dbus-launch. Renames eth0 to the name its AVB profile expects.
# Outputs: background services, logs under /tmp and an interactive shell.

export XDG_RUNTIME_DIR=/tmp/xdg-runtime/
mkdir -p $XDG_RUNTIME_DIR
chmod -R o-w $XDG_RUNTIME_DIR
export $(dbus-launch)

# PipeWire AVB's profile opens its interface by name: eth0 takes that name

ip link set eth0 down
ip link set eth0 name enp1s0
ip link set enp1s0 up

pipewire  > /tmp/pipewire.log 2>&1 &
pipewire-avb > /tmp/pipewire-avb.log 2>&1 &
bash
