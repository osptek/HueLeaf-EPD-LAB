/* SPDX-License-Identifier: MIT */
/* Synchronous HLUT/1 companion. The transport task has exclusive ownership of
 * staging, panel operations and the ACK stream. No command interpreter, register
 * passthrough or execution at upload time. */
#include "ce.h"
#include "session_images.h"
#include "hlut_image_masks.h"
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define PREFIX "HLUT/1 "
#define CAPS "hueleaf-epd-lab-v1 dashboard-v1 dashboard-ram24 dashboard-rect28" \
             " dashboard-stream-v1 dashboard-scans210 scan-timer-us mem-v1" \
             " stop-can dclear community-v1 image-v1 dashboard-raster-v2 stream-u1"
#ifndef CE_EXTERNAL_IMAGES
#define IMAGE_CAPS " image-otp-only"
#else
#define IMAGE_CAPS " image-external"
#endif

enum {
    CAN_BYTE = 0x18, RX_FLUSH_LIMIT = 32768, STAGE_LIFE_US = 60000000,
    LINE_US = 2000000, LOAD_US = 10000000, IMAGE_US = 15000000,
    SEGMENT_US = 5000000, SPARE = 24 * 1024, DMA_BLOCK = 8192, STACK_MIN = 1024
};

typedef struct {
    uint8_t *bytes;
    unsigned size, format;
    uint32_t hash;
    uint64_t stamp, mask;
} upload;

typedef struct {
    uint8_t *bytes;
    hlut_program program;
    bool validated;
} packet_slot;

typedef struct {
    uint8_t header[8];
    unsigned seq, header_used, size, used;
    uint32_t hash;
    uint64_t deadline;
} incoming;

/* Store only fields measured on the board. The global index is implicit.
 * A scan never lasts anywhere near 2^29 us; low three bits store bank id. */
typedef struct {
    uint32_t start, elapsed, busy_and_bank;
} metric;
_Static_assert(sizeof(metric) == 12, "unexpected timing memory cost");

typedef struct {
    packet_slot slots[2];
    incoming rx;
    hlut_stream validation;
    hlut_status fault;
} pipe_state;

static upload staged;
static pipe_state stream;
static bool hello, power_unknown;
static char tx[384];

static bool reply(const char *fmt, ...)
{
    if (!ce_connected()) return false;
    va_list args;
    va_start(args, fmt);
    int n = vsnprintf(tx, sizeof tx, fmt, args);
    va_end(args);
    return n > 0 && (size_t)n < sizeof tx && ce_write(tx, (size_t)n);
}

static void clear_upload(void)
{
    free(staged.bytes);
    staged = (upload){0};
}

static void discard(void)
{
    uint8_t buf[128];
    for (unsigned i = 0; i < RX_FLUSH_LIMIT;) {
        int n = ce_read(buf, sizeof buf, 0);
        if (n <= 0 || (unsigned)n > sizeof buf) break;
        i += (unsigned)n;
    }
}

/* Require another HELLO after framing loss. Never let an old payload survive
 * an error or reconnect. A protocol reset does not clear the power latch. */
static void reject(const char *why)
{
    hello = false;
    clear_upload();
    if (ce_connected()) {
        discard();
        (void)reply(PREFIX "ERR %s\n", why);
    }
}

static bool idle(void)
{
    return !power_unknown && ce_panel_idle() && ce_board_ok();
}

static bool fits(const ce_memory *m, unsigned need, unsigned largest)
{
    return m->free >= SPARE + need && m->largest >= largest &&
           m->dma_largest >= DMA_BLOCK && m->stack >= STACK_MIN;
}

static bool memory_log(const char *stage, const ce_memory *m, uint64_t stamp)
{
    return reply(PREFIX "MEM stage=%s free=%u min=%u largest=%u "
                 "dma=%u dma_largest=%u stack=%u at_us=%llu\n",
                 stage, m->free, m->min, m->largest, m->dma, m->dma_largest,
                 m->stack, (unsigned long long)stamp);
}

static bool memory(const char *stage, unsigned need, unsigned largest)
{
    ce_memory m = {0};
    ce_memory_read(&m);
    return (!stage || memory_log(stage, &m, ce_now_us())) && fits(&m, need, largest);
}

static bool read_uint(const char **s, unsigned max, unsigned *out)
{
    unsigned n = 0, len = 0;
    while (**s >= '0' && **s <= '9') {
        if (++len > 5) return false;
        n = 10u * n + (unsigned)(*(*s)++ - '0');
    }
    if (!len || n > max) return false;
    *out = n;
    return true;
}

