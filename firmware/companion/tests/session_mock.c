/* SPDX-License-Identifier: MIT */
/* Native-only fake board and deterministic input. No platform USB libraries. */
#include "ce.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

#define CHECK(test) do { if (!(test)) { \
    fprintf(stderr, "%s:%d failed: %s\n", __FILE__, __LINE__, #test); \
    exit(EXIT_FAILURE); \
} } while (0)

enum { NATIVE_BYTES = 28800, MAX_LINE_BYTES = 512 * 1024 };
static bool peer, connected = true, board_ok = true, idle = true, low_mem;
static uint64_t ticks;
static unsigned begin_count, end_count, scan_count, images, rate_seen, max_read;
static ce_poll progress;
static uint8_t queue[33000], wire[HLUT_DW2_BYTES], image[NATIVE_BYTES];
static size_t at, pending, wire_size;
static char log_text[MAX_LINE_BYTES];
static size_t log_size;
static unsigned segment_scans, n_units, active_segment, fail_segment;
static bool raw_frame, fail_tx;
static enum {
    NORMAL, BAD_HASH, WRONG_INDEX, BAD_TABLE, NO_PREFETCH, EARLY_STOP, STOP_ON_SCAN,
    BAD_POF, BAD_BEGIN, BAD_SCAN, BAD_EDGE, NO_IDLE, NO_LINK, NO_UPLOAD,
    BAD_IMAGE, CAN_HEADER, BAD_PREFETCH, QUEUED_CMD
} failure;

uint64_t ce_now_us(void) { return ticks; }
bool ce_connected(void) { return connected; }
bool ce_board_ok(void) { return board_ok; }
void ce_service(void) { }
void ce_memory_read(ce_memory *out)
{
    *out = (ce_memory){low_mem ? 100u : 192000u, 50000u, 130000u, 60000u, 50000u, 5000u};
}

/* These are fixture identities, not an approved device. */
static const char *mock_digest;
const char *ce_version(void) { return peer ? "2.0.0-ce.1" : "test-0"; }
const char *ce_elf(void)
{
    if (peer) return mock_digest;
    static char marker[65];
    memset(marker, '0', sizeof marker - 1);
    return marker;
}

static void append(const void *bytes, size_t n)
{
    if (at == pending) at = pending = 0;
    CHECK(n <= sizeof queue - pending);
    memcpy(queue + pending, bytes, n);
    pending += n;
}

static void put16(uint8_t *p, unsigned n)
{
    p[0] = (uint8_t)n;
    p[1] = (uint8_t)(n >> 8);
}

static size_t program(unsigned units, unsigned scans, bool raw, bool alternate)
{
    CHECK(units == 1 || units == 2);
    CHECK(scans > 0 && scans <= HLUT_SCANS);
    memset(wire, 0, sizeof wire);
    memcpy(wire, raw ? "DW2" : "DW1", 3);
    wire[3] = 7; wire[4] = 1; wire[5] = (uint8_t)scans;
    wire[6] = (uint8_t)units;
    wire[7] = alternate ? 2 : 1;
    size_t cursor = 7 + units * HLUT_SLOTS;
    for (unsigned i = 0; i < scans; ++i) {
        wire[cursor++] = 0;
        if (raw && !i) {
            wire[cursor++] = HLUT_RAW;
            /* A byte equal to CAN in a binary body is legal. */
            wire[cursor] = 0x18;
            cursor += HLUT_RAW_BYTES;
        } else {
            const uint8_t rect[] = {1, 13, 18, 24, 24, 0};
            memcpy(wire + cursor, rect, sizeof rect);
            cursor += sizeof rect;
        }
    }
    CHECK(cursor <= sizeof wire);
    return cursor;
}

static void segment(unsigned seq)
{
    active_segment = seq;
    uint8_t header[8] = {0};
    if (seq == fail_segment) {
        if (failure == EARLY_STOP) { append(header, 8); return; }
        if (failure == CAN_HEADER) { header[0] = 0x18; append(header, 1); return; }
        if (failure == NO_PREFETCH) return;
    }
    wire_size = program(n_units, segment_scans, raw_frame, failure == BAD_TABLE && seq == fail_segment);
    uint32_t hash = hlut_fnv(wire, wire_size);
    if (seq == fail_segment && (failure == BAD_HASH || failure == BAD_PREFETCH)) hash ^= 1;
    put16(header, seq + (failure == WRONG_INDEX && seq == fail_segment ? 1u : 0u));
    put16(header + 2, (unsigned)wire_size);
    put16(header + 4, (unsigned)(hash & 65535));
    put16(header + 6, (unsigned)(hash >> 16));
    append(header, 8);
    append(wire, wire_size > HLUT_CREDIT ? HLUT_CREDIT : wire_size);
}

