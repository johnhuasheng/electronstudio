/* ElectronStudio 串口协议（与具体芯片无关，可在电脑上编译测试）
 *
 * 命令：一行一条，KEY=VALUE 或 CMD，以 \n 结束（\r 忽略）
 * 应答：# OK 原命令    或    # ERR 原命令
 * 上报：name:value,name:value\r\n
 */
#ifndef ES_LINK_H
#define ES_LINK_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifndef ES_LINE_MAX
#define ES_LINE_MAX 160
#endif
#ifndef ES_RX_SIZE
#define ES_RX_SIZE 512 /* 必须是 2 的幂 */
#endif

/* 处理一条命令，成功返回 true。val 在无参数时为空字符串。 */
typedef bool (*es_handler_t)(const char *key, const char *val);

typedef struct {
    volatile uint16_t head, tail;
    volatile uint8_t buf[ES_RX_SIZE];
    char line[ES_LINE_MAX];
    uint16_t n;
    bool overflow;
} es_link_t;

void es_init(es_link_t *l);
void es_rx_byte(es_link_t *l, uint8_t b);       /* 在串口接收中断中调用 */
void es_poll(es_link_t *l, es_handler_t h);     /* 在主循环中调用 */

bool es_parse_float(const char *s, float *out); /* 整个字符串必须是有效且有限的数 */
bool es_parse_int(const char *s, int32_t *out);

/* 不依赖 printf 的格式化：返回写入长度，空间不足时返回 0 */
size_t es_put_str(char *p, size_t cap, const char *s);
size_t es_put_int(char *p, size_t cap, int32_t v);
size_t es_put_float(char *p, size_t cap, float v, uint8_t decimals);

uint16_t es_crc16_modbus(const uint8_t *p, size_t n);

/* 由应用实现：发送一段数据 */
void es_write(const uint8_t *p, size_t n);
#endif
