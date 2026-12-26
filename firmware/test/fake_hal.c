/* 电脑端 HAL 仿真：让例程的 main() 在电脑上运行，验证命令、上报与保护逻辑。
 * 只模拟例程用到的行为，不代表真实外设时序。
 * 用法：程序 结束毫秒 "毫秒:命令" ...    （DAC 与 ADC 例程见下方说明）
 */
#define _GNU_SOURCE
#include "stm32f1xx_hal.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>

static GPIO_TypeDef gA, gB, gC;
static TIM_TypeDef t2, t3, t6;
static USART_TypeDef u1;
static DWT_Type dwt;
static CoreDebug_Type cd;
static ADC_TypeDef a1;
static IWDG_TypeDef iw;
static DAC_TypeDef da;
static DMA_Channel_TypeDef c1, c4, c23;
GPIO_TypeDef *GPIOA = &gA, *GPIOB = &gB, *GPIOC = &gC;
TIM_TypeDef *TIM2 = &t2, *TIM3 = &t3, *TIM6 = &t6;
USART_TypeDef *USART1 = &u1;
CoreDebug_Type *CoreDebug = &cd;
ADC_TypeDef *ADC1 = &a1;
IWDG_TypeDef *IWDG = &iw;
DAC_TypeDef *DAC = &da;
DMA_Channel_TypeDef *DMA1_Channel1 = &c1, *DMA1_Channel4 = &c4, *DMA2_Channel3 = &c23;
uint32_t SystemCoreClock = 0; /* 微秒延时立即返回 */
DWT_Type *DWT = &dwt;

extern int fw_main(void);
extern void USART1_IRQHandler(void);
static int cmds, next_cmd, by_reply;
static char **cmd;
static uint32_t end_ms = 1000, tick4;
static double speed, pos;
static uint32_t hx_next, hx_shift;
static int hx_bit = -1;
static int32_t hx_value = 84213;

__attribute__((constructor)) static void flash_map(void)
{
    void *p = mmap((void *)0x0800F000u, 4096, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1, 0);
    if (p == MAP_FAILED) { perror("mmap"); exit(3); }
    memset(p, 0xFF, 4096);
}

static void finish(void) { fflush(stdout); exit(0); }

static void feed(const char *s)
{
    for (;; s++) {
        u1.SR = USART_SR_RXNE;
        u1.DR = *s ? (uint8_t)*s : '\n';
        USART1_IRQHandler();
        if (!*s) break;
    }
}

uint32_t HAL_GetTick(void)
{
    const uint32_t ms = tick4++ / 4u;
    if (tick4 % 4u == 0) { /* 每毫秒推进电机模型：一阶惯性，时间常数 0.2 s */
        const double u = (gB.r & GPIO_PIN_14) ? t2.CCR1 / 3600.0 * 3000.0 : 0.0;
        speed += (u - speed) * 0.001 / 0.2;
        pos += speed / 60000.0 * 1560.0;
        t3.CNT = (uint32_t)(long long)pos & 0xFFFFu;
        while (!by_reply && next_cmd < cmds) {
            char *c = strchr(cmd[next_cmd], ':');
            if ((uint32_t)atoi(cmd[next_cmd]) > ms) break;
            if (strncmp(c + 1, "@HX=", 4) == 0) hx_value = atoi(c + 5);
            else feed(c + 1);
            next_cmd++;
        }
    }
    if (ms >= end_ms) finish();
    return ms;
}
void HAL_IncTick(void) { }
HAL_StatusTypeDef HAL_UART_Transmit(UART_HandleTypeDef *h, const uint8_t *p, uint16_t n, uint32_t t)
{
    (void)h; (void)t;
    fwrite(p, 1, n, stdout);
    if (by_reply && n && p[n - 1] == '\n') {
        if (next_cmd >= cmds) finish();
        feed(cmd[next_cmd++]);
    }
    return HAL_OK;
}
void HAL_NVIC_EnableIRQ(IRQn_Type i) { if (i == (IRQn_Type)DMA2_Channel3_IRQn) { by_reply = 1; feed(cmd[next_cmd++]); } }

