/* SPDX-License-Identifier: MIT */
#pragma once
#include <stdbool.h>
#include <stdint.h>

/* Reference AW32001E only. No register interface is exported over USB. */
enum { CE_PMU_ADDRESS = 0x49, CE_PMU_INTERVAL_US = 5000000 };
typedef struct {
    bool (*read)(uint8_t reg, uint8_t *out);
    bool (*write)(uint8_t reg, uint8_t value);
} ce_pmu;

bool ce_charger_init(const ce_pmu *chip);
bool ce_charger_kick(const ce_pmu *chip);
