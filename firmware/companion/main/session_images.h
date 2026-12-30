/* SPDX-License-Identifier: MIT */
#ifndef HUELEAF_CE_SESSION_IMAGES_H
#define HUELEAF_CE_SESSION_IMAGES_H

#include "ce.h"

/* Optional, board-specific extension for separately licensed image modes.
 * The stock firmware does not define CE_EXTERNAL_IMAGES or reference these
 * symbols. There is no USB command for installing or enabling a backend.
 * A different backend changes the firmware identity; its qualification and
 * host capability checks must be reviewed separately.
 *
 * Return zero to disable the requested mode. Format 9 uses the native six-code
 * mask. Formats 3 and 13 each need a known 48-of-64 mask. The adapter must
 * recheck authorization, bound all waits, service power and verify POF and
 * idle before returning HLUT_OK. Report the observed positive scan count.
 */
#ifdef CE_EXTERNAL_IMAGES
uint64_t ce_external_image_mask(unsigned format);
hlut_status ce_external_image_show(unsigned format, const uint8_t *data,
                                   size_t length, uint32_t fnv, ce_poll poll,
                                   unsigned *completed);
#endif

#endif
