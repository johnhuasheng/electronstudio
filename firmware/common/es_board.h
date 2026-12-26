/* STM32F103 公共部分：时钟 72 MHz（8 MHz 外部晶振）、USART1（PA9/PA10）收发 */
#ifndef ES_BOARD_H
#define ES_BOARD_H
#include "es_link.h"
#include "stm32f1xx_hal.h"

extern UART_HandleTypeDef huart1;
extern es_link_t es_uart;

void board_init(uint32_t baud);      /* HAL、时钟、USART1 与接收中断 */
void board_error(void);              /* 停在原地并快闪 PC13 */
#endif
