#include "hlut_port.h"

hlut_status hlut_stage(hlut_ticket *t, const uint8_t *src, size_t size,
                       uint32_t check, uint64_t now_ms)
{
    if (!t) return HLUT_ARGUMENT;
    *t = (hlut_ticket){0};
    hlut_program parsed;
    hlut_status rc = hlut_parse(&parsed, src, size);
    if (rc != HLUT_OK) return rc;
    if (check != hlut_fnv(src, size)) return HLUT_CHECKSUM;
    *t = (hlut_ticket){src, size, check, now_ms};
    return HLUT_OK;
}

static bool complete(const hlut_port *p)
{
    return p && p->authorize && p->preflight && p->cancelled_or_disconnected &&
        p->prepare_white && p->bank_guard && p->load_lut && p->scan &&
        p->power_off_and_verify_idle;
}

hlut_status hlut_run(hlut_guard *g, const hlut_port *p, hlut_ticket *t,
                     uint32_t check, unsigned mhz, uint64_t now_ms, unsigned *done)
{
    if (done) *done = 0;
    if (!t) return HLUT_ARGUMENT;
    const hlut_ticket job = *t;
    *t = (hlut_ticket){0};
    if (!g || !done || !complete(p)) return HLUT_ARGUMENT;
    if (g->power_unknown) return HLUT_POWER_UNKNOWN;
    if (g->busy || !job.packet || check != job.fnv ||
        (mhz != 12 && mhz != 24) || now_ms < job.loaded_ms ||
        now_ms - job.loaded_ms >= 60000u) return HLUT_REJECTED;

    hlut_program program;
    hlut_status rc = hlut_parse(&program, job.packet, job.size);
    if (rc != HLUT_OK) return rc;
    if (hlut_fnv(job.packet, job.size) != check) return HLUT_CHECKSUM;
    g->busy = true;
    void *ctx = p->ctx;
    rc = HLUT_REJECTED;
    if (!p->preflight(ctx, &program) || !p->authorize(ctx, &program, mhz))
        goto finish;
    if (p->cancelled_or_disconnected(ctx)) {
        rc = HLUT_CANCELLED;
        goto finish;
    }
    if (hlut_fnv(job.packet, job.size) != check) {
        rc = HLUT_CHECKSUM;
        goto finish;
    }

    /* From this line on there is exactly one path back to the caller.
     * A failed initialization can leave the board powered. */
    rc = HLUT_DRIVER;
    unsigned last = HLUT_BANKS;
    if (!p->prepare_white(ctx, program.pll, mhz)) goto shutdown;
    for (unsigned i = 0; i < program.scans; ++i) {
        if (p->cancelled_or_disconnected(ctx)) {
            rc = HLUT_CANCELLED;
            goto shutdown;
        }
        unsigned bank = job.packet[program.frame[i]];
        if (bank >= program.banks) goto shutdown;
        if (bank != last) {
            const uint8_t *table = job.packet + program.bank[bank];
            if (!p->bank_guard(ctx, last == HLUT_BANKS ? 0u : 20u) ||
                !p->load_lut(ctx, table + 1, table[0])) goto shutdown;
            last = bank;
        }
        if (p->cancelled_or_disconnected(ctx)) {
            rc = HLUT_CANCELLED;
            goto shutdown;
        }
        hlut_receipt receipt = {0};
        unsigned units = job.packet[program.bank[bank]];
        if (!p->scan(ctx, &program, i, &receipt) || receipt.scan != i + 1 ||
            receipt.assertions != 1 || receipt.releases != 1 || !receipt.ended_idle ||
            receipt.busy_us < units * 7500u || receipt.busy_us > units * 16500u + 50000u ||
            receipt.busy_us > receipt.elapsed_us) goto shutdown;
        ++*done;
    }
    rc = HLUT_OK;
shutdown:
    if (!p->power_off_and_verify_idle(ctx)) {
        g->power_unknown = true;
        rc = HLUT_POWER_UNKNOWN;
    }
finish:
    g->busy = false;
    return rc;
}