bool ce_write(const char *src, size_t n)
{
    if (fail_tx || !connected) return false;
    if (peer) return fwrite(src, 1, n, stdout) == n && fflush(stdout) == 0;
    CHECK(n > 0 && src[n-1] == '\n' && strlen(src) == n);
    CHECK(log_size+n < sizeof log_text);
    memcpy(log_text+log_size, src, n);
    log_size += n;
    log_text[log_size] = '\0';
    unsigned index, offset;
    if (sscanf(src, "HLUT/1 SREADY %u", &index) == 1) {
        if (index > 2) CHECK(!idle);
        segment(index);
    } else if (sscanf(src, "HLUT/1 SCREDIT %u %u", &index, &offset) == 2) {
        CHECK(active_segment == index && offset % HLUT_CREDIT == 0 && offset < wire_size);
        size_t left = wire_size - offset;
        append(wire+offset, left > HLUT_CREDIT ? HLUT_CREDIT : left);
    } else if (sscanf(src, "HLUT/1 DREADY %u", &index) == 1) {
        if (failure != NO_UPLOAD) {
            CHECK(index == wire_size);
            append(wire, wire_size);
        }
    } else if (sscanf(src, "HLUT/1 IREADY %u", &offset) == 1) {
        CHECK(offset < NATIVE_BYTES && offset % HLUT_CREDIT == 0);
        unsigned left = NATIVE_BYTES-offset;
        append(image+offset, left > HLUT_CREDIT ? HLUT_CREDIT : left);
    } else if (!idle) {
        CHECK(!strstr(src, " scan=") && !strstr(src, "MEM ") && !strstr(src, "POF: ESP_OK"));
    }
    return true;
}

int ce_read(uint8_t *dst, size_t n, unsigned wait_ms)
{
    if (!connected) return -1;
    if (peer) {
        /* Give the Python peer a chance to supply bytes and CAN at every poll.
         * This line belongs only to the native test harness, never to HLUT. */
        char line[48];
        printf("?RX %lu %u\n", (unsigned long)n, wait_ms);
        fflush(stdout);
        if (!fgets(line, sizeof line, stdin)) { connected = false; return -1; }
        unsigned count;
        if (sscanf(line,"%u",&count) != 1 || count > n) return -1;
        if (count && fread(dst, 1, count, stdin) != count) return -1;
        if (!count) ticks += 1000u * wait_ms;
        return (int)count;
    }
    if (n > pending-at) n = pending-at;
    if (max_read && n > max_read) n = max_read;
    if (!n) { ticks += 1000u * wait_ms; return 0; }
    memcpy(dst, queue + at, n); at += n;
    return (int)n;
}

bool ce_panel_init(void) { return true; }
bool ce_panel_idle(void) { return idle; }

hlut_status ce_panel_image(const uint8_t *src, size_t n, uint32_t hash, ce_poll poll)
{
    CHECK(idle && n == NATIVE_BYTES && hlut_fnv(src, n) == hash);
    CHECK(hlut_check_image(2, src, n) == HLUT_OK);
    ++images;
    if (poll()) return HLUT_CANCELLED;
    ticks += 15;
    return failure == BAD_IMAGE ? HLUT_DRIVER : HLUT_OK;
}

hlut_status ce_panel_begin(unsigned pll, unsigned rate, ce_poll poll)
{
    CHECK(idle && (pll == 7 || pll == 4) && (rate == 12 || rate == 24));
    CHECK(peer || !active_segment || active_segment == 2);
    rate_seen=rate;
    progress=poll;
    ++begin_count;
    idle=false;
    if (failure==BAD_BEGIN) return HLUT_DRIVER;
    ticks+=1234;
    return poll() ? HLUT_CANCELLED : HLUT_OK;
}

