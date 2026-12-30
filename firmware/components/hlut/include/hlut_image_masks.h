/* Default six native codes and the sequential 48-code demonstration set. */
#ifndef HLUT_IMAGE_MASKS_H
#define HLUT_IMAGE_MASKS_H
#include <stdint.h>

static inline uint64_t hlut_image_mask(unsigned format)
{
    switch (format) {
    case 2: case 9: return UINT64_C(0x6f);
    case 13: case 3: return (UINT64_C(1) << 48) - 1;
    default: return 0;
    }
}
#endif
