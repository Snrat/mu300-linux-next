# on a file system that lasts: an orderly reboot, power cuts while a session runs, an update of the extension, an update of
# the system (only where the machine has a real disk), removal. One phase per boot
. /t/lib.sh
P=$(cat /disk/phase 2>/dev/null || echo 1); next() { echo $1 > /disk/phase; }
echo "== phase $P, kernel $(uname -r), up $(cut -d. -f1 /proc/uptime) s, root $(grep ' / ' /proc/mounts | tail -1 | cut -d' ' -f1-3)"
used_() { fp accounts | jf '@.accounts[@.name="carl"].used'; }
left_() { fp sessions | jf '@.sessions[@.kind="guest"].left'; }
note() { echo "$(used_) $(left_)" > /disk/before; echo "$1: use $(cut -d' ' -f1 /disk/before), $(cut -d' ' -f2 /disk/before) s left"; }
load_carl() { x c2 curl -s -m 60 -o /dev/null http://$IN4/big?n=$1; }
three() { echo "$(probe c1) $(probe c2) $(probe c3)"; }
cut_power() { echo; if [ -b /dev/vda ]; then echo CUTNOW; sleep 60; else sh /t/hand-over.sh; poweroff -f; sleep 60; fi; }
kept() { # use of at least $1 and the time left within what has passed
	local u=$(used_) l=$(left_) b0 b1; read b0 b1 < /disk/before
	echo "now: use $u, $l s left (before: $b0, $b1)"
	[ "$u" -ge "$1" ] && [ "$l" -le $((b1+30)) ] && [ "$l" -gt $((b1-300)) ] && echo kept
}
# from the first moment on somebody without a sign-in tries, with an address of its own
internet; air; computer; client c9 4e:00:00:00:00:09; x c9 ip addr add 192.168.77.99/24 dev wl0; x c9 ip route add default via 192.168.77.1
rm -f /tmp/st9; T0=$(cut -d. -f1 /proc/uptime); x c9 python3 /t/leak.py /tmp/st9 > /tmp/lk9 2>&1 &
for c in 1 2 3; do client c$c 4e:00:00:00:00:0$c; done; lan_up
for n in pc:pc0 c1:wl0 c2:wl0 c3:wl0; do echo "$n: $(dhcp ${n%:*} ${n#*:})"; done
c9_said() { : > /tmp/st9; sleep 1; echo "c9 since $T0 s after the start: $(cat /tmp/lk9)"; }

case $P in
1)
	ck "control: before the installation it gets answers" ": [1-9][0-9]* answers" "$(c9_said)"
	install_portal
	fp account_set '{"name":"carl","password":"secret one","data":1000}' >/dev/null
	conf <<-U
	add_list fusion_portal.main.exempt_port='usb0'
	set fusion_portal.main.enabled='1'
	set fusion_portal.main.guest_down='0'
	set fusion_portal.main.guest_up='0'
	U
	apply; sleep 1
	ck "guest c1" 303 "$(guest c1)"
	ck "carl c2" 303 "$(signin c2 carl)"; load_carl 200000000; sleep 40
	note "before the reboot"; next 2; echo "== an orderly reboot"; reboot; sleep 120 ;;
2)
	ck "from the start nothing got through" ": 0 answers, sent [0-9]{2}" "$(c9_said)"
	ubus -t 60 wait_for fusion.portal
	ck "an orderly reboot keeps the use and the time left" "kept" "$(kept 200000000)"
	ck "c1, c2 online, c3 not" "^204.*204.*302" "$(three)"; u=$(used_); load_carl 100000000
	ck "the allowance holds after the boot too" "yes" "$([ $(used_) -ge $((u+100000000)) ] && echo yes)"
	# nothing is synced after the save: what the disk has by then is the file system's own doing
	note "before the cut"; next 3; sync; load_carl 10000000; fp save >/dev/null; sleep 7; echo "== the power goes 7 s after a save"; cut_power ;;
3)
	ck "from the start nothing got through" ": 0 answers, sent [0-9]{2}" "$(c9_said)"
	ubus -t 60 wait_for fusion.portal
	ck "a power cut: what was saved is there" "kept" "$(kept 310000000)"
	ck "c1, c2 online, c3 not" "^204.*204.*302" "$(three)"; next 4; sync; load_carl 50000000; note "before the cut"
	fp save >/dev/null; echo "== the power goes right after a save"; cut_power ;;
