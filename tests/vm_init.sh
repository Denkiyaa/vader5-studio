#!/bin/bash
export PATH=/usr/bin HOME=/tmp
cd "$(dirname "$0")"
mount -t proc proc /proc; mount -t sysfs sys /sys; mount -t devtmpfs dev /dev
mount -t tmpfs tmp /tmp; mount -t tmpfs run /run
mkdir -p /run/udev/rules.d; cp ../packaging/70-vader5-studio.rules /run/udev/rules.d/
modprobe -a uhid uinput hid_playstation
/usr/lib/systemd/systemd-udevd --daemon
udevadm trigger; udevadm settle
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.. VADER5_VM=1
timeout 40 python3 -W ignore vm_test.py && ./suite.sh && echo VM-TAMAM
[ -z "$SHOTS" ] || { mkdir /tmp/shots; QT_QPA_PLATFORM=offscreen python3 -W ignore shots.py /tmp/shots; echo SHOT-BASI; tar -C /tmp/shots -c 1.png 9.png | base64 -w0; echo; echo SHOT-SONU; }
echo o >/proc/sysrq-trigger; sleep 5
