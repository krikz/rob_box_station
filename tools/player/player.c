/* player — поток MP3 в звук: радио, подкаст, книга.
 *
 *   player < поток.mp3  →  записи по 0,1 с: 8 байт — сколько байт потока уже прочитано, 9600 — звук 48 кГц, моно, s16le
 *
 * По месту в потоке хост потом продолжает с того же слова. Громкость у передач разная: радио почти вплотную к пределу,
 * книга, начитанная дома, вчетверо тише речи колонки. Программа ведёт её ровно — к LEVEL, медленно: пауза между фразами
 * шума не поднимет, а музыка не «дышит».
 *
 * Коды: 0 — поток кончился, 3 — это не MP3. Разбор MP3 — minimp3 (CC0, https://github.com/lieff/minimp3), сборка — build.sh.
 */
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#define MINIMP3_IMPLEMENTATION
#define MINIMP3_FLOAT_OUTPUT
#define MINIMP3_NO_STDIO
#include "minimp3.h"

enum { RATE = 48000, BLOCK = RATE / 10 };
enum { ROOM = 128 * 1024, ENOUGH = 16 * 1024 }; /* запас потока; столько нужно, чтобы не принять мусор за кадр */
enum { TAPS = 32, PHASES = 256 };               /* пересчёт частоты: отсчётов на точку и долей отсчёта */

#define LEVEL 0.089f   /* −21 дБ: так же громко, как голос колонки */
#define QUIET 1e-6f    /* −60 дБ: тишина между фразами в счёт громкости не идёт */
#define LOUDEST 0.89f  /* выше — ограничиваем */
#define GAIN_MIN 0.2f
#define GAIN_MAX 8.0f

/* ------------------------------------------------------------------ звук наружу */

typedef struct {
    float sound[BLOCK];
    uint64_t passed; /* байт потока, из которых получен этот звук */
    float limit;     /* во сколько раз убавить, чтобы самое громкое место не вышло за LOUDEST */
} Block;

static Block ready, next; /* готовый кусок и тот, что копится: ограничитель смотрит на кусок вперёд */
static int filled, waiting;
static uint64_t passed;
static float level, gain = 0.6f, held = 1, ramp;
static int counted;

/* Громкость передачи — по громким местам, как её слышит человек; усиление ведём к LEVEL, вниз быстрее, чем вверх */
static void weigh(Block *b) {
    float power = 0, peak = 0;
    for (int i = 0; i < BLOCK; i++) {
        power += b->sound[i] * b->sound[i];
        if (fabsf(b->sound[i]) > peak) peak = fabsf(b->sound[i]);
    }
    power /= BLOCK;
    if (power > QUIET && power > level * 0.1f) {
        if (counted < 200) counted++; /* первые 20 с — среднее, дальше помнит их же и меняется медленно */
        level += (power - level) / counted;
    }
    float goal = level > 0 ? LEVEL / sqrtf(level) : gain;
    goal = goal < GAIN_MIN ? GAIN_MIN : goal > GAIN_MAX ? GAIN_MAX : goal;
    float step = goal < gain ? 0.89f : counted < 50 ? 1.06f : 1.012f;
    gain = goal < gain ? fmaxf(goal, gain * step) : fminf(goal, gain * step);
    for (int i = 0; i < BLOCK; i++) b->sound[i] *= gain;
    b->limit = peak * gain > LOUDEST ? LOUDEST / (peak * gain) : 1;
}

static int send_ready(float ahead) {
    static int16_t sound[BLOCK];
    float goal = fminf(fminf(ready.limit, ahead), held * 1.3f), step;
    goal = fminf(goal, 1), step = (goal - held) / BLOCK;
    for (int i = 0; i < BLOCK; i++, held += step) {
        sound[i] = (int16_t)lrintf(ready.sound[i] * held * ramp * 32767);
        ramp = fminf(1, ramp + 5.0f / RATE); /* появиться плавно, за 0,2 с */
    }
    held = goal;
    uint8_t place[8];
    for (int i = 0; i < 8; i++) place[i] = (uint8_t)(ready.passed >> 8 * i);
    return fwrite(place, 1, sizeof place, stdout) == sizeof place &&
           fwrite(sound, sizeof *sound, BLOCK, stdout) == BLOCK && !fflush(stdout);
}

