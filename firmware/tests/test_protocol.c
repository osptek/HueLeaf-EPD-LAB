#include "hlut.h"
#include "hlut_image_masks.h"
#include "hlut_link.h"
#include "hlut_port.h"

#include <stdio.h>
#include <string.h>

static int checks;
#define CHECK(x) do { \
    ++checks; if (!(x)) { \
        fprintf(stderr, "check failed at %d: %s\n", __LINE__, #x); return 1; \
    } \
} while (0)

/* Synthetic packets. Never sent outside this process. */
static const uint8_t single[] = {
    'D','W','1',7,1,1,1, 0,0,0,0,0,0,0,0, 0,1, 0,0,24,24,2
};
static const uint8_t switches[] = {
    'D','W','1',7,2,3, 1,0,0,0,0,0,0,0,0, 1,0,0,0,0,0,0,0,0,
    0,0, 0,0, 1,0
};
static uint8_t data[HLUT_MAX_IMAGE + 1];

static int decoder(void)
{
    hlut_program p;
    CHECK(hlut_parse(&p, single, sizeof single) == HLUT_OK);
    CHECK(p.scans == 1 && p.estimated_ms == 115 && p.version == 1);
    CHECK(hlut_parse(&p, switches, sizeof switches) == HLUT_OK);
    CHECK(p.estimated_ms == 285);
    for (size_t i = 0; i < sizeof single; ++i) {
        CHECK(hlut_parse(&p, single, i) != HLUT_OK);
        CHECK(p.data == NULL);
    }
    CHECK(hlut_parse(&p, NULL, 0) == HLUT_ARGUMENT);
    CHECK(hlut_parse(NULL, single, sizeof single) == HLUT_ARGUMENT);
    memcpy(data, single, sizeof single);
    CHECK(hlut_parse(&p, data, sizeof single + 1) == HLUT_LENGTH);
    CHECK(hlut_parse(&p, data, HLUT_DW1_BYTES + 1) == HLUT_LENGTH);
    CHECK(hlut_parse(&p, data, HLUT_DW2_BYTES + 1) == HLUT_LENGTH);
    const uint8_t bad[][2] = {
        {0,0}, {2,'9'}, {3,1}, {4,0}, {4,9}, {5,0}, {5,211},
        {6,0}, {6,84}, {7,8}, {10,1}, {15,1}, {16,29}, {16,254}, {16,255},
        {17,217}, {18,217}, {19,0}, {20,0}, {21,8}
    };
    for (size_t i = 0; i < sizeof bad / sizeof *bad; ++i) {
        memcpy(data, single, sizeof single);
        data[bad[i][0]] = bad[i][1];
        CHECK(hlut_parse(&p, data, sizeof single) != HLUT_OK);
    }
    memset(data, 0, sizeof data);
    memcpy(data, single, 6);
    data[6] = 83;
    for (unsigned j = 0; j < 33; ++j) data[7+j] = (uint8_t)(j & 1u);
    CHECK(hlut_parse(&p, data, 673) == HLUT_TRACK);
    memset(data + 7, 0, 664);
    data[5] = 34;
    CHECK(hlut_parse(&p, data, 671+68) == HLUT_OK);
    data[5] = 35;
    CHECK(hlut_parse(&p, data, 671+70) == HLUT_TIME);
    /* Short, truncated and overlong runs. */
    memcpy(data, single, 16);
    data[2] = '2';
    data[16] = HLUT_RLE;
    data[17] = 1;
    data[18] = 0;
    data[19] = 255;
    CHECK(hlut_parse(&p, data, 20) == HLUT_PLANE);
    data[19] = 8;
    CHECK(hlut_parse(&p, data, 20) == HLUT_PLANE);
    data[17] = 146;
    data[18] = 1;
    memset(data + 19, 255, 402);
    CHECK(hlut_parse(&p, data, 421) == HLUT_PLANE);
    data[16] = HLUT_RAW;
    CHECK(hlut_parse(&p, data, 17 + HLUT_RAW_BYTES - 1) == HLUT_LENGTH);
    CHECK(hlut_parse(&p, data, 17 + HLUT_RAW_BYTES) == HLUT_OK);

    const unsigned formats[] = {2,9,3,13};
    CHECK(hlut_image_size(5) == 0 && hlut_image_size(8) == 0);
    for (unsigned j = 0; j < sizeof formats / sizeof *formats; ++j) {
        unsigned fmt = formats[j];
        size_t n = hlut_image_size(fmt);
        uint64_t valid = hlut_image_mask(fmt);
        unsigned chosen = 0;
        while (chosen < 64u && !(valid & (UINT64_C(1) << chosen))) ++chosen;
        CHECK(chosen < 64u);
        if (fmt == 2 || fmt == 9) {
            memset(data, 0x11, n);
        } else {
            CHECK(n == 43200);
            unsigned count = 0;
            for (unsigned code = 0; code < 64; ++code)
                if (valid & (UINT64_C(1) << code)) ++count;
            CHECK(count == 48);
            uint32_t all = chosen * UINT32_C(0x041041);
            for (size_t t=0; t<n; t+=3) {
                data[t]=(uint8_t)(all>>16);
                data[t+1]=(uint8_t)(all>>8);
                data[t+2]=(uint8_t)all;
            }
            /* Check every code in every bit alignment at the far side of the image. */
            for (unsigned spot=0; spot<4; ++spot) {
                unsigned shift=18u-6u*spot;
                for (unsigned code=0; code<64; ++code) {
                    uint32_t value=(all & ~(UINT32_C(63) << shift)) | ((uint32_t)code << shift);
                    data[n-3]=(uint8_t)(value>>16);
                    data[n-2]=(uint8_t)(value>>8);
                    data[n-1]=(uint8_t)value;
                    CHECK(hlut_check_image(fmt,data,n)==
                        ((valid & (UINT64_C(1) << code)) ? HLUT_OK : HLUT_IMAGE));
                }
            }
            data[n-3]=data[0];data[n-2]=data[1];data[n-1]=data[2];
        }
        CHECK(hlut_check_image(fmt, data, n) == HLUT_OK);
        CHECK(hlut_check_image(fmt, data, n-1) == HLUT_IMAGE);
        CHECK(hlut_check_image(fmt, data, n+1) == HLUT_IMAGE);
    }
    CHECK(hlut_check_image(0, data, 0) == HLUT_IMAGE);
    data[0] = 0x14;
    CHECK(hlut_check_image(2, data, 28800) == HLUT_IMAGE);
    data[0] = 0x71;
    CHECK(hlut_check_image(9, data, 28800) == HLUT_IMAGE);
    memset(data,0xff,HLUT_MAX_IMAGE);
    const uint64_t offset = hlut_image_mask(13) << 16;
    CHECK(hlut_check_image_mask(13,data,HLUT_MAX_IMAGE,offset)==HLUT_OK);
    CHECK(hlut_check_image_mask(3,data,HLUT_MAX_IMAGE,offset)==HLUT_OK);
    CHECK(hlut_check_image_mask(13,data,HLUT_MAX_IMAGE,offset|1u)==HLUT_IMAGE);
    CHECK(hlut_check_image_mask(13,data,HLUT_MAX_IMAGE,offset<<1)==HLUT_IMAGE);
    CHECK(hlut_check_image(13,data,HLUT_MAX_IMAGE)==HLUT_IMAGE);
    memset(data,0,HLUT_MAX_IMAGE);
    CHECK(hlut_check_image_mask(13,data,HLUT_MAX_IMAGE,offset)==HLUT_IMAGE);
    CHECK(hlut_check_image_mask(2,data,28800,offset)==HLUT_IMAGE);
    return 0;
}

