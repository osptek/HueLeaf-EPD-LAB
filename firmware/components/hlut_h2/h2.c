#include "hlut_h2.h"

#include "esp_rom_sys.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sdkconfig.h"
#include <string.h>

#if !CONFIG_IDF_TARGET_ESP32H2
#error "This adapter is intended for ESP32-H2"
#endif

static bool h2_preflight(void *ctx)
{
    const hlut_h2_board *b = ctx;
    return b->preflight(b->user);
}

static bool h2_authorize(void *ctx, const uint8_t *frame, size_t size)
{
    const hlut_h2_board *b = ctx;
    return b->authorize(b->user, frame, size);
}

static bool h2_cancel(void *ctx)
{
    const hlut_h2_board *b = ctx;
    return b->cancelled_or_disconnected(b->user);
}

static bool h2_reset(void *ctx, bool high)
{
    const hlut_h2_board *b = ctx;
    return gpio_set_level(b->reset, high ? 1 : 0) == ESP_OK;
}

static bool h2_write(void *ctx, bool data, const uint8_t *bytes, size_t n)
{
    const hlut_h2_board *b = ctx;
    if (!n || n > 1024 || !bytes) return false;
    if (gpio_set_level(b->dc, data ? 1 : 0) != ESP_OK) return false;
    spi_transaction_t tx = {.length = n * 8u, .override_freq_hz = 2000000};
    if (n <= sizeof tx.tx_data) {
        tx.flags = SPI_TRANS_USE_TXDATA;
        memcpy(tx.tx_data, bytes, n);
    } else {
        tx.tx_buffer = bytes;
    }
    return spi_device_polling_transmit(b->spi, &tx) == ESP_OK;
}

static bool h2_wait(void *ctx, bool busy, unsigned ms)
{
    const hlut_h2_board *b = ctx;
    const int64_t deadline = esp_timer_get_time() + (int64_t)ms * 1000;
    while (gpio_get_level(b->busy_n) != (busy ? 0 : 1)) {
        if (esp_timer_get_time() >= deadline) return false;
        if (busy) {
            esp_rom_delay_us(50);
        } else {
            if (b->service) b->service(b->user);
            vTaskDelay(1);
        }
    }
    return true;
}

static void h2_delay(void *ctx, unsigned ms)
{
    (void)ctx;
    /* vTaskDelay is tick-relative. Re-check elapsed time before returning. */
    int64_t deadline = esp_timer_get_time() + (int64_t)ms * 1000;
    while (esp_timer_get_time() < deadline) vTaskDelay(1);
}

bool hlut_h2_bind(hlut_e6_io *io, hlut_h2_board *b)
{
    if (!io) return false;
    *io = (hlut_e6_io){0};
    if (!b || !b->spi || !b->preflight || !b->authorize || !b->cancelled_or_disconnected ||
        b->dc < 0 || b->reset < 0 || b->busy_n < 0 ||
        b->dc >= GPIO_NUM_MAX || b->reset >= GPIO_NUM_MAX || b->busy_n >= GPIO_NUM_MAX ||
        !GPIO_IS_VALID_OUTPUT_GPIO(b->dc) || !GPIO_IS_VALID_OUTPUT_GPIO(b->reset) ||
        !GPIO_IS_VALID_GPIO(b->busy_n) || b->dc == b->reset ||
        b->busy_n == b->dc || b->busy_n == b->reset) return false;
    *io = (hlut_e6_io){b, h2_preflight, h2_authorize, h2_cancel, h2_reset,
                      h2_write, h2_wait, h2_delay};
    return true;
}
