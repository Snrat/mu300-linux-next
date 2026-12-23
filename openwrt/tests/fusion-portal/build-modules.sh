#!/bin/sh
# build-modules.sh SOURCE OBJECTS OUT [MAKE-VARIABLE...]: the modules the scenarios need and no image has: simulated radios
# (mac80211, mac80211_hwsim) and a USB gadget port (dummy_hcd), for exactly the kernel that OBJECTS was built as. SOURCE and
# OBJECTS are only read, so mount them read-only. MU300: CROSS_COMPILE=aarch64-linux-gnu- in its build image; Pro: LLVM=1.
set -eu
source=$1 objects=$2 out=$3; shift 3
mkdir -p "$out/mac80211" "$out/hwsim" "$out/gadget"
cp "$source"/net/mac80211/*.[ch] "$source/net/mac80211/Makefile" "$out/mac80211/"
cp "$source"/drivers/net/wireless/virtual/mac80211_hwsim.[ch] "$out/hwsim/"
cp "$source/drivers/usb/gadget/udc/dummy_hcd.c" "$out/gadget/"
# the kernel has no MAC80211 in its configuration: say here what it would have said
sed -i -e 's/obj-$(CONFIG_MAC80211) += mac80211.o/obj-m += mac80211.o/' -e '/tests\//d' "$out/mac80211/Makefile"
cat >> "$out/mac80211/Makefile" <<'K'
ccflags-y += -DCONFIG_MAC80211=1 -DCONFIG_MAC80211_RC_MINSTREL=1 -DCONFIG_MAC80211_RC_DEFAULT_MINSTREL=1 -DCONFIG_MAC80211_RC_DEFAULT='"minstrel_ht"' -DCONFIG_MAC80211_HAS_RC=1
K
printf 'obj-m := mac80211_hwsim.o\nccflags-y += -DCONFIG_MAC80211=1\n' > "$out/hwsim/Kbuild"
printf 'obj-m := dummy_hcd.o\n' > "$out/gadget/Kbuild"
wanted='mac80211/ hwsim/ gadget/'
echo "obj-m := $wanted" > "$out/Kbuild"
make -C "$objects" ARCH=arm64 "$@" CONFIG_MAC80211=m CONFIG_MAC80211_RC_MINSTREL=y -j4 M="$out" modules
mkdir -p "$out/ko"
find "$out" -name '*.ko' ! -path "$out/ko/*" -exec cp {} "$out/ko/" \;
"${STRIP:-aarch64-linux-gnu-strip}" -g "$out"/ko/*.ko
ls -l "$out/ko"
