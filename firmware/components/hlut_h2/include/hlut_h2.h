#ifndef HLUT_H2_H
#define HLUT_H2_H

#include "hlut_e6.h"
#include "driver/gpio.h"
#include "driver/spi_master.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Supply preconfigured hardware, including a dedicated mode-0 SPI device
 * with a hardware CS, no DC pre-callback and >= 1024-byte transfer capacity.
 * Configure GPIO directions and board supply outside the protocol library. */
typedef struct {
    spi_device_handle_t spi;
    gpio_num_t dc, reset, busy_n;
    void *user;
    bool (*preflight)(void *user);
    bool (*authorize)(void *user, const uint8_t *frame, size_t size);
    bool (*cancelled_or_disconnected)(void *user);
    /* Optional non-blocking PMU/watchdog service. Must not use display SPI. */
    void (*service)(void *user);
} hlut_h2_board;

/* Performs no hardware access. Keep the configuration alive and immutable
 * while the returned IO object is in use. */
bool hlut_h2_bind(hlut_e6_io *io, hlut_h2_board *board);

#ifdef __cplusplus
}
#endif
#endif
