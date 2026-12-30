/* SPDX-License-Identifier: MIT */
/* Single task owner. The only source of custom levels is a validated DW bank.
 * Full-screen white preparation and format 2 use the panel's native settings. */
#include "panel_hal.h"

enum {
    TABLE_BYTES = 799, ROW_BYTES = 88, GROUP_BYTES = 11,
    BANK_BYTES = 1 + HLUT_UNITS * HLUT_SLOTS,
    MAX_JOB_SCANS = HLUT_SCANS * HLUT_SEGMENTS,
    ASSERT_US = 100000, READY_US = 2000000, NATIVE_US = 60000000
};
_Static_assert((unsigned)PANEL_BURST >= TABLE_BYTES, "DMA workspace too small");
_Static_assert(7 + ROW_BYTES * (1 + HLUT_SLOTS) == TABLE_BYTES, "invalid table shape");
_Static_assert(ROW_BYTES == GROUP_BYTES * (HLUT_PHASES / 4), "phase capacity mismatch");

static struct {
    bool initialized, attempted, running, armed, powered, unknown, awake;
    ce_poll poll;
    hlut_status pending;
    uint64_t setup_limit;
    unsigned pll, segments, next, completed, bank_id;
    int ram_hz;
    hlut_program plan;
    uint8_t previous[BANK_BYTES];
} panel;

/* Drain USB in bounded nonblocking pieces while the panel is busy. Latch
 * cancellation but never break an in-flight command or skip power-down. */
static void pump(void)
{
    if (panel.pending != HLUT_OK) return;
    if (!ce_board_ok()) panel.pending = HLUT_DRIVER;
    else if (!ce_connected() || panel.poll()) panel.pending = HLUT_CANCELLED;
    else if (panel.setup_limit && ce_now_us() >= panel.setup_limit)
        panel.pending = HLUT_TIME;
}

static bool ready(unsigned us)
{
    uint64_t end = ce_now_us() + us;
    while (hal_low()) {
        if (ce_now_us() >= end) return false;
        ce_service();
        hal_wait(2000);
    }
    return !hal_faulted();
}

static bool reset_panel(void)
{
    for (unsigned j = 0; j < 2; ++j) {
        if (!hal_reset(false)) return false;
        hal_wait(20000);
        if (!hal_reset(true)) return false;
        hal_wait(10000);
    }
    if (!ready(READY_US)) return false;
    hal_wait(10000);
    return true;
}

static bool command(uint8_t op)
{
    return !hal_low() && !hal_faulted() && hal_tx(false, &op, 1, PANEL_IDLE_HZ);
}

static bool setting(uint8_t op, uint8_t arg)
{
    return command(op) && hal_tx(true, &arg, 1, PANEL_IDLE_HZ);
}

static bool wake(void)
{
    panel.awake = true;
    return reset_panel() && setting(0xff, 0xa5) && setting(0xae, 0x10) &&
           setting(0x31, 0x1c) && setting(0xff, 0xe3) && setting(0xe9, 0x01) &&
           ready(READY_US);
}

/* Capture both low and high edges by interrupt. No inferred completion from
 * a quiet pin, scheduler delay or an elapsed software timeout. */
static bool pulse(uint8_t opcode, unsigned units, uint32_t *duration)
{
    if (hal_faulted() || hal_low()) return false;
    const uint32_t minimum = units ? units * 7500u : 1u;
    const uint32_t maximum = units ? units * 16500u + 50000u :
                             opcode == 0x12 ? NATIVE_US : READY_US;
    edges.armed = false;
    edges.asserted = edges.released = 0;
    edges.low_us = edges.high_us = 0;
    uint64_t start = ce_now_us();
    edges.armed = true;
    /* A transport error while sending PON leaves the analogue state uncertain. */
    if (opcode == 0x04) panel.powered = true;
    bool sent = opcode == 0x04 ? command(opcode) : setting(opcode, 0);
    if (sent) {
        while (!edges.asserted && ce_now_us() - start < ASSERT_US) {
            pump();
            hal_wait(50);
        }
        while (edges.asserted && !edges.released &&
               ce_now_us() - start < (uint64_t)ASSERT_US + maximum) {
            pump();
            if (!units || ce_now_us() - start >= 80000u) {
                ce_service();
                hal_wait(2000);
            } else {
                /* Yield some CPU for long motion sequences while preserving
                 * most of the BUSY interval for the next USB segment. */
                hal_wait(80);
            }
        }
    }
    edges.armed = false;
    uint32_t width = edges.high_us - edges.low_us;
    if (!sent || edges.asserted != 1 || edges.released != 1 || hal_low() ||
        edges.low_us - (uint32_t)start > ASSERT_US ||
        width < minimum || width > maximum) return false;
    if (duration) *duration = width;
    if (opcode == 0x02) panel.powered = false;
    return true;
}

