/* SPDX-License-Identifier: MIT */
/* A deterministic electrical test double. Include in a host test instead of
 * compiling panel.c. The test supplies ce_now_us() from panel_mock.us, board
 * status, USB and ce_service(). This file never accesses a host serial port. */
#ifndef CE_PANEL_FAKE_H
#define CE_PANEL_FAKE_H

#define CE_PANEL_TEST 1
#include "../main/panel.c"

typedef struct {
    uint64_t us, rising_at, last_lut_us, last_ram_us;
    uint32_t max_gap, command_count, ram_bytes, frame_count, lut_count;
    uint32_t otp, scans, pof, pon, reset_count, sleep_count;
    unsigned errors, bank_units;
    int ram_hz;
    uint8_t command;
    bool low, high_reset, custom, spi_error;
    bool no_busy, double_busy, stuck_busy, pof_stuck, pof_once;
    bool no_ram, no_lut, no_pon, no_sleep;
    bool suppress_reset, force_short;
    uint32_t busy_override;
    uint8_t last_table[TABLE_BYTES];
    uint8_t ram[HLUT_PIXELS / 2];
} panel_mock_t;

static panel_mock_t panel_mock;

static void panel_fake_advance(unsigned us)
{
    panel_mock_t *s = &panel_mock;
    s->us += us;
    if (s->low && s->rising_at && s->us >= s->rising_at) {
        s->low = false;
        panel_edge(false, (uint32_t)s->rising_at);
        s->rising_at = 0;
    }
}

static void panel_fake_pulse(uint32_t width, bool stuck, bool duplicate)
{
    panel_mock_t *s = &panel_mock;
    s->low = true;
    s->rising_at = stuck ? 0 : s->us + width;
    panel_edge(true, (uint32_t)s->us);
    if (duplicate) panel_edge(true, (uint32_t)s->us);
}

static bool hal_init(void)
{
    panel_mock.high_reset = true;
    return true;
}
static bool hal_faulted(void) { return panel_mock.spi_error; }
static bool hal_low(void)
{
    panel_fake_advance(0);
    return panel_mock.low;
}
static void hal_wait(unsigned us) { panel_fake_advance(us); }

static bool hal_reset(bool high)
{
    panel_mock_t *s = &panel_mock;
    ++s->reset_count;
    if (s->suppress_reset) return false;
    s->high_reset = high;
    if (!high) {
        s->custom = false;
        s->low = false;
        s->rising_at = 0;
    }
    return true;
}

static bool hal_tx(bool data, const uint8_t *bytes, size_t n, int hz)
{
    panel_mock_t *s = &panel_mock;
    if (s->spi_error || !bytes || !n || n > PANEL_BURST || s->low ||
        !s->high_reset || (hz != PANEL_IDLE_HZ && hz != 12000000 && hz != 24000000)) {
        ++s->errors;
        return false;
    }
    panel_fake_advance((unsigned)((n * UINT64_C(8000000) + (unsigned)hz - 1u)/(unsigned)hz));
    if (!data) {
        if (hz != PANEL_IDLE_HZ || n != 1) { ++s->errors;return false; }
        ++s->command_count;
        s->command = bytes[0];
        if (s->command == 0x10) s->ram_bytes = 0;
        if (s->command == 0x04) {
            ++s->pon;
            if (s->no_pon) return false;
            panel_fake_pulse(8000, false, false);
        }
        return true;
    }
    if (s->command != 0x10 && hz != PANEL_IDLE_HZ) { ++s->errors;return false; }
    switch (s->command) {
    case 0x10:
        if (s->no_ram) return false;
        if (s->ram_bytes + n > sizeof s->ram) { ++s->errors;return false; }
        memcpy(s->ram + s->ram_bytes, bytes, n);
        s->ram_bytes += (unsigned)n;
        s->ram_hz = hz;
        if (s->ram_bytes == sizeof s->ram) {
            ++s->frame_count;
            s->last_ram_us = s->us;
        }
        break;
    case 0x20:
        if (s->no_lut) return false;
        if (n != TABLE_BYTES) { ++s->errors; return false; }
        s->custom = true;
        s->last_lut_us = s->us;
        ++s->lut_count;
        memcpy(s->last_table,bytes,n);
        break;
    case 0x12:
        if (s->ram_bytes != sizeof s->ram || n != 1 || bytes[0]) { ++s->errors;return false; }
        if (!s->custom) {
            ++s->otp;
            panel_fake_pulse(27600000u, false, false);
        } else {
            ++s->scans;
            if (!s->no_busy) {
                unsigned units = panel.previous[0];
                s->bank_units = units;
                uint32_t width = s->busy_override ? s->busy_override : 12500u * units;
                panel_fake_pulse(s->force_short ? 1u : width, s->stuck_busy, s->double_busy);
            }
        }
        break;
    case 0x02:
        ++s->pof;
        if (s->pof_stuck || s->pof_once) {
            s->pof_once = false;
            return true;
        }
        panel_fake_pulse(85000u, false, false);
        break;
    case 0x07:
        ++s->sleep_count;
        if(s->no_sleep) return false;
        break;
    default: break;
    }
    return true;
}

#endif
