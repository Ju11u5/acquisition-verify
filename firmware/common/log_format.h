#pragma once

#include <stdint.h>

#define ACQ_CHANNELS 3u
#define ACQ_FRAMES 120u
#define ACQ_STABILIZE_FRAMES 8u

typedef struct {
    uint32_t frame;
    uint64_t time_us;
    uint16_t raw[ACQ_CHANNELS];
} acq_frame;
