#include "es_link.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>

void es_init(es_link_t *l)
{
    memset(l, 0, sizeof *l);
}

void es_rx_byte(es_link_t *l, uint8_t b)
{
    uint16_t next = (uint16_t)((l->head + 1u) & (ES_RX_SIZE - 1u));
    if (next != l->tail) { /* 缓冲区满时丢弃新字节 */
        l->buf[l->head] = b;
        l->head = next;
    }
}

static void reply(bool ok, const char *line)
{
    es_write((const uint8_t *)(ok ? "# OK " : "# ERR "), ok ? 5 : 6);
    es_write((const uint8_t *)line, strlen(line));
    es_write((const uint8_t *)"\r\n", 2);
}

static void run(char *s, es_handler_t h)
{
    char echo[ES_LINE_MAX];
    char *v, *k = s;
    while (*k == ' ') k++;
    if (*k == '\0') return;
    strcpy(echo, k);
    v = strchr(k, '=');
    if (v) {
        *v++ = '\0';
        while (*v == ' ') v++;
    } else {
        v = k + strlen(k);
    }
    for (char *p = k; *p; p++) {
        if (*p >= 'a' && *p <= 'z') *p = (char)(*p - 32);
    }
    for (size_t n = strlen(k); n && k[n - 1] == ' '; n--) k[n - 1] = '\0';
    reply(h(k, v), echo);
}

void es_poll(es_link_t *l, es_handler_t h)
{
    while (l->tail != l->head) {
        char c = (char)l->buf[l->tail];
        l->tail = (uint16_t)((l->tail + 1u) & (ES_RX_SIZE - 1u));
        if (c == '\r') continue;
        if (c == '\n') {
            l->line[l->n] = '\0';
            if (l->overflow) reply(false, "TOO LONG");
            else run(l->line, h);
            l->n = 0;
            l->overflow = false;
        } else if (l->n < ES_LINE_MAX - 1) {
            l->line[l->n++] = c;
        } else {
            l->overflow = true;
        }
    }
}

bool es_parse_float(const char *s, float *out)
{
    char *e;
    float v;
    if (*s == '\0') return false;
    v = strtof(s, &e);
    while (*e == ' ') e++;
    if (*e != '\0' || !isfinite(v)) return false;
    *out = v;
    return true;
}

bool es_parse_int(const char *s, int32_t *out)
{
    char *e;
    long v;
    if (*s == '\0') return false;
    v = strtol(s, &e, 10);
    while (*e == ' ') e++;
    if (*e != '\0' || v > INT32_MAX || v < INT32_MIN) return false;
    *out = (int32_t)v;
    return true;
}

size_t es_put_str(char *p, size_t cap, const char *s)
{
    size_t n = strlen(s);
    if (n > cap) return 0;
    memcpy(p, s, n);
    return n;
}

static size_t put_u32(char *p, size_t cap, uint32_t v, uint8_t width)
{
    char t[10];
    uint8_t n = 0;
    do {
        t[n++] = (char)('0' + v % 10u);
        v /= 10u;
    } while (v || n < width);
    if (n > cap) return 0;
    for (uint8_t i = 0; i < n; i++) p[i] = t[n - 1 - i];
    return n;
}

size_t es_put_int(char *p, size_t cap, int32_t v)
{
    if (v < 0) {
        size_t n;
        if (cap < 2) return 0;
        *p = '-';
        n = put_u32(p + 1, cap - 1, 0u - (uint32_t)v, 1);
        return n ? n + 1 : 0;
    }
    return put_u32(p, cap, (uint32_t)v, 1);
}

size_t es_put_float(char *p, size_t cap, float v, uint8_t dec)
{
    static const uint32_t P[] = {1, 10, 100, 1000, 10000, 100000};
    size_t n = 0, k;
    uint32_t i, f;
    float r;
    if (dec > 5) dec = 5;
    if (!isfinite(v) || fabsf(v) >= 4.0e9f) return es_put_str(p, cap, "nan"); /* 上位机会忽略该值 */
    if (v < 0) {
        v = -v;
        if (cap < 2) return 0;
        p[n++] = '-';
    }
    i = (uint32_t)v;
    r = (v - (float)i) * (float)P[dec] + 0.5f;
    f = (uint32_t)r;
    if (f >= P[dec]) { /* 小数进位 */
        f -= P[dec];
        i++;
    }
    k = put_u32(p + n, cap - n, i, 1);
    if (!k) return 0;
    n += k;
    if (dec) {
        if (n + 1u + dec > cap) return 0;
        p[n++] = '.';
        n += put_u32(p + n, cap - n, f, dec);
    }
    return n;
}

uint16_t es_crc16_modbus(const uint8_t *p, size_t n)
{
    uint16_t c = 0xFFFF;
    while (n--) {
        c ^= *p++;
        for (int i = 0; i < 8; i++) c = (c & 1u) ? (uint16_t)((c >> 1) ^ 0xA001u) : (uint16_t)(c >> 1);
    }
    return c;
}
