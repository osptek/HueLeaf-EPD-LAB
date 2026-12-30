#ifndef HLUT_E6_H
#define HLUT_E6_H

#include "hlut_port.h"

#ifdef __cplusplus
extern "C" {
#endif

/* 240 x 240 native six-colour frame, format 2. The board owner must provide
 * all operations. No board wiring and no vendor waveform data are implied. */
typedef struct {
    void *ctx;
    /* Verify compatible panel, supply selection, idle power, watchdog and RAM. */
    bool (*preflight)(void *ctx);
    /* Consume a one-shot approval bound to the session and exact image. */
    bool (*authorize)(void *ctx, const uint8_t *frame, size_t size);
    bool (*cancelled_or_disconnected)(void *ctx);
    bool (*set_reset)(void *ctx, bool high);
    /* Write command (data=false) or parameters (true) synchronously. */
    bool (*write)(void *ctx, bool data, const uint8_t *bytes, size_t count);
    /* Require BUSY_N low if busy=true, high otherwise. Return false on timeout. */
    bool (*wait)(void *ctx, bool busy, unsigned timeout_ms);
    void (*delay_ms)(void *ctx, unsigned ms);
} hlut_e6_io;

/* Consumes only a native image; no host-provided table or custom action is
 * involved. Never clears a power fault. Use the same guard as hlut_run. */
hlut_status hlut_e6_show_native(hlut_guard *guard, const hlut_e6_io *io,
                               const uint8_t *frame, size_t size, uint32_t fnv);

#ifdef __cplusplus
}
#endif
#endif
