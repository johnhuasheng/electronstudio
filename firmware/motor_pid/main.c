/* 直流电机 PID 调速示例：STM32F103C8T6 + TB6612（或同类 H 桥）+ 增量编码器
 *
 * 接线：PWM  PA0 (TIM2_CH1, 20 kHz)   方向 PB12、PB13   驱动使能 PB14
 *       编码器 A/B  PA6、PA7 (TIM3 编码器模式，4 倍频)
 *       USART1 PA9/PA10，115200 8N1
 * 上报：sp:1000.0,pv:998.2,out:33.20,run:1\r\n（50 Hz）
 * 命令：KP= KI= KD= SP= LIM= PWM= RUN=0/1 STOP HB
 * 保护：上电默认停止；收到过 HB 后，运行中 1 s 收不到心跳即停机；独立看门狗约 0.4 s。
 *
 * 请先断开机械负载、限制电源电流，确认方向与编码器极性一致后再闭环。
 * 极性相反时闭环会飞车：对调编码器 A、B 两线，或把 ENC_SIGN 改为 -1。
 */
#include "es_board.h"
#include "es_pid.h"
#include <string.h>

#define TS_MS 20u
#define PWM_ARR 3599u            /* 72 MHz / 3600 = 20 kHz */
#define COUNTS_PER_REV 1560.0f   /* 13 线 x 4 倍频 x 减速比 30，按实际电机修改 */
#define ENC_SIGN 1
#define SP_MAX 3000.0f
#define HB_TIMEOUT_MS 1000u

static TIM_HandleTypeDef htim2, htim3;
static IWDG_HandleTypeDef hiwdg;
static es_pid_t pid = {.kp = 0.05f, .ki = 0.2f, .kd = 0.0f, .out_min = 0.0f, .out_max = 100.0f, .d_filter = 0.1f, .ts = TS_MS / 1000.0f};
static float sp, pv, duty, manual;
static bool running, open_loop, hb_used;
static uint32_t t_hb;

void es_write(const uint8_t *p, size_t n)
{
    HAL_UART_Transmit(&huart1, (uint8_t *)p, (uint16_t)n, 50);
}

static void drive(float percent)
{
    if (percent < 0.0f) percent = 0.0f;
    if (percent > pid.out_max) percent = pid.out_max;
    duty = percent;
    __HAL_TIM_SET_COMPARE(&htim2, TIM_CHANNEL_1, (uint32_t)(percent * 0.01f * (float)(PWM_ARR + 1u)));
}

static void stop(void)
{
    running = false;
    drive(0.0f);
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_12 | GPIO_PIN_13 | GPIO_PIN_14, GPIO_PIN_RESET);
}

static void start(void)
{
    es_pid_reset(&pid);
    drive(0.0f);
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_13, GPIO_PIN_RESET);
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_12 | GPIO_PIN_14, GPIO_PIN_SET);
    t_hb = HAL_GetTick();
    running = true;
}

static bool on_command(const char *key, const char *val)
{
    float v;
    if (strcmp(key, "STOP") == 0) { stop(); return true; }
    if (strcmp(key, "HB") == 0) { t_hb = HAL_GetTick(); hb_used = true; return true; }
    if (!es_parse_float(val, &v)) return false;
    if (strcmp(key, "RUN") == 0) {
        if (v <= 0.0f) stop();
        else if (!running) start();
        return true;
    }
    if (v < 0.0f) return false;
    if (strcmp(key, "KP") == 0) { pid.kp = v; return true; }
    if (strcmp(key, "KI") == 0) { pid.ki = v; return true; }
    if (strcmp(key, "KD") == 0) { pid.kd = v; return true; }
    if (strcmp(key, "SP") == 0) { sp = v > SP_MAX ? SP_MAX : v; open_loop = false; return true; }
    if (strcmp(key, "LIM") == 0 && v > 0.0f && v <= 100.0f) { pid.out_max = v; return true; }
    if (strcmp(key, "PWM") == 0 && v <= 100.0f) { manual = v; open_loop = true; return true; }
    return false;
}

static void report(void)
{
    char s[80];
    size_t n = 0;
    n += es_put_str(s + n, sizeof s - n, "sp:");
    n += es_put_float(s + n, sizeof s - n, sp, 1);
    n += es_put_str(s + n, sizeof s - n, ",pv:");
    n += es_put_float(s + n, sizeof s - n, pv, 1);
    n += es_put_str(s + n, sizeof s - n, ",out:");
    n += es_put_float(s + n, sizeof s - n, duty, 2);
    n += es_put_str(s + n, sizeof s - n, running ? ",run:1\r\n" : ",run:0\r\n");
    es_write((const uint8_t *)s, n);
}