4)
	ck "from the start nothing got through" ": 0 answers, sent [0-9]{2}" "$(c9_said)"
	ubus -t 60 wait_for fusion.portal
	ck "a power cut during a save: the last state or the one before, never none" "kept" "$(kept 310000000)"
	ck "c1, c2 online, c3 not" "^204.*204.*302" "$(three)"
	echo "== the extension is updated while both are online"
	if [ -e /t/update.fusion-ext.zip ]; then
		x c3 python3 /t/leak.py /tmp/st3 > /tmp/lk3 2>&1 &
		old=$(fp status | jf '@.enabled'); install_portal /t/update.fusion-ext.zip; : > /tmp/st3; sleep 1
		ck "a later build is installed" "$(version_of /t/update.fusion-ext.zip)" "$(mu300-ext list)"
		ck "still on, everybody as before" "true 204.*204.*302" "$old $(three)"
		ck "the use too" "kept" "$(kept 300000000)"
		ck "nothing got through meanwhile" "^0 answers, sent [0-9]{2}" "$(cat /tmp/lk3)"
	fi
	[ -b /dev/vda ] || finish
	echo "== the system is updated, as fusion-update does it"
	note "before the update"; next 5
	L=/opt/mu300/lib/fusion-update/fusion_update.py E=/disk/.ext
	mkdir -p /disk/stage $E; cp /disk/mu300-openwrt-rootfs.tar.gz /disk/stage/
	ck "a package for the new system: the kept one" "kept" "$(python3 $L --root / extensions-plan --old /disk/openwrt --rootfs /disk/stage/mu300-openwrt-rootfs.tar.gz --out $E | tr -d ' \n' | grep -o '"source":"kept"')"
	cat > /tmp/update.sh <<-U
	MU300_LIB=1 . /opt/mu300/bin/mu300-update
	DISK=/disk STAGE=/disk/stage
	new_system_hook() { python3 $L --root / extensions-carry --old /disk/openwrt --new "\$1" --staged $E > $E/carry.json; }
	apply_one openwrt test
	U
	sh /tmp/update.sh > /tmp/update.log 2>&1; echo "update rc=$?"; tail -3 /tmp/update.log; tr -d ' \n' < $E/carry.json; echo
	ck "the new system has settings, state and the package waiting" "enabled '1'.*state.json.*fusion-portal-[0-9.]*-[0-9]*.fusion-ext.zip" "$(grep "enabled '1'" /disk/openwrt/etc/config/fusion_portal | head -1) $(ls /disk/openwrt/etc/fusion-portal | tr '\n' ' ') $(ls /disk/openwrt/etc/mu300/extensions/pending)"
	ck "and not the extension's programs" "^no$" "$([ -e /disk/openwrt/usr/libexec/fusion-portald ] && echo yes || echo no)"
	echo "== reboot into the new system"; reboot; sleep 120 ;;
5)
	n=0; until ubus list fusion.portal >/dev/null 2>&1; do n=$((n+1)); [ $n -gt 90 ] && break; sleep 1; done; sleep 2
	# the hotspot is open from its start until the extension has been installed again
	echo "$(c9_said)"; logread | grep -E 'wlan0\) entered forwarding|fusion-portal.*gate on|- (early|init) -' | cut -c1-120; cat /etc/mu300/extensions/last-install.json | tr -d '\n'; echo
	ck "installed again, switched on" "true on" "$(fp status | jf '@.enabled') $(fp status | jf '@.gate')"
	ck "the accounts, the use and the time left are there" "kept" "$(kept 300000000)"
	ck "c1, c2 online, c3 not" "^204.*204.*302" "$(three)"
	ck "nothing waits any more, the package is kept for the next time" "^0 fusion-portal" "$(ls /etc/mu300/extensions/pending 2>/dev/null | grep -c fusion-ext) $(ls /etc/mu300/extensions/packages)"
	echo "== removed"
	mu300-ext remove fusion-portal; sleep 1
	ck "removed: open, no table, no process" "^204 none 0" "$(probe c3 | cut -c1-3) $(nft list tables | grep fusion_portal || echo none) $(ps w | grep -cE '[f]usion-portal|[n]ft monitor')"
	finish ;;
esac
finish
