#!/bin/bash
# Copy stage-ro to the iPod (Apple firmware), verify, then RAM-boot Rockbox at the next DFU.
S=~/rockbox-dev/stage-ro; [ -f $S/.rockbox/rockbox.ipod ] || { echo "stage missing"; exit 1; }
P=; for i in $(seq 3600); do for d in /sys/block/sd*; do [ -e $d ] || continue; u=$(readlink -f $d | grep -oE '.*/usb[0-9]+/[0-9.-]+'); [ "$(cat $u/manufacturer 2>/dev/null)" = "Apple Inc." ] && [ "$(cat $u/idProduct)" = 1262 ] && [ -b /dev/${d##*/}1 ] && P=/dev/${d##*/}1; done; [ -n "$P" ] && break; sleep 1; done
[ -z "$P" ] && { echo "Apple disk not seen in 60 min"; exit 2; }
sleep 5; M=$(findmnt -nro TARGET $P | head -1); O=uid=$(id -u),gid=$(id -g),errors=remount-ro
[ -z "$M" ] && { M=/mnt/rbtest; sudo -n mkdir -p $M; sudo -n mount -o $O $P $M; }
[ "$(sudo -n blkid -s LABEL -o value $P)" = MOLOY ] || { echo "unexpected label, not writing"; exit 3; }
rsync -rtc --modify-window=2 "$S/" "$M/"; echo "copy $?"; sync -f $M; sudo -n umount $M; echo "umount $?"
sudo -n blockdev --flushbufs $P; sudo -n mkdir -p /mnt/rbtest; sudo -n mount -o ro,$O $P /mnt/rbtest
D=$(rsync -rnci "$S/" /mnt/rbtest/; echo "rc$?"); echo "verify: $D"; sudo -n umount /mnt/rbtest; sudo -n eject $P; echo "eject $?"
[ "$D" = rc0 ] || { echo "verification failed, not starting Rockbox"; exit 4; }
echo "copy verified $(date +%T)"
for i in $(seq 3600); do lsusb -d 05ac:1223 >/dev/null && break; sleep 1; done; lsusb -d 05ac:1223 || { echo "no DFU in 60 min"; exit 5; }
sleep 2; T=$(cut -d. -f1 /proc/uptime); sudo -n ~/rockbox-dev/rockbox/utils/mks5lboot/mks5lboot --dfusend ~/rockbox-dev/ramboot.dfu | tail -1
sleep 60; date; for f in manufacturer product; do echo "$f: $(cat /sys/bus/usb/devices/3-2/$f 2>/dev/null)"; done; lsblk -o NAME,SIZE,RO,LABEL,MOUNTPOINTS /dev/sda 2>&1; sudo -n dmesg | awk -F'[][ ]+' -v t=$T '$2+0>=t' | tail -15
