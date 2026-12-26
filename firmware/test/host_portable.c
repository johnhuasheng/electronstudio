/* 电脑端测试：把可移植部分编译为动态库，由 tests/test_firmware.py 调用 */
#include "es_link.h"
#include "es_pid.h"
#include "../hx711_scale/hx711.h"
#include <string.h>

static char out[4096];
static size_t n_out;
void es_write(const uint8_t *p, size_t n) { if (n_out + n < sizeof out) { memcpy(out + n_out, p, n); n_out += n; } }

static es_link_t link_;
static bool handler(const char *k, const char *v)
{
    float f;
    if (strcmp(k, "STOP") == 0) return *v == '\0';
    return strcmp(k, "KP") == 0 && es_parse_float(v, &f);
}
const char *t_feed(const uint8_t *p, size_t n)
{
    n_out = 0;
    for (size_t i = 0; i < n; i++) { es_rx_byte(&link_, p[i]); es_poll(&link_, handler); }
    out[n_out] = '\0';
    return out;
}
int t_float(char *p, float v, int dec) { const size_t n = es_put_float(p, 31, v, (uint8_t)dec); p[n] = '\0'; return (int)n; }
int t_int(char *p, int32_t v) { const size_t n = es_put_int(p, 31, v); p[n] = '\0'; return (int)n; }
int32_t t_sign(uint32_t v) { return hx711_sign(v); }

static es_pid_t pid;
void t_pid_init(float kp, float ki, float kd, float lo, float hi, float df, float ts)
{
    pid = (es_pid_t){.kp = kp, .ki = ki, .kd = kd, .out_min = lo, .out_max = hi, .d_filter = df, .ts = ts};
    es_pid_reset(&pid);
}
float t_pid(float sp, float pv) { return es_pid_step(&pid, sp, pv); }