static bool read_hash(const char **s, uint32_t *out)
{
    uint32_t n = 0;
    for (unsigned i = 0; i < 8; ++i) {
        char c = **s;
        unsigned d;
        if (c >= '0' && c <= '9') d = (unsigned)(c - '0');
        else if (c >= 'a' && c <= 'f') d = (unsigned)(c - 'a' + 10);
        else if (c >= 'A' && c <= 'F') d = (unsigned)(c - 'A' + 10);
        else return false;
        n = (n << 4) | d;
        ++*s;
    }
    *out = n;
    return true;
}

static bool receive(uint8_t *dst, size_t n, uint64_t deadline)
{
    while (n) {
        if (!ce_connected() || !ce_board_ok() || ce_now_us() >= deadline) return false;
        int got = ce_read(dst, n, 20);
        if (got < 0 || (size_t)got > n || ce_now_us() > deadline) return false;
        n -= (size_t)got;
        dst += got;
        ce_service();
    }
    return true;
}

static uint64_t mask_for(unsigned fmt)
{
    if (fmt == 2) return hlut_image_mask(2);
#ifdef CE_EXTERNAL_IMAGES
    if (fmt == 9 || fmt == 3 || fmt == 13)
        return ce_external_image_mask(fmt);
#endif
    return 0;
}

static bool valid_upload(const upload *u)
{
    if (!u->bytes || u->hash != hlut_fnv(u->bytes, u->size)) return false;
    if (u->format)
        return u->mask == mask_for(u->format) &&
               hlut_check_image_mask(u->format, u->bytes, u->size, u->mask) == HLUT_OK;
    return hlut_parse(&stream.slots[0].program, u->bytes, u->size) == HLUT_OK;
}

static void load(const char *s, bool image)
{
    clear_upload();
    unsigned fmt = 0, size;
    uint32_t hash;
    if (image && (!read_uint(&s, 13, &fmt) || *s++ != ' ' || !hlut_image_size(fmt) || !mask_for(fmt))) {
        reject("IMAGE_FORMAT");
        return;
    }
    if (!read_uint(&s, image ? HLUT_MAX_IMAGE : HLUT_DW2_BYTES, &size) ||
        (image ? size != hlut_image_size(fmt) : size < 6u) ||
        *s++ != ' ' || !read_hash(&s, &hash) || *s) {
        reject("LENGTH");
        return;
    }
    if (!idle() || !memory(NULL, size, size) || !(staged.bytes = malloc(size))) {
        reject("NOT_READY");
        return;
    }
    staged.format = fmt;
    staged.size = size;
    staged.hash = hash;
    staged.mask = mask_for(fmt);
    uint64_t deadline = ce_now_us() + (image ? IMAGE_US : LOAD_US);
    for (unsigned pos = 0; pos < size;) {
        unsigned count = size - pos;
        if (image && count > HLUT_CREDIT) count = HLUT_CREDIT;
        bool sent = image ? reply(PREFIX "IREADY %u\n", pos) : reply(PREFIX "DREADY %u\n", size);
        if (!sent || !receive(staged.bytes + pos, count, deadline)) {
            reject("INCOMPLETE");
            return;
        }
        pos += count;
    }
    if (!valid_upload(&staged)) {
        reject("PAYLOAD");
        return;
    }
    staged.stamp = ce_now_us();
    if (!(image ? reply(PREFIX "ILOADED %u %08lx\n", fmt, (unsigned long)hash)
                : reply(PREFIX "DLOADED %08lx\n", (unsigned long)hash)))
        reject("LOST");
}

static unsigned le16(const uint8_t *p)
{
    return p[0] | ((unsigned)p[1] << 8);
}

static packet_slot *buffer(unsigned seq)
{
    return &stream.slots[(seq - 1u) & 1u];
}

static bool request(unsigned seq)
{
    if (stream.rx.seq || seq != stream.validation.next || seq > stream.validation.count)
        return false;
    buffer(seq)->validated = false;
    stream.rx = (incoming){.seq = seq, .deadline = ce_now_us() + SEGMENT_US};
    return reply(PREFIX "SREADY %u\n", seq);
}

/* At most one bounded read per call. The first byte of a segment index cannot
 * be CAN for a legal segment. CAN inside the payload is ordinary image data. */
