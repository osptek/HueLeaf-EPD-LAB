/* SPDX-License-Identifier: MIT */
#ifndef HUELEAF_CE_H
#define HUELEAF_CE_H
#include "hlut_port.h"

/* One task owns the session and the panel. All waits have a deadline. */
typedef struct {
    unsigned free, min, largest, dma, dma_largest, stack;
} ce_memory;
uint64_t ce_now_us(void);
int ce_read(uint8_t *dst, size_t capacity, unsigned timeout_ms); /* 0 timeout, -1 lost */
bool ce_write(const char *src, size_t n); /* bounded, all bytes or false */
bool ce_connected(void);
bool ce_board_ok(void); /* supply and watchdog health, no SPI */
void ce_service(void); /* maintain PMU during long transfers and waits */
void ce_memory_read(ce_memory *out);
const char *ce_version(void);
const char *ce_elf(void); /* 64 lowercase hex characters */

/* Returns true to request a stop at a scan boundary. Poll is non-blocking,
 * pumps prefetched USB bytes, and must never issue another display command. */
typedef bool (*ce_poll)(void);
bool ce_panel_init(void); /* configure SPI and GPIO, no reset or refresh */
bool ce_panel_idle(void); /* no job or unconfirmed power state */
hlut_status ce_panel_image(const uint8_t *data, size_t n, uint32_t fnv, ce_poll poll);
hlut_status ce_panel_begin(unsigned pll, unsigned ram_mhz, ce_poll poll);
hlut_status ce_panel_scan(const hlut_program *program, unsigned local_index,
                          hlut_receipt *receipt);
hlut_status ce_panel_end(void); /* mandatory even after a failed begin */
void ce_session_step(void); /* one command or one bounded idle wait */
#endif
