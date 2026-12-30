#include "hlut_link.h"
#include "hlut_image_masks.h"

#include <stdarg.h>
#include <stdio.h>
#include <string.h>

static bool reply(const hlut_io *io, const char *fmt, ...)
{
    char body[128];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(body, sizeof body, fmt, ap);
    va_end(ap);
    return n > 0 && (size_t)n < sizeof body && io->write(io->ctx, body, (size_t)n);
}

static bool fail(const hlut_io *io, const char *reason)
{
    (void)reply(io, "HLUT/1 ERR %s\n", reason);
    return false;
}

static bool read_exact(const hlut_io *io, uint8_t *dst, size_t count, uint64_t end)
{
    while (count) {
        uint64_t now = io->now_ms(io->ctx);
        if (now >= end) return false;
        unsigned wait = (unsigned)(end - now > 40u ? 40u : end - now);
        int n = io->read(io->ctx, dst, count, wait);
        if (n < 0 || (size_t)n > count || io->now_ms(io->ctx) > end) return false;
        dst += (size_t)n;
        count -= (size_t)n;
    }
    return true;
}

static bool decimal(const char **s, unsigned max, unsigned *v)
{
    unsigned n = 0, digits = 0;
    while (**s >= '0' && **s <= '9') {
        if (++digits > 5) return false;
        n = n * 10u + (unsigned)(**s - '0');
        ++*s;
    }
    if (!digits || n > max) return false;
    *v = n;
    return true;
}

static bool checksum(const char *s, uint32_t *out)
{
    if (strlen(s) != 8) return false;
    uint32_t n = 0;
    for (; *s; ++s) {
        unsigned d;
        if (*s >= '0' && *s <= '9') d = (unsigned)(*s - '0');
        else if (*s >= 'a' && *s <= 'f') d = (unsigned)(*s - 'a' + 10);
        else if (*s >= 'A' && *s <= 'F') d = (unsigned)(*s - 'A' + 10);
        else return false;
        n = n * 16u + d;
    }
    *out = n;
    return true;
}

static bool packet(const hlut_io *io, const char *args, uint8_t *buf, bool image,
                   uint64_t full, uint64_t fast)
{
    unsigned format = 0, n;
    uint32_t fnv;
    if (image && (!decimal(&args, 13, &format) || !hlut_image_size(format) ||
                  *args++ != ' ')) return fail(io, "IMAGE_HEADER");
    if (!decimal(&args, image ? HLUT_MAX_IMAGE : HLUT_DW2_BYTES, &n) ||
        (image ? n != hlut_image_size(format) : n < 6u) ||
        *args++ != ' ' || !checksum(args, &fnv))
        return fail(io, "LENGTH");

    uint64_t end = io->now_ms(io->ctx) + (image ? 15000u : 10000u);
    if (image) {
        for (unsigned offset = 0; offset < n; offset += HLUT_CREDIT) {
            unsigned count = n - offset;
            if (count > HLUT_CREDIT) count = HLUT_CREDIT;
            if (!reply(io, "HLUT/1 IREADY %u\n", offset)) return false;
            if (!read_exact(io, buf + offset, count, end)) return fail(io, "INCOMPLETE");
        }
    } else {
        if (!reply(io, "HLUT/1 DREADY %u\n", n)) return false;
        if (!read_exact(io, buf, n, end)) return fail(io, "INCOMPLETE");
    }
    if (hlut_fnv(buf, n) != fnv) return fail(io, "CHECKSUM");
    hlut_program p;
    uint64_t mask = format == 13u ? full : format == 3u ? fast : hlut_image_mask(format);
    hlut_status status = image ? hlut_check_image_mask(format, buf, n, mask) : hlut_parse(&p, buf, n);
    if (status != HLUT_OK) return fail(io, hlut_reason(status));
    return reply(io, "HLUT/1 VALIDATED %s bytes=%u fnv=%08lx\n",
                 image ? "image" : "program", n, (unsigned long)fnv);
}