/* Called even after failed setup or a cancelled transfer. A reset alone is
 * never evidence of POF. Reconnecting USB cannot clear an uncertain state. */
static hlut_status shut_down(unsigned settle_us)
{
    if (panel.unknown) return HLUT_POWER_UNKNOWN;
    panel.setup_limit = 0;
    bool fault = false;
    if (panel.powered) {
        if (!ready(READY_US) || !pulse(0x02, 0, NULL)) {
            fault = true;
            if (hal_faulted() || (hal_low() && !reset_panel()) ||
                !pulse(0x02, 0, NULL)) {
                panel.unknown = true;
                return HLUT_POWER_UNKNOWN;
            }
        }
        /* Keep the watchdog/PMU service alive through the settling interval. */
        uint64_t until = ce_now_us() + settle_us;
        while (ce_now_us() < until) {
            ce_service();
            hal_wait(2000);
        }
    }
    if (panel.awake) {
        if (!ready(READY_US) || !setting(0x07, 0xa5)) fault = true;
        else hal_wait(100000);
        panel.awake = false;
    }
    return fault ? HLUT_DRIVER : HLUT_OK;
}

static hlut_status native_frame(const uint8_t *image)
{
    if (!wake() || !command(0x10)) return HLUT_DRIVER;
    /* Code 1 is the native white image index. No white waveform is stored. */
    if (!image) memset(dma, 0x11, sizeof dma);
    for (unsigned at = 0; at < HLUT_PIXELS / 2u; at += PANEL_BURST) {
        pump();
        if (panel.pending != HLUT_OK) return panel.pending;
        if (!hal_tx(true, image ? image + at : dma, PANEL_BURST, PANEL_IDLE_HZ))
            return HLUT_DRIVER;
    }
    pump();
    if (panel.pending != HLUT_OK) return panel.pending;
    if (!ready(READY_US) || !pulse(0x04, 0, NULL)) return HLUT_DRIVER;
    hal_wait(10000);
    pump();
    if (panel.pending != HLUT_OK) return panel.pending;
    if (!ready(READY_US) || !pulse(0x12, 0, NULL)) return HLUT_DRIVER;
    return panel.pending;
}

/* The controller stores complemented timing fields with permuted bit lines.
 * This function encodes a single field, not a bank of preset values. */
static uint8_t wire_field(unsigned x)
{
    unsigned v = ((x & 1u) << 4) | ((x & 2u) << 6) | ((x & 4u) << 4) |
                 ((x & 8u) >> 2) | ((x & 16u) >> 4) | ((x & 32u) >> 2) |
                 ((x & 64u) >> 4) | ((x & 128u) >> 2);
    return (uint8_t)~v;
}

static bool encode_slot(uint8_t *dst, const uint8_t *levels, unsigned units)
{
    unsigned next = 0, used = 0;
    while (next < units) {
        if (used + GROUP_BYTES > ROW_BYTES) return false;
        unsigned level[4] = {0}, width[4] = {0};
        for (unsigned i = 0; i < 4 && next < units; ++i) {
            level[i] = levels[next];
            if (level[i] >= HLUT_SLOTS) return false;
            do {
                ++next;
                ++width[i];
            } while (next < units && levels[next] == level[i]);
        }
        uint8_t *g = dst + used;
        g[0] = wire_field(1);
        g[1] = wire_field((level[0] << 5) | (level[1] << 2));
        g[2] = wire_field((level[2] << 5) | (level[3] << 2));
        g[3] = wire_field(width[0]);
        g[4] = wire_field(width[1]);
        g[5] = wire_field(0);
        g[6] = wire_field(1);
        g[7] = wire_field(width[2]);
        g[8] = wire_field(width[3]);
        g[9] = wire_field(0);
        g[10] = wire_field(width[2] != 0);
        used += GROUP_BYTES;
    }
    return true;
}

