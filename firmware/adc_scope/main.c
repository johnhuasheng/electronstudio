/* 四通道 ADC 采集示例：STM32F103C8T6，10 kSa/s/通道，二进制帧上传
 *
 * 输入：PA0~PA3，0~3.3 V（超出范围会损坏芯片，请加分压与限幅）
 * 串口：USART1 PA9，921600 8N1，DMA 发送
 * 帧格式（与上位机“高速 ADC 二进制帧”预设一致）：
 *   AA 55 | 长度 200 | 25 组 x 4 通道 uint16 小端 | CRC16-Modbus（从 AA 起算，低字节在前）
 * 数据率：205 字节 x 400 帧/s = 82 KB/s，占 921600 波特率的 89%。提高采样率前请先提高波特率。
 */
#include "es_board.h"
#include <string.h>

#define CH 4u
#define GROUPS 25u
#define PAYLOAD (CH * GROUPS * 2u)
#define FRAME (3u + PAYLOAD + 2u)

static ADC_HandleTypeDef hadc1;
static DMA_HandleTypeDef hdma_adc, hdma_tx;
static TIM_HandleTypeDef htim3;
static uint16_t adc[2u * CH * GROUPS];        /* DMA 双缓冲 */
static uint8_t tx[2][FRAME];
static volatile uint8_t pending;              /* bit0 前半、bit1 后半已就绪 */
static volatile uint32_t dropped;
static uint8_t which;

void es_write(const uint8_t *p, size_t n) { (void)p; (void)n; } /* 本例只上传二进制帧 */

static void hw_init(void)
{
    GPIO_InitTypeDef g = {0};
    ADC_ChannelConfTypeDef c = {0};
    TIM_MasterConfigTypeDef m = {0};
    RCC_PeriphCLKInitTypeDef pc = {0};
    static const uint32_t CHS[CH] = {ADC_CHANNEL_0, ADC_CHANNEL_1, ADC_CHANNEL_2, ADC_CHANNEL_3};
    static const uint32_t RANK[CH] = {ADC_REGULAR_RANK_1, ADC_REGULAR_RANK_2, ADC_REGULAR_RANK_3, ADC_REGULAR_RANK_4};

    __HAL_RCC_GPIOA_CLK_ENABLE();
    __HAL_RCC_ADC1_CLK_ENABLE();
    __HAL_RCC_DMA1_CLK_ENABLE();
    __HAL_RCC_TIM3_CLK_ENABLE();
    pc.PeriphClockSelection = RCC_PERIPHCLK_ADC;
    pc.AdcClockSelection = RCC_ADCPCLK2_DIV6; /* 12 MHz，ADC 上限 14 MHz */
    if (HAL_RCCEx_PeriphCLKConfig(&pc) != HAL_OK) board_error();

    g.Pin = GPIO_PIN_0 | GPIO_PIN_1 | GPIO_PIN_2 | GPIO_PIN_3;
    g.Mode = GPIO_MODE_ANALOG;
    HAL_GPIO_Init(GPIOA, &g);

    hdma_adc.Instance = DMA1_Channel1;
    hdma_adc.Init.Direction = DMA_PERIPH_TO_MEMORY;
    hdma_adc.Init.PeriphInc = DMA_PINC_DISABLE;
    hdma_adc.Init.MemInc = DMA_MINC_ENABLE;
    hdma_adc.Init.PeriphDataAlignment = DMA_PDATAALIGN_HALFWORD;
    hdma_adc.Init.MemDataAlignment = DMA_MDATAALIGN_HALFWORD;
    hdma_adc.Init.Mode = DMA_CIRCULAR;
    hdma_adc.Init.Priority = DMA_PRIORITY_HIGH;
    if (HAL_DMA_Init(&hdma_adc) != HAL_OK) board_error();
    __HAL_LINKDMA(&hadc1, DMA_Handle, hdma_adc);

    hdma_tx.Instance = DMA1_Channel4; /* USART1_TX */
    hdma_tx.Init.Direction = DMA_MEMORY_TO_PERIPH;
    hdma_tx.Init.PeriphInc = DMA_PINC_DISABLE;
    hdma_tx.Init.MemInc = DMA_MINC_ENABLE;
    hdma_tx.Init.PeriphDataAlignment = DMA_PDATAALIGN_BYTE;
    hdma_tx.Init.MemDataAlignment = DMA_MDATAALIGN_BYTE;
    hdma_tx.Init.Mode = DMA_NORMAL;
    hdma_tx.Init.Priority = DMA_PRIORITY_MEDIUM;
    if (HAL_DMA_Init(&hdma_tx) != HAL_OK) board_error();
    __HAL_LINKDMA(&huart1, hdmatx, hdma_tx);

    HAL_NVIC_SetPriority(DMA1_Channel1_IRQn, 1, 0);
    HAL_NVIC_EnableIRQ(DMA1_Channel1_IRQn);
    HAL_NVIC_SetPriority(DMA1_Channel4_IRQn, 2, 0);
    HAL_NVIC_EnableIRQ(DMA1_Channel4_IRQn);

    hadc1.Instance = ADC1;
    hadc1.Init.ScanConvMode = ADC_SCAN_ENABLE;
    hadc1.Init.ContinuousConvMode = DISABLE;
    hadc1.Init.DiscontinuousConvMode = DISABLE;
    hadc1.Init.ExternalTrigConv = ADC_EXTERNALTRIGCONV_T3_TRGO;
    hadc1.Init.DataAlign = ADC_DATAALIGN_RIGHT;
    hadc1.Init.NbrOfConversion = CH;
    if (HAL_ADC_Init(&hadc1) != HAL_OK) board_error();
    for (uint32_t i = 0; i < CH; i++) { /* 每通道 (55.5+12.5)/12 MHz = 5.67 us，通道间存在该固定时差 */
        c.Channel = CHS[i];
        c.Rank = RANK[i];
        c.SamplingTime = ADC_SAMPLETIME_55CYCLES_5;
        if (HAL_ADC_ConfigChannel(&hadc1, &c) != HAL_OK) board_error();
    }
    HAL_ADCEx_Calibration_Start(&hadc1);

    htim3.Instance = TIM3; /* 72 MHz / 72 / 100 = 10 kHz */
    htim3.Init.Prescaler = 71;
    htim3.Init.CounterMode = TIM_COUNTERMODE_UP;
    htim3.Init.Period = 99;
    htim3.Init.ClockDivision = TIM_CLOCKDIVISION_DIV1;
    if (HAL_TIM_Base_Init(&htim3) != HAL_OK) board_error();
    m.MasterOutputTrigger = TIM_TRGO_UPDATE;
    m.MasterSlaveMode = TIM_MASTERSLAVEMODE_DISABLE;
    if (HAL_TIMEx_MasterConfigSynchronization(&htim3, &m) != HAL_OK) board_error();
}

