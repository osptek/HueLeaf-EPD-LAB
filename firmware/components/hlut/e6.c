#include "hlut_e6.h"

/* Load the controller's existing factory settings at boot. This path never
 * programs OTP and never transmits a host LUT. */
enum { IDLE_MS = 60000, ASSERT_MS = 100, CLEANUP_MS = 2000, BURST = 1024 };

static bool reset(const hlut_e6_io *p, unsigned timeout_ms)
{
    for (unsigned i = 0; i < 2; ++i) {
        if (!p->set_reset(p->ctx, false)) return false;
        p->delay_ms(p->ctx, 20);
        if (!p->set_reset(p->ctx, true)) return false;
        p->delay_ms(p->ctx, 10);
    }
    if (!p->wait(p->ctx, false, timeout_ms)) return false;
    p->delay_ms(p->ctx, 10);
    return true;
}

static bool command(const hlut_e6_io *p, uint8_t opcode)
{
    return p->write(p->ctx, false, &opcode, 1);
}

static bool parameter(const hlut_e6_io *p, uint8_t opcode, uint8_t value)
{
    return command(p, opcode) && p->write(p->ctx, true, &value, 1);
}

static bool native_init(const hlut_e6_io *p)
{
    return reset(p, IDLE_MS) &&
           parameter(p, 0xff, 0xa5) &&
           parameter(p, 0xae, 0x10) &&
           parameter(p, 0x31, 0x1c) &&
           parameter(p, 0xff, 0xe3) &&
           parameter(p, 0xe9, 0x01) &&
           p->wait(p->ctx, false, IDLE_MS);
}

/* PON, DRF and POF require a measured assertion AND a release. */
static bool cycle(const hlut_e6_io *p, uint8_t opcode, unsigned release_ms)
{
    if (opcode == 0x04) {
        if (!command(p, opcode)) return false;
    } else if (!parameter(p, opcode, 0)) {
        return false;
    }
    return p->wait(p->ctx, true, ASSERT_MS) &&
           p->wait(p->ctx, false, release_ms);
}

static bool quiesce(const hlut_e6_io *p, bool recovery)
{
    if (!p->wait(p->ctx, false, CLEANUP_MS)) {
        if (!recovery || !reset(p, CLEANUP_MS)) return false;
    }
    return cycle(p, 0x02, recovery ? CLEANUP_MS : IDLE_MS);
}

hlut_status hlut_e6_show_native(hlut_guard *g, const hlut_e6_io *p,
                               const uint8_t *frame, size_t size, uint32_t check)
{
    if (!g || !p || !p->preflight || !p->authorize || !p->cancelled_or_disconnected ||
        !p->set_reset || !p->write || !p->wait || !p->delay_ms)
        return HLUT_ARGUMENT;
    if (g->power_unknown) return HLUT_POWER_UNKNOWN;
    if (g->busy) return HLUT_REJECTED;
    if (hlut_check_image(2, frame, size) != HLUT_OK) return HLUT_IMAGE;
    if (hlut_fnv(frame, size) != check) return HLUT_CHECKSUM;

    g->busy = true;
    hlut_status rc = HLUT_REJECTED;
    if (!p->preflight(p->ctx) || !p->authorize(p->ctx, frame, size)) goto finish;
    if (p->cancelled_or_disconnected(p->ctx)) {
        rc = HLUT_CANCELLED;
        goto finish;
    }
    if (hlut_fnv(frame, size) != check) {
        rc = HLUT_CHECKSUM;
        goto finish;
    }
    rc = HLUT_DRIVER;
    if (!native_init(p) || !p->wait(p->ctx, false, IDLE_MS) || !command(p, 0x10))
        goto finish;
    for (size_t sent = 0; sent < size;) {
        size_t n = size - sent;
        if (n > BURST) n = BURST;
        if (!p->write(p->ctx, true, frame + sent, n)) goto finish;
        sent += n;
    }
    if (p->cancelled_or_disconnected(p->ctx)) {
        rc = HLUT_CANCELLED;
        goto finish;
    }
    if (!p->wait(p->ctx, false, IDLE_MS)) goto finish;

    /* Even an unacknowledged PON can have changed the analogue power state.
     * Do not abandon a refresh once issued. A failed POF latches uncertainty. */
    g->power_unknown = true;
    if (cycle(p, 0x04, IDLE_MS)) {
        p->delay_ms(p->ctx, 10);
        if (p->cancelled_or_disconnected(p->ctx)) rc = HLUT_CANCELLED;
        else if (p->wait(p->ctx, false, IDLE_MS) && cycle(p, 0x12, IDLE_MS))
            rc = HLUT_OK;
    }
    if (rc != HLUT_OK || !quiesce(p, false)) {
        if (rc == HLUT_OK) rc = HLUT_DRIVER;
        if (!quiesce(p, true)) {
            rc = HLUT_POWER_UNKNOWN;
            goto finish;
        }
    }
    g->power_unknown = false;
    p->delay_ms(p->ctx, 20);
    if (!p->wait(p->ctx, false, CLEANUP_MS) || !parameter(p, 0x07, 0xa5))
        rc = HLUT_DRIVER;
    else
        p->delay_ms(p->ctx, 100);
finish:
    g->busy = false;
    return rc;
}
