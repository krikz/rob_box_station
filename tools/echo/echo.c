/* echo — вычесть из микрофона то, что играет сама колонка.
 *
 *   arecord -D multi_capture -f S16_LE -r 48000 -c 6 -t raw | echo  →  s16le 16 кГц моно
 *
 * На входе каналы вперемешку: 0–3 — микрофоны, 4–5 — опорные, то, что играет динамик, уже после усилителя.
 * Каналы приводятся к 16 кГц, эхо вычитает адаптивный фильтр SpeexDSP (mdf.c): он сам узнаёт комнату и не портит речь
 * человека, когда говорят разом. Динамик молчит — звук проходит как есть. Сборка — build.sh.
 */
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "speex/speex_echo.h"

enum { RATE = 16000, STEP = 3, CHANNELS = 6, MIC = 0, PLAYED = 4 };
enum { FRAME = 160, TAPS = 48 };      /* 10 мс; длина фильтра, который убирает всё выше 7,2 кГц */
enum { TAIL = RATE / 5 };             /* эхо комнаты помним 0,2 с */

static float lowpass[TAPS];

static void design(void) {
    double cut = 0.45 / STEP, sum = 0;
    for (int i = 0; i < TAPS; i++) {
        double t = i - (TAPS - 1) / 2.0, turn = 2 * M_PI * i / (TAPS - 1);
        lowpass[i] = (float)(sin(2 * M_PI * cut * t) / (M_PI * t) * (0.42 - 0.5 * cos(turn) + 0.08 * cos(2 * turn)));
        sum += lowpass[i];
    }
    for (int i = 0; i < TAPS; i++) lowpass[i] /= (float)sum;
}

/* Один канал куска: 48 → 16 кГц. past — хвост прошлого куска */
static void slower(const int16_t *in, int channel, float *past, int16_t *out) {
    float line[TAPS + FRAME * STEP];
    memcpy(line, past, TAPS * sizeof(float));
    for (int i = 0; i < FRAME * STEP; i++) line[TAPS + i] = in[i * CHANNELS + channel];
    for (int i = 0; i < FRAME; i++) {
        float acc = 0;
        for (int k = 0; k < TAPS; k++) acc += lowpass[k] * line[STEP * (i + 1) + k];
        out[i] = acc > 32767 ? 32767 : acc < -32768 ? -32768 : (int16_t)lrintf(acc);
    }
    memcpy(past, line + FRAME * STEP, TAPS * sizeof(float));
}

int main(void) {
    static int16_t in[FRAME * STEP * CHANNELS], heard[FRAME], played[FRAME], clean[FRAME];
    static float past[2][TAPS];
    int rate = RATE;
    design();
    SpeexEchoState *echo = speex_echo_state_init(FRAME, TAIL);
    if (!echo) return 2;
    speex_echo_ctl(echo, SPEEX_ECHO_SET_SAMPLING_RATE, &rate);
    while (fread(in, sizeof(int16_t) * CHANNELS, FRAME * STEP, stdin) == FRAME * STEP) {
        slower(in, MIC, past[0], heard);
        slower(in, PLAYED, past[1], played);
        speex_echo_cancellation(echo, heard, played, clean);
        if (fwrite(clean, sizeof(int16_t), FRAME, stdout) != FRAME || fflush(stdout)) return 1;
    }
    return 0;
}
