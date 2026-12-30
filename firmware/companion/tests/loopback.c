/* SPDX-License-Identifier: MIT
 * A transcript runner, not a serial tool. stdin holds little-endian length
 * prefixed host writes. Only an explicit grant may consume the next payload.
 * The protocol, bank encoder, scan state machine and RAM renderer are real.
 */
#include "panel_fake.h"
#include <stdio.h>
#include <stdlib.h>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

static uint8_t rx[HLUT_DW2_BYTES + 8];
static size_t pending_bytes, pos;
static const char *digest;
static bool abort_first, aborted;
static unsigned service_calls;
static uint64_t last_service, max_service_gap;

static bool next_transfer(void)
{
    if (pos != pending_bytes) exit(3);
    int lo = fgetc(stdin);
    if (lo == EOF) return false;
    int hi = fgetc(stdin);
    if (hi == EOF) exit(4);
    size_t n = (unsigned)lo + ((unsigned)hi << 8);
    if (!n || n > sizeof rx || fread(rx, 1, n, stdin) != n) exit(5);
    pending_bytes = n;
    pos = 0;
    return true;
}

const char *ce_version(void) { return "2.0.0-ce.1"; }
const char *ce_elf(void) { return digest; }
uint64_t ce_now_us(void) { return panel_mock.us; }
bool ce_connected(void) { return true; }
bool ce_board_ok(void) { return true; }
void ce_service(void)
{
    uint64_t gap = ce_now_us() - last_service;
    if (gap > max_service_gap) max_service_gap = gap;
    last_service = ce_now_us();
    ++service_calls;
}

void ce_memory_read(ce_memory *out)
{
    *out = (ce_memory){214000, 108000, 144000, 180000, 90000, 5800};
}

int ce_read(uint8_t *dst, size_t n, unsigned wait_ms)
{
    if (abort_first && panel_mock.scans && !aborted) {
        aborted = true;
        *dst = 0x18;
        return 1;
    }
    if (pos == pending_bytes) {
        if (wait_ms) panel_fake_advance(wait_ms * 1000u);
        return 0;
    }
    if (n > pending_bytes - pos) n = pending_bytes - pos;
    if (n > 61) n = 61;
    memcpy(dst, rx + pos, n);
    pos += n;
    panel_fake_advance(2);
    return (int)n;
}

bool ce_write(const char *msg, size_t n)
{
    if (!n || msg[n-1] != '\n') exit(6);
    printf("%lu ", (unsigned long)ce_now_us());
    if (fwrite(msg, 1, n, stdout) != n) exit(7);
    if (strstr(msg, "HLUT/1 DREADY ") || strstr(msg, "HLUT/1 IREADY ") ||
        strstr(msg, "HLUT/1 SREADY ") || strstr(msg, "HLUT/1 SCREDIT "))
        return next_transfer();
    return true;
}

int main(int argc, char **argv)
{
#ifdef _WIN32
    _setmode(0, _O_BINARY);
#endif
    if (argc != 3) return 2;
    digest = argv[1];
    abort_first = !strcmp(argv[2], "cancel");
    panel_mock.no_busy = !strcmp(argv[2], "silent");
    panel_mock.pof_stuck = !strcmp(argv[2], "power");
    if (!ce_panel_init()) return 8;
    while (next_transfer()) ce_session_step();
    printf("TEST otp=%u scans=%u pon=%u pof=%u uploads=%u ram=%08lx guard_us=%lu idle=%d\n",
           panel_mock.otp, panel_mock.scans, panel_mock.pon, panel_mock.pof, panel_mock.lut_count,
           (unsigned long)hlut_fnv(panel_mock.ram, sizeof panel_mock.ram),
           (unsigned long)max_service_gap, (int)ce_panel_idle());
    return panel_mock.errors || !service_calls ? 9 : 0;
}
