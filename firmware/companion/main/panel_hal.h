/* SPDX-License-Identifier: MIT */
#ifndef CE_PANEL_HAL_H
#define CE_PANEL_HAL_H

#include "ce.h"
#include <string.h>

enum { PANEL_IDLE_HZ = 2000000, PANEL_BURST = HLUT_SIDE / 2 * 16 };
typedef struct {
    volatile unsigned asserted, released;
    volatile uint32_t low_us, high_us;
    volatile bool armed;
} panel_edge_log;
static panel_edge_log edges;

/* GPIO ISR and the display task run on the same H2 core. Disarm before
 * resetting counters. Unsigned subtraction handles a timer wrap mid-pulse. */
static void panel_edge(bool busy, uint32_t us)
{
    if (!edges.armed) return;
    if (busy) {
        edges.low_us = us;
        ++edges.asserted;
    } else {
        edges.high_us = us;
        ++edges.released;
    }
}

#ifdef CE_PANEL_TEST
static uint8_t dma[PANEL_BURST];
static bool hal_init(void);
static bool hal_low(void);
static bool hal_reset(bool high);
static void hal_wait(unsigned us);
static bool hal_tx(bool dc, const uint8_t *payload, size_t n, int hz);
static bool hal_faulted(void);
#else
#include "driver/gpio.h"
#include "driver/spi_master.h"
#include "esp_attr.h"
#include "esp_rom_sys.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sdkconfig.h"

#if !CONFIG_IDF_TARGET_ESP32H2
#error "This companion targets ESP32-H2"
#endif

#define PANEL_CS GPIO_NUM_8
#define PANEL_SCLK GPIO_NUM_10
#define PANEL_MOSI GPIO_NUM_11
#define PANEL_DC GPIO_NUM_12
#define PANEL_RST GPIO_NUM_13
#define PANEL_BUSY GPIO_NUM_14

static DMA_ATTR uint8_t dma[PANEL_BURST];
static spi_device_handle_t panel_spi;
static spi_transaction_t in_flight;
static bool spi_fault;
static bool hal_faulted(void) { return spi_fault; }
static bool hal_low(void) { return gpio_get_level(PANEL_BUSY) == 0; }

static void panel_irq(void *ctx)
{
    (void)ctx;
    panel_edge(hal_low(), (uint32_t)esp_timer_get_time());
}

static bool hal_reset(bool high)
{
    return gpio_set_level(PANEL_RST, high ? 1 : 0) == ESP_OK;
}

static void hal_wait(unsigned us)
{
    if (us < 2000) {
        esp_rom_delay_us(us);
        return;
    }
    int64_t end = esp_timer_get_time() + us;
    do {
        vTaskDelay(1);
    } while (esp_timer_get_time() < end);
}

static bool hal_init(void)
{
    /* Preload the latches before enabling outputs. The board owns its
     * supply selector. This module never reconfigures that selector. */
    if (!hal_reset(true) || gpio_set_level(PANEL_DC, 1) != ESP_OK ||
        gpio_set_level(PANEL_CS, 1) != ESP_OK) return false;
    gpio_config_t out = {
        .pin_bit_mask = (1ULL << PANEL_RST) | (1ULL << PANEL_DC) | (1ULL << PANEL_CS),
        .mode = GPIO_MODE_OUTPUT, .intr_type = GPIO_INTR_DISABLE
    };
    gpio_config_t in = {
        .pin_bit_mask = 1ULL << PANEL_BUSY,
        .mode = GPIO_MODE_INPUT, .intr_type = GPIO_INTR_DISABLE
    };
    if (gpio_config(&out) != ESP_OK || gpio_config(&in) != ESP_OK) return false;

    spi_bus_config_t bus = {
        .mosi_io_num = PANEL_MOSI, .miso_io_num = -1, .sclk_io_num = PANEL_SCLK,
        .quadwp_io_num = -1, .quadhd_io_num = -1, .max_transfer_sz = PANEL_BURST
    };
    spi_device_interface_config_t config = {
        .clock_speed_hz = PANEL_IDLE_HZ, .mode = 0, .spics_io_num = PANEL_CS,
        /* CS setup/hold use SCLK periods, including overridden RAM rates.
         * Two periods at the maximum 24 MHz leave 83 ns on either edge. */
        .queue_size = 1, .cs_ena_pretrans = 2, .cs_ena_posttrans = 2,
        .flags = SPI_DEVICE_NO_DUMMY
    };
    if (spi_bus_initialize(SPI2_HOST, &bus, SPI_DMA_CH_AUTO) != ESP_OK ||
        spi_bus_add_device(SPI2_HOST, &config, &panel_spi) != ESP_OK) return false;

    esp_err_t installed = gpio_install_isr_service(0);
    if (installed != ESP_OK && installed != ESP_ERR_INVALID_STATE) return false;
    return gpio_set_intr_type(PANEL_BUSY, GPIO_INTR_ANYEDGE) == ESP_OK &&
           gpio_isr_handler_add(PANEL_BUSY, panel_irq, NULL) == ESP_OK &&
           gpio_intr_enable(PANEL_BUSY) == ESP_OK;
}

/* Queue depth one, exclusive owner. Never reuse the DMA buffer or transaction
 * descriptor after a timeout. The descriptor itself is not on the stack. */
static bool hal_tx(bool dc, const uint8_t *payload, size_t n, int hz)
{
    if (spi_fault || !panel_spi || !payload || !n || n > PANEL_BURST) return false;
    if (gpio_set_level(PANEL_DC, dc ? 1 : 0) != ESP_OK) return false;
    in_flight = (spi_transaction_t){.length = n * 8u, .override_freq_hz = hz};
    if (n <= sizeof in_flight.tx_data) {
        in_flight.flags = SPI_TRANS_USE_TXDATA;
        memcpy(in_flight.tx_data, payload, n);
    } else {
        if (payload != dma) memcpy(dma, payload, n);
        in_flight.tx_buffer = dma;
    }
    TickType_t wait = pdMS_TO_TICKS(60) + 1;
    if (spi_device_queue_trans(panel_spi, &in_flight, wait) != ESP_OK) return false;
    spi_transaction_t *reply = NULL;
    int actual_khz = 0;
    if (spi_device_get_trans_result(panel_spi, &reply, wait) != ESP_OK || reply != &in_flight) {
        spi_fault = true;
        return false;
    }
    /* Reject a silently retained divider, including after a RAM burst.
     * The transaction is finished, so a POF attempt may still use SPI. */
    return spi_device_get_actual_freq(panel_spi, &actual_khz) == ESP_OK &&
        actual_khz == hz / 1000;
}
#endif
#endif
