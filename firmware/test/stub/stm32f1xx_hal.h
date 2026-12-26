/* 仅用于编译检查的 HAL 声明桩：常量数值大多没有意义，不能用于真实工程。 */
#ifndef STUB_HAL_H
#define STUB_HAL_H
#include <stddef.h>
#include <stdint.h>
typedef enum { HAL_OK, HAL_ERROR, HAL_BUSY, HAL_TIMEOUT } HAL_StatusTypeDef;
enum { DISABLE, ENABLE };
typedef enum { GPIO_PIN_RESET, GPIO_PIN_SET } GPIO_PinState;
typedef int IRQn_Type;
typedef struct { volatile uint32_t r; } GPIO_TypeDef, ADC_TypeDef, IWDG_TypeDef, DAC_TypeDef;
typedef struct { volatile uint32_t CCR; } DMA_Channel_TypeDef;
typedef struct { volatile uint32_t SR, DR, CR1; } USART_TypeDef;
typedef struct { volatile uint32_t EGR, CNT, CCR1, ARR, PSC; } TIM_TypeDef;
typedef struct { volatile uint32_t CTRL, CYCCNT; } DWT_Type;
typedef struct { volatile uint32_t DEMCR; } CoreDebug_Type;
extern GPIO_TypeDef *GPIOA, *GPIOB, *GPIOC;
extern ADC_TypeDef *ADC1; extern IWDG_TypeDef *IWDG; extern DAC_TypeDef *DAC;
extern DMA_Channel_TypeDef *DMA1_Channel1, *DMA1_Channel4, *DMA2_Channel3;
extern TIM_TypeDef *TIM2, *TIM3, *TIM6;
extern USART_TypeDef *USART1; extern DWT_Type *DWT; extern CoreDebug_Type *CoreDebug;
extern uint32_t SystemCoreClock;
typedef struct { uint32_t Pin, Mode, Pull, Speed; } GPIO_InitTypeDef;
typedef struct { uint32_t PLLState, PLLSource, PLLMUL; } RCC_PLLInitTypeDef;
typedef struct { uint32_t OscillatorType, HSEState, HSEPredivValue, LSEState, HSIState; RCC_PLLInitTypeDef PLL; } RCC_OscInitTypeDef;
typedef struct { uint32_t ClockType, SYSCLKSource, AHBCLKDivider, APB1CLKDivider, APB2CLKDivider; } RCC_ClkInitTypeDef;
typedef struct { uint32_t PeriphClockSelection, AdcClockSelection; } RCC_PeriphCLKInitTypeDef;
typedef struct { uint32_t Direction, PeriphInc, MemInc, PeriphDataAlignment, MemDataAlignment, Mode, Priority; } DMA_InitTypeDef;
typedef struct { DMA_Channel_TypeDef *Instance; DMA_InitTypeDef Init; void *Parent; } DMA_HandleTypeDef;
typedef struct { uint32_t BaudRate, WordLength, StopBits, Parity, Mode, HwFlowCtl, OverSampling; } UART_InitTypeDef;
typedef struct { USART_TypeDef *Instance; UART_InitTypeDef Init; volatile uint32_t gState; DMA_HandleTypeDef *hdmatx; } UART_HandleTypeDef;
typedef struct { uint32_t Prescaler, CounterMode, Period, ClockDivision, RepetitionCounter, AutoReloadPreload; } TIM_Base_InitTypeDef;
typedef struct { TIM_TypeDef *Instance; TIM_Base_InitTypeDef Init; } TIM_HandleTypeDef;
typedef struct { uint32_t OCMode, Pulse, OCPolarity, OCNPolarity, OCFastMode; } TIM_OC_InitTypeDef;
typedef struct { uint32_t EncoderMode, IC1Polarity, IC1Selection, IC1Prescaler, IC1Filter, IC2Polarity, IC2Selection, IC2Prescaler, IC2Filter; } TIM_Encoder_InitTypeDef;
typedef struct { uint32_t MasterOutputTrigger, MasterSlaveMode; } TIM_MasterConfigTypeDef;
typedef struct { uint32_t DataAlign, ScanConvMode, ContinuousConvMode, NbrOfConversion, DiscontinuousConvMode, ExternalTrigConv; } ADC_InitTypeDef;
typedef struct { ADC_TypeDef *Instance; ADC_InitTypeDef Init; DMA_HandleTypeDef *DMA_Handle; } ADC_HandleTypeDef;
typedef struct { uint32_t Channel, Rank, SamplingTime; } ADC_ChannelConfTypeDef;
typedef struct { DAC_TypeDef *Instance; DMA_HandleTypeDef *DMA_Handle1; } DAC_HandleTypeDef;
typedef struct { uint32_t DAC_Trigger, DAC_OutputBuffer; } DAC_ChannelConfTypeDef;
typedef struct { uint32_t Prescaler, Reload; } IWDG_InitTypeDef;
typedef struct { IWDG_TypeDef *Instance; IWDG_InitTypeDef Init; } IWDG_HandleTypeDef;
typedef struct { uint32_t TypeErase, Banks, PageAddress, NbPages; } FLASH_EraseInitTypeDef;
#define H HAL_StatusTypeDef
H HAL_Init(void); void HAL_IncTick(void); uint32_t HAL_GetTick(void);
H HAL_RCC_OscConfig(RCC_OscInitTypeDef *); H HAL_RCC_ClockConfig(RCC_ClkInitTypeDef *, uint32_t);
H HAL_RCCEx_PeriphCLKConfig(RCC_PeriphCLKInitTypeDef *);
void HAL_GPIO_Init(GPIO_TypeDef *, GPIO_InitTypeDef *); void HAL_GPIO_WritePin(GPIO_TypeDef *, uint16_t, GPIO_PinState);
GPIO_PinState HAL_GPIO_ReadPin(GPIO_TypeDef *, uint16_t); void HAL_GPIO_TogglePin(GPIO_TypeDef *, uint16_t);
void HAL_NVIC_SetPriority(IRQn_Type, uint32_t, uint32_t); void HAL_NVIC_EnableIRQ(IRQn_Type);
H HAL_UART_Init(UART_HandleTypeDef *); H HAL_UART_Transmit(UART_HandleTypeDef *, const uint8_t *, uint16_t, uint32_t);
H HAL_UART_Transmit_DMA(UART_HandleTypeDef *, const uint8_t *, uint16_t); void HAL_UART_IRQHandler(UART_HandleTypeDef *);
H HAL_DMA_Init(DMA_HandleTypeDef *); void HAL_DMA_IRQHandler(DMA_HandleTypeDef *);
H HAL_TIM_Base_Init(TIM_HandleTypeDef *); H HAL_TIM_Base_Start(TIM_HandleTypeDef *); H HAL_TIM_Base_Stop(TIM_HandleTypeDef *);
H HAL_TIM_PWM_Init(TIM_HandleTypeDef *); H HAL_TIM_PWM_ConfigChannel(TIM_HandleTypeDef *, const TIM_OC_InitTypeDef *, uint32_t);
H HAL_TIM_PWM_Start(TIM_HandleTypeDef *, uint32_t);
H HAL_TIM_Encoder_Init(TIM_HandleTypeDef *, const TIM_Encoder_InitTypeDef *); H HAL_TIM_Encoder_Start(TIM_HandleTypeDef *, uint32_t);
H HAL_TIMEx_MasterConfigSynchronization(TIM_HandleTypeDef *, const TIM_MasterConfigTypeDef *);
H HAL_ADC_Init(ADC_HandleTypeDef *); H HAL_ADC_ConfigChannel(ADC_HandleTypeDef *, ADC_ChannelConfTypeDef *);
H HAL_ADCEx_Calibration_Start(ADC_HandleTypeDef *); H HAL_ADC_Start_DMA(ADC_HandleTypeDef *, uint32_t *, uint32_t);
void HAL_ADC_ConvHalfCpltCallback(ADC_HandleTypeDef *); void HAL_ADC_ConvCpltCallback(ADC_HandleTypeDef *);
H HAL_DAC_Init(DAC_HandleTypeDef *); H HAL_DAC_ConfigChannel(DAC_HandleTypeDef *, const DAC_ChannelConfTypeDef *, uint32_t);
H HAL_DAC_Start_DMA(DAC_HandleTypeDef *, uint32_t, const uint32_t *, uint32_t, uint32_t); H HAL_DAC_Stop_DMA(DAC_HandleTypeDef *, uint32_t);
H HAL_IWDG_Init(IWDG_HandleTypeDef *); H HAL_IWDG_Refresh(IWDG_HandleTypeDef *);
H HAL_FLASH_Unlock(void); H HAL_FLASH_Lock(void); H HAL_FLASHEx_Erase(FLASH_EraseInitTypeDef *, uint32_t *); H HAL_FLASH_Program(uint32_t, uint32_t, uint64_t);
#undef H
uint32_t __get_PRIMASK(void); void __set_PRIMASK(uint32_t); void __disable_irq(void); void __enable_irq(void);
#define __HAL_LINKDMA(h, f, d) do { (h)->f = &(d); (d).Parent = (h); } while (0)
#define __HAL_DMA_DISABLE_IT(h, i) ((h)->Instance->CCR &= ~(uint32_t)(i))
#define __HAL_UART_ENABLE_IT(h, i) ((h)->Instance->CR1 |= (i))
#define __HAL_TIM_SET_COMPARE(h, c, v) ((h)->Instance->CCR1 = (v))
#define __HAL_TIM_GET_COUNTER(h) ((h)->Instance->CNT)
#define __HAL_TIM_SET_PRESCALER(h, v) ((h)->Instance->PSC = (v))
#define __HAL_TIM_SET_AUTORELOAD(h, v) ((h)->Instance->ARR = (v))

