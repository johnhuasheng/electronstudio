/* 与上位机仿真使用同一算法：微分作用于测量值，条件积分抗饱和 */
#ifndef ES_PID_H
#define ES_PID_H
#include <stdbool.h>

typedef struct {
    float kp, ki, kd;      /* 并联式；ki 单位 1/s，kd 单位 s */
    float out_min, out_max;
    float d_filter;        /* 微分低通系数，时间常数 = d_filter*kd/kp */
    float ts;              /* 控制周期 s */
    float i, d, last_pv;
    bool first;
} es_pid_t;

void es_pid_reset(es_pid_t *p);
float es_pid_step(es_pid_t *p, float sp, float pv);
#endif