hlut_status ce_panel_scan(const hlut_program *p, unsigned local, hlut_receipt *out)
{
    CHECK(!idle && p && p->data && local < p->scans);
    ++scan_count;
    unsigned bank = p->data[p->frame[local]];
    unsigned units = p->data[p->bank[bank]];
    uint32_t hold = units * 10000u;
    if (failure == NO_LINK) connected=false;
    if (failure == STOP_ON_SCAN) append("\x18",1);
    if (failure == QUEUED_CMD) append("HLUT/1 PROBE\n",13);
    size_t state = hlut_fnv(p->data,p->size);
    for (unsigned i=0; i<40; ++i) {
        if (progress() || peer) break;
    }
    CHECK(hlut_fnv(p->data,p->size)==state);
    ticks+=hold+400u;
    *out=(hlut_receipt){local+1u,hold,hold+400u,failure==BAD_EDGE?0u:1u,1,true};
    return failure==BAD_SCAN ? HLUT_DRIVER : HLUT_OK;
}

hlut_status ce_panel_end(void)
{
    CHECK(!idle);
    ++end_count;
    idle=failure!=NO_IDLE;
    return failure==BAD_POF ? HLUT_POWER_UNKNOWN : HLUT_OK;
}

static void reset(void)
{
    connected=board_ok=idle=true;
    low_mem=fail_tx=false;
    begin_count=end_count=scan_count=rate_seen=images=active_segment=fail_segment=0;
    failure=NORMAL;
    n_units=2;segment_scans=4;raw_frame=false;
    max_read=0;
    at=pending=log_size=0;
    log_text[0]='\0';
    memset(image,0x11,sizeof image);
}

static char *seen(const char *what) { return strstr(log_text, what); }
static void cmd(const char *str)
{
    CHECK(pending==at);
    append(str,strlen(str));
    ce_session_step();
}

static void hello_once(void)
{
    reset();
    cmd("HLUT/1 HELLO\r\n");
    CHECK(seen("CAPS e6 240 240 ") && seen("community-v1") && seen("image-otp-only"));
    CHECK(seen("stream-u1") && !seen("title-erase7"));
    cmd("HLUT/1 PROBE\n");
    CHECK(seen("MEM stage=idle"));
}

static void single(const char *action)
{
    wire_size=program(n_units,4,raw_frame,false);
    char line[112];
    uint32_t hash=hlut_fnv(wire,wire_size);
    snprintf(line,sizeof line,"HLUT/1 DLOAD %lu %08lx\n",(unsigned long)wire_size,(unsigned long)hash);
    cmd(line);
    if (!action) return;
    CHECK(seen("DLOADED "));
    snprintf(line,sizeof line,"HLUT/1 DPLAY %08lx%s\n",(unsigned long)hash,action);
    cmd(line);
}

static void stream_case(unsigned count)
{
    char line[90];
    snprintf(line,sizeof line,"HLUT/1 DSTREAM %u %u\n",count,count*segment_scans);
    cmd(line);
}

static void check_order(const char *role, const char *body)
{
    const char *start=seen(role), *pre=seen("MEM stage=pre "), *ready=seen("MEM stage=ready "),
        *pof=seen("POF: ESP_OK"), *part=seen(body), *after=seen("MEM stage=after "),
        *done=seen("HLUT/1 DONE e6 ");
    CHECK(start && pre && ready && pof && part && after && done);
    CHECK(start<pre && pre<ready && ready<pof && pof<part && part<after && after<done);
    if (strstr(role,"image")==NULL) {
        const char *powered=seen("powered ram_mhz=");
        CHECK(powered && ready<powered && powered<pof);
    }
}

static void image_play(void)
{
    char line[80];
    uint32_t hash=hlut_fnv(image,sizeof image);
    snprintf(line,sizeof line,"HLUT/1 ILOAD 2 %u %08lx\n",NATIVE_BYTES,(unsigned long)hash);
    cmd(line);
    if (!seen("ILOADED")) return;
    snprintf(line,sizeof line,"HLUT/1 IPLAY %08lx\n",(unsigned long)hash);
    cmd(line);
}

