#!/usr/bin/env bash
# On a cold boot udev can still hold the device when zramctl configures it.
# Keep swap policy, sizing and configuration in the pinned QA helper.
set -euo pipefail
ZRAM_SIZE_MIB=auto
if [[ -f /etc/default/xenoid-qa-zram ]]; then
    source /etc/default/xenoid-qa-zram
fi
if [[ $ZRAM_SIZE_MIB == 0 || -n $(swapon --show=NAME --noheadings --raw) ]]; then
    exit 0
fi
modprobe zram num_devices=1
if [[ -d /sys/block/zram0 ]]; then
    udevadm wait --timeout=15 --initialized=yes /dev/zram0
fi
