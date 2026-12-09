#!/bin/sh
# openwrt/signed-sha256.sh URL FILE KEY
# Print the sha256 of FILE from URL/sha256sums, and only when that sha256sums carries a valid usign signature
# (URL/sha256sums.sig) by KEY, a pinned public key file of openwrt/keys/usign (dikeckaan/mu300-linux#392). Without
# the check, whoever could change the download (a mirror, a proxy) could change sha256sums with it, and the tarball
# would match. tools/usign-verify.py does the Ed25519 check in plain Python: no usign is needed on the build host.
set -eu
[ $# -eq 3 ] || { echo "usage: $0 URL FILE KEY" >&2; exit 2; }
url=$1 file=$2 key=$3
top=$(cd "$(dirname "$0")/.." && pwd)
[ -s "$key" ] || { echo "no pinned usign key $key" >&2; exit 1; }
sums=$(mktemp -d)
trap 'rm -rf "$sums"' EXIT
if ! curl -fsL -o "$sums/sha256sums" "$url/sha256sums" || ! curl -fsL -o "$sums/sha256sums.sig" "$url/sha256sums.sig"; then
    echo "cannot download $url/sha256sums and its signature" >&2
    exit 1
fi
python3 -I "$top/tools/usign-verify.py" "$key" "$sums/sha256sums.sig" "$sums/sha256sums" >/dev/null ||
    { echo "$url/sha256sums: no valid signature by the pinned key ${key##*/}" >&2; exit 1; }
name=$(printf '%s' "$file" | sed 's/[].[*^$\/]/\\&/g')
want=$(sed -n "s/^\([0-9a-f]\{64\}\) \*$name\$/\1/p" "$sums/sha256sums" | head -n1)
[ -n "$want" ] || { echo "$file is not in the signed sha256sums" >&2; exit 1; }
printf '%s\n' "$want"
