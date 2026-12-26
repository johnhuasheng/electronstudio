/* HX711 电子秤示例：STM32F103C8T6，5 kg 称重传感器
 *
 * 接线：HX711 SCK=PA0，DT=PA1；USART1 TX=PA9，RX=PA10，115200 8N1
 * 上报：raw:84213,net:0[,w:123.4]\r\n，每次转换完成上报一次（10 Hz）
 *       net 为相对皮重的码值，上电后首个读数作为初始皮重，因此上电时请保持空秤
 * 命令：TARE           以当前码值作为 net 与重量的皮重
 *       ZERO=码值      空秤码值
 *       K=灵敏度       LSB/g，K 与 ZERO 立即生效，并在收到最后一条 0.1 s 后保存到 Flash
 *       保存失败时上报 # ERR FLASH
 */
#include "es_board.h"
#include "hx711.h"
#include <math.h>
#include <string.h>

#define FLASH_ADDR 0x0800FC00u /* F103C8 最后一页（64 KB 器件） */
#define MAGIC 0x45534331u
#define SAVE_DELAY_MS 100u

typedef struct {
    uint32_t magic;
    float zero, k;
    uint32_t crc;
} calib_t;

static calib_t cal;
static int32_t last_raw, tare_raw;
static bool have_raw, tared, have_ref, unsaved;
static uint32_t t_set;

static uint32_t calib_crc(const calib_t *c)
{
    return es_crc16_modbus((const uint8_t *)c, offsetof(calib_t, crc));
}

static void calib_load(void)
{
    memcpy(&cal, (const void *)FLASH_ADDR, sizeof cal);
    if (cal.magic != MAGIC || cal.crc != calib_crc(&cal) || !isfinite(cal.k) || !isfinite(cal.zero)) {
        cal.magic = MAGIC;
        cal.zero = 0.0f;
        cal.k = 0.0f; /* 0 表示未标定，不上报重量 */
    }
}

static bool calib_save(void)
{
    FLASH_EraseInitTypeDef e = {0};
    uint32_t err = 0;
    uint16_t w[sizeof(calib_t) / 2];
    bool ok;
    cal.crc = calib_crc(&cal);
    memcpy(w, &cal, sizeof cal);
    HAL_FLASH_Unlock();
    e.TypeErase = FLASH_TYPEERASE_PAGES;
    e.PageAddress = FLASH_ADDR;
    e.NbPages = 1;
    ok = HAL_FLASHEx_Erase(&e, &err) == HAL_OK;
    for (size_t i = 0; ok && i < sizeof w / 2; i++) {
        ok = HAL_FLASH_Program(FLASH_TYPEPROGRAM_HALFWORD, FLASH_ADDR + 2u * i, w[i]) == HAL_OK;
    }
    HAL_FLASH_Lock();
    return ok && memcmp((const void *)FLASH_ADDR, &cal, sizeof cal) == 0;
}

void es_write(const uint8_t *p, size_t n)
{
    HAL_UART_Transmit(&huart1, (uint8_t *)p, (uint16_t)n, 100);
}

static void calib_changed(void)
{
    unsaved = true;
    t_set = HAL_GetTick();
}

/* 擦写 Flash 时 CPU 停顿 20~40 ms，期间收到的串口数据会丢失。上位机连续发送 ZERO 和 K，
 * 因此等命令收完再保存，不能在处理 ZERO 时立即擦写。 */
static void calib_poll(void)
{
    if (!unsaved || HAL_GetTick() - t_set < SAVE_DELAY_MS) return;
    unsaved = false;
    if (!calib_save()) es_write((const uint8_t *)"# ERR FLASH\r\n", 13);
}

static bool on_command(const char *key, const char *val)
{
    float v;
    if (strcmp(key, "TARE") == 0) {
        if (!have_raw) return false;
        tare_raw = last_raw;
        tared = true;
        return true;
    }
    if (!es_parse_float(val, &v)) return false;
    if (strcmp(key, "ZERO") == 0) {
        cal.zero = v;
        tare_raw = (int32_t)v;
        tared = false;
        calib_changed();
        return true;
    }
    if (strcmp(key, "K") == 0 && v != 0.0f) {
        cal.k = v;
        calib_changed();
        return true;
    }
    return false;
}

static void report(int32_t raw)
{
    char s[80];
    size_t n = 0;
    n += es_put_str(s + n, sizeof s - n, "raw:");
    n += es_put_int(s + n, sizeof s - n, raw);
    n += es_put_str(s + n, sizeof s - n, ",net:");
    n += es_put_int(s + n, sizeof s - n, raw - tare_raw);
    if (cal.k != 0.0f) {
        const float z = tared ? (float)tare_raw : cal.zero;
        n += es_put_str(s + n, sizeof s - n, ",w:");
        n += es_put_float(s + n, sizeof s - n, ((float)raw - z) / cal.k, 1);
    }
    n += es_put_str(s + n, sizeof s - n, "\r\n");
    es_write((const uint8_t *)s, n);
}

int main(void)
{
    uint32_t t_ok, t_warn = 0;
    board_init(115200);
    hx711_init();
    calib_load();
    t_ok = HAL_GetTick();
    for (;;) {
        es_poll(&es_uart, on_command);
        calib_poll();
        if (hx711_ready()) {
            last_raw = hx711_read();
            have_raw = true;
            if (!have_ref) {
                tare_raw = last_raw;
                have_ref = true;
            }
            t_ok = HAL_GetTick();
            report(last_raw);
            HAL_GPIO_TogglePin(GPIOC, GPIO_PIN_13);
        } else if (HAL_GetTick() - t_ok > 1000 && HAL_GetTick() - t_warn > 1000) {
            t_warn = HAL_GetTick(); /* 不上报旧数据，只提示故障 */
            es_write((const uint8_t *)"# HX711 no data\r\n", 17);
        }
    }
}
