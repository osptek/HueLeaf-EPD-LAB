#ifndef HLUT_H
#define HLUT_H

/* C11 transport and program checks. No panel registers, pin assignments or
 * voltage tables. A program borrows its packet until the last consumer returns.
 * Treat that storage and all validated views as immutable. */

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
    HLUT_SIDE = 240, HLUT_PIXELS = 240 * 240, HLUT_SLOTS = 8, HLUT_HOLD = 3,
    HLUT_BANKS = 8, HLUT_SCANS = 210, HLUT_RECTS = 28,
    HLUT_UNITS = 83, HLUT_PHASES = 32, HLUT_PROGRAM_MS = 30000,
    HLUT_DW1_BYTES = 14000, HLUT_DW2_BYTES = 30000,
    HLUT_RLE = 254, HLUT_RAW = 255, HLUT_RAW_BYTES = 21600,
    HLUT_SEGMENTS = 16, HLUT_CREDIT = 3072, HLUT_MAX_IMAGE = HLUT_PIXELS * 6 / 8,
    HLUT_LINE = 95
};

typedef enum {
    HLUT_OK, HLUT_ARGUMENT, HLUT_HEADER, HLUT_LENGTH, HLUT_BANK,
    HLUT_TRACK, HLUT_RECT, HLUT_PLANE, HLUT_TIME, HLUT_IMAGE,
    HLUT_CHECKSUM, HLUT_STREAM, HLUT_CANCELLED, HLUT_REJECTED,
    HLUT_DRIVER, HLUT_POWER_UNKNOWN
} hlut_status;

const char *hlut_reason(hlut_status status);
uint32_t hlut_fnv(const uint8_t *data, size_t size);

typedef struct {
    const uint8_t *data;
    size_t size;
    uint16_t bank[HLUT_BANKS];  /* offsets of the units bytes */
    uint16_t frame[HLUT_SCANS]; /* offsets of the bank selectors */
    uint32_t estimated_ms;
    uint8_t version, pll, banks, scans;
} hlut_program;

/* Errors invalidate the destination. The header names a wire format, not a
 * physical screen type. Successful parsing does not grant permission to run. */
hlut_status hlut_parse(hlut_program *out, const uint8_t *data, size_t size);

/* Receive one row of 240 unpacked action slots at a time. Copy the row in the
 * callback if it must outlive the call. Return false to stop enumeration. */
typedef bool (*hlut_row_fn)(void *ctx, unsigned y, const uint8_t *slots);
hlut_status hlut_render(const hlut_program *p, unsigned scan, hlut_row_fn row, void *ctx);

size_t hlut_image_size(unsigned format);
hlut_status hlut_check_image(unsigned format, const uint8_t *data, size_t size);
/* For user-selected 48-code modes, bit i means that original code i is enabled.
 * Other cardinalities are invalid. Native six-colour codes stay fixed. */
hlut_status hlut_check_image_mask(unsigned format, const uint8_t *data, size_t size,
                                  uint64_t active);

typedef struct {
    unsigned next, count, remaining;
    uint8_t bank[1 + 2 * HLUT_SLOTS];
} hlut_stream;

hlut_status hlut_stream_begin(hlut_stream *s, unsigned segments, unsigned scans);
/* Feed exactly one numbered segment. Any error invalidates the stream. */
hlut_status hlut_stream_add(hlut_stream *s, unsigned seq, uint32_t check,
                            const uint8_t *packet, size_t size);
bool hlut_stream_complete(const hlut_stream *s);

#ifdef __cplusplus
}
#endif
#endif