static bool make_table(const uint8_t *bank)
{
    unsigned units = *bank++;
    if (!units || units > HLUT_UNITS) return false;
    const uint8_t *hold = bank + HLUT_HOLD * units;
    for (unsigned j = 0; j < units; ++j) if (hold[j]) return false;
    memset(dma, 0, 7);
    memset(dma + 7, 0xff, TABLE_BYTES - 7);
    /* The common row is always the all-zero logical track. */
    if (!encode_slot(dma + 7, hold, units)) return false;
    for (unsigned j = 0; j < HLUT_SLOTS; ++j)
        if (!encode_slot(dma + 7 + (j+1) * ROW_BYTES, bank + j * units, units))
            return false;
    return true;
}

static hlut_status select_bank(unsigned id, const uint8_t *bank)
{
    size_t n = 1u + (unsigned)bank[0] * HLUT_SLOTS;
    if (!bank[0] || n > sizeof panel.previous) return HLUT_BANK;
    /* A transition is defined by the table number, not the logical values.
     * The same number must continue to point at the same immutable content. */
    if (panel.previous[0] && panel.bank_id == id)
        return !memcmp(bank, panel.previous, n) ? HLUT_OK :
               panel.segments > 1 ? HLUT_STREAM : HLUT_BANK;
    if (panel.segments > 1) return HLUT_STREAM;
    if (panel.previous[0]) {
        hal_wait(20000);
        if (hal_low()) return HLUT_DRIVER;
        pump();
        if (panel.pending != HLUT_OK) return panel.pending;
    }
    if (!make_table(bank)) return HLUT_TRACK;
    const uint8_t psr[2] = {0x0f, 0xa9};
    if (!ready(READY_US) || !command(0x00) || !hal_tx(true, psr, sizeof psr, PANEL_IDLE_HZ) ||
        !command(0x20) || !hal_tx(true, dma, TABLE_BYTES, PANEL_IDLE_HZ)) return HLUT_DRIVER;
    hal_wait(10000);
    memcpy(panel.previous, bank, n);
    panel.bank_id = id;
    return HLUT_OK;
}

static bool pack_line(void *ctx, unsigned row, const uint8_t *slots)
{
    (void)ctx;
    uint8_t *dst = dma + (row % 16u) * (HLUT_SIDE / 2u);
    for (unsigned x = 0; x < HLUT_SIDE; x += 2)
        *dst++ = (uint8_t)((slots[x] << 4) | slots[x+1]);
    return row % 16u != 15u || hal_tx(true, dma, PANEL_BURST, panel.ram_hz);
}

static hlut_status enter(ce_poll poll)
{
    if (!panel.initialized || !poll) return HLUT_ARGUMENT;
    if (panel.unknown || hal_faulted()) return HLUT_POWER_UNKNOWN;
    if (panel.running || panel.powered || panel.awake || !ce_board_ok()) return HLUT_REJECTED;
    panel.running = true;
    panel.armed = false;
    panel.poll = poll;
    panel.pending = HLUT_OK;
    panel.segments = panel.next = panel.completed = 0;
    panel.previous[0] = 0;
    panel.setup_limit = ce_now_us() + UINT64_C(77000000);
    pump();
    return panel.pending;
}

bool ce_panel_init(void)
{
    if (!panel.attempted) {
        panel.attempted = true;
        panel.initialized = ce_board_ok() && hal_init();
    }
    return panel.initialized && !panel.unknown && !hal_faulted();
}

bool ce_panel_idle(void)
{
    return panel.initialized && !panel.running && !panel.powered &&
           !panel.awake && !panel.unknown && !hal_faulted();
}

hlut_status ce_panel_image(const uint8_t *data, size_t n, uint32_t fnv, ce_poll poll)
{
    if (!data || hlut_check_image(2, data, n) != HLUT_OK) return HLUT_IMAGE;
    if (hlut_fnv(data, n) != fnv) return HLUT_CHECKSUM;
    if (panel.running) return HLUT_REJECTED;
    hlut_status rc = enter(poll);
    if (!panel.running) return rc;
    if (rc == HLUT_OK) rc = native_frame(data);
    hlut_status off = shut_down(20000);
    panel.running = false;
    panel.poll = NULL;
    return off == HLUT_OK ? rc : off;
}