static bool stream(const hlut_io *io, const char *args, uint8_t *buf)
{
    unsigned segments, scans;
    hlut_stream s;
    if (!decimal(&args, HLUT_SEGMENTS, &segments) || *args++ != ' ' ||
        !decimal(&args, HLUT_SEGMENTS * HLUT_SCANS, &scans) || *args ||
        hlut_stream_begin(&s, segments, scans) != HLUT_OK)
        return fail(io, "STREAM_LENGTH");

    for (unsigned seq = 1; seq <= segments; ++seq) {
        uint8_t header[8];
        if (!reply(io, "HLUT/1 SREADY %u\n", seq)) return false;
        uint64_t end = io->now_ms(io->ctx) + 5000u;
        if (!read_exact(io, header, 1, end)) return fail(io, "INCOMPLETE");
        if (header[0] == 0x18) return fail(io, "CANCELLED");
        if (!read_exact(io, header + 1, 7, end)) return fail(io, "INCOMPLETE");
        unsigned index = header[0] + ((unsigned)header[1] << 8);
        unsigned n = header[2] + ((unsigned)header[3] << 8);
        uint32_t fnv = 0;
        for (unsigned k = 0; k < 4; ++k) fnv |= (uint32_t)header[4+k] << (8u*k);
        if (!index && !n && !fnv) return fail(io, "CANCELLED");
        if (index != seq || n < 6 || n > HLUT_DW2_BYTES) return fail(io, "STREAM_HEADER");
        for (unsigned offset = 0; offset < n; offset += HLUT_CREDIT) {
            unsigned count = n - offset;
            if (count > HLUT_CREDIT) count = HLUT_CREDIT;
            if (offset && !reply(io, "HLUT/1 SCREDIT %u %u\n", seq, offset)) return false;
            if (!read_exact(io, buf + offset, count, end)) return fail(io, "INCOMPLETE");
        }
        hlut_status status = hlut_stream_add(&s, seq, fnv, buf, n);
        if (status != HLUT_OK) return fail(io, hlut_reason(status));
    }
    return hlut_stream_complete(&s) &&
           reply(io, "HLUT/1 VALIDATED stream segments=%u scans=%u\n", segments, scans);
}

bool hlut_verify_one(const hlut_io *io, uint8_t *buf, size_t capacity)
{
    return hlut_verify_one_with_masks(io, buf, capacity, hlut_image_mask(13), hlut_image_mask(3));
}

bool hlut_verify_one_with_masks(const hlut_io *io, uint8_t *buf, size_t capacity,
                                uint64_t full, uint64_t fast)
{
    if (!buf || capacity < HLUT_MAX_IMAGE || !io || !io->read || !io->write || !io->now_ms)
        return false;
    char line[HLUT_LINE + 1];
    unsigned pos = 0;
    bool cr = false;
    uint64_t deadline = 0;
    for (;;) {
        uint8_t c;
        int n = io->read(io->ctx, &c, 1, 40);
        if (n < 0 || n > 1) return false;
        if (deadline && io->now_ms(io->ctx) >= deadline) return fail(io, "LINE_TIMEOUT");
        if (!n) {
            if (!pos && !cr) return true;
            continue;
        }
        if (!deadline) deadline = io->now_ms(io->ctx) + 2000u;
        if (c == 0x18) return fail(io, "CANCELLED");
        if (c == '\n') break;
        if (cr) return fail(io, "INVALID_LINE");
        if (c == '\r') { cr = true; continue; }
        if (c < 32 || c > 126 || pos == HLUT_LINE) return fail(io, "INVALID_LINE");
        line[pos++] = (char)c;
    }
    line[pos] = 0;
    if (strncmp(line, "HLUT/1 ", 7)) return fail(io, "BAD_COMMAND");
    const char *cmd = line + 7;
    if (!strcmp(cmd, "HELLO") || !strcmp(cmd, "PROBE"))
        return reply(io, "HLUT/1 VALIDATOR DW1 DW2 image stream no-panel\n");
    if (!strcmp(cmd, "DCLEAR")) return reply(io, "HLUT/1 DCLEARED\n");
    if (!strncmp(cmd, "DLOAD ", 6)) return packet(io, cmd + 6, buf, false, full, fast);
    if (!strncmp(cmd, "ILOAD ", 6)) return packet(io, cmd + 6, buf, true, full, fast);
    if (!strncmp(cmd, "DSTREAM ", 8)) return stream(io, cmd + 8, buf);
    return fail(io, "NO_PANEL");
}
