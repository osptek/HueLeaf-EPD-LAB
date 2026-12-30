/* SPDX-License-Identifier: MIT */
#include "ce.h"
#include "power.h"
#include "charger.h"
#include "driver/gpio.h"
#include "driver/i2c_master.h"
#include "hal/gpio_ll.h"
#include "soc/gpio_struct.h"

enum { GATE = GPIO_NUM_2, TIMEOUT_MS = 30 };
static i2c_master_dev_handle_t pmu;
static uint64_t next_kick;
static bool healthy;

static bool read_pmu(uint8_t reg, uint8_t *value)
{
    return i2c_master_transmit_receive(pmu, &reg, 1, value, 1, TIMEOUT_MS) == ESP_OK;
}

static bool write_pmu(uint8_t reg, uint8_t value)
{
    const uint8_t pair[2] = {reg, value};
    return i2c_master_transmit(pmu, pair, sizeof pair, TIMEOUT_MS) == ESP_OK;
}

static const ce_pmu charger = {read_pmu, write_pmu};

static bool gate_high(void)
{
    const uint32_t bit = 1u << GATE;
    return (GPIO.out.val & bit) && (GPIO.enable.val & bit) &&
           gpio_ll_is_digital_io_hold(&GPIO, GATE) && gpio_get_level(GATE) == 1;
}

static bool retain_e6(void)
{
    const gpio_config_t cfg = {
        .pin_bit_mask = 1ULL << GATE, .mode = GPIO_MODE_INPUT_OUTPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE, .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE
    };
    /* HIGH disables the additional BW supply. Never pulse this signal low. */
    return gpio_set_level(GATE, 1) == ESP_OK && gpio_config(&cfg) == ESP_OK &&
           gpio_sleep_sel_dis(GATE) == ESP_OK && gpio_hold_dis(GATE) == ESP_OK &&
           gpio_hold_en(GATE) == ESP_OK && gate_high();
}

bool ce_power_init(void)
{
    if (!retain_e6()) return false;
    i2c_master_bus_handle_t bus;
    const i2c_master_bus_config_t pins = {
        .i2c_port = I2C_NUM_1, .sda_io_num = GPIO_NUM_25, .scl_io_num = GPIO_NUM_22,
        .clk_source = I2C_CLK_SRC_DEFAULT, .glitch_ignore_cnt = 7,
        .flags.enable_internal_pullup = true
    };
    const i2c_device_config_t device = {
        .dev_addr_length = I2C_ADDR_BIT_LEN_7, .device_address = CE_PMU_ADDRESS,
        .scl_speed_hz = 400000
    };
    if (i2c_new_master_bus(&pins, &bus) != ESP_OK ||
        i2c_master_probe(bus, CE_PMU_ADDRESS, TIMEOUT_MS) != ESP_OK ||
        i2c_master_bus_add_device(bus, &device, &pmu) != ESP_OK ||
        !ce_charger_init(&charger)) return false;
    next_kick = ce_now_us() + CE_PMU_INTERVAL_US;
    healthy = gate_high();
    return healthy;
}

bool ce_board_ok(void)
{
    if (healthy && !gate_high()) healthy = false;
    return healthy;
}

void ce_service(void)
{
    /* Single owner, also called during the controller's long OTP refresh.
     * Latch failures for the rest of this boot. Do not retry an active job. */
    if (!healthy) return;
    const uint64_t now = ce_now_us();
    if (now >= next_kick) {
        next_kick = now + CE_PMU_INTERVAL_US;
        healthy = gate_high() && ce_charger_kick(&charger);
    }
}