#define ADC_CHANNEL_0 1u
#define ADC_CHANNEL_1 2u
#define ADC_CHANNEL_2 3u
#define ADC_CHANNEL_3 4u
#define ADC_DATAALIGN_RIGHT 5u
#define ADC_EXTERNALTRIGCONV_T3_TRGO 6u
#define ADC_REGULAR_RANK_1 7u
#define ADC_REGULAR_RANK_2 8u
#define ADC_REGULAR_RANK_3 9u
#define ADC_REGULAR_RANK_4 10u
#define ADC_SAMPLETIME_55CYCLES_5 11u
#define ADC_SCAN_ENABLE 12u
#define CoreDebug_DEMCR_TRCENA_Msk 13u
#define DAC_ALIGN_12B_R 14u
#define DAC_CHANNEL_1 15u
#define DAC_OUTPUTBUFFER_ENABLE 16u
#define DAC_TRIGGER_T6_TRGO 17u
#define DMA1_Channel1_IRQn 18u
#define DMA1_Channel4_IRQn 19u
#define DMA2_Channel3_IRQn 20u
#define DMA_CIRCULAR 21u
#define DMA_IT_TC 2u
#define DMA_IT_HT 4u
#define DMA_IT_TE 8u
#define DMA_MDATAALIGN_BYTE 22u
#define DMA_MDATAALIGN_HALFWORD 23u
#define DMA_MEMORY_TO_PERIPH 24u
#define DMA_MINC_ENABLE 25u
#define DMA_NORMAL 26u
#define DMA_PDATAALIGN_BYTE 27u
#define DMA_PDATAALIGN_HALFWORD 28u
#define DMA_PDATAALIGN_WORD 29u
#define DMA_PERIPH_TO_MEMORY 30u
#define DMA_PINC_DISABLE 31u
#define DMA_PRIORITY_HIGH 32u
#define DMA_PRIORITY_MEDIUM 33u
#define DWT_CTRL_CYCCNTENA_Msk 34u
#define FLASH_LATENCY_2 35u
#define FLASH_TYPEERASE_PAGES 36u
#define FLASH_TYPEPROGRAM_HALFWORD 37u
#define GPIO_MODE_AF_PP 38u
#define GPIO_MODE_ANALOG 39u
#define GPIO_MODE_INPUT 40u
#define GPIO_MODE_OUTPUT_PP 41u
#define GPIO_PIN_0 1u
#define GPIO_PIN_1 2u
#define GPIO_PIN_10 1024u
#define GPIO_PIN_12 4096u
#define GPIO_PIN_13 8192u
#define GPIO_PIN_14 16384u
#define GPIO_PIN_2 4u
#define GPIO_PIN_3 8u
#define GPIO_PIN_4 16u
#define GPIO_PIN_6 64u
#define GPIO_PIN_7 128u
#define GPIO_PIN_9 512u
#define GPIO_PULLUP 54u
#define GPIO_SPEED_FREQ_HIGH 55u
#define GPIO_SPEED_FREQ_LOW 56u
#define HAL_UART_STATE_READY 57u
#define IWDG_PRESCALER_64 58u
#define RCC_ADCPCLK2_DIV6 59u
#define RCC_CLOCKTYPE_HCLK 60u
#define RCC_CLOCKTYPE_PCLK1 61u
#define RCC_CLOCKTYPE_PCLK2 62u
#define RCC_CLOCKTYPE_SYSCLK 63u
#define RCC_HCLK_DIV1 64u
#define RCC_HCLK_DIV2 65u
#define RCC_HSE_ON 66u
#define RCC_HSE_PREDIV_DIV1 67u
#define RCC_HSI_ON 68u
#define RCC_OSCILLATORTYPE_HSE 69u
#define RCC_PERIPHCLK_ADC 70u
#define RCC_PLLSOURCE_HSE 71u
#define RCC_PLL_MUL9 72u
#define RCC_PLL_ON 73u
#define RCC_SYSCLKSOURCE_PLLCLK 74u
#define RCC_SYSCLK_DIV1 75u
#define TIM_AUTORELOAD_PRELOAD_ENABLE 76u
#define TIM_CHANNEL_1 77u
#define TIM_CHANNEL_ALL 78u
#define TIM_CLOCKDIVISION_DIV1 79u
#define TIM_COUNTERMODE_UP 80u
#define TIM_EGR_UG 81u
#define TIM_ENCODERMODE_TI12 82u
#define TIM_ICPOLARITY_RISING 83u
#define TIM_ICPSC_DIV1 84u
#define TIM_ICSELECTION_DIRECTTI 85u
#define TIM_MASTERSLAVEMODE_DISABLE 86u
#define TIM_OCMODE_PWM1 87u
#define TIM_OCPOLARITY_HIGH 88u
#define TIM_TRGO_UPDATE 89u
#define UART_HWCONTROL_NONE 90u
#define UART_IT_RXNE 91u
#define UART_MODE_TX_RX 92u
#define UART_OVERSAMPLING_16 93u
#define UART_PARITY_NONE 94u
#define UART_STOPBITS_1 95u
#define UART_WORDLENGTH_8B 96u
#define USART1_IRQn 97u
#define USART_CR1_TCIE 98u
#define USART_SR_FE 2u
#define USART_SR_NE 4u
#define USART_SR_ORE 8u
#define USART_SR_RXNE 16u
#define USART_SR_TC 32u
#define __HAL_RCC_ADC1_CLK_ENABLE() ((void)0)
#define __HAL_RCC_DAC_CLK_ENABLE() ((void)0)
#define __HAL_RCC_DMA1_CLK_ENABLE() ((void)0)
#define __HAL_RCC_DMA2_CLK_ENABLE() ((void)0)
#define __HAL_RCC_GPIOA_CLK_ENABLE() ((void)0)
#define __HAL_RCC_GPIOB_CLK_ENABLE() ((void)0)
#define __HAL_RCC_GPIOC_CLK_ENABLE() ((void)0)
#define __HAL_RCC_TIM2_CLK_ENABLE() ((void)0)
#define __HAL_RCC_TIM3_CLK_ENABLE() ((void)0)
#define __HAL_RCC_TIM6_CLK_ENABLE() ((void)0)
#define __HAL_RCC_USART1_CLK_ENABLE() ((void)0)
#endif