static void command_checks(void)
{
    hello_once();
    cmd("READ 0x40\n");
    CHECK(seen("ERR BAD_COMMAND") && !begin_count);
    hello_once();
    cmd("HLUT/1 TITLE24\n");
    CHECK(seen("ERR BAD_COMMAND") && !begin_count);
    hello_once();
    cmd("HLUT/1 DLOAD 30001 00000000\n");
    CHECK(seen("ERR LENGTH") && !begin_count);
    hello_once();
    cmd("HLUT/1 DSTREAM 17 30\n");
    CHECK(seen("ERR STREAM_LENGTH"));
    hello_once();
    cmd("HLUT/1 DSTREAM 2 421\n");
    CHECK(seen("ERR STREAM_LENGTH"));
    hello_once();
    cmd("HLUT/1 DLOAD 20 0000000!\n");
    CHECK(seen("ERR LENGTH"));
    hello_once();
    cmd("HLUT/1 PROBE\rjunk\n");
    CHECK(seen("ERR INVALID_LINE"));
    hello_once();
    cmd("HLUT/1 PR");
    CHECK(seen("ERR LINE_TIMEOUT"));
    hello_once();
    cmd("HLUT/1 ILOAD 9 28800 00000000\n");
    CHECK(seen("ERR IMAGE_FORMAT") && !seen("IREADY "));
    hello_once();
    cmd("HLUT/1 ILOAD 13 43200 00000000\n");
    CHECK(seen("ERR IMAGE_FORMAT"));
    hello_once();
    cmd("HLUT/1 ILOAD 3 43200 00000000\n");
    CHECK(seen("ERR IMAGE_FORMAT"));
    hello_once();
    cmd("HLUT/1 ILOAD 5 64800 00000000\n");
    CHECK(seen("ERR IMAGE_FORMAT"));
}

static void staging_checks(void)
{
    hello_once();
    low_mem=true;single(NULL);
    CHECK(seen("ERR NOT_READY") && !seen("DREADY ") && !begin_count);
    hello_once();
    failure=NO_UPLOAD;single(NULL);
    CHECK(seen("ERR INCOMPLETE") && !begin_count);
    hello_once();
    single(NULL);
    char play[80];
    snprintf(play,sizeof play,"HLUT/1 DPLAY %08lx\n",(unsigned long)hlut_fnv(wire,wire_size));
    cmd("HLUT/1 DCLEAR\n");
    cmd(play);
    CHECK(seen("DCLEARED") && seen("ERR NOT_LOADED") && !begin_count);
    hello_once();single(NULL);ticks+=60000000u;cmd(play);
    CHECK(seen("ERR NOT_LOADED") && !begin_count);
    hello_once();single(NULL);cmd("HLUT/1 DPLAY ffffffff\n");
    CHECK(seen("ERR NOT_LOADED") && !begin_count);
    hello_once();single(NULL);connected=false;ce_session_step();connected=true;
    cmd(play);
    CHECK(seen("ERR HELLO_REQUIRED") && !begin_count);
    hello_once();single(NULL);cmd("\x18");cmd(play);
    CHECK(seen("ERR NOT_LOADED") && !begin_count);
    hello_once();single(" 12");
    CHECK(seen("ERR NOT_LOADED") && !begin_count);
    hello_once();single("");
    CHECK(rate_seen==12 && begin_count==1 && end_count==1 && scan_count==4);
    CHECK(seen("DONE e6 workbench ESP_OK") && seen("phase=stopped scans=4/4"));
    check_order("START e6 workbench","E6 DASH scan=1 ");
    cmd(play);CHECK(begin_count==1 && seen("ERR NOT_LOADED"));
    hello_once();max_read=7;raw_frame=true;single(" 24");
    CHECK(rate_seen==24 && end_count==1 && seen("DONE e6 workbench ESP_OK"));
    hello_once();max_read=23;image_play();
    CHECK(images==1 && seen("IREADY 27648") && seen("DONE e6 image ESP_OK"));
    check_order("START e6 image","E6 IMAGE format=2");
    cmd("HLUT/1 SLEEP\n");CHECK(seen("SLEEP ESP_OK"));
    hello_once();image[1]=0x44;image_play();
    CHECK(!images && seen("ERR PAYLOAD"));
    hello_once();failure=BAD_IMAGE;image_play();
    CHECK(images==1 && !seen("POF: ESP_OK") && !seen("DONE e6 image ESP_OK"));
}

