/* Inspect local files or binary stdin. No serial transport. */
#include "hlut.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

static uint8_t buffer[HLUT_MAX_IMAGE + 1];

static int problem(const char *why)
{
    fprintf(stderr, "dw_check: %s\n", why);
    return 1;
}

static bool read_packet(const char *name, size_t *bytes)
{
    FILE *f;
    if (!strcmp(name, "-")) {
        f = stdin;
#ifdef _WIN32
        if (_setmode(_fileno(stdin), _O_BINARY) < 0) return false;
#endif
    } else {
        f = fopen(name, "rb");
        if (!f) return false;
    }
    *bytes = fread(buffer, 1, sizeof buffer, f);
    bool ok = *bytes < sizeof buffer && !ferror(f);
    if (f != stdin) fclose(f);
    return ok;
}

static bool accumulate(void *ctx, unsigned y, const uint8_t *line)
{
    (void)y;
    uint32_t *value = ctx;
    for (size_t x = 0; x < HLUT_SIDE; ++x)
        *value = (*value ^ line[x]) * UINT32_C(16777619);
    return true;
}

static unsigned as_number(const char *s)
{
    if (!*s || strlen(s) > 5 || strspn(s, "0123456789") != strlen(s)) return 0;
    return (unsigned)strtoul(s, NULL, 10);
}

int main(int argc, char **argv)
{
    size_t bytes;
    if (argc >= 5 && !strcmp(argv[1], "--stream")) {
        unsigned count = (unsigned)(argc - 3), scans = as_number(argv[2]);
        hlut_stream chain;
        if (hlut_stream_begin(&chain, count, scans) != HLUT_OK) return problem("stream length");
        size_t total = 0;
        for (unsigned j = 0; j < count; ++j) {
            if (!read_packet(argv[3+j], &bytes)) return problem("read failed");
            hlut_status rc = hlut_stream_add(&chain, j + 1, hlut_fnv(buffer, bytes), buffer, bytes);
            if (rc != HLUT_OK) return problem(hlut_reason(rc));
            total += bytes;
        }
        if (!hlut_stream_complete(&chain)) return problem("incomplete stream");
        printf("{\"segments\":%u,\"scans\":%u,\"bytes\":%lu}\n",
               count, scans, (unsigned long)total);
        return 0;
    }
    if (argc == 4 && !strcmp(argv[1], "--image")) {
        unsigned fmt = as_number(argv[2]);
        if (!read_packet(argv[3], &bytes)) return problem("read failed");
        if (hlut_check_image(fmt, buffer, bytes) != HLUT_OK) return problem("image");
        printf("{\"image\":%u,\"bytes\":%lu,\"fnv\":\"%08lx\"}\n",
               fmt, (unsigned long)bytes, (unsigned long)hlut_fnv(buffer, bytes));
        return 0;
    }
    if (argc != 2) return problem("FILE | --image FORMAT FILE | --stream SCANS FILE FILE ...");
    if (!read_packet(argv[1], &bytes)) return problem("read failed");
    hlut_program p;
    hlut_status rc = hlut_parse(&p, buffer, bytes);
    if (rc != HLUT_OK) return problem(hlut_reason(rc));
    uint32_t pixels = UINT32_C(2166136261);
    for (unsigned i = 0; i < p.scans; ++i)
        if (hlut_render(&p, i, accumulate, &pixels) != HLUT_OK)
            return problem("invalid plane");
    printf("{\"format\":\"DW%u\",\"bytes\":%lu,\"scans\":%u,\"banks\":%u,"
           "\"pll\":%u,\"estimatedMs\":%lu,\"fnv\":\"%08lx\",\"planeFnv\":\"%08lx\"}\n",
           (unsigned)p.version, (unsigned long)bytes, (unsigned)p.scans, (unsigned)p.banks,
           (unsigned)p.pll, (unsigned long)p.estimated_ms, (unsigned long)hlut_fnv(buffer, bytes),
           (unsigned long)pixels);
    return 0;
}
