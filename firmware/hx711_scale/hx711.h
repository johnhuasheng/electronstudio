/* HX711 24 位 ADC 驱动。SCK=PA0，DOUT=PA1，通道 A 增益 128。 */
#ifndef HX711_H
#define HX711_H
#include <stdbool.h>
#include <stdint.h>

/* 把 24 位补码扩展为 int32 */
static inline int32_t hx711_sign(uint32_t v)
{
    return (int32_t)((v & 0x800000u) ? (v | 0xFF000000u) : v);
}

void hx711_init(void);
bool hx711_ready(void);          /* DOUT 为低表示转换完成 */
int32_t hx711_read(void);        /* 必须在 ready 之后调用，约 60 us */
#endif
