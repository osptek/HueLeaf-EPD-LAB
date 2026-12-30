/* SPDX-License-Identifier: MIT */
#include "charger.h"
#include <stdio.h>
#include <string.h>

static uint8_t regs[256];
static unsigned writes, reads, fail_read, fail_write, bad;
static bool ignore, corrupt;

static bool get_reg(uint8_t reg, uint8_t *v)
{
    if (++reads == fail_read) return false;
    *v = regs[reg];
    return true;
}

static bool set_reg(uint8_t reg, uint8_t v)
{
    if (++writes == fail_write) return false;
    if (reg == 2) {
        if ((v & 0x80) || ((v & 0x3f) != 0x0b)) ++bad;
        if (corrupt && (v & 0x40)) regs[5] ^= 1u;
        v &= 0x3f;
    } else if (reg == 1) {
        if (v != (regs[1] & 0xf7) || (regs[2] & 63u) != 11 || (regs[11] & 0x80)) ++bad;
    } else if (reg == 11) {
        if (v != (regs[11] & 0x7f)) ++bad;
    } else ++bad;
    if (!ignore) regs[reg] = v;
    return true;
}

static void reset(void)
{
    memset(regs, 0, sizeof regs);
    regs[10] = CE_PMU_ADDRESS;
    regs[1] = 0xad;
    regs[2] = 7;
    regs[5] = 0x5d;
    regs[11] = 0xd6;
    reads = writes = fail_read = fail_write = 0;
    ignore = corrupt = false;
}
#define CHECK(c) do { if (!(c)) { fprintf(stderr, "charger:%d: %s\n", __LINE__, #c); return 1; } } while (0)

int main(void)
{
    const ce_pmu bus = {get_reg, set_reg};
    reset();
    CHECK(ce_charger_init(&bus));
    unsigned read_count = reads, write_count = writes;
    CHECK(write_count == 4 && regs[1] == 0xa5 && regs[2] == 11 && regs[11] == 0x56);
    CHECK(ce_charger_kick(&bus) && writes == write_count + 1);
    regs[5] = 0;
    CHECK(ce_charger_kick(&bus) && writes == write_count + 1);
    regs[2] ^= 1;
    CHECK(!ce_charger_kick(&bus) && writes == write_count + 1);
    reset();
    regs[10] = 0;
    CHECK(!ce_charger_init(&bus) && !writes);
    reset();
    ignore = true;
    CHECK(!ce_charger_init(&bus) && writes == 1);
    reset();
    corrupt = true;
    CHECK(!ce_charger_init(&bus));
    for (unsigned i = 1; i <= read_count; ++i) {
        reset();
        fail_read = i;
        CHECK(!ce_charger_init(&bus));
        if (i <= 4) CHECK(!writes);
    }
    for (unsigned i = 1; i <= write_count; ++i) {
        reset();
        fail_write = i;
        CHECK(!ce_charger_init(&bus) && writes == i);
    }
    CHECK(!bad);
    puts("Reference PMU controls and fault paths passed");
    return 0;
}