void HAL_GPIO_WritePin(GPIO_TypeDef *g, uint16_t pin, GPIO_PinState s)
{
    if (g == GPIOA && s == GPIO_PIN_SET && !(g->r & pin)) { /* HX711 SCK 上升沿 */
        if (++hx_bit < 24) hx_shift = ((uint32_t)hx_value >> (23 - hx_bit)) & 1u;
        if (hx_bit == 24) { hx_bit = -1; hx_next = tick4 / 4u + 100u; }
    }
    if (s) g->r |= pin; else g->r &= ~(uint32_t)pin;
}
GPIO_PinState HAL_GPIO_ReadPin(GPIO_TypeDef *g, uint16_t pin)
{
    (void)g; (void)pin;
    if (hx_bit >= 0) return hx_shift ? GPIO_PIN_SET : GPIO_PIN_RESET;
    return hx_value == -9999999 || tick4 / 4u < hx_next ? GPIO_PIN_SET : GPIO_PIN_RESET;
}
HAL_StatusTypeDef HAL_FLASHEx_Erase(FLASH_EraseInitTypeDef *e, uint32_t *err)
{
    tick4 += 4u * 40u; /* 真机擦除一页约 40 ms，CPU 停顿，期间到达的命令丢失 */
    while (next_cmd < cmds && (uint32_t)atoi(cmd[next_cmd]) <= tick4 / 4u) next_cmd++;
    *err = 0xFFFFFFFFu;
    memset((void *)(uintptr_t)e->PageAddress, 0xFF, 1024);
    printf("@FLASH erase\n");
    return HAL_OK;
}
HAL_StatusTypeDef HAL_FLASH_Program(uint32_t t, uint32_t a, uint64_t v) { const uint16_t w = (uint16_t)v; (void)t; memcpy((void *)(uintptr_t)a, &w, 2); return HAL_OK; }

HAL_StatusTypeDef HAL_DAC_Start_DMA(DAC_HandleTypeDef *h, uint32_t c, const uint32_t *p, uint32_t n, uint32_t al)
{
    (void)c; (void)al;
    h->DMA_Handle1->Instance->CCR |= DMA_IT_TC | DMA_IT_HT | DMA_IT_TE; /* 与官方 HAL 相同 */
    printf("@DAC n=%u psc=%u arr=%u:", n, t6.PSC, t6.ARR);
    for (uint32_t i = 0; i < n; i++) printf(" %u", ((const uint16_t *)(const void *)p)[i]);
    printf("\n");
    return HAL_OK;
}
HAL_StatusTypeDef HAL_DAC_Stop_DMA(DAC_HandleTypeDef *h, uint32_t c) { (void)h; (void)c; printf("@DAC stop\n"); return HAL_OK; }

/* ADC 例程：每发送一帧就填充下一半缓冲区，码值为 通道*1000 + 组序号 % 1000 */
static uint16_t *adc_buf;
static uint32_t adc_len, grp, frames;
static void fill(uint32_t half)
{
    for (uint32_t i = 0; i < adc_len / 8u; i++, grp++) for (uint32_t c = 0; c < 4; c++) adc_buf[half * adc_len / 2u + i * 4u + c] = (uint16_t)(c * 1000u + grp % 1000u);
}
__attribute__((weak)) void HAL_ADC_ConvHalfCpltCallback(ADC_HandleTypeDef *h) { (void)h; }
__attribute__((weak)) void HAL_ADC_ConvCpltCallback(ADC_HandleTypeDef *h) { (void)h; }
HAL_StatusTypeDef HAL_ADC_Start_DMA(ADC_HandleTypeDef *h, uint32_t *p, uint32_t n) { adc_buf = (uint16_t *)(void *)p; adc_len = n; fill(0); HAL_ADC_ConvHalfCpltCallback(h); return HAL_OK; }
HAL_StatusTypeDef HAL_UART_Transmit_DMA(UART_HandleTypeDef *h, const uint8_t *p, uint16_t n)
{
    (void)h;
    fwrite(p, 1, n, stdout);
    if (++frames >= end_ms) finish();
    fill(frames & 1u);
    if (frames & 1u) HAL_ADC_ConvCpltCallback(NULL); else HAL_ADC_ConvHalfCpltCallback(NULL);
    return HAL_OK;
}

