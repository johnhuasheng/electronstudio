#include "es_pid.h"

void es_pid_reset(es_pid_t *p)
{
    p->i = 0.0f;
    p->d = 0.0f;
    p->first = true;
}

float es_pid_step(es_pid_t *p, float sp, float pv)
{
    const float e = sp - pv;
    const float raw = p->first ? 0.0f : -(pv - p->last_pv) / p->ts;
    const float tf = p->kp > 0.0f ? p->d_filter * p->kd / p->kp : 0.0f;
    const float in = p->i + p->ki * e * p->ts;
    float u;
    p->last_pv = pv;
    p->first = false;
    p->d += p->ts / (tf + p->ts) * (raw - p->d);
    u = p->kp * e + in + p->kd * p->d;
    if ((u > p->out_max && e > 0.0f) || (u < p->out_min && e < 0.0f)) {
        u = p->kp * e + p->i + p->kd * p->d; /* 输出饱和，停止积分 */
    } else {
        p->i = in;
    }
    if (u > p->out_max) u = p->out_max;
    if (u < p->out_min) u = p->out_min;
    return u;
}
