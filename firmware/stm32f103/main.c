#include <stdbool.h>
#include <stdint.h>

#include "log_format.h"
#ifndef ACQ_PROFILE_PATH
#define ACQ_PROFILE_PATH "profile.h"
#endif
#include ACQ_PROFILE_PATH

#define MMIO32(address) (*(volatile uint32_t *)(uintptr_t)(address))
#define RCC_CR MMIO32(0x40021000u)
#define RCC_CFGR MMIO32(0x40021004u)
#define RCC_APB2ENR MMIO32(0x40021018u)
#define GPIOA_CRL MMIO32(0x40010800u)
#define GPIOA_CRH MMIO32(0x40010804u)
#define USART1_SR MMIO32(0x40013800u)
#define USART1_DR MMIO32(0x40013804u)
#define USART1_BRR MMIO32(0x40013808u)
#define USART1_CR1 MMIO32(0x4001380Cu)
#define ADC1_SR MMIO32(0x40012400u)
#define ADC1_CR2 MMIO32(0x40012408u)
#define ADC1_SMPR1 MMIO32(0x4001240Cu)
#define ADC1_SMPR2 MMIO32(0x40012410u)
#define ADC1_SQR3 MMIO32(0x40012434u)
#define ADC1_DR MMIO32(0x4001244Cu)
#define DEMCR MMIO32(0xE000EDFCu)
#define DWT_CTRL MMIO32(0xE0001000u)
#define DWT_CYCCNT MMIO32(0xE0001004u)
#define SCB_AIRCR MMIO32(0xE000ED0Cu)

#define BIT(n) (UINT32_C(1) << (n))
#define CYCLES_PER_US 8u

typedef struct { uint8_t adc; uint8_t setting; char channel; } slot;
#ifdef ACQ_INTERNAL_SMOKE
static const slot schedule[] = {{17u, 7u, 'V'}};
#else
static const slot schedule[] = ACQ_F103_CHANNELS;
#endif
#define SLOT_COUNT (sizeof schedule / sizeof schedule[0])
static acq_frame readings[ACQ_FRAMES];

static bool wait_bits(volatile uint32_t *reg, uint32_t mask, uint32_t value)
{
    for (uint32_t remaining = 1000000u; remaining; --remaining) {
        if ((*reg & mask) == value) return true;
    }
    return false;
}

static void putch(char c)
{
    if (wait_bits(&USART1_SR, BIT(7), BIT(7))) USART1_DR = (uint8_t)c;
}

static void print(const char *p)
{
    while (*p) putch(*p++);
}

static void print_uint(uint32_t value)
{
    char digits[10];
    unsigned count = 0;
    do {
        digits[count++] = (char)('0' + value % 10u);
        value /= 10u;
    } while (value);
    while (count) putch(digits[--count]);
}

static void wait_cycles(uint32_t cycles)
{
    const uint32_t start = DWT_CYCCNT;
    while (DWT_CYCCNT-start < cycles) {}
}

