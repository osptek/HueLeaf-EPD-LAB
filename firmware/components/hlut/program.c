#include "hlut.h"
#include "hlut_image_masks.h"
#include <string.h>

_Static_assert(HLUT_DW2_BYTES < UINT16_MAX, "short offsets must fit");
_Static_assert(HLUT_PIXELS * 3u == HLUT_RAW_BYTES * 8u, "inconsistent raw packing");

const char *hlut_reason(hlut_status status)
{
    static const char *const names[] = {
        "ok", "argument", "header", "length", "bank", "track", "rectangle",
        "plane", "duration", "image", "checksum", "stream", "cancelled",
        "rejected", "driver", "power_unknown"
    };
    return (unsigned)status < sizeof names / sizeof *names ? names[status] : "unknown";
}

uint32_t hlut_fnv(const uint8_t *data, size_t size)
{
    uint32_t result = UINT32_C(2166136261);
    for (size_t i = 0; i < size; ++i)
        result = (result ^ data[i]) * UINT32_C(16777619);
    return result;
}

static unsigned le16(const uint8_t *p)
{
    return (unsigned)p[0] + ((unsigned)p[1] << 8);
}

/* Parse a plane once without an output callback during validation. The optional
 * callback path is used only after the whole program has been accepted. */
static hlut_status expand(const uint8_t *data, size_t bytes, hlut_row_fn row, void *ctx)
{
    uint8_t line[HLUT_SIDE];
    unsigned pixels = 0;
    for (size_t pos = 0; pos < bytes;) {
        uint8_t token = data[pos++];
        unsigned run = (token >> 3) + 1u;
        if (run == 32) {
            if (pos == bytes) return HLUT_PLANE;
            run += data[pos++];
        }
        if (run > HLUT_PIXELS - pixels) return HLUT_PLANE;
        if (!row) {
            pixels += run;
            continue;
        }
        while (run) {
            unsigned x = pixels % HLUT_SIDE, take = HLUT_SIDE - x;
            if (take > run) take = run;
            memset(line + x, token & 7u, take);
            pixels += take;
            run -= take;
            if (x + take == HLUT_SIDE && !row(ctx, pixels / HLUT_SIDE - 1u, line))
                return HLUT_CANCELLED;
        }
    }
    return pixels == HLUT_PIXELS ? HLUT_OK : HLUT_PLANE;
}