static int stream_rules(void)
{
    hlut_stream s;
    const uint32_t h = hlut_fnv(single, sizeof single);
    CHECK(hlut_stream_begin(&s, 1, 1) == HLUT_STREAM);
    CHECK(hlut_stream_begin(&s, 17, 17) == HLUT_STREAM);
    CHECK(hlut_stream_begin(&s, 16, 3361) == HLUT_STREAM);
    CHECK(hlut_stream_begin(&s, 16, 16) == HLUT_OK);
    for (unsigned j = 1; j <= 16; ++j)
        CHECK(hlut_stream_add(&s, j, h, single, sizeof single) == HLUT_OK);
    CHECK(hlut_stream_complete(&s));
    CHECK(hlut_stream_add(&s, 17, h, single, sizeof single) == HLUT_STREAM);
    CHECK(!hlut_stream_complete(&s));
    CHECK(hlut_stream_begin(&s, 2, 2) == HLUT_OK);
    CHECK(hlut_stream_add(&s, 2, h, single, sizeof single) == HLUT_STREAM);
    CHECK(hlut_stream_begin(&s, 2, 2) == HLUT_OK);
    CHECK(hlut_stream_add(&s, 1, h+1, single, sizeof single) == HLUT_CHECKSUM);
    CHECK(hlut_stream_begin(&s, 2, 212) == HLUT_OK);
    CHECK(hlut_stream_add(&s, 1, h, single, sizeof single) == HLUT_STREAM);
    CHECK(hlut_stream_begin(&s, 2, 2) == HLUT_OK);
    CHECK(hlut_stream_add(&s, 1, h, single, sizeof single) == HLUT_OK);
    memcpy(data, single, sizeof single);
    data[7] = 1;
    CHECK(hlut_stream_add(&s, 2, hlut_fnv(data, sizeof single), data, sizeof single) == HLUT_STREAM);
    CHECK(!hlut_stream_complete(&s));
    return 0;
}