static hlut_status pump(unsigned wait_ms)
{
    incoming *r = &stream.rx;
    if (!r->seq) return HLUT_OK;
    if (ce_now_us() >= r->deadline || !ce_connected()) return HLUT_CANCELLED;
    if (r->header_used < sizeof r->header) {
        size_t left = sizeof r->header - r->header_used;
        int n = ce_read(r->header + r->header_used, left, wait_ms);
        if (n < 0 || (size_t)n > left) return HLUT_CANCELLED;
        r->header_used += (unsigned)n;
        if (r->header_used && r->header[0] == CAN_BYTE) return HLUT_CANCELLED;
        if (r->header_used < sizeof r->header) return HLUT_OK;
        unsigned id = le16(r->header);
        r->size = le16(r->header + 2);
        r->hash = (uint32_t)le16(r->header + 4) | ((uint32_t)le16(r->header + 6) << 16);
        if (!id && !r->size && !r->hash) return HLUT_CANCELLED;
        if (id != r->seq || r->size < 6 || r->size > HLUT_DW2_BYTES) return HLUT_STREAM;
        return HLUT_OK;
    }
    if (r->used == r->size) return HLUT_OK;
    size_t left = r->size - r->used;
    unsigned credit = HLUT_CREDIT - r->used % HLUT_CREDIT;
    if (left > credit) left = credit;
    int n = ce_read(buffer(r->seq)->bytes + r->used, left, wait_ms);
    if (n < 0 || (size_t)n > left || ce_now_us() > r->deadline) return HLUT_CANCELLED;
    r->used += (unsigned)n;
    if (n && r->used < r->size && !(r->used % HLUT_CREDIT) &&
        !reply(PREFIX "SCREDIT %u %u\n", r->seq, r->used))
        return HLUT_CANCELLED;
    return HLUT_OK;
}

static bool received(void)
{
    return stream.rx.seq && stream.rx.size && stream.rx.used == stream.rx.size;
}

/* Validation is deliberately deferred to a scan boundary. Parsing a long
 * compressed plane in the BUSY polling loop could hide a real edge. */
static hlut_status accept_packet(void)
{
    incoming *r = &stream.rx;
    packet_slot *slot = buffer(r->seq);
    hlut_status rc = hlut_stream_add(&stream.validation, r->seq, r->hash, slot->bytes, r->size);
    if (rc != HLUT_OK) return rc;
    rc = hlut_parse(&slot->program, slot->bytes, r->size);
    if (rc == HLUT_OK) {
        slot->validated = true;
        r->seq = 0;
    }
    return rc;
}

static hlut_status prefill(unsigned seq)
{
    if (!request(seq)) return HLUT_CANCELLED;
    while (!received()) {
        ce_service();
        if (!ce_board_ok()) return HLUT_DRIVER;
        hlut_status rc = pump(20);
        if (rc != HLUT_OK) return rc;
    }
    return accept_packet();
}

/* Called by the driver only at places where cancellation is safe or can
 * be latched. Do not perform heap walks, blocking reads or serial logging. */
static bool poll_job(void)
{
    if (stream.fault != HLUT_OK) return true;
    if (!ce_connected()) stream.fault = HLUT_CANCELLED;
    else if (!ce_board_ok()) stream.fault = HLUT_DRIVER;
    else if (stream.rx.seq && !received()) stream.fault = pump(0);
    else {
        uint8_t ch;
        int n = ce_read(&ch, 1, 0);
        if (n) stream.fault = n < 0 || (n == 1 && ch == CAN_BYTE) ? HLUT_CANCELLED : HLUT_REJECTED;
    }
    return stream.fault != HLUT_OK;
}

static const char *status_text(hlut_status rc)
{
    if (rc == HLUT_OK) return "ESP_OK";
    if (rc == HLUT_CANCELLED) return "ESP_ERR_NOT_FINISHED";
    if (rc == HLUT_POWER_UNKNOWN) return "POWER_UNKNOWN";
    return "ESP_FAIL";
}

static void done(const char *name, hlut_status rc)
{
    if (rc == HLUT_POWER_UNKNOWN) power_unknown = true;
    if (rc != HLUT_OK) {
        hello = false;
        discard();
    }
    if (!memory("after", 0, 0) && rc == HLUT_OK) rc = HLUT_DRIVER;
    if (!ce_connected() || !ce_board_ok() || !ce_panel_idle() || power_unknown)
        rc = power_unknown ? HLUT_POWER_UNKNOWN : HLUT_DRIVER;
    if (rc != HLUT_OK) {
        hello = false;
        (void)reply("E6 failed reason=%s power_unknown=%u\n",
                    hlut_reason(rc), power_unknown ? 1u : 0u);
    }
    if (!reply(PREFIX "DONE e6 %s %s\n", name, status_text(rc))) hello = false;
}

