#ifndef HLUT_PORT_H
#define HLUT_PORT_H
#include "hlut.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Optional interface for a separately reviewed single-packet board adapter.
 * The USB validator never invokes this API. There is no default driver.
 * Implementations must bound their own waits and serialize all operations.
 * The host remains responsible for matching the approved firmware. */
typedef struct {
    unsigned scan;  /* 1-based */
    uint32_t busy_us, elapsed_us;
    unsigned assertions, releases;
    bool ended_idle;
} hlut_receipt;

typedef struct {
    void *ctx;
    /* Confirm the current device/session and consume operator approval for
     * this exact immutable packet and rate. FNV is not a permission token. */
    bool (*authorize)(void *ctx, const hlut_program *p, unsigned mhz);
    /* Includes resource budget, electrical restrictions and idle pins. */
    bool (*preflight)(void *ctx, const hlut_program *p);
    bool (*cancelled_or_disconnected)(void *ctx);
    bool (*prepare_white)(void *ctx, unsigned pll, unsigned mhz);
    /* Include a bounded BUSY-idle check. No replacement before delay_ms. */
    bool (*bank_guard)(void *ctx, unsigned delay_ms);
    /* LUT extension point: eight tracks, each units logical levels long.
     * The board provider owns encoding, authorization and upload. There is
     * no built-in table, fallback or register write for this operation. */
    bool (*load_lut)(void *ctx, const uint8_t *levels, unsigned units);
    /* Complete one scan before honoring cancellation. Capture a real BUSY
     * edge pair, never synthesize a success from elapsed time. */
    bool (*scan)(void *ctx, const hlut_program *p, unsigned index, hlut_receipt *r);
    /* Attempt safe shutdown on every exit after prepare_white, even if it
     * failed. Return true only after acknowledged POF and confirmed idle. */
    bool (*power_off_and_verify_idle)(void *ctx);
} hlut_port;

typedef struct {
    const uint8_t *packet;
    size_t size;
    uint32_t fnv;
    uint64_t loaded_ms;
} hlut_ticket;

typedef struct {
    /* Single owner. Preserve this state across all sessions and reconnects.
     * Clear power_unknown only after a verified physical power reset. */
    bool busy, power_unknown;
} hlut_guard;

hlut_status hlut_stage(hlut_ticket *ticket, const uint8_t *packet, size_t size,
                       uint32_t fnv, uint64_t now_ms);

/* Consumes a staged ticket on every attempt, including invalid requests. */
hlut_status hlut_run(hlut_guard *guard, const hlut_port *port, hlut_ticket *ticket,
                     uint32_t fnv, unsigned mhz, uint64_t now_ms, unsigned *completed);

#ifdef __cplusplus
}
#endif
#endif