typedef struct {
    unsigned fail, starts, wait, scans, off;
    bool cancel;
} fake_port;

static bool approved(void *ctx, const hlut_program *p, unsigned rate)
{
    return ((fake_port *)ctx)->fail != 1 && p->scans == 3 && rate == 24;
}
static bool preflight(void *ctx, const hlut_program *p)
{
    return ((fake_port *)ctx)->fail != 2 && p->pll == 7;
}
static bool cancelled(void *ctx)
{
    fake_port *f = ctx;
    return f->cancel || (f->fail == 3 && f->scans > 0);
}
static bool begin(void *ctx, unsigned pll, unsigned rate)
{
    fake_port *f = ctx;
    ++f->starts;
    return pll == 7 && rate == 24 && f->fail != 4;
}
static bool guard(void *ctx, unsigned delay)
{
    fake_port *f = ctx;
    f->wait += delay;
    return f->fail != 5;
}
static bool load(void *ctx, const uint8_t *levels, unsigned units)
{
    return ((fake_port *)ctx)->fail != 6 && levels[3] == 0 && units == 1;
}
static bool run(void *ctx, const hlut_program *p, unsigned i, hlut_receipt *r)
{
    fake_port *f = ctx;
    ++f->scans;
    *r = (hlut_receipt){ i+1, 10000, 15000, 1, 1, true };
    if (f->fail == 7) r->releases = 0;
    if (f->fail == 8) r->assertions = 2;
    if (f->fail == 9) r->busy_us = 10;
    if (f->fail == 10) r->ended_idle = false;
    if (f->fail == 11) r->scan = 2;
    if (f->fail == 12) { r->elapsed_us = 90000; r->busy_us = 80000; }
    return p->scans == 3;
}
static bool off(void *ctx)
{
    fake_port *f = ctx;
    ++f->off;
    return f->fail != 13;
}