static int put(float value) {
    next.sound[filled++] = value;
    if (filled < BLOCK) return 1;
    filled = 0, next.passed = passed;
    weigh(&next);
    int fine = !waiting || send_ready(next.limit);
    ready = next, waiting = 1;
    return fine;
}

/* ------------------------------------------------------------------ любая частота → 48 кГц */

static float table[PHASES + 1][TAPS], past[TAPS];
static double place;  /* где следующая точка между отсчётами входа */
static int from;      /* частота входа */

static void tune(int hz) {
    const double cut = 0.92 * (hz < RATE ? 1.0 : (double)RATE / hz);
    for (int p = 0; p <= PHASES; p++) {
        double sum = 0;
        for (int i = 0; i < TAPS; i++) {
            double x = i - TAPS / 2 + 1 - (double)p / PHASES, y = M_PI * x * cut;
            double window = 0.42 + 0.5 * cos(2 * M_PI * x / TAPS) + 0.08 * cos(4 * M_PI * x / TAPS);
            table[p][i] = (float)((fabs(x) < 1e-9 ? 1 : sin(y) / y) * (fabs(x) < TAPS / 2.0 ? window : 0));
            sum += table[p][i];
        }
        for (int i = 0; i < TAPS; i++) table[p][i] /= (float)sum;
    }
    memset(past, 0, sizeof past);
    from = hz, place = 0;
}

static int hear(float value) {
    if (from == RATE) return put(value);
    memmove(past, past + 1, sizeof past - sizeof *past);
    past[TAPS - 1] = value;
    for (; place < 1; place += (double)from / RATE) {
        double where = place * PHASES;
        int p = (int)where;
        float part = (float)(where - p), out = 0;
        for (int i = 0; i < TAPS; i++) out += past[i] * (table[p][i] + part * (table[p + 1][i] - table[p][i]));
        if (!put(out)) return 0;
    }
    place -= 1;
    return 1;
}

/* ------------------------------------------------------------------ поток */

int main(void) {
    static uint8_t stream[ROOM];
    static float pcm[MINIMP3_MAX_SAMPLES_PER_FRAME];
    static mp3dec_t decoder;
    size_t have = 0, skip = 0;
    int over = 0, any = 0;
    mp3dec_init(&decoder);
    for (;;) {
        while (!over && have < ENOUGH) {
            ssize_t got = read(STDIN_FILENO, stream + have, ROOM - have);
            if (got <= 0) over = 1;
            else have += (size_t)got;
            if (skip) {  /* обложка внутри метки ID3: сотни килобайт, и в ней попадаются «кадры» */
                size_t away = skip < have ? skip : have;
                memmove(stream, stream + away, have -= away);
                skip -= away, passed += away;
            }
        }
        if (have > 10 && !memcmp(stream, "ID3", 3) && !skip) {
            skip = 10 + ((size_t)(stream[6] & 127) << 21 | (size_t)(stream[7] & 127) << 14 |
                         (size_t)(stream[8] & 127) << 7 | (size_t)(stream[9] & 127));
            size_t away = skip < have ? skip : have;
            memmove(stream, stream + away, have -= away);
            skip -= away, passed += away;
            continue;
        }
        if (!have) break;
        mp3dec_frame_info_t info = {0};
        int count = mp3dec_decode_frame(&decoder, stream, (int)have, pcm, &info);
        size_t away = info.frame_bytes ? (size_t)info.frame_bytes : over ? have : have / 2;
        memmove(stream, stream + away, have -= away);
        passed += away;
        if (!count || info.hz < 8000) continue;
        any = 1;
        if (info.hz != from) tune(info.hz);
        for (int i = 0; i < count; i++) {
            float value = info.channels == 2 ? (pcm[2 * i] + pcm[2 * i + 1]) / 2 : pcm[i];
            if (!hear(value)) return 1;
        }
    }
    while (filled)
        if (!put(0)) return 1;
    return waiting && !send_ready(1) ? 1 : any ? 0 : 3;
}