hlut_status ce_panel_begin(unsigned pll, unsigned ram_mhz, ce_poll poll)
{
    if ((pll != 4 && pll != 7) || (ram_mhz != 12 && ram_mhz != 24))
        return HLUT_ARGUMENT;
    hlut_status rc = enter(poll);
    if (rc != HLUT_OK) return rc;
    rc = native_frame(NULL);
    uint64_t limit = panel.setup_limit;
    hlut_status off = shut_down(20000);
    if (off != HLUT_OK) return off;
    if (rc != HLUT_OK) return rc;
    panel.setup_limit = limit;
    pump();
    if (panel.pending != HLUT_OK) return panel.pending;
    panel.pll = pll;
    panel.ram_hz = (int)ram_mhz * 1000000;
    if (!wake() || !setting(0x30, 0x04) || !setting(0x41, 1) ||
        !setting(0xe0, 2) || !setting(0xe6, 25) || !ready(READY_US) ||
        !setting(0x30, (uint8_t)pll)) return HLUT_DRIVER;
    pump();
    if (panel.pending != HLUT_OK) return panel.pending;
    if (!ready(READY_US) || !pulse(0x04, 0, NULL)) return HLUT_DRIVER;
    hal_wait(100000);
    pump();
    if (panel.pending != HLUT_OK) return panel.pending;
    panel.setup_limit = 0;
    panel.armed = true;
    return HLUT_OK;
}

static hlut_status scan(const hlut_program *program, unsigned i, hlut_receipt *r)
{
    if (!program || !program->data || !r || !panel.armed ||
        !panel.running || !panel.powered || panel.unknown || hal_faulted())
        return HLUT_REJECTED;
    pump();
    if (panel.pending != HLUT_OK) return panel.pending;
    const uint64_t start = ce_now_us();
    if (!i) {
        if (panel.segments && (panel.next != panel.plan.scans ||
            panel.plan.banks != 1 || panel.pll != 7 || panel.ram_hz != 24000000 ||
            panel.previous[0] > 2)) return HLUT_STREAM;
        if (panel.segments >= HLUT_SEGMENTS) return HLUT_STREAM;
        hlut_status rc = hlut_parse(&panel.plan, program->data, program->size);
        if (rc != HLUT_OK) return rc;
        if (panel.plan.pll != panel.pll || (panel.segments && panel.plan.banks != 1))
            return HLUT_STREAM;
        ++panel.segments;
        panel.next = 0;
    }
    const hlut_program *p = &panel.plan;
    if (program->data != p->data || program->size != p->size || i != panel.next ||
        i >= p->scans || panel.completed >= MAX_JOB_SCANS) return HLUT_ARGUMENT;
    unsigned index = p->data[p->frame[i]];
    if (index >= p->banks) return HLUT_BANK;
    const uint8_t *bank = p->data + p->bank[index];
    hlut_status rc = select_bank(index, bank);
    if (rc != HLUT_OK) return rc;
    pump();
    if (panel.pending != HLUT_OK) return panel.pending;
    if (!ready(50000) || !command(0x10)) return HLUT_DRIVER;
    hal_wait(1000);
    if (!ready(50000)) return HLUT_DRIVER;
    if (hlut_render(p, i, pack_line, NULL) != HLUT_OK) return HLUT_DRIVER;
    pump();
    if (panel.pending != HLUT_OK) return panel.pending;
    uint32_t width = 0;
    if (!pulse(0x12, bank[0], &width)) return HLUT_DRIVER;
    *r = (hlut_receipt){
        .scan = i+1, .elapsed_us = (uint32_t)(ce_now_us() - start),
        .busy_us = width, .assertions = edges.asserted, .releases = edges.released,
        .ended_idle = !hal_low()
    };
    if (!r->ended_idle || r->busy_us > r->elapsed_us) return HLUT_DRIVER;
    ++panel.next;
    ++panel.completed;
    ce_service();
    return HLUT_OK;
}

hlut_status ce_panel_scan(const hlut_program *program, unsigned local_index, hlut_receipt *r)
{
    if (r) *r = (hlut_receipt){0};
    hlut_status rc = scan(program, local_index, r);
    if (rc != HLUT_OK) panel.armed = false;
    return rc;
}

hlut_status ce_panel_end(void)
{
    if (!panel.running) return ce_panel_idle() ? HLUT_OK :
                             panel.unknown || hal_faulted() ? HLUT_POWER_UNKNOWN : HLUT_REJECTED;
    panel.armed = false;
    hlut_status off = shut_down(1000000);
    panel.running = false;
    panel.poll = NULL;
    return off;
}
