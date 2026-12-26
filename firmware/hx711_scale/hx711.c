#include "hx711.h"
#include "stm32f1xx_hal.h"

#define SCK_PIN GPIO_PIN_0
#define DT_PIN GPIO_PIN_1
#define PORT GPIOA

static void delay_us(uint32_t us)
{
    const uint32_t t = DWT->CYCCNT, n = us * (SystemCoreClock / 1000000u);
    while (DWT->CYCCNT - t < n) { }
}

void hx711_init(void)
{
    GPIO_InitTypeDef g = {0};
    __HAL_RCC_GPIOA_CLK_ENABLE();
    CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk; /* 打开周期计数器用于微秒延时 */
    DWT->CYCCNT = 0;
    DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
    HAL_GPIO_WritePin(PORT, SCK_PIN, GPIO_PIN_RESET);
    g.Pin = SCK_PIN;
    g.Mode = GPIO_MODE_OUTPUT_PP;
    g.Speed = GPIO_SPEED_FREQ_HIGH;
    HAL_GPIO_Init(PORT, &g);
    g.Pin = DT_PIN;
    g.Mode = GPIO_MODE_INPUT;
    g.Pull = GPIO_PULLUP; /* 未接线时读到高电平，表现为一直未就绪 */
    HAL_GPIO_Init(PORT, &g);
}

bool hx711_ready(void)
{
    return HAL_GPIO_ReadPin(PORT, DT_PIN) == GPIO_PIN_RESET;
}

int32_t hx711_read(void)
{
    uint32_t v = 0;
    /* SCK 高电平超过 60 us 会使 HX711 掉电，因此逐个脉冲关中断 */
    for (int i = 0; i < 25; i++) { /* 24 位数据 + 1 个脉冲选择通道 A、增益 128 */
        const uint32_t m = __get_PRIMASK();
        __disable_irq();
        HAL_GPIO_WritePin(PORT, SCK_PIN, GPIO_PIN_SET);
        delay_us(1);
        if (i < 24) v = (v << 1) | (HAL_GPIO_ReadPin(PORT, DT_PIN) == GPIO_PIN_SET ? 1u : 0u);
        HAL_GPIO_WritePin(PORT, SCK_PIN, GPIO_PIN_RESET);
        __set_PRIMASK(m);
        delay_us(1);
    }
    return hx711_sign(v);
}
