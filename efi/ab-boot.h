/* Space Grade Linux — Dual-Slot A/B + Recovery UEFI Boot Contract.
 *
 * Shared between the GNU-EFI loader (efi/ab-loader.c) and userspace boot
 * confirmation guard (host/boot-guard/). Because the Yoga 83QR kernel builds
 * with CONFIG_CMDLINE_FORCE=y and efi=noruntime (no efivarfs), all slot
 * state lives in a single 512-byte FAT32 ESP sector (\SGL\ABSTATE.BIN) using
 * strict uppercase 8.3 names compatible with scripts/fat32.py and verify-iso.
 */
#ifndef SGL_AB_BOOT_H
#define SGL_AB_BOOT_H

#if defined(_EFI_INCLUDE_) || defined(__EFI_H__) || \
    (!defined(SGL_AB_HOST) && defined(__has_include) && __has_include(<efi.h>))
#define SGL_AB_EFI 1
#include <efi.h>
#include <efilib.h>
typedef UINT8  sgl_u8;
typedef UINT16 sgl_u16;
typedef UINT32 sgl_u32;
typedef UINT64 sgl_u64;
#else
#define SGL_AB_EFI 0
#include <stddef.h>
#include <stdint.h>
typedef uint8_t  sgl_u8;
typedef uint16_t sgl_u16;
typedef uint32_t sgl_u32;
typedef uint64_t sgl_u64;
#endif

/* Board / loader identity matching efi/probe.c. */
#ifdef SGL_MAHUA
#define SGL_AB_TAG   L"SGL12"
#define SGL_AB_MODEL L"Yoga 83QR / Mahua 12-core"
#else
#define SGL_AB_TAG   L"SGL11"
#define SGL_AB_MODEL L"Yoga 83QR"
#endif

/* Visual GOP stripe RGB triplets matching efi/probe.c. */
#define SGL_STRIPE_BLUE_R   20
#define SGL_STRIPE_BLUE_G   110
#define SGL_STRIPE_BLUE_B   255

#define SGL_STRIPE_AMBER_R  255
#define SGL_STRIPE_AMBER_G  170
#define SGL_STRIPE_AMBER_B  0

#define SGL_STRIPE_GREEN_R  0
#define SGL_STRIPE_GREEN_G  220
#define SGL_STRIPE_GREEN_B  90

#define SGL_STRIPE_RED_R    255
#define SGL_STRIPE_RED_G    30
#define SGL_STRIPE_RED_B    30

#define SGL_STRIPE_RECOV_R  0
#define SGL_STRIPE_RECOV_G  190
#define SGL_STRIPE_RECOV_B  220

/* Payload header signatures checked before LoadImage (matching efi/probe.c). */
#define SGL_MAGIC_DTB_0     0xd0U
#define SGL_MAGIC_DTB_1     0x0dU
#define SGL_MAGIC_DTB_2     0xfeU
#define SGL_MAGIC_DTB_3     0xedU

#define SGL_MAGIC_INITRD_0  0x1fU
#define SGL_MAGIC_INITRD_1  0x8bU
#define SGL_MAGIC_INITRD_2  0x08U

#define SGL_MAGIC_KERNEL_0  'M'
#define SGL_MAGIC_KERNEL_1  'Z'

/* Strict uppercase 8.3 ESP paths (ASCII for host tools / Python parity). */
#define SGL_ASCII_PATH_STATE_BIN      "/SGL/ABSTATE.BIN"
#define SGL_ASCII_PATH_BOOT_CFG       "/SGL/BOOT.CFG"

#define SGL_ASCII_PATH_SLOTA_DIR      "/SGL/A"
#define SGL_ASCII_PATH_SLOTA_KERNEL   "/SGL/A/SGL.EFI"
#define SGL_ASCII_PATH_SLOTA_DTB      "/SGL/A/YOGA.DTB"
#define SGL_ASCII_PATH_SLOTA_INITRD   "/SGL/A/INITRD.GZ"