static void image_play(upload job)
{
    hlut_status rc = HLUT_REJECTED;
    stream.fault = HLUT_OK;
    stream.rx.seq = 0;
    unsigned scans = 0;
    if (!reply(PREFIX "START e6 image\n")) {
        free(job.bytes);
        reject("LOST");
        return;
    }
    uint64_t start = ce_now_us();
    if (memory("pre", 0, 0) && idle() && !poll_job() && memory("ready", 0, 0) && !poll_job()) {
        if (job.format == 2) {
            rc = ce_panel_image(job.bytes, job.size, job.hash, poll_job);
            if (rc == HLUT_OK) scans = 1;
        }
#ifdef CE_EXTERNAL_IMAGES
        else {
            rc = ce_external_image_show(job.format, job.bytes, job.size, job.hash, poll_job, &scans);
        }
#endif
        if (!ce_panel_idle()) rc = HLUT_POWER_UNKNOWN;
        if (rc == HLUT_OK && !scans) rc = HLUT_DRIVER;
    }
    uint64_t elapsed = ce_now_us() - start;
    if (rc == HLUT_OK && !reply("E6 POF: ESP_OK\n")) rc = HLUT_CANCELLED;
    if (rc != HLUT_POWER_UNKNOWN && stream.fault != HLUT_OK) rc = stream.fault;
    if (!elapsed || !reply("E6 IMAGE format=%u bytes=%u fnv=%08lx scans=%u elapsed_us=%llu status=%s\n",
                           job.format, job.size, (unsigned long)job.hash, scans,
                           (unsigned long long)elapsed, status_text(rc))) {
        if (rc == HLUT_OK) rc = HLUT_DRIVER;
    }
    free(job.bytes);
    done("image", rc);
}

static bool commit_scan(metric *m, const hlut_program *p, unsigned local, unsigned bank,
                        const hlut_receipt *ack, uint64_t start, uint64_t end, uint64_t origin)
{
    unsigned units = p->data[p->bank[bank]];
    if (start < origin || end <= start || end - origin > UINT32_MAX ||
        ack->scan != local + 1 || ack->assertions != 1 || ack->releases != 1 || !ack->ended_idle ||
        ack->busy_us < units * 7500u || ack->busy_us > units * 16500u + 50000u ||
        ack->busy_us > ack->elapsed_us || ack->elapsed_us > end - start) return false;
    m->start = (uint32_t)(start - origin);
    m->elapsed = (uint32_t)(end - start);
    m->busy_and_bank = (ack->busy_us << 3) | bank;
    return true;
}

static hlut_status scan_all(metric *metrics, unsigned count, unsigned total,
                            uint64_t origin, unsigned *played)
{
    for (unsigned seq = 1; seq <= count; ++seq) {
        packet_slot *slot = buffer(seq);
        if (!slot->validated) return HLUT_STREAM;
        const hlut_program *p = &slot->program;
        if (seq > 1 && seq < count && !request(seq + 1)) return HLUT_CANCELLED;
        for (unsigned local = 0; local < p->scans; ++local) {
            if (*played >= total) return HLUT_STREAM;
            if (poll_job()) return stream.fault;
            unsigned bank = p->data[p->frame[local]];
            if (bank >= p->banks) return HLUT_BANK;
            hlut_receipt ack = {0};
            uint64_t start = ce_now_us();
            hlut_status rc = ce_panel_scan(p, local, &ack);
            uint64_t end = ce_now_us();
            if (rc != HLUT_OK) return rc;
            if (!commit_scan(&metrics[*played], p, local, bank, &ack, start, end, origin))
                return HLUT_DRIVER;
            ++*played;
            if (poll_job()) return stream.fault;
            if (received()) {
                rc = accept_packet();
                if (rc != HLUT_OK) return rc;
            }
        }
        slot->validated = false;
        /* Never wait with the panel powered for a slow or missing packet. */
        if (seq < count && !buffer(seq + 1)->validated) return HLUT_STREAM;
    }
    if (*played != total || (count > 1 && !hlut_stream_complete(&stream.validation))) return HLUT_STREAM;
    return HLUT_OK;
}