static hlut_status parse_body(hlut_program *p, const uint8_t *src, size_t n)
{
    if (n < 6 || n > HLUT_DW2_BYTES) return HLUT_LENGTH;
    if (src[0] != 'D' || src[1] != 'W' || (src[2] != '1' && src[2] != '2'))
        return HLUT_HEADER;
    p->version = (uint8_t)(src[2] - '0');
    if (p->version == 1 && n > HLUT_DW1_BYTES) return HLUT_LENGTH;
    p->pll = src[3];
    p->banks = src[4];
    p->scans = src[5];
    if ((p->pll != 4 && p->pll != 7) ||
        !p->banks || p->banks > HLUT_BANKS || !p->scans || p->scans > HLUT_SCANS)
        return HLUT_HEADER;
    size_t pos = 6;
    for (unsigned b = 0; b < p->banks; ++b) {
        if (pos >= n) return HLUT_LENGTH;
        p->bank[b] = (uint16_t)pos;
        unsigned units = src[pos++];
        if (!units || units > HLUT_UNITS) return HLUT_BANK;
        if (n - pos < units * HLUT_SLOTS) return HLUT_LENGTH;
        for (unsigned k = 0; k < HLUT_SLOTS; ++k) {
            unsigned phases = 1;
            for (unsigned u = 0; u < units; ++u, ++pos) {
                if (src[pos] >= HLUT_SLOTS || (k == HLUT_HOLD && src[pos]))
                    return HLUT_TRACK;
                if (u && src[pos] != src[pos - 1] && ++phases > HLUT_PHASES)
                    return HLUT_TRACK;
            }
        }
    }
    unsigned previous = HLUT_BANKS;
    for (unsigned s = 0; s < p->scans; ++s) {
        if (n - pos < 2) return HLUT_LENGTH;
        p->frame[s] = (uint16_t)pos;
        unsigned b = src[pos++], tag = src[pos++];
        if (b >= p->banks) return HLUT_BANK;
        if (b != previous) p->estimated_ms += 60u;
        p->estimated_ms += 45u + src[p->bank[b]] * (p->pll == 4 ? 16u : 10u);
        previous = b;
        if (p->estimated_ms > HLUT_PROGRAM_MS) return HLUT_TIME;
        if (p->version == 2 && tag == HLUT_RAW) {
            if (n - pos < HLUT_RAW_BYTES) return HLUT_LENGTH;
            pos += HLUT_RAW_BYTES;
        } else if (p->version == 2 && tag == HLUT_RLE) {
            if (n - pos < 2) return HLUT_LENGTH;
            unsigned bytes = le16(src + pos);
            pos += 2;
            if (n - pos < bytes) return HLUT_LENGTH;
            if (expand(src + pos, bytes, NULL, NULL) != HLUT_OK) return HLUT_PLANE;
            pos += bytes;
        } else {
            if (tag > HLUT_RECTS) return HLUT_RECT;
            if (n - pos < 5u * tag) return HLUT_LENGTH;
            for (unsigned j = 0; j < tag; ++j, pos += 5) {
                const uint8_t *r = src + pos;
                if (!r[2] || !r[3] || r[0] + r[2] > HLUT_SIDE ||
                    r[1] + r[3] > HLUT_SIDE || r[4] >= HLUT_SLOTS)
                    return HLUT_RECT;
            }
        }
    }
    if (pos != n) return HLUT_LENGTH;
    p->data = src;
    p->size = n;
    return HLUT_OK;
}

hlut_status hlut_parse(hlut_program *out, const uint8_t *data, size_t size)
{
    if (!out) return HLUT_ARGUMENT;
    *out = (hlut_program){0};
    if (!data) return HLUT_ARGUMENT;
    hlut_status rc = parse_body(out, data, size);
    if (rc != HLUT_OK) *out = (hlut_program){0};
    return rc;
}

hlut_status hlut_render(const hlut_program *p, unsigned scan, hlut_row_fn row, void *ctx)
{
    if (!p || !p->data || !row || scan >= p->scans || scan >= HLUT_SCANS)
        return HLUT_ARGUMENT;
    size_t pos = p->frame[scan];
    if (pos > p->size || p->size - pos < 2) return HLUT_LENGTH;
    uint8_t tag = p->data[pos + 1];
    const uint8_t *body = p->data + pos + 2;
    size_t space = p->size - pos - 2;
    if (p->version == 2 && tag == HLUT_RLE) {
        if (space < 2 || le16(body) > space - 2) return HLUT_LENGTH;
        return expand(body + 2, le16(body), row, ctx);
    }
    bool raw = p->version == 2 && tag == HLUT_RAW;
    if (raw && space < HLUT_RAW_BYTES) return HLUT_LENGTH;
    if (!raw && (tag > HLUT_RECTS || space < 5u * tag)) return HLUT_RECT;
    uint8_t line[HLUT_SIDE];
    for (unsigned y = 0; y < HLUT_SIDE; ++y) {
        if (raw) {
            for (unsigned x = 0; x < HLUT_SIDE; x += 8, body += 3) {
                uint32_t bits = (uint32_t)le16(body) + ((uint32_t)body[2] << 16);
                for (unsigned j = 0; j < 8; ++j, bits >>= 3)
                    line[x + j] = (uint8_t)(bits & 7u);
            }
        } else {
            memset(line, HLUT_HOLD, sizeof line);
            for (unsigned i = 0; i < tag; ++i) {
                const uint8_t *r = body + 5u * i;
                if (r[0] + r[2] > HLUT_SIDE || r[4] >= HLUT_SLOTS)
                    return HLUT_RECT;
                if (r[1] <= y && y < (unsigned)r[1] + r[3])
                    memset(line + r[0], r[4], r[2]);
            }
        }
        if (!row(ctx, y, line)) return HLUT_CANCELLED;
    }
    return HLUT_OK;
}