#define SGL_ASCII_PATH_SLOTB_DIR      "/SGL/B"
#define SGL_ASCII_PATH_SLOTB_KERNEL   "/SGL/B/SGL.EFI"
#define SGL_ASCII_PATH_SLOTB_DTB      "/SGL/B/YOGA.DTB"
#define SGL_ASCII_PATH_SLOTB_INITRD   "/SGL/B/INITRD.GZ"

#define SGL_ASCII_PATH_RECOV_DIR      "/SGL/RECOV"
#define SGL_ASCII_PATH_RECOV_KERNEL   "/SGL/RECOV/SGL.EFI"
#define SGL_ASCII_PATH_RECOV_DTB      "/SGL/RECOV/YOGA.DTB"
#define SGL_ASCII_PATH_RECOV_INITRD   "/SGL/RECOV/INITRD.GZ"

#define SGL_ASCII_PATH_LEGACY_KERNEL  "/SGL.EFI"
#define SGL_ASCII_PATH_LEGACY_DTB     "/YOGA.DTB"
#define SGL_ASCII_PATH_LEGACY_INITRD  "/INITRD.GZ"

#define SGL_ASCII_PATH_SGL_LOADER     "/EFI/SGL83QR/BOOTAA64.EFI"
#define SGL_ASCII_PATH_FALLBACK_EFI   "/EFI/BOOT/BOOTAA64.EFI"
#define SGL_ASCII_PATH_WIN_BOOTMGR    "/EFI/Microsoft/Boot/bootmgfw.efi"

#if SGL_AB_EFI
/* Wide UTF-16LE paths for GNU-EFI (-fshort-wchar). */
#define SGL_WPATH_STATE_BIN           L"\\SGL\\ABSTATE.BIN"
#define SGL_WPATH_BOOT_CFG            L"\\SGL\\BOOT.CFG"

#define SGL_WPATH_SLOTA_DIR           L"\\SGL\\A"
#define SGL_WPATH_SLOTA_KERNEL        L"\\SGL\\A\\SGL.EFI"
#define SGL_WPATH_SLOTA_DTB           L"\\SGL\\A\\YOGA.DTB"
#define SGL_WPATH_SLOTA_INITRD        L"\\SGL\\A\\INITRD.GZ"

#define SGL_WPATH_SLOTB_DIR           L"\\SGL\\B"
#define SGL_WPATH_SLOTB_KERNEL        L"\\SGL\\B\\SGL.EFI"
#define SGL_WPATH_SLOTB_DTB           L"\\SGL\\B\\YOGA.DTB"
#define SGL_WPATH_SLOTB_INITRD        L"\\SGL\\B\\INITRD.GZ"

#define SGL_WPATH_RECOV_DIR           L"\\SGL\\RECOV"
#define SGL_WPATH_RECOV_KERNEL        L"\\SGL\\RECOV\\SGL.EFI"
#define SGL_WPATH_RECOV_DTB           L"\\SGL\\RECOV\\YOGA.DTB"
#define SGL_WPATH_RECOV_INITRD        L"\\SGL\\RECOV\\INITRD.GZ"

#define SGL_WPATH_LEGACY_KERNEL       L"\\SGL.EFI"
#define SGL_WPATH_LEGACY_DTB          L"\\YOGA.DTB"
#define SGL_WPATH_LEGACY_INITRD       L"\\INITRD.GZ"

#define SGL_WPATH_SGL_LOADER          L"\\EFI\\SGL83QR\\BOOTAA64.EFI"
#define SGL_WPATH_FALLBACK_EFI        L"\\EFI\\BOOT\\BOOTAA64.EFI"
#define SGL_WPATH_WIN_BOOTMGR         L"\\EFI\\Microsoft\\Boot\\bootmgfw.efi"

typedef struct {
    const CHAR16 *label;
    const CHAR16 *kernel;
    const CHAR16 *dtb;
    const CHAR16 *initrd;
} sgl_ab_slot_paths_t;
#endif /* SGL_AB_EFI */