static bool emit_metrics(const metric *data, unsigned played, unsigned total,
                         bool multi, uint64_t elapsed)
{
    const char *tag = multi ? "STREAM" : "DASH";
    for (unsigned i = 0; i < played; ++i) {
        const metric *m = &data[i];
        if (i % 32u == 0) ce_service();
        if (!reply("E6 %s scan=%u bank=%u busy_us=%lu start_us=%lu elapsed_us=%lu\n",
                   tag, i+1, (unsigned)(m->busy_and_bank & 7u), (unsigned long)(m->busy_and_bank >> 3),
                   (unsigned long)m->start, (unsigned long)m->elapsed)) return false;
    }
    return reply("E6 %s%s scans=%u/%u elapsed_us=%llu\n",
                 tag, multi ? " stopped" : " phase=stopped", played, total,
                 (unsigned long long)elapsed);
}

static void free_packets(void)
{
    for (unsigned i = 0; i < 2; ++i) {
        free(stream.slots[i].bytes);
        stream.slots[i] = (packet_slot){0};
    }
    stream.rx.seq = 0;
}

/* For a single packet the caller transfers ownership of the staged bytes.
 * Streaming instead keeps one immutable program active and one spare slot. */
static void play(unsigned count, unsigned total, unsigned rate)
{
    bool multi = count > 1;
    const char *name = multi ? "stream" : "workbench";
    unsigned timing = total * sizeof(metric);
    unsigned request_bytes = timing + (multi ? 2u * HLUT_DW2_BYTES : 0u);
    unsigned largest = multi && timing < HLUT_DW2_BYTES ? HLUT_DW2_BYTES : timing;
    stream.fault = HLUT_OK;
    stream.rx.seq = 0;
    ce_memory pre = {0};
    ce_memory_read(&pre);
    uint64_t before = ce_now_us();
    if (!idle() || !fits(&pre, request_bytes, largest)) {
        free_packets();
        reject("MEMORY");
        return;
    }
    metric *report = malloc(timing);
    if (multi) for (unsigned i = 0; i < 2; ++i) stream.slots[i].bytes = malloc(HLUT_DW2_BYTES);
    if (!report || !stream.slots[0].bytes || (multi && !stream.slots[1].bytes)) {
        free_packets();
        free(report);
        reject("MEMORY");
        return;
    }
    if (multi) {
        hlut_status check = prefill(1);
        if (check == HLUT_OK) check = prefill(2);
        if (check != HLUT_OK) {
            free_packets();
            free(report);
            if (check == HLUT_CANCELLED) done(name, check);
            else reject("STREAM_HEADER");
            return;
        }
    }
    if (!idle() || !reply(PREFIX "START e6 %s\n", name) ||
        !memory_log("pre", &pre, before) || !memory("ready", 0, 0)) {
        free_packets();
        free(report);
        reject("NOT_READY");
        return;
    }

    hlut_status rc = HLUT_CANCELLED;
    uint64_t elapsed = 0;
    unsigned played = 0;
    if (!poll_job()) {
        unsigned pll = stream.slots[0].program.pll;
        rc = ce_panel_begin(pll, rate, poll_job);
        bool began = rc == HLUT_OK;
        if (began && !poll_job()) {
            uint64_t origin = ce_now_us();
            bool sent = multi ?
                reply("E6 STREAM powered ram_mhz=24 segments=%u total=%u units=%u\n",
                      count, total, (unsigned)stream.validation.bank[0]) :
                reply("E6 DASH phase=powered ram_mhz=%u frames=%u pll=%u\n", rate, total, pll);
            rc = sent ? scan_all(report, count, total, origin, &played) : HLUT_CANCELLED;
            elapsed = ce_now_us() - origin;
        }
        if (rc != HLUT_POWER_UNKNOWN && stream.fault != HLUT_OK) rc = stream.fault;
        stream.rx.seq = 0;
        /* All exits after begin converge here, including a failed begin. */
        hlut_status power = ce_panel_end();
        if (power != HLUT_OK || !ce_panel_idle()) rc = HLUT_POWER_UNKNOWN;
        else if (began && rc != HLUT_POWER_UNKNOWN && !reply("E6 POF: ESP_OK\n"))
            rc = HLUT_CANCELLED;
    }
    bool written = emit_metrics(report, played, total, multi, elapsed);
    if (rc == HLUT_OK && (!written || !elapsed || played != total)) rc = HLUT_DRIVER;
    free_packets();
    free(report);
    done(name, rc);
}

