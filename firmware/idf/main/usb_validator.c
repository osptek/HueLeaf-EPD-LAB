/* ESP32-H2 USB packet validator. No display driver and no panel capability. */
#include "hlut_link.h"
#include "driver/usb_serial_jtag.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sdkconfig.h"

#if !CONFIG_IDF_TARGET_ESP32H2 || !CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG_ENABLED
#error "Build for ESP32-H2 with the USB Serial/JTAG console"
#endif

static uint8_t payload[HLUT_MAX_IMAGE];

static int receive(void *ctx, uint8_t *data, size_t size, unsigned timeout_ms)
{
    (void)ctx;
    if (!usb_serial_jtag_is_connected()) return -1;
    TickType_t ticks = pdMS_TO_TICKS(timeout_ms);
    return usb_serial_jtag_read_bytes(data, size, ticks ? ticks : 1);
}

static bool send(void *ctx, const char *line, size_t bytes)
{
    (void)ctx;
    return usb_serial_jtag_write_bytes(line, bytes, pdMS_TO_TICKS(300)) == (int)bytes;
}

static uint64_t millis(void *ctx)
{
    (void)ctx;
    return (uint64_t)esp_timer_get_time() / 1000u;
}

void app_main(void)
{
    usb_serial_jtag_driver_config_t options = {
        .tx_buffer_size = 4096, .rx_buffer_size = 32768
    };
    if (!usb_serial_jtag_is_driver_installed() &&
        usb_serial_jtag_driver_install(&options) != ESP_OK) return;
    const hlut_io link = {NULL, receive, send, millis};
    for (;;) {
        if (!usb_serial_jtag_is_connected()) {
            vTaskDelay(pdMS_TO_TICKS(40));
            continue;
        }
        if (!hlut_verify_one(&link, payload, sizeof payload)) {
            /* Discard any remaining binary data until the line goes quiet. */
            while (usb_serial_jtag_read_bytes(payload, 256, pdMS_TO_TICKS(50)) > 0)
                vTaskDelay(1);
        }
    }
}