/* Slot identifiers and metadata bounds. */
#define SGL_SLOT_A              0U
#define SGL_SLOT_B              1U
#define SGL_SLOT_RECOVERY       2U
#define SGL_SLOT_AB_COUNT       2U
#define SGL_SLOT_COUNT          3U
#define SGL_SLOT_NONE           0xFFU

#define SGL_MODE_NORMAL         0U
#define SGL_MODE_RECOVERY       1U
#define SGL_MODE_MENU           2U

/* State record format constants ("SGLA" little-endian = 0x414C4753). */
#define SGL_AB_MAGIC            0x414C4753U
#define SGL_AB_STATE_VERSION    1U
#define SGL_AB_SECTOR_SIZE      512U
#define SGL_AB_CRC_LEN          508U

#define SGL_AB_MAX_PRIORITY     15U
#define SGL_AB_MAX_TRIES        7U
#define SGL_AB_DEFAULT_TRIES    3U
#define SGL_AB_DEFAULT_MENU_SEC 3U

/* QCOM_WDT (qcom,apss-wdt-glymur, 20-bit counter @ 32 kHz sleep_clk) caps
 * hardware reset bite timeout at 0xFFFFF / 32000 = 32 seconds. */
#define SGL_QCOM_WDT_MAX_SEC    32U
#define SGL_AB_DEFAULT_WDT_SEC  30U

/* State policy flags. */
#define SGL_AB_FLAG_MENU_ENABLED   (1U << 0)
#define SGL_AB_FLAG_RECOV_FALLBACK (1U << 1)
#define SGL_AB_FLAG_WDT_REQUIRED   (1U << 2)
#define SGL_AB_FLAG_CHAINLOAD_WIN  (1U << 3)

typedef struct __attribute__((packed)) {
    sgl_u8  priority;        /* 0 = unbootable, 1..15 = selection weight */
    sgl_u8  tries_remaining; /* Trial boots left when successful == 0 (0..7) */
    sgl_u8  successful;      /* 1 = confirmed healthy by host/boot-guard */
    sgl_u8  boot_attempts;   /* Saturating counter of boot attempts (0..255) */
    sgl_u32 last_error;      /* Last EFI_STATUS (low 32 bits) on load failure */
    sgl_u8  hash_prefix[8];  /* Optional first 8 bytes of SGL.EFI SHA-256 */
} sgl_ab_slot_info_t;

typedef struct __attribute__((packed)) {
    sgl_u32 magic;                     /* SGL_AB_MAGIC ('S','G','L','A') */
    sgl_u16 version;                   /* SGL_AB_STATE_VERSION (1) */
    sgl_u16 struct_size;               /* SGL_AB_SECTOR_SIZE (512) */
    sgl_u32 seq;                       /* Monotonic state update sequence */
    sgl_u8  active_slot;               /* Preferred slot (0=A, 1=B, 2=RECOV) */
    sgl_u8  last_boot_slot;            /* Slot most recently handed to Linux */
    sgl_u8  oneshot_slot;              /* Next-boot override, or SGL_SLOT_NONE */
    sgl_u8  boot_mode;                 /* SGL_MODE_* */
    sgl_ab_slot_info_t slots[SGL_SLOT_COUNT];
    sgl_u16 wdt_timeout_sec;           /* QCOM_WDT timeout (<= 32 s) */
    sgl_u16 menu_timeout_sec;          /* UEFI menu wait in seconds (0 = skip) */
    sgl_u32 flags;                     /* SGL_AB_FLAG_* bitmask */
    sgl_u32 rollback_count;            /* Cumulative automatic rollbacks */
    sgl_u8  reserved[432];             /* Zero-filled padding to 508 bytes */
    sgl_u32 crc32;                     /* IEEE 802.3 CRC-32 over bytes 0..507 */
} sgl_ab_state_t;

