# the disk image under an overlay root goes to the console, for the next boot; with a real disk there is nothing to do
bb=/opt/mu300/bin/busybox
for p in /proc/[0-9]*; do
	grep -q 7777777 $p/cmdline 2>/dev/null && [ -e $p/root/disk.img ] || continue
	echo; echo "DISK BEGIN"; $bb gzip -1 -c $p/root/disk.img | $bb base64; echo "DISK END"
	break
done
