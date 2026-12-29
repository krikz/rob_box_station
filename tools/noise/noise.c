/* Шум вместо тишины: дождь, море, ветер, костёр… считается на ходу и не повторяется — записей в комплекте нет.
 *
 *   noise rain        бесконечно: кусками по 0,1 с — 8 байт места (нули) и звук, s16le моно 48 кГц, как у player
 *   noise rain 12     то же, но двенадцать секунд
 *   noise             имена шумов, по одному в строке
 *
 * Сборка — build.sh рядом. Чистый C и libm. */
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define RATE 48000
#define BLOCK 4800
#define TAU 6.2831853f

static uint32_t seed = 1;

static float flat(void) { /* ровно от 0 до 1 */
    seed ^= seed << 13;
    seed ^= seed >> 17;
    seed ^= seed << 5;
    return (float)(seed >> 8) / 16777216.0f;
}

static float white(void) { return 2 * flat() - 1; }
static float between(float low, float high) { return low + (high - low) * flat(); }

/* Случится ли на этом отсчёте то, что бывает `often` раз в секунду. */
static int strikes(float often) { return flat() < often / RATE; }

/* ---------------------------------------------------------------- фильтры */

typedef struct { float z; } Pole; /* одна ступень, 6 дБ на октаву */

static float low(Pole *p, float in, float hz) {
    p->z += (1 - expf(-TAU * hz / RATE)) * (in - p->z);
    return p->z;
}

static float high(Pole *p, float in, float hz) { return in - low(p, in, hz); }

typedef struct { float a, b; } Band; /* фильтр состояния: полоса вокруг hz, узость q */

static float band(Band *f, float in, float hz, float q) {
    float g = 2 * sinf(0.5f * TAU * hz / RATE / 2), k = 1 / q, top = in - f->a - k * f->b;
    f->b += g * top;
    f->a += g * f->b;
    return f->b * k;
}

typedef struct { float b[7]; } Pink;

static float pink(Pink *p) { /* Пол Келлет: ровно 3 дБ на октаву */
    float w = white(), *b = p->b, out;
    b[0] = 0.99886f * b[0] + w * 0.0555179f;
    b[1] = 0.99332f * b[1] + w * 0.0750759f;
    b[2] = 0.96900f * b[2] + w * 0.1538520f;
    b[3] = 0.86650f * b[3] + w * 0.3104856f;
    b[4] = 0.55000f * b[4] + w * 0.5329522f;
    b[5] = -0.7616f * b[5] - w * 0.0168980f;
    out = b[0] + b[1] + b[2] + b[3] + b[4] + b[5] + b[6] + w * 0.5362f;
    b[6] = w * 0.115926f;
    return out * 0.2f;
}

typedef struct { float now, goal, left; } Drift; /* медленно бродит между low и high, меняя цель раз в seconds */

static float drift(Drift *d, float least, float most, float seconds) {
    if (d->left <= 0) {
        if (d->now == 0) d->now = between(least, most);
        d->goal = between(least, most);
        d->left = between(0.6f, 1.4f) * seconds * RATE;
    }
    d->left -= 1;
    d->now += (d->goal - d->now) * 3 / (seconds * RATE);
    return d->now;
}

/* ---------------------------------------------------------------- звуки, которые звучат и гаснут */

#define VOICES 48

typedef struct { float phase, hz, slide, level, fade, rough; } Voice; /* rough — доля шума вместо тона */

static Voice voices[VOICES];

static void ring(float hz, float slide, float level, float seconds, float rough) {
    int quietest = 0;
    for (int i = 0; i < VOICES; i++)
        if (voices[i].level < voices[quietest].level) quietest = i;
    voices[quietest] = (Voice){0, hz, slide, level, expf(-1 / (seconds * RATE)), rough};
}

static float ringing(void) {
    float sum = 0;
    for (int i = 0; i < VOICES; i++) {
        Voice *v = &voices[i];
        if (v->level < 1e-4f) continue;
        v->phase += v->hz / RATE;
        v->phase -= floorf(v->phase);
        v->hz += v->slide / RATE;
        sum += v->level * ((1 - v->rough) * sinf(TAU * v->phase) + v->rough * white());
        v->level *= v->fade;
    }
    return sum;
}

/* Громкость случайной капли или искры: много тихих, мало громких. */
static float loudness(float most) {
    float share = flat();
    return most * share * share * share;
}

/* ---------------------------------------------------------------- шумы */

