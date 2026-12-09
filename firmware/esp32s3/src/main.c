#include <inttypes.h>
#include <stdbool.h>
#include <stdatomic.h>
#include <stdio.h>

#include "esp_adc/adc_cali.h"
#include "esp_adc/adc_cali_scheme.h"
#include "esp_adc/adc_continuous.h"
#include "esp_err.h"
#include "esp_timer.h"
#include "soc/soc_caps.h"

#include "log_format.h"

/* On ESP32-S3 the input channels 3..5 are GPIO 4..6. Read exactly 12 raw
 * conversions at a time. Retain the first group and discard three whole groups. */
enum { SAMPLE_HZ = 1200, SLOT_COUNT = ACQ_CHANNELS * 4,
       BLOCK_BYTES = SLOT_COUNT * SOC_ADC_DIGI_RESULT_BYTES };
static const adc_channel_t input_channels[ACQ_CHANNELS] = {
    ADC_CHANNEL_3, ADC_CHANNEL_4, ADC_CHANNEL_5
};
static acq_frame captures[ACQ_FRAMES];
static adc_cali_handle_t calibration[ACQ_CHANNELS];
static atomic_uint overflow;

static bool IRAM_ATTR pooled_overflow(adc_continuous_handle_t handle,
                                     const adc_continuous_evt_data_t *event, void *context)
{
    (void)handle;
    (void)event;
    (void)context;
    atomic_store_explicit(&overflow, 1u, memory_order_relaxed);
    return false;
}

static void stop_and_report(adc_continuous_handle_t handle, const char *stage, esp_err_t error)
{
    if (handle) {
        esp_err_t stop = adc_continuous_stop(handle);
        esp_err_t close = adc_continuous_deinit(handle);
        printf("# cleanup: stop=%s deinit=%s\n", esp_err_to_name(stop), esp_err_to_name(close));
    }
    printf("# acquisition_error stage=%s status=%s\n", stage, esp_err_to_name(error));
}

void app_main(void)
{
    adc_continuous_handle_t handle = NULL;
    adc_continuous_handle_cfg_t handle_cfg = {
        .max_store_buf_size = BLOCK_BYTES * 8,
        .conv_frame_size = BLOCK_BYTES
    };
    esp_err_t error = adc_continuous_new_handle(&handle_cfg, &handle);
    if (error != ESP_OK) {
        stop_and_report(NULL, "handle", error);
        return;
    }
    adc_digi_pattern_config_t pattern[ACQ_CHANNELS] = {0};
    for (unsigned i = 0; i < ACQ_CHANNELS; ++i) {
        pattern[i].atten = ADC_ATTEN_DB_12;
        pattern[i].channel = input_channels[i];
        pattern[i].unit = ADC_UNIT_1;
        pattern[i].bit_width = ADC_BITWIDTH_12;
        adc_cali_curve_fitting_config_t cfg = {
            .unit_id = ADC_UNIT_1,
            .chan = input_channels[i],
            .atten = ADC_ATTEN_DB_12,
            .bitwidth = ADC_BITWIDTH_12
        };
        error = adc_cali_create_scheme_curve_fitting(&cfg, &calibration[i]);
        if (error != ESP_OK) {
            adc_continuous_deinit(handle);
            stop_and_report(NULL, "efuse-calibration", error);
            return;
        }
    }
    adc_continuous_config_t cfg = {
        .pattern_num = ACQ_CHANNELS,
        .adc_pattern = pattern,
        .sample_freq_hz = SAMPLE_HZ,
        .conv_mode = ADC_CONV_SINGLE_UNIT_1,
        .format = ADC_DIGI_OUTPUT_FORMAT_TYPE2
    };
    error = adc_continuous_config(handle, &cfg);
    adc_continuous_evt_cbs_t callbacks = {.on_pool_ovf = pooled_overflow};
    if (error == ESP_OK) {
        error = adc_continuous_register_event_callbacks(handle, &callbacks, NULL);
    }
    if (error == ESP_OK) {
        error = adc_continuous_start(handle);
    }
    if (error != ESP_OK) {
        adc_continuous_deinit(handle);
        stop_and_report(NULL, "start", error);
        return;
    }

    uint8_t block[BLOCK_BYTES] __attribute__((aligned(4)));
    for (uint32_t frame = 0; frame < ACQ_FRAMES + ACQ_STABILIZE_FRAMES; ++frame) {
        uint32_t produced = 0;
        error = adc_continuous_read(handle, block, sizeof block, &produced, 200);
        if (atomic_load_explicit(&overflow, memory_order_relaxed)) {
            stop_and_report(handle, "adc-pool-overflow", ESP_ERR_INVALID_STATE);
            return;
        }
        if (error != ESP_OK || produced != sizeof block) {
            stop_and_report(handle, "read-frame", error == ESP_OK ? ESP_ERR_INVALID_SIZE : error);
            return;
        }
        uint64_t received_at = (uint64_t)esp_timer_get_time();
        for (unsigned j = 0; j < SLOT_COUNT; ++j) {
            const adc_digi_output_data_t *slot = (const void *)(block + j * SOC_ADC_DIGI_RESULT_BYTES);
            if (slot->type2.channel != input_channels[j % ACQ_CHANNELS] || slot->type2.unit != ADC_UNIT_1) {
                stop_and_report(handle, "adc-channel-order", ESP_ERR_INVALID_RESPONSE);
                return;
            }
            if (frame >= ACQ_STABILIZE_FRAMES && j < ACQ_CHANNELS) {
                acq_frame *item = &captures[frame - ACQ_STABILIZE_FRAMES];
                item->frame = frame - ACQ_STABILIZE_FRAMES;
                item->time_us = received_at;
                item->raw[j] = slot->type2.data;
            }
        }
    }
    error = adc_continuous_stop(handle);
    if (error != ESP_OK || adc_continuous_deinit(handle) != ESP_OK) {
        stop_and_report(NULL, "stop-or-deinit", ESP_FAIL);
        return;
    }
    puts("sample,frame,t_us,channel,code,calibrated_mv");
    for (uint32_t frame = 0; frame < ACQ_FRAMES; ++frame) {
        const acq_frame *item = &captures[frame];
        for (unsigned channel = 0; channel < ACQ_CHANNELS; ++channel) {
            int mv;
            error = adc_cali_raw_to_voltage(calibration[channel], item->raw[channel], &mv);
            if (error != ESP_OK) {
                stop_and_report(NULL, "convert-to-mv", error);
                return;
            }
            printf("%" PRIu32 ",%" PRIu32 ",%" PRIu64 ",%c,%u,%d\n", frame*ACQ_CHANNELS+channel,
                   item->frame, item->time_us - captures[0].time_us, (int)('A'+channel),
                   (unsigned)item->raw[channel], mv);
        }
    }
    puts("# done");
    for (unsigned i = 0; i < ACQ_CHANNELS; ++i) {
        adc_cali_delete_scheme_curve_fitting(calibration[i]);
    }
}