_Static_assert(sizeof(sgl_ab_slot_info_t) == 16,
               "sgl_ab_slot_info_t must be 16 bytes");
_Static_assert(sizeof(sgl_ab_state_t) == SGL_AB_SECTOR_SIZE,
               "sgl_ab_state_t must fit a single 512-byte sector");
_Static_assert(offsetof(sgl_ab_state_t, crc32) == SGL_AB_CRC_LEN,
               "crc32 must occupy the final 4 bytes of the 512-byte sector");

#if SGL_AB_EFI
static inline const sgl_ab_slot_paths_t *sgl_ab_slot_paths(sgl_u8 slot)
{
    static const sgl_ab_slot_paths_t table[SGL_SLOT_COUNT] = {
        { L"SLOT A",   SGL_WPATH_SLOTA_KERNEL, SGL_WPATH_SLOTA_DTB, SGL_WPATH_SLOTA_INITRD },
        { L"SLOT B",   SGL_WPATH_SLOTB_KERNEL, SGL_WPATH_SLOTB_DTB, SGL_WPATH_SLOTB_INITRD },
        { L"RECOVERY", SGL_WPATH_RECOV_KERNEL, SGL_WPATH_RECOV_DTB, SGL_WPATH_RECOV_INITRD },
    };
    if (slot >= SGL_SLOT_COUNT)
        return NULL;
    return &table[slot];
}
#endif

/* Freestanding IEEE 802.3 CRC-32 (matches Python zlib.crc32). */
static inline sgl_u32 sgl_ab_crc32(const void *data, sgl_u32 len)
{
    const sgl_u8 *p = (const sgl_u8 *)data;
    sgl_u32 crc = 0xFFFFFFFFU;

    for (sgl_u32 i = 0; i < len; i++) {
        crc ^= (sgl_u32)p[i];
        for (sgl_u32 bit = 0; bit < 8; bit++) {
            sgl_u32 mask = (sgl_u32)-(sgl_u32)(crc & 1U);
            crc = (crc >> 1) ^ (0xEDB88320U & mask);
        }
    }
    return ~crc;
}

static inline void sgl_ab_zero(void *dst, sgl_u32 len)
{
    sgl_u8 *p = (sgl_u8 *)dst;
    for (sgl_u32 i = 0; i < len; i++)
        p[i] = 0;
}

static inline void sgl_ab_seal(sgl_ab_state_t *st)
{
    st->crc32 = sgl_ab_crc32(st, SGL_AB_CRC_LEN);
}

static inline void sgl_ab_init_default(sgl_ab_state_t *st)
{
    sgl_ab_zero(st, sizeof(*st));
    st->magic = SGL_AB_MAGIC;
    st->version = SGL_AB_STATE_VERSION;
    st->struct_size = SGL_AB_SECTOR_SIZE;
    st->seq = 1U;
    st->active_slot = SGL_SLOT_A;
    st->last_boot_slot = SGL_SLOT_NONE;
    st->oneshot_slot = SGL_SLOT_NONE;
    st->boot_mode = SGL_MODE_NORMAL;

    st->slots[SGL_SLOT_A].priority = SGL_AB_MAX_PRIORITY;
    st->slots[SGL_SLOT_A].successful = 1U;

    st->slots[SGL_SLOT_RECOVERY].priority = 1U;
    st->slots[SGL_SLOT_RECOVERY].successful = 1U;

    st->wdt_timeout_sec = SGL_AB_DEFAULT_WDT_SEC;
    st->menu_timeout_sec = SGL_AB_DEFAULT_MENU_SEC;
    st->flags = SGL_AB_FLAG_MENU_ENABLED | SGL_AB_FLAG_RECOV_FALLBACK |
                SGL_AB_FLAG_WDT_REQUIRED;
    sgl_ab_seal(st);
}