size_t hlut_image_size(unsigned format)
{
    switch (format) {
    case 2: case 9: return HLUT_PIXELS / 2u;
    case 3: case 13: return HLUT_MAX_IMAGE;
    default: return 0;
    }
}

hlut_status hlut_check_image(unsigned format, const uint8_t *data, size_t size)
{
    return hlut_check_image_mask(format, data, size, hlut_image_mask(format));
}

hlut_status hlut_check_image_mask(unsigned format, const uint8_t *data, size_t size,
                                  uint64_t valid)
{
    if (!data || !size || size != hlut_image_size(format)) return HLUT_IMAGE;
    if (!valid) return HLUT_IMAGE;
    if (format == 2 || format == 9) {
        if (valid != hlut_image_mask(format)) return HLUT_IMAGE;
        for (size_t i = 0; i < size; ++i) {
            if (!(valid & (1u << (data[i] & 15u))) ||
                !(valid & (1u << (data[i] >> 4))))
                return HLUT_IMAGE;
        }
    } else {
        unsigned count = 0;
        for (uint64_t bits = valid; bits; bits &= bits-1u) ++count;
        if (count != 48u) return HLUT_IMAGE;
        /* Four original 6-bit codes per three bytes, most significant first. */
        for (size_t i = 0; i < size; i += 3) {
            const uint32_t group = ((uint32_t)data[i] << 16)
                | ((uint32_t)data[i + 1] << 8) | (uint32_t)data[i + 2];
            for (unsigned j = 0; j < 4; ++j) {
                unsigned code = (group >> (18u - 6u*j)) & 63u;
                if (!(valid & (UINT64_C(1) << code))) return HLUT_IMAGE;
            }
        }
    }
    return HLUT_OK;
}

hlut_status hlut_stream_begin(hlut_stream *s, unsigned segments, unsigned scans)
{
    if (!s) return HLUT_ARGUMENT;
    *s = (hlut_stream){0};
    if (segments < 2 || segments > HLUT_SEGMENTS || scans < segments ||
        scans > segments * HLUT_SCANS) return HLUT_STREAM;
    s->next = 1;
    s->count = segments;
    s->remaining = scans;
    return HLUT_OK;
}

hlut_status hlut_stream_add(hlut_stream *s, unsigned seq, uint32_t check,
                            const uint8_t *packet, size_t size)
{
    if (!s) return HLUT_ARGUMENT;
    hlut_status rc = HLUT_STREAM;
    if (s->next && s->next <= s->count && seq == s->next) {
        hlut_program p;
        rc = hlut_parse(&p, packet, size);
        if (rc == HLUT_OK && hlut_fnv(packet, size) != check) rc = HLUT_CHECKSUM;
        if (rc == HLUT_OK) {
            unsigned later = s->count - seq;
            const uint8_t *bank = packet + p.bank[0];
            if (p.banks != 1 || p.pll != 7 || bank[0] > 2 ||
                s->remaining < p.scans + later ||
                s->remaining > p.scans + later * HLUT_SCANS ||
                (seq > 1 && (s->bank[0] != bank[0] ||
                             memcmp(s->bank, bank, 1u + (unsigned)bank[0] * HLUT_SLOTS)))) {
                rc = HLUT_STREAM;
            } else {
                if (seq == 1) memcpy(s->bank, bank, 1u + (unsigned)bank[0] * HLUT_SLOTS);
                s->remaining -= p.scans;
                ++s->next;
                return HLUT_OK;
            }
        }
    }
    *s = (hlut_stream){0};
    return rc;
}

bool hlut_stream_complete(const hlut_stream *s)
{
    return s && s->count >= 2 && s->next == s->count + 1 && s->remaining == 0;
}
