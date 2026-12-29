/* Шум вместо тишины: дождь, море, ветер, костёр… считается на ходу и не повторяется — записей в комплекте нет.
 *
 *   noise rain        бесконечно: кусками по 0,1 с — 8 байт места (нули) и звук, s16le моно 48 кГц, как у player
 *   noise rain 12     то же, но двенадцать секунд
 *   noise farm 0 0 cow_moo.wav rooster_crow.wav …
 *                     сценка: звери — из файлов (wav, s16le моно 16 кГц), подают голос вразнобой, ближе и дальше;
 *                     первый ноль — без конца, второй — всякий раз по-новому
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

/* ---------------------------------------------------------------- сценки: звери подают голос */

#define CRY_RATE 16000
#define CRIES 40
#define BEASTS 4

typedef struct { int16_t *sound; long length; } Cry;

static Cry cries[CRIES];
static int known;

/* Крик из файла. Не тот формат — без него. */
static void learn(const char *path) {
    FILE *file = fopen(path, "rb");
    uint8_t head[12], part[8], form[16] = {0};
    if (!file) return;
    if (known < CRIES && fread(head, 1, 12, file) == 12 && !memcmp(head, "RIFF", 4) && !memcmp(head + 8, "WAVE", 4)) {
        while (fread(part, 1, 8, file) == 8) {
            uint32_t size = part[4] | part[5] << 8 | part[6] << 16 | (uint32_t)part[7] << 24;
            if (!memcmp(part, "fmt ", 4) && size >= 16) {
                if (fread(form, 1, 16, file) != 16) break;
                size -= 16;
            } else if (!memcmp(part, "data", 4)) { /* PCM, один канал, 16 кГц, 16 бит */
                int ours = form[0] == 1 && form[2] == 1 && (form[4] | form[5] << 8) == CRY_RATE && form[14] == 16;
                int16_t *sound = ours && size < 4u << 20 ? malloc(size) : NULL;
                if (sound && fread(sound, 1, size, file) == size) cries[known++] = (Cry){sound, size / 2};
                break;
            }
            if (fseek(file, size + (size & 1), SEEK_CUR)) break;
        }
    }
    fclose(file);
}

typedef struct { const Cry *cry; float at, pace, near; Pole air; } Beast; /* near — от 0 (вдали) до 1 */

/* Кто-нибудь из зверей раз в least…most секунд. Дальний — тише и глуше; подряд один и тот же голос не звучит. */
static float herd(float least, float most) {
    static Beast beasts[BEASTS];
    static float wait = 0.5f;
    static int last = -1;
    float sum = 0;
    if (known && (wait -= 1.0f / RATE) <= 0) {
        int who = (int)(flat() * known);
        if (who == last) who = (who + 1) % known;
        wait = between(least, most);
        for (int i = 0; i < BEASTS; i++)
            if (!beasts[i].cry) {
                float near = flat();
                beasts[i] = (Beast){&cries[who], 0, between(0.94f, 1.06f) * CRY_RATE / RATE, near * near, {0}};
                last = who;
                break;
            }
    }
    for (int i = 0; i < BEASTS; i++) {
        Beast *b = &beasts[i];
        if (!b->cry) continue;
        long now = (long)b->at;
        if (now + 1 >= b->cry->length) {
            b->cry = NULL;
            continue;
        }
        float part = b->at - now, raw = b->cry->sound[now] * (1 - part) + b->cry->sound[now + 1] * part;
        sum += (0.12f + 0.88f * b->near) * low(&b->air, raw / 32768, 1400 + 6200 * b->near);
        b->at += b->pace;
    }
    return sum;
}

/* Курица: «ко… ко-ко-ко», а изредка и «ку-дах!». Голос подобран чужим ухом (YAMNet: «Chicken, rooster», «Cluck»):
 * пила пополам с шумом, хрипит сто раз в секунду, клюв гудит на 1100 Гц. */
typedef struct { float level, wait, at, lasts, phase, rasp, hz; int left, loud; Band beak, throat; } Hen;

static float cluck(Hen *h) {
    if (h->at >= h->lasts) {
        if ((h->wait -= 1.0f / RATE) > 0) return 0;
        if (h->left <= 0) {
            h->left = 2 + (int)(flat() * 5);
            h->loud = flat() < 0.2f;
        }
        h->left--;
        h->at = 0;
        h->hz = 436 * between(0.92f, 1.08f);
        h->lasts = h->loud && !h->left ? between(0.22f, 0.36f) : between(0.054f, 0.097f);
        h->wait = h->left ? between(0.21f, 0.46f) : between(0.6f, 3);
    }
    float part = h->at / h->lasts, cry = h->lasts > 0.2f;
    float hz = h->hz * (cry ? 1.12f + 0.69f * sinf(TAU / 2 * powf(part, 0.58f)) : 1.3f - 0.49f * part);
    float shape = fminf(1, h->at / 0.006f) * (1 - part) * (1 - part) * (1 - part);
    h->at += 1.0f / RATE;
    h->phase += hz / RATE;
    h->phase -= floorf(h->phase);
    h->rasp += 102.0f / RATE;
    h->rasp -= floorf(h->rasp);
    float voice = (0.54f * (2 * h->phase - 1) + 0.8f * white()) * (0.87f - 0.13f * sinf(TAU * h->rasp));
    float open = band(&h->beak, voice, 1100, 5) + 0.1f * band(&h->throat, voice, 3360, 4);
    return h->level * (cry ? 1.3f : 1) * tanhf(4.2f * shape * open);
}