static inline int sgl_ab_validate(const sgl_ab_state_t *st)
{
    if (!st)
        return 0;
    if (st->magic != SGL_AB_MAGIC ||
        st->version != SGL_AB_STATE_VERSION ||
        st->struct_size != SGL_AB_SECTOR_SIZE)
        return 0;
    if (st->active_slot >= SGL_SLOT_COUNT)
        return 0;
    if (st->last_boot_slot >= SGL_SLOT_COUNT && st->last_boot_slot != SGL_SLOT_NONE)
        return 0;
    if (st->oneshot_slot >= SGL_SLOT_COUNT && st->oneshot_slot != SGL_SLOT_NONE)
        return 0;
    if (st->boot_mode > SGL_MODE_MENU)
        return 0;
    if (st->wdt_timeout_sec == 0U || st->wdt_timeout_sec > SGL_QCOM_WDT_MAX_SEC)
        return 0;

    for (sgl_u32 i = 0; i < SGL_SLOT_COUNT; i++) {
        if (st->slots[i].priority > SGL_AB_MAX_PRIORITY ||
            st->slots[i].tries_remaining > SGL_AB_MAX_TRIES ||
            st->slots[i].successful > 1U)
            return 0;
    }

    return st->crc32 == sgl_ab_crc32(st, SGL_AB_CRC_LEN);
}

static inline int sgl_ab_slot_is_bootable(const sgl_ab_slot_info_t *slot)
{
    if (!slot || slot->priority == 0U)
        return 0;
    return (slot->successful != 0U) || (slot->tries_remaining > 0U);
}

static inline sgl_u8 sgl_ab_select_slot(const sgl_ab_state_t *st)
{
    if (!st)
        return SGL_SLOT_RECOVERY;
    if (st->oneshot_slot < SGL_SLOT_COUNT)
        return st->oneshot_slot;
    if (st->boot_mode == SGL_MODE_RECOVERY)
        return SGL_SLOT_RECOVERY;

    int a_ok = sgl_ab_slot_is_bootable(&st->slots[SGL_SLOT_A]);
    int b_ok = sgl_ab_slot_is_bootable(&st->slots[SGL_SLOT_B]);

    if (a_ok && b_ok) {
        if (st->slots[SGL_SLOT_B].priority > st->slots[SGL_SLOT_A].priority)
            return SGL_SLOT_B;
        if (st->slots[SGL_SLOT_A].priority > st->slots[SGL_SLOT_B].priority)
            return SGL_SLOT_A;
        return (st->active_slot == SGL_SLOT_B) ? SGL_SLOT_B : SGL_SLOT_A;
    }
    if (a_ok)
        return SGL_SLOT_A;
    if (b_ok)
        return SGL_SLOT_B;
    return SGL_SLOT_RECOVERY;
}

/* Pre-boot atomic decrement contract:
 * Must be committed to \SGL\ABSTATE.BIN BEFORE BS->StartImage() transfers
 * control to Linux, because a crashed or watchdog-reset kernel never returns
 * to UEFI. If an unconfirmed trial slot exhausted its tries on the prior boot,
 * selecting a healthy fallback slot increments rollback_count. */
static inline int sgl_ab_begin_boot(sgl_ab_state_t *st, sgl_u8 slot)
{
    if (!st || slot >= SGL_SLOT_COUNT)
        return -1;

    if (slot < SGL_SLOT_AB_COUNT &&
        st->slots[slot].successful == 0U &&
        st->slots[slot].tries_remaining == 0U &&
        st->oneshot_slot != slot)
        return -1;

    if (st->last_boot_slot < SGL_SLOT_AB_COUNT &&
        st->last_boot_slot != slot &&
        !sgl_ab_slot_is_bootable(&st->slots[st->last_boot_slot])) {
        st->rollback_count++;
        if (slot < SGL_SLOT_AB_COUNT)
            st->active_slot = slot;
    }

    if (st->oneshot_slot == slot)
        st->oneshot_slot = SGL_SLOT_NONE;
    if (st->boot_mode == SGL_MODE_RECOVERY && slot != SGL_SLOT_RECOVERY)
        st->boot_mode = SGL_MODE_NORMAL;

    st->last_boot_slot = slot;
    st->seq++;

    if (st->slots[slot].boot_attempts < 255U)
        st->slots[slot].boot_attempts++;

    if (slot < SGL_SLOT_AB_COUNT &&
        st->slots[slot].successful == 0U &&
        st->slots[slot].tries_remaining > 0U)
        st->slots[slot].tries_remaining--;

    sgl_ab_seal(st);
    return 0;
}