static int guards(void)
{
    fake_port f = {0};
    hlut_guard g = {0};
    hlut_port port = {&f, approved, preflight, cancelled, begin, guard, load, run, off};
    hlut_ticket ticket;
    unsigned n;
    const uint32_t h = hlut_fnv(switches, sizeof switches);
    CHECK(hlut_stage(&ticket, switches, sizeof switches, h + 1, 0) == HLUT_CHECKSUM);
    CHECK(hlut_stage(&ticket, switches, sizeof switches, h, 100) == HLUT_OK);
    CHECK(hlut_run(&g, &port, &ticket, h, 24, 60100, &n) == HLUT_REJECTED);
    CHECK(hlut_stage(&ticket, switches, sizeof switches, h, 0) == HLUT_OK);
    CHECK(hlut_run(&g, &port, &ticket, h, 25, 10, &n) == HLUT_REJECTED);
    CHECK(hlut_stage(&ticket, switches, sizeof switches, h, 0) == HLUT_OK);
    CHECK(hlut_run(&g, NULL, &ticket, h, 24, 1, &n) == HLUT_ARGUMENT);
    hlut_port no_loader = port;
    no_loader.load_lut = NULL;
    CHECK(hlut_stage(&ticket, switches, sizeof switches, h, 0) == HLUT_OK);
    CHECK(hlut_run(&g, &no_loader, &ticket, h, 24, 1, &n) == HLUT_ARGUMENT);
    CHECK(ticket.packet == NULL);
    CHECK(f.starts == 0);
    for (unsigned fault = 0; fault <= 13; ++fault) {
        f = (fake_port){.fail=fault};
        CHECK(hlut_stage(&ticket, switches, sizeof switches, h, 0) == HLUT_OK);
        hlut_status rc = hlut_run(&g, &port, &ticket, h, 24, 1, &n);
        CHECK(!g.busy && ticket.packet == NULL);
        CHECK(f.starts == f.off);
        if (!fault) {
            CHECK(rc == HLUT_OK && f.wait == 20 && n == 3);
            CHECK(hlut_run(&g, &port, &ticket, h, 24, 2, &n) == HLUT_REJECTED);
        } else if (fault <= 2) {
            CHECK(rc == HLUT_REJECTED && f.starts == 0);
        } else if (fault == 3) {
            CHECK(rc == HLUT_CANCELLED && n == 1);
        } else if (fault <= 12) {
            CHECK(rc == HLUT_DRIVER && n == 0);
        } else {
            CHECK(rc == HLUT_POWER_UNKNOWN && g.power_unknown && f.off == 1);
            CHECK(hlut_stage(&ticket, switches, sizeof switches, h, 3) == HLUT_OK);
            CHECK(hlut_run(&g, &port, &ticket, h, 24, 4, &n) == HLUT_POWER_UNKNOWN);
            CHECK(f.starts == 1);
        }
    }
    return 0;
}

typedef struct {
    uint8_t input[70000];
    size_t pos, n, sent;
    char log[2048];
    uint64_t ms;
} device;
static device dev;

