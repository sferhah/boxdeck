#!/bin/sh
# Put here by BoxDeck when this system was started for a try: makes @NAME@ the next one to start,
# and goes back to it by itself if the network doesn't work.
# To stay: touch /etc/boxdeck-stay    To remove: rm /etc/init.d/boxdeck-return* /etc/rc*.d/S*boxdeck-return
LOG=/home/root/boxdeck-return.log
say() { echo "$(date '+%F %T') up $(cut -d. -f1 /proc/uptime)s: $1" >> $LOG; }
prepare() {
  D=/tmp/boxdeck-bootpart; mkdir -p $D
  mount -t vfat @DEVICE@ $D || { say "can't mount the boot partition"; return 1; }
  if [ -s $D/@FILE@ ]; then
    cmp -s $D/@FILE@ $D/STARTUP || cp $D/@FILE@ $D/STARTUP
    sync
    cmp -s $D/@FILE@ $D/STARTUP && say "next start: @NAME@" || say "STARTUP not written"
  fi
  umount $D && rmdir $D
}
online() {
  G=$(ip route 2>/dev/null | awk '/^default/{print $3; exit}')
  [ -n "$G" ] && ping -c 1 -W 2 $G >/dev/null 2>&1
}
back() {
  say "going back to @NAME@: $1"
  prepare; sync
  reboot; sleep 90; reboot -f
}
watch() {
  say "watching the network"
  bad=0; n=0; was=
  while :; do      # every 30 s
    sleep 30; n=$((n+1))
    [ -e /etc/init.d/boxdeck-return ] || { say "removed: staying here"; return; }
    [ -e /etc/boxdeck-stay ] && continue
    if online; then
      [ "$was" = up ] || say "router reached"; was=up; bad=0
    else
      [ "$was" = down ] || say "router not reached"; was=down; bad=$((bad+1))
      [ $bad -eq 5 ] && { say "restarting eth0"; ifdown eth0; ifup eth0; } >> $LOG 2>&1
      [ $bad -ge 10 ] && { back "no network for 5 minutes"; return; }
    fi
  done
}
case "$1" in
  prepare) prepare ;;
  start) prepare; watch </dev/null >/dev/null 2>&1 & ;;
esac
exit 0