#define OK1(name, ...) HAL_StatusTypeDef name(__VA_ARGS__) { return HAL_OK; }
#pragma GCC diagnostic ignored "-Wunused-parameter"
OK1(HAL_Init, void)
OK1(HAL_RCC_OscConfig, RCC_OscInitTypeDef *a)
OK1(HAL_RCC_ClockConfig, RCC_ClkInitTypeDef *a, uint32_t b)
OK1(HAL_RCCEx_PeriphCLKConfig, RCC_PeriphCLKInitTypeDef *a)
HAL_StatusTypeDef HAL_UART_Init(UART_HandleTypeDef *h) { h->gState = HAL_UART_STATE_READY; return HAL_OK; }
OK1(HAL_DMA_Init, DMA_HandleTypeDef *a)
OK1(HAL_TIM_Base_Init, TIM_HandleTypeDef *a)
HAL_StatusTypeDef HAL_TIM_Base_Start(TIM_HandleTypeDef *h)
{
    if (h->Instance == TIM6 && (c23.CCR & (DMA_IT_TC | DMA_IT_HT))) printf("@DAC irq\n"); /* 循环输出时会反复进中断 */
    return HAL_OK;
}
OK1(HAL_TIM_Base_Stop, TIM_HandleTypeDef *a)
OK1(HAL_TIM_PWM_Init, TIM_HandleTypeDef *a)
OK1(HAL_TIM_PWM_ConfigChannel, TIM_HandleTypeDef *a, const TIM_OC_InitTypeDef *b, uint32_t c)
OK1(HAL_TIM_PWM_Start, TIM_HandleTypeDef *a, uint32_t b)
OK1(HAL_TIM_Encoder_Init, TIM_HandleTypeDef *a, const TIM_Encoder_InitTypeDef *b)
OK1(HAL_TIM_Encoder_Start, TIM_HandleTypeDef *a, uint32_t b)
OK1(HAL_TIMEx_MasterConfigSynchronization, TIM_HandleTypeDef *a, const TIM_MasterConfigTypeDef *b)
OK1(HAL_ADC_Init, ADC_HandleTypeDef *a)
OK1(HAL_ADC_ConfigChannel, ADC_HandleTypeDef *a, ADC_ChannelConfTypeDef *b)
OK1(HAL_ADCEx_Calibration_Start, ADC_HandleTypeDef *a)
OK1(HAL_DAC_Init, DAC_HandleTypeDef *a)
OK1(HAL_DAC_ConfigChannel, DAC_HandleTypeDef *a, const DAC_ChannelConfTypeDef *b, uint32_t c)
OK1(HAL_IWDG_Init, IWDG_HandleTypeDef *a)
OK1(HAL_IWDG_Refresh, IWDG_HandleTypeDef *a)
OK1(HAL_FLASH_Unlock, void)
OK1(HAL_FLASH_Lock, void)
void HAL_GPIO_Init(GPIO_TypeDef *a, GPIO_InitTypeDef *b) { }
void HAL_GPIO_TogglePin(GPIO_TypeDef *a, uint16_t b) { }
void HAL_NVIC_SetPriority(IRQn_Type a, uint32_t b, uint32_t c) { }
void HAL_UART_IRQHandler(UART_HandleTypeDef *a) { }
void HAL_DMA_IRQHandler(DMA_HandleTypeDef *a) { }
uint32_t __get_PRIMASK(void) { return 0; }
void __set_PRIMASK(uint32_t a) { }
void __disable_irq(void) { }
void __enable_irq(void) { }

#undef main
int main(int argc, char **argv)
{
    if (argc > 1) end_ms = (uint32_t)atoi(argv[1]);
    cmd = argv + 2;
    cmds = argc > 2 ? argc - 2 : 0;
    return fw_main();
}