static int receive(void *ctx, uint8_t *dest, size_t size, unsigned wait)
{
    device *d = ctx;
    if (d->pos == d->n) { d->ms += wait; return 0; }
    if (size > d->n - d->pos) size = d->n - d->pos;
    if (size > 17) size = 17;
    memcpy(dest, d->input + d->pos, size);
    d->pos += size;
    return (int)size;
}
static bool transmit(void *ctx, const char *msg, size_t size)
{
    device *d = ctx;
    if (size >= sizeof d->log - d->sent) return false;
    memcpy(d->log + d->sent, msg, size);
    d->sent += size;
    d->log[d->sent] = 0;
    return true;
}
static uint64_t millis(void *ctx) { return ((device *)ctx)->ms; }
static void command(const char *msg)
{
    memset(&dev, 0, sizeof dev);
    dev.n = strlen(msg);
    memcpy(dev.input, msg, dev.n);
}
static void append(const uint8_t *buf, size_t n)
{
    memcpy(dev.input + dev.n, buf, n);
    dev.n += n;
}
static void header(unsigned seq, unsigned n, uint32_t fnv)
{
    uint8_t h[8] = {(uint8_t)seq,0,(uint8_t)n,(uint8_t)(n>>8)};
    for (unsigned i=0; i<4; ++i) h[4+i] = (uint8_t)(fnv >> (8*i));
    append(h, 8);
}
static bool verify(void)
{
    const hlut_io io = {&dev, receive, transmit, millis};
    return hlut_verify_one(&io, data, sizeof data);
}
static int usb(void)
{
    char msg[100];
    command("HLUT/1 HELLO\r\n");
    CHECK(verify() && strstr(dev.log, "VALIDATOR") && !strstr(dev.log, "CAPS"));
    command("HLUT/1 PROBE\n");
    CHECK(verify() && strstr(dev.log, "no-panel"));
    command("HLUT/1 HELLO\r \n");
    CHECK(!verify());
    command("HLUT/1 DLOAD +22 00000000\n");
    CHECK(!verify());
    command("HLUT/1 DLOAD 22 ffffffffX\n");
    CHECK(!verify());
    command("HLUT/1 DLOAD 22 00000000\n");
    CHECK(!verify() && dev.ms==10000);
    const uint32_t h = hlut_fnv(single, sizeof single);
    snprintf(msg,sizeof msg,"HLUT/1 DLOAD %u %08lx\n",(unsigned)sizeof single,(unsigned long)h);
    command(msg); append(single,sizeof single);
    CHECK(verify() && strstr(dev.log, "VALIDATED program"));
    CHECK(!strstr(dev.log, "DLOADED"));
    command("HLUT/1 DPLAY 00000000 24\n");
    CHECK(!verify() && strstr(dev.log, "NO_PANEL") && !strstr(dev.log, "DONE"));
    command("HLUT/1 IPLAY 00000000\n");
    CHECK(!verify() && !strstr(dev.log, "DONE"));
    command("HLUT/1 DSTREAM 2 2\n");
    header(1, sizeof single, h);append(single,sizeof single);
    header(2, sizeof single, h);append(single,sizeof single);
    CHECK(verify() && strstr(dev.log,"SREADY 2") && strstr(dev.log,"VALIDATED stream"));
    CHECK(!strstr(dev.log,"START") && !strstr(dev.log,"DONE"));
    command("HLUT/1 DSTREAM 2 2\n"); header(0,0,0);
    CHECK(!verify() && strstr(dev.log,"CANCELLED"));
    command("HLUT/1 DSTREAM 2 2\n"); { uint8_t can=0x18;append(&can,1); }
    CHECK(!verify() && strstr(dev.log,"CANCELLED"));
    static uint8_t raw[17 + HLUT_RAW_BYTES];
    memcpy(raw, single, 16); raw[2]='2';raw[16]=HLUT_RAW;
    memset(raw+17,0x18,HLUT_RAW_BYTES);
    command("HLUT/1 DSTREAM 2 2\n");
    header(1,sizeof raw,hlut_fnv(raw,sizeof raw));append(raw,sizeof raw);
    header(2,sizeof single,h);append(single,sizeof single);
    CHECK(verify() && strstr(dev.log,"SCREDIT 1 3072") && strstr(dev.log,"SCREDIT 1 21504"));
    memset(data, 0x11, 28800);
    snprintf(msg,sizeof msg,"HLUT/1 ILOAD 2 28800 %08lx\n",(unsigned long)hlut_fnv(data,28800));
    command(msg);append(data,28800);
    CHECK(verify() && strstr(dev.log,"IREADY 27648") && strstr(dev.log,"VALIDATED image"));
    const hlut_io io = {&dev, receive, transmit, millis};
    const uint64_t shifted = hlut_image_mask(13) << 16;
    memset(data,0xff,43200);
    snprintf(msg,sizeof msg,"HLUT/1 ILOAD 13 43200 %08lx\n",(unsigned long)hlut_fnv(data,43200));
    command(msg);append(data,43200);
    CHECK(hlut_verify_one_with_masks(&io,data,sizeof data,shifted,hlut_image_mask(3)));
    command(msg);append(data,43200);
    CHECK(!hlut_verify_one_with_masks(&io,data,sizeof data,hlut_image_mask(13),shifted));
    snprintf(msg,sizeof msg,"HLUT/1 ILOAD 3 43200 %08lx\n",(unsigned long)hlut_fnv(data,43200));
    command(msg);append(data,43200);
    CHECK(hlut_verify_one_with_masks(&io,data,sizeof data,hlut_image_mask(13),shifted));
    command(msg);append(data,43200);
    CHECK(!hlut_verify_one_with_masks(&io,data,sizeof data,shifted,hlut_image_mask(3)));
    return 0;
}

int main(void)
{
    if (decoder() || stream_rules() || guards() || usb()) return 1;
    printf("%d protocol checks passed\n", checks);
    return 0;
}