static bool init(void)
{
    RCC_CR |= BIT(0);
    if (!wait_bits(&RCC_CR, BIT(1), BIT(1))) return false;
    /* HSI 8 MHz, APB2 /1, ADCPRE /2 = 4 MHz. */
    RCC_CFGR = 0u;
    if (!wait_bits(&RCC_CFGR, BIT(3)|BIT(2), 0u)) return false;
    RCC_APB2ENR |= BIT(2) | BIT(9) | BIT(14);
    GPIOA_CRH = (GPIOA_CRH & ~(0xFu << 4)) | (0xBu << 4);  /* PA9 USART1_TX */
    USART1_BRR = 69u;                                     /* 8 MHz / 115200 */
    USART1_CR1 = BIT(13) | BIT(3);
    DEMCR |= BIT(24);
    DWT_CYCCNT = 0u;
    DWT_CTRL |= 1u;
    ADC1_CR2 = BIT(0) | (7u << 17) | BIT(20);
#ifdef ACQ_INTERNAL_SMOKE
    /* VREFINT is ADC1 channel 17. Use the longest sampling time. */
    ADC1_SMPR1 = (ADC1_SMPR1 & ~(7u << 21)) | ((uint32_t)schedule[0].setting << 21);
    ADC1_CR2 |= BIT(23);
#else
    for (unsigned i = 0; i < SLOT_COUNT; ++i) {
        if (schedule[i].adc > 7u || schedule[i].setting > 7u) return false;
        const uint32_t pin = schedule[i].adc;
        GPIOA_CRL &= ~(0xFu << (pin * 4u));
        ADC1_SMPR2 = (ADC1_SMPR2 & ~(7u << (pin * 3u))) | ((uint32_t)schedule[i].setting << (pin*3u));
    }
#endif
    const uint32_t tick = DWT_CYCCNT;
    volatile unsigned probe = 32;
    while (probe) --probe;
    if (DWT_CYCCNT == tick) return false;
    wait_cycles(16u*CYCLES_PER_US);
    ADC1_CR2 |= BIT(3);  /* reset calibration */
    if (!wait_bits(&ADC1_CR2, BIT(3), 0u)) return false;
    ADC1_CR2 |= BIT(2);
    return wait_bits(&ADC1_CR2, BIT(2), 0u);
}

static bool sample(const slot *input, uint16_t *code)
{
    ADC1_SQR3 = input->adc;
    ADC1_CR2 |= BIT(22);
    if (!wait_bits(&ADC1_SR, BIT(1), BIT(1))) return false;
    *code = (uint16_t)ADC1_DR;
    return true;
}

void main(void)
{
    if (!init()) {
        print("# acquisition_error stage=init\r\n");
        return;
    }
    const uint32_t period = FRAME_PERIOD_US * CYCLES_PER_US;
    const uint32_t start = DWT_CYCCNT;
    for (uint32_t physical = 0; physical < ACQ_FRAMES + ACQ_STABILIZE_FRAMES; ++physical) {
        const uint32_t target = physical * period;
        while (DWT_CYCCNT - start < target) {}
        const uint32_t elapsed = DWT_CYCCNT-start;
        if (elapsed-target >= period) {
            print("# acquisition_error stage=frame-overrun\r\n");
            return;
        }
        uint16_t codes[SLOT_COUNT];
        for (unsigned j = 0; j < SLOT_COUNT; ++j) {
            if (!sample(&schedule[j], &codes[j])) {
                print("# acquisition_error stage=adc-timeout\r\n");
                return;
            }
        }
        if (physical >= ACQ_STABILIZE_FRAMES) {
            const uint32_t i = physical - ACQ_STABILIZE_FRAMES;
            readings[i].frame = i;
            readings[i].time_us = elapsed / CYCLES_PER_US;
            for (unsigned j = 0; j < SLOT_COUNT; ++j) readings[i].raw[j] = codes[j];
        }
    }
    print("sample,frame,t_us,channel,code\r\n");
    for (uint32_t i = 0; i < ACQ_FRAMES; ++i) {
        for (unsigned j = 0; j < SLOT_COUNT; ++j) {
            print_uint(i*SLOT_COUNT+j); putch(',');
            print_uint(i); putch(',');
            print_uint((uint32_t)(readings[i].time_us-readings[0].time_us)); putch(',');
            putch(schedule[j].channel); putch(',');
            print_uint(readings[i].raw[j]);
            print("\r\n");
        }
    }
    print("# done\r\n");
#ifdef ACQ_INTERNAL_SMOKE
    /* Let the last byte leave the UART before booting from the jumper again. */
    if (wait_bits(&USART1_SR, BIT(6), BIT(6))) {
        wait_cycles(100000u * CYCLES_PER_US);
        SCB_AIRCR = (UINT32_C(0x5FA) << 16) | BIT(2);
        __asm__ volatile ("dsb" ::: "memory");
    }
#endif
}