static float hiss(void) { /* белый, но без режущего верха */
    static Pole top;
    return 0.42f * low(&top, white(), 7000);
}

static float rose(void) {
    static Pink p;
    static Pole floor;
    return 1.1f * high(&floor, pink(&p), 60);
}

static float brown(void) {
    static Pole deep, floor;
    return 9 * high(&floor, low(&deep, white(), 90), 60);
}

static float rain(void) { /* шорох и тысяча мелких капель в секунду, а поверх — те, что бьют по подоконнику */
    static Pole floor, top, soft;
    static Drift gust;
    float force = drift(&gust, 0.7f, 1.2f, 5), wash = low(&top, high(&floor, white(), 1750), 8600);
    if (strikes(970 * force)) ring(between(2500, 9000), 0, loudness(0.49f), between(0.0004f, 0.0016f), 0.7f);
    if (strikes(6 * force)) ring(between(700, 2600), between(-2500, 0), loudness(0.47f), between(0.003f, 0.01f), 0.25f);
    return 0.18f * force * wash + 0.9f * low(&soft, ringing(), 10000);
}

/* Волна: набегает, рушится и откатывается с шипением. */
typedef struct { float at, lasts, big; Pole top, floor; Pink p; } Wave;

static float wave(Wave *w) {
    if (w->at >= w->lasts) {
        w->at = 0;
        w->lasts = between(8, 13);
        w->big = between(0.65f, 1);
    }
    float part = w->at / w->lasts, swell, open;
    w->at += 1.0f / RATE;
    swell = part < 0.38f ? powf(part / 0.38f, 2.2f) : expf(-(part - 0.38f) * 5.2f);
    open = 350 + 5200 * swell * swell;
    return w->big * swell * low(&w->top, high(&w->floor, pink(&w->p), 90), open);
}

static float sea(void) {
    static Wave waves[3] = {{.at = 3, .lasts = 11, .big = 0.9f}, {.at = 7, .lasts = 12, .big = 0.7f},
                            {.at = 1, .lasts = 10, .big = 0.8f}};
    static Pole deep, floor;
    float sum = 0.55f * high(&floor, low(&deep, white(), 220), 70) * 3;
    for (int i = 0; i < 3; i++) sum += 1.9f * wave(&waves[i]);
    return 0.8f * sum;
}

static float wind(void) { /* порывы: гул внизу, широкая полоса выше — вместе с силой ветра она и воет */
    static Pink p, q;
    static Band one, two;
    static Drift tone, force, other;
    static Pole deep, floor, top;
    float power = drift(&force, 0.5f, 1.1f, 0.7f), in = pink(&p);
    float hz = 2100 * (0.55f + 0.75f * power) * drift(&tone, 0.85f, 1.15f, 2);
    float howl = band(&one, in, hz, 2) + 0.5f * band(&two, pink(&q), hz * drift(&other, 1.6f, 2.4f, 3), 3.3f);
    float body = low(&deep, high(&floor, in, 60), 120);
    return power * power * (0.5f * howl + 2.8f * body) + 0.037f * low(&top, white(), 5000);
}

static float fire(void) { /* треск — это почти всё, что слышно у костра; гул пламени еле заметен */
    static Pink p;
    static Pole top, floor;
    static Drift flame, spark;
    float roar = low(&top, high(&floor, pink(&p), 90), 1040) * drift(&flame, 0.6f, 1.3f, 0.9f);
    float busy = drift(&spark, 11, 80, 1.6f);
    if (strikes(busy)) ring(between(1200, 3300), 0, 0.06f + loudness(0.9f), between(0.0003f, 0.0026f), 0.95f);
    if (strikes(busy / 23)) /* полено треснуло: горсть щелчков разом */
        for (int i = 0; i < 4; i++) ring(between(800, 6000), 0, between(0.15f, 0.7f), between(0.0006f, 0.002f), 0.9f);
    return 0.15f * roar + ringing();
}

static float stream(void) { /* ручей — это пузырьки: каждый звенит и чуть повышается */
    static Pink p;
    static Pole floor, top;
    static Drift hurry;
    if (strikes(75 * drift(&hurry, 0.6f, 1.4f, 1.5f))) {
        float hz = 420 * powf(7, flat());
        ring(hz, hz * between(0.5f, 6), loudness(0.3f), between(3, 9) / hz, 0);
    }
    return 0.5f * low(&top, high(&floor, pink(&p), 500), 6000) + 0.9f * ringing();
}

