/* DAC 任意波形输出示例：STM32F103RCT6（C8T6 没有 DAC，不能使用本例）
 *
 * 输出：PA4 (DAC_OUT1)，0~3.3 V，驱动能力弱，请加运放跟随器
 * 串口：USART1 PA9/PA10，115200 8N1
 * 命令：DACRUN=0/1        停止 / 启动（上电默认停止）
 *       DACN=点数         1~1024
 *       DACF=更新率       Sa/s，1~1000000
 *       DACD=起始,码值…   12 位码值，每行最多 16 个
 * 启动前会检查 DACN 范围内的数据是否全部收到。
 */
#include "es_board.h"
#include <stdlib.h>
#include <string.h>

#define NMAX 1024u
static DAC_HandleTypeDef hdac;
static DMA_HandleTypeDef hdma;
static TIM_HandleTypeDef htim6;
static uint16_t wave[NMAX];
static uint8_t got[NMAX / 8u];
static uint32_t count;
static float rate = 100000.0f;
static bool running;

void es_write(const uint8_t *p, size_t n)
{
    HAL_UART_Transmit(&huart1, (uint8_t *)p, (uint16_t)n, 100);
}

static void dac_stop(void)
{
    if (running) {
        HAL_TIM_Base_Stop(&htim6);
        HAL_DAC_Stop_DMA(&hdac, DAC_CHANNEL_1);
        running = false;
    }
}

static bool dac_start(void)
{
    uint32_t div, psc;
    if (!count) return false;
    for (uint32_t i = 0; i < count; i++) {
        if (!(got[i >> 3] & (1u << (i & 7u)))) return false;
    }
    dac_stop();
    div = (uint32_t)(72000000.0f / rate + 0.5f);
    psc = (div - 1u) / 65536u + 1u;
    __HAL_TIM_SET_PRESCALER(&htim6, psc - 1u);
    __HAL_TIM_SET_AUTORELOAD(&htim6, div / psc - 1u);
    htim6.Instance->EGR = TIM_EGR_UG;
    if (HAL_DAC_Start_DMA(&hdac, DAC_CHANNEL_1, (uint32_t *)wave, count, DAC_ALIGN_12B_R) != HAL_OK) return false;
    /* 循环输出用不到半传输和传输完成中断。HAL 默认打开它们，点数少、更新率高时会占满 CPU，收不到停止命令 */
    __HAL_DMA_DISABLE_IT(&hdma, DMA_IT_TC | DMA_IT_HT);
    HAL_TIM_Base_Start(&htim6);
    running = true;
    return true;
}

/* 解析 起始,码值,码值… 全部合法才写入 */
static bool load(const char *s)
{
    uint16_t v[16];
    uint32_t n = 0;
    char *e;
    long at = strtol(s, &e, 10);
    if (e == s || at < 0) return false;
    while (*e == ',') {
        const char *p = e + 1;
        long x = strtol(p, &e, 10);
        if (e == p || x < 0 || x > 4095 || n >= 16u) return false;
        v[n++] = (uint16_t)x;
    }
    if (*e != '\0' || !n || (uint32_t)at + n > NMAX) return false;
    for (uint32_t i = 0; i < n; i++) {
        const uint32_t k = (uint32_t)at + i;
        wave[k] = v[i];
        got[k >> 3] |= (uint8_t)(1u << (k & 7u));
    }
    return true;
}

static bool on_command(const char *key, const char *val)
{
    float f;
    int32_t n;
    if (strcmp(key, "DACD") == 0) return !running && load(val);
    if (strcmp(key, "DACN") == 0) {
        if (running || !es_parse_int(val, &n) || n < 1 || n > (int32_t)NMAX) return false;
        count = (uint32_t)n;
        memset(got, 0, sizeof got);
        return true;
    }
    if (!es_parse_float(val, &f)) return false;
    if (strcmp(key, "DACF") == 0) {
        if (running || f < 1.0f || f > 1000000.0f) return false;
        rate = f;
        return true;
    }
    if (strcmp(key, "DACRUN") == 0) {
        if (f > 0.0f) return dac_start();
        dac_stop();
        return true;
    }
    return false;
}

static void hw_init(void)
{
    GPIO_InitTypeDef g = {0};
    DAC_ChannelConfTypeDef c = {0};
    TIM_MasterConfigTypeDef m = {0};
    __HAL_RCC_GPIOA_CLK_ENABLE();
    __HAL_RCC_DAC_CLK_ENABLE();
    __HAL_RCC_DMA2_CLK_ENABLE();
    __HAL_RCC_TIM6_CLK_ENABLE();
    g.Pin = GPIO_PIN_4;
    g.Mode = GPIO_MODE_ANALOG;
    HAL_GPIO_Init(GPIOA, &g);

    htim6.Instance = TIM6;
    htim6.Init.Prescaler = 0;
    htim6.Init.CounterMode = TIM_COUNTERMODE_UP;
    htim6.Init.Period = 719;
    if (HAL_TIM_Base_Init(&htim6) != HAL_OK) board_error();
    m.MasterOutputTrigger = TIM_TRGO_UPDATE;
    m.MasterSlaveMode = TIM_MASTERSLAVEMODE_DISABLE;
    if (HAL_TIMEx_MasterConfigSynchronization(&htim6, &m) != HAL_OK) board_error();

    hdac.Instance = DAC;
    if (HAL_DAC_Init(&hdac) != HAL_OK) board_error();
    c.DAC_Trigger = DAC_TRIGGER_T6_TRGO;
    c.DAC_OutputBuffer = DAC_OUTPUTBUFFER_ENABLE; /* 有缓冲时输出范围约 0.2 V ~ VDDA-0.2 V */
    if (HAL_DAC_ConfigChannel(&hdac, &c, DAC_CHANNEL_1) != HAL_OK) board_error();

    hdma.Instance = DMA2_Channel3; /* DAC 通道 1 */
    hdma.Init.Direction = DMA_MEMORY_TO_PERIPH;
    hdma.Init.PeriphInc = DMA_PINC_DISABLE;
    hdma.Init.MemInc = DMA_MINC_ENABLE;
    hdma.Init.PeriphDataAlignment = DMA_PDATAALIGN_WORD;
    hdma.Init.MemDataAlignment = DMA_MDATAALIGN_HALFWORD;
    hdma.Init.Mode = DMA_CIRCULAR;
    hdma.Init.Priority = DMA_PRIORITY_HIGH;
    if (HAL_DMA_Init(&hdma) != HAL_OK) board_error();
    __HAL_LINKDMA(&hdac, DMA_Handle1, hdma);
    HAL_NVIC_SetPriority(DMA2_Channel3_IRQn, 3, 0);
    HAL_NVIC_EnableIRQ(DMA2_Channel3_IRQn);
}

void DMA2_Channel3_IRQHandler(void) { HAL_DMA_IRQHandler(&hdma); }

int main(void)
{
    board_init(115200);
    hw_init();
    for (;;) es_poll(&es_uart, on_command);
}