static void commit(const char *s, bool image)
{
    /* Every attempt consumes the ticket, even after a bad digest or expiry. */
    upload job = staged;
    staged = (upload){0};
    uint32_t sent_hash = 0;
    uint64_t now = ce_now_us();
    if (!job.bytes || (job.format != 0) != image || !read_hash(&s, &sent_hash) ||
        sent_hash != job.hash || now < job.stamp || now - job.stamp >= STAGE_LIFE_US ||
        !valid_upload(&job) || !idle() || (image ? *s != '\0' : (*s && strcmp(s, " 24")))) {
        free(job.bytes);
        reject("NOT_LOADED");
        return;
    }
    if (image) image_play(job);
    else {
        stream.slots[0].bytes = job.bytes;
        stream.slots[0].validated = true;
        play(1, stream.slots[0].program.scans, *s ? 24 : 12);
    }
}

static void command(const char *line)
{
    if (strncmp(line, PREFIX, sizeof PREFIX - 1u)) {
        reject("BAD_COMMAND");
        return;
    }
    const char *s = line + sizeof PREFIX - 1u;
    if (!strcmp(s, "HELLO")) {
        clear_upload();
        hello = false;
        const char *version = ce_version(), *elf = ce_elf();
        if (!version || !elf || strlen(elf) != 64 || strspn(elf, "0123456789abcdef") != 64 ||
            !*version || strlen(version) > 32 || strspn(version, "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ.-_") != strlen(version)) {
            reject("IDENTITY");
            return;
        }
        if (!idle()) {
            reject("PANEL_NOT_IDLE");
            return;
        }
        hello = reply(PREFIX "CAPS e6 240 240 " CAPS IMAGE_CAPS " version=%s elf=%s\n", version, elf);
    } else if (!strcmp(s, "DCLEAR")) {
        clear_upload();
        if (!reply(PREFIX "DCLEARED\n")) hello = false;
    } else if (!hello) reject("HELLO_REQUIRED");
    else if (!idle()) reject("PANEL_NOT_IDLE");
    else if (!strcmp(s, "PROBE")) {
        if (!memory("idle", 0, 0)) reject("MEMORY");
    } else if (!strcmp(s, "SLEEP")) {
        clear_upload();
        if (!reply(PREFIX "SLEEP ESP_OK\n")) hello = false;
    } else if (!strncmp(s, "DLOAD ", 6)) load(s+6, false);
    else if (!strncmp(s, "DPLAY ", 6)) commit(s+6, false);
    else if (!strncmp(s, "ILOAD ", 6)) load(s+6, true);
    else if (!strncmp(s, "IPLAY ", 6)) commit(s+6, true);
    else if (!strncmp(s, "DSTREAM ", 8)) {
        clear_upload();
        unsigned count, scans;
        s += 8;
        if (!read_uint(&s, HLUT_SEGMENTS, &count) || *s++ != ' ' ||
            !read_uint(&s, HLUT_SEGMENTS*HLUT_SCANS, &scans) || *s ||
            hlut_stream_begin(&stream.validation, count, scans) != HLUT_OK) {
            reject("STREAM_LENGTH");
            return;
        }
        play(count, scans, 24);
    } else reject("BAD_COMMAND");
}

void ce_session_step(void)
{
    ce_service();
    if (!ce_connected() || !ce_board_ok()) {
        clear_upload();
        hello = false;
        return;
    }
    if (staged.bytes && ce_now_us() - staged.stamp >= STAGE_LIFE_US) clear_upload();
    char line[HLUT_LINE+1];
    unsigned used = 0;
    bool cr = false;
    uint64_t until = 0;
    for (;;) {
        uint8_t c;
        int n = ce_read(&c, 1, 12);
        if (n < 0 || n > 1 || !ce_connected()) {
            clear_upload();
            hello = false;
            return;
        }
        if (until && ce_now_us() >= until) {
            reject("LINE_TIMEOUT");
            return;
        }
        if (!n) {
            if (!used && !cr) return;
            ce_service();
            continue;
        }
        if (!until) until = ce_now_us() + LINE_US;
        if (c == CAN_BYTE) {
            clear_upload();
            discard();
            return;
        }
        if (c == '\n') break;
        if (cr || c<32 || c>126 || used==HLUT_LINE) {
            if (c=='\r' && !cr) cr=true;
            else {
                reject("INVALID_LINE");
                return;
            }
        } else line[used++]=(char)c;
    }
    line[used]='\0';
    command(line);
}
