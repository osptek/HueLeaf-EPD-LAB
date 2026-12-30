/* All bus activity terminates here. No external device, board or image. */
#include "hlut_e6.h"
#include <stdio.h>
#include <string.h>

static unsigned checks;
#define CHECK(x) do { \
    ++checks; if (!(x)) { \
        fprintf(stderr, "check failed at %d: %s\n", __LINE__, #x); return 1; \
    } \
} while (0)

typedef enum {
    CLEAN, NOT_APPROVED, BAD_SUPPLY, EARLY_CANCEL, PON_ERROR, PON_NO_EDGE,
    DRF_NO_EDGE, DRF_STUCK, POF_ONCE, POF_STUCK, CANCEL_WHILE_ON, SLEEP_ERROR,
    RAM_ERROR, NO_RELEASE
} fault;

typedef struct {
    fault fault;
    uint8_t commands[40];
    unsigned used, resets, edges, off, asserted, errors, cancels;
    size_t bytes;
    bool high, blocked;
} env;

static bool preflight(void *ctx)
{
    return ((env *)ctx)->fault != BAD_SUPPLY;
}

static bool permit(void *ctx, const uint8_t *image, size_t size)
{
    return ((env *)ctx)->fault != NOT_APPROVED && size == 28800 && image[0] == 0x11;
}

static bool cancel(void *ctx)
{
    env *e = ctx;
    ++e->cancels;
    return e->fault == EARLY_CANCEL || (e->fault == CANCEL_WHILE_ON && e->cancels == 3);
}

static bool reset(void *ctx, bool high)
{
    env *e = ctx;
    if (high == e->high) ++e->errors;
    e->high = high;
    ++e->resets;
    return true;
}

static bool write_bus(void *ctx, bool data, const uint8_t *p, size_t length)
{
    env *e = ctx;
    if (!p || !length || e->blocked || length > 1024) {
        ++e->errors;
        return false;
    }
    if (!data) {
        if (length != 1 || e->used >= sizeof e->commands || p[0] == 0x20) {
            ++e->errors;
            return false;
        }
        e->commands[e->used++] = p[0];
        if (p[0] == 0x02) ++e->off;
        if (p[0] == 0x04 && e->fault == PON_ERROR) return false;
        if (p[0] == 0x07 && e->fault == SLEEP_ERROR) return false;
        return true;
    }
    if (!e->used) { ++e->errors;return false; }
    uint8_t command = e->commands[e->used-1];
    if (command == 0x10) {
        if (e->fault == RAM_ERROR) return false;
        for (size_t i=0; i<length; ++i)
            if (p[i]!=0x11) ++e->errors;
        e->bytes += length;
    } else {
        if (length != 1) ++e->errors;
        switch (command) {
        case 0xff: if (p[0] != (e->used == 1 ? 0xa5 : 0xe3)) ++e->errors; break;
        case 0xae: if (p[0] != 0x10) ++e->errors; break;
        case 0x31: if (p[0] != 0x1c) ++e->errors; break;
        case 0xe9: if (p[0] != 1) ++e->errors; break;
        case 0x12: case 0x02: if (p[0]) ++e->errors; break;
        case 0x07: if (p[0] != 0xa5) ++e->errors; break;
        default: ++e->errors; break;
        }
    }
    return true;
}

static bool wait_busy(void *ctx, bool busy, unsigned ms)
{
    env *e = ctx;
    if (e->blocked) return false;
    uint8_t cmd = e->used ? e->commands[e->used-1] : 0;
    if (busy) {
        if (ms != 100) ++e->errors;
        ++e->asserted;
        if (cmd == 0x04 && e->fault == PON_NO_EDGE) return false;
        if (cmd == 0x12 && e->fault == DRF_NO_EDGE) return false;
        if (cmd == 0x02 && (e->fault == POF_STUCK ||
                           (e->fault == POF_ONCE && e->off == 1))) return false;
        ++e->edges;
    } else {
        if (ms != 2000 && ms != 60000) ++e->errors;
        if (cmd == 0x12 && e->fault == DRF_STUCK) { e->blocked=true; return false; }
        if (cmd == 0x04 && e->fault == NO_RELEASE && e->asserted==1) {
            ++e->asserted; return false;
        }
    }
    return true;
}

static void delay(void *ctx, unsigned ms)
{
    if (ms != 10 && ms != 20 && ms != 100) ++((env *)ctx)->errors;
}

int main(void)
{
    uint8_t white[28800];
    memset(white,0x11,sizeof white);
    uint32_t check=hlut_fnv(white,sizeof white);
    env e = { .high=true };
    hlut_guard g = {0};
    hlut_e6_io io = {&e,preflight,permit,cancel,reset,write_bus,wait_busy,delay};
    CHECK(hlut_e6_show_native(&g,NULL,white,sizeof white,check)==HLUT_ARGUMENT);
    CHECK(hlut_e6_show_native(&g,&io,white,sizeof white-1,check)==HLUT_IMAGE);
    CHECK(hlut_e6_show_native(&g,&io,white,sizeof white,check+1)==HLUT_CHECKSUM);
    white[1]=0x44;
    CHECK(hlut_e6_show_native(&g,&io,white,sizeof white,check)==HLUT_IMAGE);
    white[1]=0x11;
    g.busy=true;
    CHECK(hlut_e6_show_native(&g,&io,white,sizeof white,check)==HLUT_REJECTED);
    CHECK(e.used==0 && e.resets==0);

    for (unsigned k = CLEAN; k <= NO_RELEASE; ++k) {
        g=(hlut_guard){0};
        e=(env){ .high=true, .fault=(fault)k };
        hlut_status rc=hlut_e6_show_native(&g,&io,white,sizeof white,check);
        CHECK(!g.busy && !e.errors);
        if (k == CLEAN) {
            const uint8_t commands[]={0xff,0xae,0x31,0xff,0xe9,0x10,0x04,0x12,0x02,0x07};
            CHECK(rc==HLUT_OK && !g.power_unknown && e.bytes==sizeof white);
            CHECK(e.resets==4 && e.asserted==3 && e.edges==3 && e.off==1);
            CHECK(e.used==sizeof commands && !memcmp(e.commands,commands,e.used));
        } else if (k==NOT_APPROVED || k==BAD_SUPPLY || k==EARLY_CANCEL) {
            CHECK(rc==(k==EARLY_CANCEL ? HLUT_CANCELLED : HLUT_REJECTED));
            CHECK(!e.used && !e.resets && !g.power_unknown);
        } else if (k==DRF_STUCK || k==POF_STUCK) {
            CHECK(rc==HLUT_POWER_UNKNOWN && g.power_unknown);
            CHECK(e.off==(k==DRF_STUCK ? 0u : 2u));
            unsigned previous=e.used;
            CHECK(hlut_e6_show_native(&g,&io,white,sizeof white,check)==HLUT_POWER_UNKNOWN);
            CHECK(previous==e.used);
        } else {
            CHECK(rc==(k==CANCEL_WHILE_ON ? HLUT_CANCELLED : HLUT_DRIVER));
            CHECK(!g.power_unknown);
            CHECK(e.off==(k==RAM_ERROR ? 0u : k==POF_ONCE ? 2u : 1u));
        }
    }
    printf("%u native controller checks passed\n",checks);
    return 0;
}