/* Called by efi/ab-loader.c if payload header checks or LoadImage() fail
 * prior to StartImage(), disabling the unconfirmed slot immediately. */
static inline void sgl_ab_record_load_error(sgl_ab_state_t *st, sgl_u8 slot, sgl_u32 err)
{
    if (!st || slot >= SGL_SLOT_COUNT)
        return;

    st->slots[slot].last_error = err;
    if (slot < SGL_SLOT_AB_COUNT && st->slots[slot].successful == 0U)
        st->slots[slot].tries_remaining = 0U;
    st->seq++;
    sgl_ab_seal(st);
}

/* Called by host/boot-guard/ after Linux health checks pass and before
 * disarming QCOM_WDT, promoting last_boot_slot to confirmed-good. */
static inline int sgl_ab_confirm_boot(sgl_ab_state_t *st)
{
    if (!st)
        return -1;
    sgl_u8 slot = st->last_boot_slot;
    if (slot == SGL_SLOT_RECOVERY)
        return 1;
    if (slot >= SGL_SLOT_AB_COUNT)
        return -1;

    sgl_u8 other = (slot == SGL_SLOT_A) ? SGL_SLOT_B : SGL_SLOT_A;
    if (st->slots[slot].priority == 0U)
        st->slots[slot].priority = SGL_AB_MAX_PRIORITY;
    if (st->slots[other].priority >= st->slots[slot].priority) {
        if (st->slots[slot].priority <= 1U)
            st->slots[slot].priority = SGL_AB_MAX_PRIORITY;
        st->slots[other].priority = (st->slots[slot].priority > 10U)
            ? 10U
            : (sgl_u8)(st->slots[slot].priority - 1U);
    }

    st->slots[slot].successful = 1U;
    st->slots[slot].tries_remaining = 0U;
    st->slots[slot].last_error = 0U;
    st->active_slot = slot;
    st->boot_mode = SGL_MODE_NORMAL;
    st->seq++;
    sgl_ab_seal(st);
    return 0;
}

/* Stage a candidate slot for trial boot with a bounded try budget. */
static inline int sgl_ab_stage_slot(sgl_ab_state_t *st, sgl_u8 slot,
                                    sgl_u8 priority, sgl_u8 tries)
{
    if (!st || slot >= SGL_SLOT_AB_COUNT ||
        priority == 0U || priority > SGL_AB_MAX_PRIORITY ||
        tries == 0U || tries > SGL_AB_MAX_TRIES)
        return -1;

    sgl_u8 other = (slot == SGL_SLOT_A) ? SGL_SLOT_B : SGL_SLOT_A;
    if (sgl_ab_slot_is_bootable(&st->slots[other]) &&
        st->slots[other].priority >= priority) {
        if (priority <= 1U)
            return -1;
        st->slots[other].priority = (priority > 10U)
            ? 10U
            : (sgl_u8)(priority - 1U);
    }

    st->slots[slot].priority = priority;
    st->slots[slot].tries_remaining = tries;
    st->slots[slot].successful = 0U;
    st->slots[slot].boot_attempts = 0U;
    st->slots[slot].last_error = 0U;
    st->oneshot_slot = SGL_SLOT_NONE;
    st->boot_mode = SGL_MODE_NORMAL;
    st->seq++;
    sgl_ab_seal(st);
    return 0;
}

#endif /* SGL_AB_BOOT_H */
