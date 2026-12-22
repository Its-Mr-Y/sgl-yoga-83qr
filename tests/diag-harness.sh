#!/bin/bash
# Exercise scripts/diag-init on a loop-backed fake SSD. Root only. CHROOT=<extracted initramfs>
# runs it with the image's own ARM64 tools (qemu-user binfmt). Modes: real zeros nopart eio-c eio-d.
set -euo pipefail
script=$1
root=${CHROOT:-}
mkdir -p "$root/tmp"
work=$(mktemp -d "$root/tmp/diag.XXXX")
in=${work#"$root"}
trap '[ -n "$root" ] && umount "$root/dev" 2>/dev/null; losetup -d "$loop" "$l1" "$p2" 2>/dev/null || :; rm -rf "$work"' EXIT
img=$work/ssd.img
truncate -s 3G "$img"
sfdisk -q "$img" <<EOF
label: gpt
start=2048, size=2097152, type=C12A7328-F81F-11D2-BA4B-00A0C93EC93B, name="SGL83QR-ESP"
start=2099200, type=CA7D7CCB-63ED-4C53-861C-1742536059CC, name="SGL83QR-ROOT"
EOF
loop=$(losetup -f --show "$img")
l1=$(losetup -f --show -o 1048576 --sizelimit 1073741824 "$img")
p2=$(losetup -f --show -o $((2099200*512)) "$img")
# Reused loop devices can keep a read-only flag. Touch only the three made here.
blockdev --setrw "$loop" "$l1" "$p2"
printf 'test-phrase' | cryptsetup luksFormat -q --type luks2 --pbkdf pbkdf2 --pbkdf-force-iterations 1000 \
    --key-file - "$p2"
# Ciphertext-like content for the first 1.1 GiB after the 16 MiB header.
fill=/dev/urandom; [ "${2:-real}" = zeros ] && fill=/dev/zero
head -c $((1100 * 1048576)) "$fill" | dd of="$p2" bs=4M seek=4 conv=notrunc status=none

mkdir -p "$work/dev" "$work/tmp" "$work/sys/block/nvme0n1/queue" "$work/sys/class/nvme/nvme0"
ln -s "$loop" "$work/dev/nvme0n1"
ln -s "$l1" "$work/dev/nvme0n1p1"
ln -s "$p2" "$work/dev/nvme0n1p2"
b=$work/sys/block/nvme0n1
echo $((3 * 2097152)) > "$b/size"; echo 0 > "$b/removable"
echo 1280 > "$b/queue/max_sectors_kb"; echo 1280 > "$b/queue/max_hw_sectors_kb"; echo 512 > "$b/queue/logical_block_size"
for n in 1 2; do
    mkdir -p "$b/nvme0n1p$n"
    [ $n = 1 ] && { echo 2048 > "$b/nvme0n1p1/start"; echo 2097152 > "$b/nvme0n1p1/size"; }
    [ $n = 2 ] && { echo 2099200 > "$b/nvme0n1p2/start"; echo $((3*2097152-2099200-34)) > "$b/nvme0n1p2/size"; }
done
echo PARTNAME=SGL83QR-ESP > "$b/nvme0n1p1/uevent"; echo PARTNAME=SGL83QR-ROOT > "$b/nvme0n1p2/uevent"
echo "WD PC SN8000S TEST" > "$work/sys/class/nvme/nvme0/model"; echo live > "$work/sys/class/nvme/nvme0/state"
echo 0 > "$b/ro"

# Source the program without running main, then drive the same sequence main uses.
export SGL_DIAG_TEST=1 SGL_DIAG_SYS=$in/sys SGL_DIAG_DEV=$in/dev SGL_DIAG_TMP=$in/tmp
runner="sh"
if [ -n "$root" ]; then mount --bind /dev "$root/dev"; cp "$script" "$work/diag-init"; script=$in/diag-init; runner="chroot $root /bin/sh"; fi
mode=${2:-real}
$runner -c '
    . "$0"
    : > "$tmp/report"
    dmesg() { printf "%s\n" "[ 1.0] boot" "${FAKE_KLOG:-}"; }
    case "$1" in eio-c|eio-d)
        # Inject EIO for reads larger than EIO_ABOVE bytes, to test verdicts C and D.
        EIO_ABOVE=4096
        read_chunk() {
            if [ "$3" -gt "$EIO_ABOVE" ]; then echo eio
            else head -c "$3" /dev/urandom > "$tmp/chunk"; echo ok; fi
        } ;;
    esac
    if [ "$1" = nopart ]; then rm -f "$dev/nvme0n1p2"; fi
    lock_readonly_real() {
        for path in "$dev/$drive" "$dev/$drive"p*; do
            [ -b "$path" ] || continue
            blockdev --setro "$path" && [ "$(blockdev --getro "$path")" = 1 ] || return 1
        done
        echo 1 > "$sys/block/$drive/ro"
    }
    lock_readonly_real || { echo LOCK-FAILED; exit 1; }
    say "SGL-83QR: DIAG-READONLY"
    inventory; test_gpt
    retry_bad=x; scan_bad=x
    if test_luks; then
        test_superblock
        scan $((16 * MiB)) T4
        if [ "$scan_bad" != 0 ]; then
            echo 128 > "$sys/block/$drive/queue/max_sectors_kb"
            [ "$1" = eio-c ] && EIO_ABOVE=$((1 << 30))
            scan $((16 * MiB)) T5 && retry_bad=$scan_bad
            scan_bad=1
        fi
    fi
    test_far
    still_readonly || { echo RO-LOST; exit 1; }
    verdict
' "$script" "$mode"
# The loop device must still be read-only and the image unchanged in the LUKS header.
[ "$(blockdev --getro "$loop")" = 1 ] && [ "$(blockdev --getro "$p2")" = 1 ] && echo "PASS ro-lock held"
cryptsetup isLuks "$p2" && echo "PASS LUKS header intact"