static void hw_init(void)
{
    GPIO_InitTypeDef g = {0};
    TIM_OC_InitTypeDef oc = {0};
    TIM_Encoder_InitTypeDef en = {0};
    __HAL_RCC_GPIOA_CLK_ENABLE();
    __HAL_RCC_GPIOB_CLK_ENABLE();
    __HAL_RCC_TIM2_CLK_ENABLE();
    __HAL_RCC_TIM3_CLK_ENABLE();

    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_12 | GPIO_PIN_13 | GPIO_PIN_14, GPIO_PIN_RESET);
    g.Pin = GPIO_PIN_12 | GPIO_PIN_13 | GPIO_PIN_14;
    g.Mode = GPIO_MODE_OUTPUT_PP;
    g.Speed = GPIO_SPEED_FREQ_LOW;
    HAL_GPIO_Init(GPIOB, &g);
    g.Pin = GPIO_PIN_0;
    g.Mode = GPIO_MODE_AF_PP;
    g.Speed = GPIO_SPEED_FREQ_HIGH;
    HAL_GPIO_Init(GPIOA, &g);
    g.Pin = GPIO_PIN_6 | GPIO_PIN_7;
    g.Mode = GPIO_MODE_INPUT;
    g.Pull = GPIO_PULLUP;
    HAL_GPIO_Init(GPIOA, &g);

    htim2.Instance = TIM2;
    htim2.Init.Prescaler = 0;
    htim2.Init.CounterMode = TIM_COUNTERMODE_UP;
    htim2.Init.Period = PWM_ARR;
    htim2.Init.ClockDivision = TIM_CLOCKDIVISION_DIV1;
    htim2.Init.AutoReloadPreload = TIM_AUTORELOAD_PRELOAD_ENABLE;
    if (HAL_TIM_PWM_Init(&htim2) != HAL_OK) board_error();
    oc.OCMode = TIM_OCMODE_PWM1;
    oc.Pulse = 0;
    oc.OCPolarity = TIM_OCPOLARITY_HIGH;
    if (HAL_TIM_PWM_ConfigChannel(&htim2, &oc, TIM_CHANNEL_1) != HAL_OK) board_error();
    HAL_TIM_PWM_Start(&htim2, TIM_CHANNEL_1);

    htim3.Instance = TIM3;
    htim3.Init.Prescaler = 0;
    htim3.Init.CounterMode = TIM_COUNTERMODE_UP;
    htim3.Init.Period = 0xFFFF;
    htim3.Init.ClockDivision = TIM_CLOCKDIVISION_DIV1;
    en.EncoderMode = TIM_ENCODERMODE_TI12;
    en.IC1Polarity = TIM_ICPOLARITY_RISING;
    en.IC1Selection = TIM_ICSELECTION_DIRECTTI;
    en.IC1Prescaler = TIM_ICPSC_DIV1;
    en.IC1Filter = 6;
    en.IC2Polarity = TIM_ICPOLARITY_RISING;
    en.IC2Selection = TIM_ICSELECTION_DIRECTTI;
    en.IC2Prescaler = TIM_ICPSC_DIV1;
    en.IC2Filter = 6;
    if (HAL_TIM_Encoder_Init(&htim3, &en) != HAL_OK) board_error();
    HAL_TIM_Encoder_Start(&htim3, TIM_CHANNEL_ALL);

    hiwdg.Instance = IWDG; /* 40 kHz / 64 = 625 Hz，250 个计数约 0.4 s */
    hiwdg.Init.Prescaler = IWDG_PRESCALER_64;
    hiwdg.Init.Reload = 250;
    if (HAL_IWDG_Init(&hiwdg) != HAL_OK) board_error();
}

int main(void)
{
    uint32_t t;
    uint16_t last;
    board_init(115200);
    hw_init();
    stop();
    last = (uint16_t)__HAL_TIM_GET_COUNTER(&htim3);
    t = HAL_GetTick();
    for (;;) {
        es_poll(&es_uart, on_command);
        if (running && hb_used && HAL_GetTick() - t_hb > HB_TIMEOUT_MS) {
            stop();
            es_write((const uint8_t *)"# STOP TIMEOUT\r\n", 16);
        }
        if (HAL_GetTick() - t >= TS_MS) {
            const uint16_t c = (uint16_t)__HAL_TIM_GET_COUNTER(&htim3);
            const int16_t d = (int16_t)(c - last); /* 自动处理计数器回绕 */
            t += TS_MS;
            last = c;
            pv = (float)(ENC_SIGN * d) / COUNTS_PER_REV * (60000.0f / TS_MS); /* r/min */
            if (running) drive(open_loop ? manual : es_pid_step(&pid, sp, pv));
            report();
            HAL_IWDG_Refresh(&hiwdg);
        }
    }
}