void HAL_ADC_ConvHalfCpltCallback(ADC_HandleTypeDef *h) { (void)h; if (pending & 1u) dropped++; pending |= 1u; }
void HAL_ADC_ConvCpltCallback(ADC_HandleTypeDef *h) { (void)h; if (pending & 2u) dropped++; pending |= 2u; }
void DMA1_Channel1_IRQHandler(void) { HAL_DMA_IRQHandler(&hdma_adc); }
void DMA1_Channel4_IRQHandler(void) { HAL_DMA_IRQHandler(&hdma_tx); }

static void send_half(uint32_t half)
{
    uint8_t *f = tx[which];
    uint16_t crc;
    f[0] = 0xAA;
    f[1] = 0x55;
    f[2] = PAYLOAD;
    memcpy(f + 3, &adc[half * CH * GROUPS], PAYLOAD); /* Cortex-M3 为小端，可直接复制 */
    crc = es_crc16_modbus(f, 3u + PAYLOAD);
    f[3u + PAYLOAD] = (uint8_t)crc;
    f[4u + PAYLOAD] = (uint8_t)(crc >> 8);
    while (huart1.gState != HAL_UART_STATE_READY) { } /* 等待上一帧发完 */
    HAL_UART_Transmit_DMA(&huart1, f, FRAME);
    which ^= 1u;
}

int main(void)
{
    uint32_t seen = 0;
    board_init(921600);
    hw_init();
    HAL_ADC_Start_DMA(&hadc1, (uint32_t *)adc, 2u * CH * GROUPS);
    HAL_TIM_Base_Start(&htim3);
    for (;;) {
        for (uint32_t h = 0; h < 2; h++) {
            if (pending & (1u << h)) {
                send_half(h);
                __disable_irq();
                pending &= (uint8_t)~(1u << h);
                __enable_irq();
            }
        }
        if (dropped != seen) { /* 发送跟不上采样：LED 翻转提示 */
            seen = dropped;
            HAL_GPIO_TogglePin(GPIOC, GPIO_PIN_13);
        }
    }
}