typedef struct { float hz, level, every, wait, pulse, left, phase; } Cricket;

static float cricket(Cricket *c) { /* трель — четыре коротких звона, потом пауза; темп у каждого свой */
    if (c->left <= 0) {
        if ((c->wait -= 1.0f / RATE) > 0) return 0;
        c->left = 4;
        c->wait = c->every * between(0.92f, 1.08f) * (flat() < 0.04f ? 5 : 1);
        c->pulse = 0;
    }
    c->pulse += 37.6f / RATE; /* звонов в секунду */
    c->phase += c->hz * (1.02f - 0.04f * c->pulse) / RATE;
    c->phase -= floorf(c->phase);
    float shape = c->pulse < 0.3f ? sinf(TAU / 2 * c->pulse / 0.3f) : 0;
    if (c->pulse >= 1) {
        c->pulse -= 1;
        c->left -= 1;
    }
    return c->level * shape * shape * sinf(TAU * c->phase);
}

static float night(void) {
    static Cricket crickets[6] = {{.hz = 4440, .level = 0.3f, .every = 0.3f},
                                  {.hz = 4210, .level = 0.17f, .every = 0.36f, .wait = 0.3f},
                                  {.hz = 4700, .level = 0.12f, .every = 0.33f, .wait = 0.2f},
                                  {.hz = 3990, .level = 0.08f, .every = 0.4f, .wait = 0.5f},
                                  {.hz = 4880, .level = 0.06f, .every = 0.28f, .wait = 0.4f},
                                  {.hz = 4300, .level = 0.05f, .every = 0.43f, .wait = 0.6f}};
    static Pink p;
    static Pole top, floor;
    float sum = 0.05f * low(&top, high(&floor, pink(&p), 150), 400);
    for (int i = 0; i < 6; i++) sum += cricket(&crickets[i]);
    return sum;
}

static float fan(void) { /* ровный гул: мотор и лопасти, которые режут воздух */
    static Pink p;
    static Pole top, floor;
    static float at;
    at += 33.9f / RATE;
    if (at >= 60) at -= 60;
    float blade = 1 + 0.03f * sinf(TAU * at), hum = 0;
    for (int part = 1; part < 7; part++) hum += sinf(TAU * at * 6 * part) / part;
    return 0.53f * blade * low(&top, high(&floor, pink(&p), 445), 2450) + 0.075f * hum;
}

/* Последнее число — громкость: на слух все одинаковы (по кривой A) и вдвое тише передачи. */
static const struct { const char *name; float (*sound)(void); float gain; } NOISES[] = {
    {"white", hiss, 0.39f}, {"pink", rose, 0.24f},  {"brown", brown, 0.49f},  {"rain", rain, 0.92f},   {"sea", sea, 0.39f},
    {"wind", wind, 0.83f},  {"fire", fire, 1.12f},  {"stream", stream, 0.6f}, {"night", night, 0.85f}, {"fan", fan, 0.68f}};

int main(int argc, char **argv) {
    int count = sizeof NOISES / sizeof *NOISES, chosen = -1;
    for (int i = 0; i < count; i++)
        if (argc > 1 && !strcmp(argv[1], NOISES[i].name)) chosen = i;
    if (chosen < 0) {
        for (int i = 0; i < count; i++) puts(NOISES[i].name);
        return argc > 1;
    }
    long blocks = argc > 2 ? lround(atof(argv[2]) * RATE / BLOCK) : -1, played = 0;
    seed = argc > 3 ? (uint32_t)atol(argv[3]) | 1 : (uint32_t)time(NULL) * 2654435761u | 1;
    static struct { uint8_t place[8]; int16_t sound[BLOCK]; } block;
    for (int i = 0; i < RATE; i++) NOISES[chosen].sound(); /* фильтры разогнались, первая волна уже идёт */
    while (blocks < 0 || played < blocks) {
        for (int i = 0; i < BLOCK; i++) {
            float rise = played < 15 ? (played * BLOCK + i) / (15.0f * BLOCK) : 1; /* полторы секунды — из тишины */
            float out = tanhf(NOISES[chosen].sound() * NOISES[chosen].gain * rise);
            block.sound[i] = (int16_t)lrintf(28000 * out);
        }
        if (fwrite(&block, sizeof block, 1, stdout) != 1 || fflush(stdout)) return 0; /* слушатель ушёл */
        played++;
    }
    return 0;
}
