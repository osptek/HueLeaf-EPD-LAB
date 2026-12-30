#ifndef HLUT_LINK_H
#define HLUT_LINK_H

#include "hlut.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Read only as many bytes as requested. read() returns -1 for a disconnected
 * or failed transport, 0 after a bounded wait, otherwise 1..capacity bytes.
 * write() must send the entire reply or return false. */
typedef struct {
    void *ctx;
    int (*read)(void *ctx, uint8_t *buf, size_t capacity, unsigned timeout_ms);
    bool (*write)(void *ctx, const char *reply, size_t bytes);
    uint64_t (*now_ms)(void *ctx);
} hlut_io;

/* One command per call. Disconnect or framing failure requires transport
 * reset by the caller. Verification never drives a display or retains a
 * ticket. Use a dedicated workspace of at least HLUT_MAX_IMAGE bytes. */
bool hlut_verify_one(const hlut_io *io, uint8_t *workspace, size_t capacity);
/* The caller supplies approved masks, never data from the upload header. */
bool hlut_verify_one_with_masks(const hlut_io *io, uint8_t *workspace, size_t capacity,
                                uint64_t full, uint64_t fast);

#ifdef __cplusplus
}
#endif
#endif
