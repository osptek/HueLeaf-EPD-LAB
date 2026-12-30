/* SPDX-License-Identifier: MIT */
#include "ce.h"
#include "power.h"
#include "driver/usb_serial_jtag.h"
#include "driver/usb_serial_jtag_vfs.h"
#include "esp_app_desc.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sdkconfig.h"
#include <string.h>

#if !CONFIG_IDF_TARGET_ESP32H2 || !CONFIG_USJ_ENABLE_USB_SERIAL_JTAG || !CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG_ENABLED
#error "Use ESP32-H2 and native USB Serial/JTAG"
#endif

enum { RX_SIZE = 32768, TX_SIZE = 8192 };
_Static_assert((int)RX_SIZE > (int)HLUT_DW2_BYTES, "DLOAD must fit in RX");
static char elf[65];

uint64_t ce_now_us(void) { return (uint64_t)esp_timer_get_time(); }
bool ce_connected(void) { return usb_serial_jtag_is_connected(); }
const char *ce_version(void) { return esp_app_get_description()->version; }
const char *ce_elf(void) { return elf; }

void ce_memory_read(ce_memory *out)
{
    multi_heap_info_t ram, dma;
    const uint32_t caps = MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT;
    heap_caps_get_info(&ram, caps);
    heap_caps_get_info(&dma, caps | MALLOC_CAP_DMA);
    *out = (ce_memory){
        .free = ram.total_free_bytes, .min = ram.minimum_free_bytes,
        .largest = ram.largest_free_block, .dma = dma.total_free_bytes,
        .dma_largest = dma.largest_free_block,
        .stack = uxTaskGetStackHighWaterMark(NULL)
    };
}

int ce_read(uint8_t *dst, size_t capacity, unsigned timeout_ms)
{
    if (!dst || !capacity || !ce_connected()) return -1;
    TickType_t wait = pdMS_TO_TICKS(timeout_ms);
    if (timeout_ms && !wait) wait = 1;
    int n = usb_serial_jtag_read_bytes(dst, capacity, wait);
    return ce_connected() ? n : -1;
}

static bool prefix(const char *s, size_t n, const char *part)
{
    return n >= strlen(part) && !memcmp(s, part, strlen(part));
}

bool ce_write(const char *src, size_t n)
{
    if (!src || !n || !ce_connected()) return false;
    bool urgent = prefix(src, n, "HLUT/1 SCREDIT ") || prefix(src, n, "HLUT/1 SREADY ")
        || prefix(src, n, "E6 DASH phase=powered") || prefix(src, n, "E6 STREAM powered");
    const TickType_t timeout = pdMS_TO_TICKS(300);
    if (usb_serial_jtag_write_bytes(src, n, urgent ? 0 : timeout) != (int)n)
        return false;
    if (prefix(src, n, "HLUT/1 START ") && usb_serial_jtag_wait_tx_done(timeout) != ESP_OK)
        return false;
    return ce_connected();
}

static bool usb_init(void)
{
    usb_serial_jtag_driver_config_t cfg = {
        .tx_buffer_size = TX_SIZE, .rx_buffer_size = RX_SIZE
    };
    if (!usb_serial_jtag_is_driver_installed() &&
        usb_serial_jtag_driver_install(&cfg) != ESP_OK) return false;
    usb_serial_jtag_vfs_use_driver();
    const esp_app_desc_t *desc = esp_app_get_description();
    static const char hex[] = "0123456789abcdef";
    for (unsigned i = 0; i < 32; ++i) {
        elf[2*i] = hex[desc->app_elf_sha256[i] >> 4];
        elf[2*i + 1] = hex[desc->app_elf_sha256[i] & 15];
    }
    return true;
}

void app_main(void)
{
    const bool supply = ce_power_init();
    const bool usb = usb_init();
    const bool panel = supply && usb && ce_panel_init();
    /* The serial protocol owns this port. Never start a refresh on boot. */
    esp_log_level_set("*", ESP_LOG_NONE);
    for (;;) {
        ce_service();
        if (!usb) {
            vTaskDelay(pdMS_TO_TICKS(100));
        } else if (!panel || !ce_board_ok()) {
            /* Never advertise usable CAPS after a supply/initialization fault. */
            uint8_t discard[128];
            int n = ce_read(discard, sizeof discard, 50);
            if (n > 0 && memchr(discard, '\n', (size_t)n)) {
                static const char blocked[] = "HLUT/1 ERR BOARD_NOT_READY\n";
                ce_write(blocked, sizeof blocked - 1);
            }
            if (n < 0) vTaskDelay(pdMS_TO_TICKS(50));
        } else {
            ce_session_step();
            if (!ce_connected()) vTaskDelay(pdMS_TO_TICKS(20));
        }
    }
}