static float farm(void) { /* двор: куры у ног, остальные — кто где */
    static Hen hens[4] = {{.level = 0.3f}, {.level = 0.2f, .wait = 0.7f}, {.level = 0.12f, .wait = 1.3f},
                          {.level = 0.07f, .wait = 0.4f}};
    float sum = 0.05f * wind() + 0.85f * herd(1.4f, 6);
    for (int i = 0; i < 4; i++) sum += cluck(&hens[i]);
    return sum;
}

/* Певчая птица: два-три свиста подряд, и так несколько раз. Свист подобран чужим ухом (YAMNet: «Chirp, tweet»). */
typedef struct { float level, shift, wait, at, phase, hz[3], lasts[3], rise[3]; int notes, note, times; } Songbird;

static float chirp(Songbird *b) {
    if ((b->wait -= 1.0f / RATE) > 0) return 0;
    if (!b->times) {
        b->notes = 1 + (int)(flat() * 3);
        b->times = 2 + (int)(flat() * 4);
        for (int i = 0; i < b->notes; i++) {
            b->hz[i] = 3775 * b->shift * exp2f(between(-0.36f, 0.36f));
            b->lasts[i] = between(0.06f, 0.27f);
            b->rise[i] = between(-0.14f, 0.14f);
        }
    }
    float part = b->at / b->lasts[b->note];
    float bend = b->rise[b->note] * (part - 0.5f) - 0.38f * sinf(TAU / 2 * part) + 0.07f * sinf(TAU * 35 * b->at);
    float shape = powf(fmaxf(0, sinf(TAU / 2 * powf(part, 0.58f))), 1.7f);
    b->phase += b->hz[b->note] * exp2f(bend) / RATE;
    b->phase -= floorf(b->phase);
    if ((b->at += 1.0f / RATE) >= b->lasts[b->note]) {
        b->at = 0;
        b->wait = 0.113f;
        if (++b->note >= b->notes) {
            b->note = 0;
            if (!--b->times) b->wait = between(0.6f, 5);
        }
    }
    return b->level * shape * sinf(TAU * b->phase);
}

static float cuckoo(void) { /* кукует издали, от трёх до девяти раз, и надолго замолкает */
    static float wait = 5, at, phase;
    static int left;
    if ((wait -= 1.0f / RATE) > 0) return 0;
    if (!left) left = 3 + (int)(flat() * 7);
    float hz = at < 0.36f ? 690 : 552, part = at < 0.36f ? at / 0.19f : (at - 0.36f) / 0.3f;
    float shape = part < 1 ? sinf(TAU / 2 * powf(part, 0.6f)) : 0;
    phase += hz / RATE;
    phase -= floorf(phase);
    if ((at += 1.0f / RATE) >= 0.7f) {
        at = 0;
        wait = --left ? 0.62f : between(20, 60);
    }
    return shape * (sinf(TAU * phase) + 0.12f * sinf(2 * TAU * phase));
}

static float forest(void) { /* листва и птицы: одна поёт рядом, другие отвечают издали */
    static Songbird birds[3] = {{.level = 0.3f, .shift = 1}, {.level = 0.15f, .shift = 0.82f, .wait = 1.5f},
                                {.level = 0.09f, .shift = 1.18f, .wait = 0.8f}};
    static Pole top, floor;
    static Drift gust;
    float leaves = low(&top, high(&floor, white(), 900), 5200) * drift(&gust, 0.3f, 1, 3);
    float sum = 0.06f * leaves + 0.1f * wind() + 0.09f * cuckoo() + 0.35f * herd(7, 25);
    for (int i = 0; i < 3; i++) sum += chirp(&birds[i]);
    return sum;
}

static float swamp(void) { return 0.45f * night() + 0.8f * herd(0.4f, 1.9f); } /* сверчки и лягушачий хор */

/* Последнее число — громкость: на слух все одинаковы (по кривой A) и вдвое тише передачи. */
static const struct { const char *name; float (*sound)(void); float gain; } NOISES[] = {
    {"white", hiss, 0.39f}, {"pink", rose, 0.24f},  {"brown", brown, 0.49f},  {"rain", rain, 0.92f},   {"sea", sea, 0.39f},
    {"wind", wind, 0.83f},  {"fire", fire, 1.12f},  {"stream", stream, 0.6f}, {"night", night, 0.85f}, {"fan", fan, 0.68f},
    {"farm", farm, 1.6f},   {"forest", forest, 0.56f}, {"swamp", swamp, 1.05f}};

int main(int argc, char **argv) {
    int count = sizeof NOISES / sizeof *NOISES, chosen = -1;
    for (int i = 0; i < count; i++)
        if (argc > 1 && !strcmp(argv[1], NOISES[i].name)) chosen = i;
    if (chosen < 0) {
        for (int i = 0; i < count; i++) puts(NOISES[i].name);
        return argc > 1;
    }
    long blocks = argc > 2 && atof(argv[2]) > 0 ? lround(atof(argv[2]) * RATE / BLOCK) : -1, played = 0;
    seed = argc > 3 && atol(argv[3]) ? (uint32_t)atol(argv[3]) | 1 : (uint32_t)time(NULL) * 2654435761u | 1;
    for (int i = 4; i < argc; i++) learn(argv[i]);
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
