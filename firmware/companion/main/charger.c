/* SPDX-License-Identifier: MIT */
#include "charger.h"

enum {
    CONTROL = 0x01, CURRENT = 0x02, TIMER = 0x05, ID = 0x0a, DIVIDER = 0x0b,
    CHARGE_MASK = 0x3f, REF_96MA = 0x0b, WATCHDOG = 0x60, KICK = 0x40
};

static bool identify(const ce_pmu *chip)
{
    uint8_t id;
    return chip && chip->read && chip->write && chip->read(ID, &id) && id == CE_PMU_ADDRESS;
}

static bool write_checked(const ce_pmu *chip, uint8_t reg, uint8_t value, uint8_t mask)
{
    uint8_t actual;
    return chip->write(reg, value) && chip->read(reg, &actual) &&
           ((actual ^ value) & mask) == 0;
}

bool ce_charger_kick(const ce_pmu *chip)
{
    uint8_t current, timer, verify, control, divider;
    if (!identify(chip) || !chip->read(CURRENT, &current) || !chip->read(TIMER, &timer)
        || !chip->read(CONTROL, &control) || !chip->read(DIVIDER, &divider)
        || (current & CHARGE_MASK) != REF_96MA || (divider & 0x80) || (control & 8))
        return false;
    if (!(timer & WATCHDOG)) return true;
    /* Write WD_TMR_RST, never REG_RST. Do not change TIMER or the charge code. */
    return write_checked(chip, CURRENT, (uint8_t)((current & CHARGE_MASK) | KICK), CHARGE_MASK)
           && chip->read(TIMER, &verify) && verify == timer;
}

bool ce_charger_init(const ce_pmu *chip)
{
    uint8_t control, current, divider;
    if (!identify(chip) || !chip->read(CONTROL, &control) ||
        !chip->read(CURRENT, &current) || !chip->read(DIVIDER, &divider)) return false;
    /* Match the reference board's existing 96 mA configuration. Set current
     * before changing CEB, preserve all other control and protection bits. */
    if ((current & CHARGE_MASK) != REF_96MA &&
        !write_checked(chip, CURRENT, REF_96MA, CHARGE_MASK)) return false;
    if ((divider & 0x80) && !write_checked(chip, DIVIDER, divider & 0x7f, 0xff)) return false;
    if ((control & 8) && !write_checked(chip, CONTROL, control & 0xf7, 0xff)) return false;
    return ce_charger_kick(chip);
}
