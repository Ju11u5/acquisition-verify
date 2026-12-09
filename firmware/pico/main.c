#include <inttypes.h>
#include <stdbool.h>
#include <stdio.h>

#include "hardware/adc.h"
#include "hardware/clocks.h"
#include "hardware/i2c.h"
#include "hardware/regs/adc.h"
#include "pico/stdlib.h"

#include "log_format.h"

static acq_frame captures[ACQ_FRAMES];
enum { DECIMATE = 4, CONVERSION_RATE_HZ = 1200, FRAME_TIME_US = 10000 };

#if ACQ_ADS1115
enum { ADS_ADDR = 0x48, I2C_TIMEOUT_US = 2000 };

static bool ads_register_read(uint8_t address, uint16_t *out)
{
    uint8_t bytes[2];
    if (i2c_write_timeout_us(i2c0, ADS_ADDR, &address, 1u, true, I2C_TIMEOUT_US) != 1 ||
        i2c_read_timeout_us(i2c0, ADS_ADDR, bytes, 2u, false, I2C_TIMEOUT_US) != 2) return false;
    *out = (uint16_t)((uint16_t)bytes[0] << 8 | bytes[1]);
    return true;
}

static bool ads_sample(unsigned channel, uint16_t *output)
{
    /* OS/start, AINx versus ground, +/-4.096 V, single shot, 860 SPS, comparator off. */
    uint16_t reg = (uint16_t)(0x83e3u | ((4u + channel) << 12));
    const uint8_t bytes[3] = {1u, (uint8_t)(reg >> 8), (uint8_t)reg};
    if (i2c_write_timeout_us(i2c0, ADS_ADDR, bytes, sizeof bytes, false, I2C_TIMEOUT_US) != sizeof bytes)
        return false;
    sleep_us(150u);
    const uint64_t deadline = time_us_64() + 4000u;
    do {
        if (!ads_register_read(1u, &reg)) return false;
        if (reg & 0x8000u) return ads_register_read(0u, output);
        sleep_us(100u);
    } while (time_us_64() < deadline);
    return false;
}

static bool acquire(void)
{
    i2c_init(i2c0, 400000u);
    gpio_set_function(4u, GPIO_FUNC_I2C);
    gpio_set_function(5u, GPIO_FUNC_I2C);
    /* Use external pullups to the shared 3.3 V supply. */
    uint64_t start = time_us_64();
    for (uint32_t i = 0; i < ACQ_FRAMES + ACQ_STABILIZE_FRAMES; ++i) {
        const uint64_t due = start + (uint64_t)i * FRAME_TIME_US;
        sleep_until(from_us_since_boot(due));
        uint64_t now = time_us_64();
        if (now >= due + FRAME_TIME_US) return false;
        for (unsigned j = 0; j < ACQ_CHANNELS; ++j) {
            uint16_t raw;
            if (!ads_sample(j, &raw)) return false;
            if (i >= ACQ_STABILIZE_FRAMES) captures[i-ACQ_STABILIZE_FRAMES].raw[j] = raw;
        }
        if (i >= ACQ_STABILIZE_FRAMES) captures[i-ACQ_STABILIZE_FRAMES].time_us = now;
    }
    return true;
}
#else
static bool acquire(void)
{
    adc_init();
    for (unsigned j = 0; j < ACQ_CHANNELS; ++j) adc_gpio_init(26u+j);
    adc_select_input(0u);
    adc_set_round_robin(7u);
    adc_fifo_setup(true, false, 1u, true, false);
    adc_fifo_drain();
    adc_set_clkdiv((float)clock_get_hz(clk_adc) / CONVERSION_RATE_HZ - 1.0f);
    adc_run(true);
    for (uint32_t frame = 0; frame < ACQ_FRAMES + ACQ_STABILIZE_FRAMES; ++frame) {
        for (unsigned j = 0; j < ACQ_CHANNELS * DECIMATE; ++j) {
            const uint64_t deadline = time_us_64() + 5000u;
            while (adc_fifo_is_empty() && time_us_64() < deadline) tight_loop_contents();
            if (adc_fifo_is_empty() || (adc_hw->fcs & ADC_FCS_OVER_BITS)) {
                adc_run(false);
                return false;
            }
            const uint16_t result = adc_fifo_get();
            if (result & ADC_FIFO_ERR_BITS) {
                adc_run(false);
                return false;
            }
            if (frame >= ACQ_STABILIZE_FRAMES && j < ACQ_CHANNELS)
                captures[frame-ACQ_STABILIZE_FRAMES].raw[j] = result & ADC_FIFO_VAL_BITS;
        }
        if (frame >= ACQ_STABILIZE_FRAMES)
            captures[frame-ACQ_STABILIZE_FRAMES].time_us = time_us_64();
    }
    adc_run(false);
    return true;
}
#endif

int main(void)
{
    stdio_init_all();
    if (!acquire()) {
        puts("# acquisition_error stage=capture");
        return 1;
    }
    puts("sample,frame,t_us,channel,code");
    for (uint32_t i = 0; i < ACQ_FRAMES; ++i) {
        for (unsigned j = 0; j < ACQ_CHANNELS; ++j) {
            const uint16_t raw = captures[i].raw[j];
            int code = raw;
#if ACQ_ADS1115
            if (raw & 0x8000u) code -= 65536;
#endif
            printf("%" PRIu32 ",%" PRIu32 ",%" PRIu64 ",%c,%d\n", i*ACQ_CHANNELS+j, i,
                   captures[i].time_us-captures[0].time_us, (int)('A'+j), code);
        }
    }
    puts("# done");
    return 0;
}
