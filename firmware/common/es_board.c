#include "es_board.h"

UART_HandleTypeDef huart1;
es_link_t es_uart;

static void clock_init(void)
{
    RCC_OscInitTypeDef osc = {0};
    RCC_ClkInitTypeDef clk = {0};
    osc.OscillatorType = RCC_OSCILLATORTYPE_HSE;
    osc.HSEState = RCC_HSE_ON;
    osc.HSEPredivValue = RCC_HSE_PREDIV_DIV1;
    osc.HSIState = RCC_HSI_ON;
    osc.PLL.PLLState = RCC_PLL_ON;
    osc.PLL.PLLSource = RCC_PLLSOURCE_HSE;
    osc.PLL.PLLMUL = RCC_PLL_MUL9; /* 8 MHz x 9 = 72 MHz */
    if (HAL_RCC_OscConfig(&osc) != HAL_OK) board_error();
    clk.ClockType = RCC_CLOCKTYPE_HCLK | RCC_CLOCKTYPE_SYSCLK | RCC_CLOCKTYPE_PCLK1 | RCC_CLOCKTYPE_PCLK2;
    clk.SYSCLKSource = RCC_SYSCLKSOURCE_PLLCLK;
    clk.AHBCLKDivider = RCC_SYSCLK_DIV1;
    clk.APB1CLKDivider = RCC_HCLK_DIV2; /* 36 MHz，定时器时钟仍为 72 MHz */
    clk.APB2CLKDivider = RCC_HCLK_DIV1;
    if (HAL_RCC_ClockConfig(&clk, FLASH_LATENCY_2) != HAL_OK) board_error();
}

void board_init(uint32_t baud)
{
    GPIO_InitTypeDef g = {0};
    HAL_Init();
    __HAL_RCC_GPIOC_CLK_ENABLE();
    g.Pin = GPIO_PIN_13; /* 板载 LED，低电平点亮。先于时钟初始化，晶振不起振时 board_error 才能闪灯 */
    g.Mode = GPIO_MODE_OUTPUT_PP;
    g.Speed = GPIO_SPEED_FREQ_LOW;
    HAL_GPIO_Init(GPIOC, &g);
    clock_init();
    es_init(&es_uart);

    __HAL_RCC_GPIOA_CLK_ENABLE();
    __HAL_RCC_USART1_CLK_ENABLE();

    g.Pin = GPIO_PIN_9; /* TX */
    g.Mode = GPIO_MODE_AF_PP;
    g.Speed = GPIO_SPEED_FREQ_HIGH;
    HAL_GPIO_Init(GPIOA, &g);
    g.Pin = GPIO_PIN_10; /* RX */
    g.Mode = GPIO_MODE_INPUT;
    g.Pull = GPIO_PULLUP;
    HAL_GPIO_Init(GPIOA, &g);

    huart1.Instance = USART1;
    huart1.Init.BaudRate = baud;
    huart1.Init.WordLength = UART_WORDLENGTH_8B;
    huart1.Init.StopBits = UART_STOPBITS_1;
    huart1.Init.Parity = UART_PARITY_NONE;
    huart1.Init.Mode = UART_MODE_TX_RX;
    huart1.Init.HwFlowCtl = UART_HWCONTROL_NONE;
    huart1.Init.OverSampling = UART_OVERSAMPLING_16;
    if (HAL_UART_Init(&huart1) != HAL_OK) board_error();
    HAL_NVIC_SetPriority(USART1_IRQn, 5, 0);
    HAL_NVIC_EnableIRQ(USART1_IRQn);
    __HAL_UART_ENABLE_IT(&huart1, UART_IT_RXNE);
}

void board_error(void)
{
    for (;;) {
        for (volatile uint32_t i = 0; i < 200000; i++) { }
        HAL_GPIO_TogglePin(GPIOC, GPIO_PIN_13);
    }
}

/* 接收直接读寄存器，不经过 HAL 的收发互斥锁，主循环阻塞发送时也不会丢失接收。
 * 使用 CubeMX 生成的工程时，stm32f1xx_it.c 中可能已有下面两个函数，请删除其中一份。 */
void USART1_IRQHandler(void)
{
    const uint32_t sr = USART1->SR;
    if (sr & (USART_SR_RXNE | USART_SR_ORE | USART_SR_FE | USART_SR_NE)) {
        const uint8_t b = (uint8_t)USART1->DR; /* 先读 SR 再读 DR，同时清除错误标志 */
        if ((sr & USART_SR_RXNE) && !(sr & (USART_SR_FE | USART_SR_NE))) es_rx_byte(&es_uart, b);
    }
    if ((sr & USART_SR_TC) && (USART1->CR1 & USART_CR1_TCIE)) HAL_UART_IRQHandler(&huart1); /* DMA 发送完成 */
}

void SysTick_Handler(void)
{
    HAL_IncTick();
}