static void stream_checks(void)
{
    hello_once();max_read=3;n_units=1;stream_case(3);
    CHECK(begin_count==1 && end_count==1 && scan_count==12 && rate_seen==24);
    CHECK(seen("DONE e6 stream ESP_OK") && seen("units=1") && seen("STREAM stopped scans=12/12"));
    check_order("START e6 stream","E6 STREAM scan=1 ");
    hello_once();raw_frame=true;max_read=384;stream_case(4);
    CHECK(seen("SCREDIT 4 21504") && scan_count==16 && seen("DONE e6 stream ESP_OK"));
    hello_once();segment_scans=210;stream_case(16);
    CHECK(scan_count==3360 && seen("scan=3360 ") && seen("DONE e6 stream ESP_OK"));
    hello_once();failure=BAD_HASH;fail_segment=2;stream_case(2);
    CHECK(!begin_count && !seen("START e6 stream") && seen("ERR STREAM_HEADER"));
    hello_once();failure=WRONG_INDEX;fail_segment=1;stream_case(2);
    CHECK(!begin_count && seen("ERR STREAM_HEADER"));
    hello_once();failure=BAD_TABLE;fail_segment=2;stream_case(3);
    CHECK(!begin_count && seen("ERR STREAM_HEADER"));
    hello_once();failure=EARLY_STOP;fail_segment=1;stream_case(3);
    CHECK(!begin_count && seen("ESP_ERR_NOT_FINISHED"));
    hello_once();failure=CAN_HEADER;fail_segment=2;stream_case(3);
    CHECK(!begin_count && seen("ESP_ERR_NOT_FINISHED"));
    hello_once();failure=NO_PREFETCH;fail_segment=1;stream_case(3);
    CHECK(!begin_count && !seen("DONE e6 stream ESP_OK"));
    hello_once();failure=NO_PREFETCH;fail_segment=3;stream_case(3);
    CHECK(begin_count==1 && end_count==1 && scan_count==8 && !seen("DONE e6 stream ESP_OK"));
    hello_once();failure=BAD_PREFETCH;fail_segment=3;stream_case(3);
    CHECK(begin_count==1 && end_count==1 && scan_count<9 && !seen("DONE e6 stream ESP_OK"));
}

static void fault_checks(void)
{
    hello_once();failure=STOP_ON_SCAN;single("");
    CHECK(begin_count==1 && scan_count==1 && end_count==1 && seen("ESP_ERR_NOT_FINISHED"));
    hello_once();failure=QUEUED_CMD;single("");
    CHECK(scan_count==1 && end_count==1 && !seen("DONE e6 workbench ESP_OK"));
    hello_once();failure=BAD_EDGE;single("");
    CHECK(scan_count==1 && end_count==1 && !seen("DONE e6 workbench ESP_OK"));
    hello_once();failure=BAD_BEGIN;single("");
    CHECK(begin_count==1 && end_count==1 && !scan_count && !seen("DONE e6 workbench ESP_OK"));
    hello_once();failure=BAD_SCAN;single("");
    CHECK(scan_count==1 && end_count==1 && !seen("DONE e6 workbench ESP_OK"));
    hello_once();failure=NO_LINK;single("");
    CHECK(scan_count==1 && end_count==1 && !seen("DONE e6 workbench ESP_OK"));
    /* Last test: even another HELLO cannot clear the power-state latch. */
    hello_once();failure=BAD_POF;single("");
    CHECK(end_count==1 && seen("power_unknown=1") && !seen("POF: ESP_OK") &&
          !seen("DONE e6 workbench ESP_OK"));
    cmd("HLUT/1 HELLO\n");
    CHECK(seen("ERR PANEL_NOT_IDLE"));
}

int main(int argc, char **argv)
{
    if (argc==3 && !strcmp(argv[1],"--peer")) {
        mock_digest=argv[2];
        CHECK(strlen(mock_digest)==64);
#ifdef _WIN32
        _setmode(0, _O_BINARY);
        _setmode(1, _O_BINARY);
#endif
        reset();peer=true;
        while (connected) ce_session_step();
        return EXIT_SUCCESS;
    }
    if(argc!=1)return EXIT_FAILURE;
    command_checks();
    staging_checks();
    stream_checks();
    fault_checks();
    puts("HLUT companion session: parser, transfer, timing, cancellation and POF checks passed.");
    return EXIT_SUCCESS;
}
