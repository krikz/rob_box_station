/* Что шумит в машине: за чем ходит лишний звук - за оборотами, за скоростью, за тормозом или ни за чем.
 *
 *   rattle < запрос
 *
 * Запрос: строка «rows N», N строк «секунда об/мин км/ч» (чего машина не сказала - nan), дальше до конца - звук: s16le, моно,
 * 16 кГц, полминуты. Ответ - строками, разбирает их scripts/station_rattle_ear.py:
 *
 *   engine адаптер|слух|нет  опоздание  об/мин: меньше всего, середина, больше всего
 *   tone   за чем ходит (e мотор, w колёса, f ни за чем; «ew» - не различить)  заметность, дБ  громче шума своей
 *          критической полосы, дБ  доля времени  Гц: низ, середина, верх  раз на оборот мотора  раз на оборот колеса
 *   knock  e|w  раз на оборот  заметность, дБ
 *   brake  Гц  заметность, дБ  сколько остаётся без тормоза, дБ
 *   done
 *
 * Как. Спектр каждые 0,1 с, в каждом - насколько точка громче соседей по частоте. Обороты адаптера (они опаздывают) подгоняются
 * к слышимым гармоникам мотора; скорость на включённой передаче считается по ним же. Гармоники мотора вычёркиваются, а по
 * остальному водятся дорожки: «столько-то раз на оборот мотора», «…колеса», «ровно столько-то герц». Чья дорожка собрала
 * больше - за тем шум и ходит, но спор решают только мгновения, где дорожки расходятся: на одной передаче мотор от колёс не
 * отличить, и программа так и говорит. Стуки ищутся так же, в огибающей, развёрнутой по углу поворота.
 *
 * Сборка - build.sh рядом. Чистый C и libm. */
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define RATE 16000
#define SIZE 8192
#define HOP 1600
#define BINS (SIZE / 2)
#define STEP ((float)RATE / SIZE)
#define MOST 620           /* кадров: минута звука */
#define TOP 24.0f          /* превышение больше этого ничего не добавляет, дБ */
#define LOOSE 0.004f       /* на столько частоты дорожка может промахнуться */
#define WHEEL_M 2.02f      /* окружность колеса; ±5 % на ответ не влияют */
#define LEAST 2.6f         /* тише - не составляющая, дБ над пустым местом той же частоты */
#define TONES 5
#define TAU 6.28318530718f

static float excess[MOST][BINS], left_[MOST][BINS], wide[MOST][BINS];
static float crank[MOST], wheel[MOST], when[MOST];
static int frames;

/* ---------------------------------------------------------------- мелочи */

static int by_value(const void *a, const void *b) {
    float x = *(const float *)a, y = *(const float *)b;
    return (x > y) - (x < y);
}

static float median_of(const float *from, int count) {
    float some[4096];
    if (count <= 0) return 0;
    if (count > 4096) count = 4096;
    memcpy(some, from, sizeof(float) * count);
    qsort(some, count, sizeof(float), by_value);
    return count % 2 ? some[count / 2] : (some[count / 2 - 1] + some[count / 2]) / 2;
}

/* Бегущая медиана окна 2*half+1; за краем - крайнее значение. */
static void running_median(const float *in, float *out, int count, int half) {
    float sorted[256];
    int width = 2 * half + 1;
#define AT(i) in[(i) < 0 ? 0 : (i) >= count ? count - 1 : (i)]
    for (int i = 0; i < width; i++) sorted[i] = AT(i - half);
    qsort(sorted, width, sizeof(float), by_value);
    for (int i = 0; i < count; i++) {
        out[i] = sorted[half];
        float gone = AT(i - half), came = AT(i + half + 1);
        int place = 0;
        while (place < width - 1 && sorted[place] < gone) place++;
        for (; place < width - 1 && sorted[place + 1] < came; place++) sorted[place] = sorted[place + 1];
        for (; place > 0 && sorted[place - 1] > came; place--) sorted[place] = sorted[place - 1];
        sorted[place] = came;
    }
#undef AT
}

static void fft(float *re, float *im, int count) { /* на месте; count - степень двойки */
    for (int i = 1, j = 0; i < count; i++) {
        int bit = count >> 1;
        for (; j & bit; bit >>= 1) j ^= bit;
        j ^= bit;
        if (i < j) {
            float t = re[i]; re[i] = re[j]; re[j] = t;
            t = im[i]; im[i] = im[j]; im[j] = t;
        }
    }
    for (int half = 1; half < count; half <<= 1) {
        for (int k = 0; k < half; k++) {
            float c = cosf(TAU / 2 * k / half), s = -sinf(TAU / 2 * k / half);
            for (int i = k; i < count; i += 2 * half) {
                int j = i + half;
                float x = re[j] * c - im[j] * s, y = re[j] * s + im[j] * c;
                re[j] = re[i] - x; im[j] = im[i] - y;
                re[i] += x; im[i] += y;
            }
        }
    }
}

/* ---------------------------------------------------------------- показания */

typedef struct { int count; float at[4096], value[4096]; } Reading;

static Reading rpm, kmh;

static void tell(Reading *r, float at, float value) {
    if (isfinite(value) && r->count < 4096) { r->at[r->count] = at; r->value[r->count++] = value; }
}

static float read_at(const Reading *r, float at) {
    if (!r->count) return 0;
    if (at <= r->at[0]) return r->value[0];
    int low = 0, high = r->count - 1;
    if (at >= r->at[high]) return r->value[high];
    while (high - low > 1) {
        int middle = (low + high) / 2;
        if (r->at[middle] <= at) low = middle; else high = middle;
    }
    float part = (at - r->at[low]) / fmaxf(r->at[high] - r->at[low], 1e-6f);
    return r->value[low] + part * (r->value[high] - r->value[low]);
}

/* ---------------------------------------------------------------- спектр */

static void spectra(const float *sound) {
    static float window[SIZE], re[SIZE], im[SIZE], level[BINS], around[BINS];
    for (int i = 0; i < SIZE; i++) window[i] = 0.5f - 0.5f * cosf(TAU * i / (SIZE - 1));
    for (int f = 0; f < frames; f += 2) { /* два кадра за одно преобразование */
        const float *one = sound + (long)f * HOP, *two = f + 1 < frames ? one + HOP : one;
        for (int i = 0; i < SIZE; i++) { re[i] = one[i] * window[i]; im[i] = two[i] * window[i]; }
        fft(re, im, SIZE);
        for (int side = 0; side < 2 && f + side < frames; side++) {
            for (int k = 0; k < BINS; k++) {
                int m = (SIZE - k) % SIZE;
                float a = side ? im[k] + im[m] : re[k] + re[m], b = side ? re[m] - re[k] : im[k] - im[m];
                level[k] = 10 * log10f((a * a + b * b) / 4 + 1e-14f);
            }
            running_median(level, around, BINS, 23);
            for (int k = 0; k < BINS; k++) excess[f + side][k] = fmaxf(level[k] - around[k], 0);
            when[f + side] = ((f + side) * (float)HOP + SIZE / 2) / RATE;
        }
    }
}

/* Громче всего рядом с точкой: дорожка могла промахнуться на LOOSE своей частоты. */
static void widen(void) {
    for (int f = 0; f < frames; f++)
        for (int k = 0; k < BINS; k++) {
            int reach = (int)(k * LOOSE);
            float most = 0;
            for (int i = k - reach < 0 ? 0 : k - reach; i <= k + 1 + reach && i < BINS; i++)
                if (left_[f][i] > most) most = left_[f][i];
            wide[f][k] = most;
        }
}

static float along(int f, float hz) { /* превышение на частоте hz; вне спектра - минус один */
    int k = (int)(hz / STEP);
    return k >= 8 && k < BINS - 40 ? wide[f][k] : -1;
}

static float near(int f, float hz) { /* то же по нетронутому спектру и без запаса */
    int k = (int)(hz / STEP);
    return k >= 8 && k < BINS - 40 ? fminf(fmaxf(excess[f][k], excess[f][k + 1]), TOP) : 0;
}

static void restore(void) { /* нетронутый спектр - на разбор */
    for (int f = 0; f < frames; f++) for (int k = 0; k < BINS; k++) left_[f][k] = fminf(excess[f][k], TOP);
}

/* Слышен ли тон: насколько он громче шума своей критической полосы, дБ. Ниже -4 шум его заглушает. */
static float audible(int f, float hz) {
    int k = (int)(hz / STEP), reach = (int)(k * LOOSE);
    float most = 0, band = 25 + 75 * powf(1 + 1.4f * hz * hz / 1e6f, 0.69f);
    for (int i = k - reach < 0 ? 0 : k - reach; i <= k + 1 + reach && i < BINS; i++) most = fmaxf(most, excess[f][i]);
    return powf(10, most / 10) / (band / STEP);
}

/* ---------------------------------------------------------------- мотор и колёса */

static float comb(int f, float turns) {
    static const float firing[] = {2, 4, 6, 8, 10, 12}, halves[] = {0.5f, 1, 1.5f, 2.5f, 3, 3.5f, 5, 7};
    float total = 0;
    for (int i = 0; i < 6; i++) total += near(f, turns * firing[i]) * sqrtf(2 / firing[i]);
    for (int i = 0; i < 8; i++) total += 0.25f * near(f, turns * halves[i]);
    return total;
}

#define STATES 640
static float score[MOST][STATES];
static int8_t back[MOST][STATES];

/* Самая дорогая непрерывная дорожка: шаг в сторону стоит cost, дальше reach за кадр не бывает. */
static void best_path(int states, int reach, float cost, int *path) {
    static float total[STATES], next[STATES];
    memcpy(total, score[0], sizeof(float) * states);
    for (int f = 1; f < frames; f++) {
        for (int s = 0; s < states; s++) {
            float most = -1e9f;
            int move = 0;
            for (int m = -reach; m <= reach; m++) {
                if (s + m < 0 || s + m >= states) continue;
                float worth = total[s + m] - cost * abs(m);
                if (worth > most) { most = worth; move = m; }
            }
            next[s] = most + score[f][s];
            back[f][s] = (int8_t)move;
        }
        memcpy(total, next, sizeof(float) * states);
    }
    int s = 0;
    for (int i = 1; i < states; i++) if (total[i] > total[s]) s = i;
    for (int f = frames - 1; f >= 0; f--) { path[f] = s; if (f) s += back[f][s]; }
}

static float lag;
static const char *source = "нет";

/* Обороты адаптера опаздывают и округлены: подогнать их к слышимым гармоникам. */
static void follow_engine(void) {
    static int path[MOST];
    float best = -1;
    for (float late = -0.2f; late < 1.24f; late += 0.05f) {
        float total = 0;
        for (int f = 0; f < frames; f++) {
            float most = 0, base = read_at(&rpm, when[f] + late) / 60;
            for (int s = -5; s <= 5; s++) most = fmaxf(most, comb(f, base * expf(s * 0.004f)));
            total += most;
        }
        if (total > best) { best = total; lag = late; }
    }
    for (int f = 0; f < frames; f++) {
        float base = fmaxf(read_at(&rpm, when[f] + lag) / 60, 5);
        for (int s = 0; s < 65; s++) score[f][s] = comb(f, base * expf((s - 32) * 0.0025f)) - 40 * fabsf((s - 32) * 0.0025f);
    }
    best_path(65, 4, 0.9f, path);
    for (int f = 0; f < frames; f++) crank[f] = fmaxf(read_at(&rpm, when[f] + lag) / 60, 5) * expf((path[f] - 32) * 0.0025f);
    source = "адаптер";
}

/* Адаптера нет: вести мотор по одному звуку. Слышно его плохо - не верить. */
static int hear_engine(void) {
    static int path[MOST];
    static float heard[MOST];
    static const float firing[] = {2, 4, 6, 8, 10, 12};
    for (int f = 0; f < frames; f++)
        for (int s = 0; s < STATES; s++) {
            float turns = 9 * expf(s * 0.004f), total = 0;
            for (int i = 0; i < 6; i++) total += near(f, turns * firing[i]) * sqrtf(2 / firing[i]);
            for (int i = 0; i < 6; i++) total -= 0.35f * near(f, turns * (1.5f + 2 * i)) / sqrtf(1.0f + 2 * i);
            score[f][s] = total;
        }
    best_path(STATES, 20, 60 * 0.004f, path);
    for (int f = 0; f < frames; f++) { crank[f] = 9 * expf(path[f] * 0.004f); heard[f] = score[f][path[f]]; }
    if (median_of(heard, frames) < 22) return 0;
    source = "слух";
    return 1;
}

/* Передача либо включена, либо нет. На включённой колесо считаем по оборотам: точнее скорости и без опоздания. */
static void follow_wheel(void) {
    static float ratio[MOST], some[MOST];
    static char free_[MOST], mine[MOST];
    for (int f = 0; f < frames; f++) {
        wheel[f] = read_at(&kmh, when[f] + lag) / 3.6f / WHEEL_M;
        free_[f] = wheel[f] > 1.2f;
        ratio[f] = free_[f] ? logf(crank[f] / wheel[f]) : 0;
    }
    for (int gear = 0; gear < 6; gear++) {
        int most = 0, at = 0;
        for (int f = 0; f < frames; f++) {
            int votes = 0;
            if (!free_[f]) continue;
            for (int g = 0; g < frames; g++) votes += free_[g] && fabsf(ratio[g] - ratio[f]) < 0.02f;
            if (votes > most) { most = votes; at = f; }
        }
        if (most < 20) return;
        int count = 0;
        for (int f = 0; f < frames; f++) if (free_[f] && fabsf(ratio[f] - ratio[at]) < 0.02f) some[count++] = ratio[f];
        float gear_ratio = median_of(some, count);
        for (int f = 0; f < frames; f++) mine[f] = free_[f] && fabsf(ratio[f] - gear_ratio) < 0.07f;
        for (int f = 0; f < frames; f++) {
            int end = f;
            while (end < frames && mine[end]) { free_[end] = 0; end++; }
            if (end - f >= 10) for (int g = f; g < end; g++) wheel[g] = crank[g] / expf(gear_ratio);
            if (end > f) f = end;
        }
    }
}

/* ---------------------------------------------------------------- тона */

#define PLACES 1900
enum { ENGINE, WHEEL, FIXED, WHO };
static const char letter[WHO] = {'e', 'w', 'f'};
static float place[WHO][PLACES], sums[WHO][PLACES];
static int places[WHO];

static float track(int who, int f, float at) { return who == ENGINE ? crank[f] * at : who == WHEEL ? wheel[f] * at : at; }

static void hide(int who, float at, float bins, float share) {
    for (int f = 0; f < frames; f++) {
        float hz = track(who, f, at), reach = bins * STEP + share * hz;
        int low = (int)ceilf((hz - reach) / STEP), high = (int)floorf((hz + reach) / STEP);
        for (int k = low < 0 ? 0 : low; k <= high && k < BINS; k++) left_[f][k] = 0;
    }
}

static void gather(int who) {
    static float raw[PLACES], base[PLACES];
    for (int p = 0; p < places[who]; p++) {
        float total = 0;
        int count = 0;
        for (int f = 0; f < frames; f++) {
            float value = along(f, track(who, f, place[who][p]));
            if (value >= 0) { total += value; count++; }
        }
        raw[p] = count >= 0.3f * frames ? total / count : 0;
    }
    running_median(raw, base, places[who], 30); /* сколько набирает пустое место той же частоты */
    for (int p = 0; p < places[who]; p++) sums[who][p] = fmaxf(raw[p] - base[p], 0);
}

static float middle[WHO]; /* середина дорожки «раз на оборот» */

static float middle_hz(int who, float at) {
    static float some[MOST];
    if (!(middle[who] > 0)) {
        for (int f = 0; f < frames; f++) some[f] = track(who, f, 1);
        middle[who] = fmaxf(median_of(some, frames), 1e-3f);
    }
    return middle[who] * at;
}

static struct { int who, still; float at; } found[TONES]; /* still - могла и не ходить ни за чем */
static int founds;

/* Одна составляющая: найти, рассудить, за чем ходит, напечатать и вычеркнуть. */
static int one_tone(const int *known) {
    int who = -1, at = 0;
    widen();
    for (int w = 0; w < WHO; w++) {
        if (!known[w]) continue;
        gather(w);
        for (int p = 0; p < places[w]; p++)
            if (who < 0 || sums[w][p] > sums[who][at]) { who = w; at = p; }
    }
    if (who < 0 || sums[who][at] < LEAST) return 0;
    float hz = middle_hz(who, place[who][at]), rival[WHO] = {0, 0, 0};
    int alive[WHO] = {known[0], known[1], known[2]};
    for (int w = 0; w < WHO; w++) {
        float most = -1;
        for (int p = 0; known[w] && p < places[w]; p++)
            if (sums[w][p] > most && fabsf(logf(fmaxf(middle_hz(w, place[w][p]), 1) / hz)) < 0.3f) { most = sums[w][p]; rival[w] = place[w][p]; }
        if (!(rival[w] > 0)) alive[w] = 0;
    }
    for (int one = 0; one < WHO; one++)
        for (int two = one + 1; two < WHO; two++) {
            if (!(rival[one] > 0) || !(rival[two] > 0)) continue;
            float far = one == ENGINE && two == WHEEL ? 0.05f : 0.03f, first = 0, second = 0; /* ближе - это погрешность дорожек */
            int apart = 0;
            for (int f = 0; f < frames; f++) {
                float a = fmaxf(track(one, f, rival[one]), 1), b = fmaxf(track(two, f, rival[two]), 1);
                if (fabsf(logf(a / b)) <= far) continue;
                apart++;
                first += fmaxf(along(f, a), 0);
                second += fmaxf(along(f, b), 0);
            }
            if (apart < 12 || fabsf(first - second) < 3.0f * apart) continue;
            alive[first > second ? two : one] = 0;
        }
    int active = 0;
    float low = 1e9f, high = 0, loud = 0;
    for (int f = 0; f < frames; f++) {
        float now = track(who, f, place[who][at]);
        low = fminf(low, now); high = fmaxf(high, now);
        if (along(f, now) > 7) { active++; loud += audible(f, now); }
    }
    printf("tone ");
    int some = 0;
    for (int w = 0; w < WHO; w++) if (alive[w]) { putchar(letter[w]); some = 1; }
    if (!some) putchar('-');
    printf(" %.1f %.1f %.2f %.0f %.0f %.0f %.2f %.2f\n", sums[who][at], 10 * log10f(loud / (active ? active : 1) + 1e-9f),
           (float)active / frames, low, hz, high, rival[ENGINE], rival[WHEEL]);
    hide(who, place[who][at], 2.5f, 0.012f);
    found[founds].who = who;
    found[founds].still = alive[FIXED];
    found[founds++].at = place[who][at];
    return 1;
}

/* Гармоники самого мотора: целые - до шестнадцатой, половинные слышны ниже. Шире вычёркивать нельзя: на одной передаче под
 * них попадёт и звук колёс. */
static void hide_engine(void) {
    for (int half = 1; half <= 32; half++) if (half <= 20 || half % 2 == 0) hide(ENGINE, half / 2.0f, 1.6f, 0.004f);
}

/* ---------------------------------------------------------------- тормоза */

static void brakes(void) {
    static float speed[MOST], slows[MOST], raw[PLACES], base[PLACES];
    static char on[MOST], now[MOST];
    int count = 0, used = 0, best = 0, n = 0;
    for (int f = 0; f < frames; f++) {
        float total = 0, weight = 0;
        for (int i = -6; i <= 6; i++) {
            float w = 0.5f - 0.5f * cosf(TAU * (i + 6) / 12);
            total += w * read_at(&kmh, when[f < -i ? 0 : f + i >= frames ? frames - 1 : f + i]) / 3.6f;
            weight += w;
        }
        speed[f] = total / weight;
    }
    for (int f = 0; f < frames; f++) {
        int a = f ? f - 1 : 0, b = f + 1 < frames ? f + 1 : f;
        slows[f] = (speed[a] - speed[b]) / fmaxf(when[b] - when[a], 0.05f);
        now[f] = slows[f] > 0.8f;
    }
    for (int f = 0; f < frames; f++) {
        on[f] = 0;
        for (int i = -2; i <= 2; i++) if (f + i >= 0 && f + i < frames) on[f] |= now[f + i];
        count += on[f];
    }
    if (count < 8 || frames - count < 40) return;
    restore();
    hide_engine();
    for (int i = 0; i < founds; i++) if (!found[i].still) hide(found[i].who, found[i].at, 2.5f, 0.012f);
    widen();
    for (; 900 * expf(n * 0.003f) < 7600; n++) {
        raw[n] = 0;
        for (int f = 0; f < frames; f++) if (on[f]) raw[n] += fmaxf(along(f, 900 * expf(n * 0.003f)), 0) / count;
    }
    running_median(raw, base, n, 30);
    for (int p = 0; p < n; p++) if (raw[p] - base[p] > raw[best] - base[best]) best = p;
    if (raw[best] - base[best] < 5.5f) return;
    float hz = 900 * expf(best * 0.003f), outside = 0, floor_ = 0;
    static const float beside[] = {0.9f, 0.93f, 0.96f, 1.04f, 1.07f, 1.1f};
    for (int f = 0; f < frames; f++) {
        if (on[f]) continue;
        outside += fmaxf(along(f, hz), 0);
        for (int i = 0; i < 6; i++) floor_ += fmaxf(along(f, fminf(hz * beside[i], 7800)), 0) / 6;
        used++;
    }
    printf("brake %.0f %.1f %.1f\n", hz, raw[best] - base[best], (outside - floor_) / used);
}

/* ---------------------------------------------------------------- стуки */

#define PULSE 200 /* раз в секунду - огибающая */

static int envelope(const float *sound, long count, float *out) {
    /* полоса 700-5000 Гц: два звена второго порядка */
    float b[2][3], a[2][2], z[2][2] = {{0, 0}, {0, 0}};
    for (int s = 0; s < 2; s++) {
        float w = TAU * (s ? 5000.0f : 700.0f) / RATE, alpha = sinf(w) / 1.41421356f, c = cosf(w), d = 1 + alpha;
        float edge = s ? (1 - c) / 2 : (1 + c) / 2;
        b[s][0] = edge / d; b[s][1] = (s ? 2 : -2) * edge / d; b[s][2] = edge / d;
        a[s][0] = -2 * c / d; a[s][1] = (1 - alpha) / d;
    }
    int step = RATE / PULSE, made = 0;
    float power = 0;
    for (long i = 0; i < count; i++) {
        float x = sound[i];
        for (int s = 0; s < 2; s++) {
            float y = b[s][0] * x + z[s][0];
            z[s][0] = b[s][1] * x - a[s][0] * y + z[s][1];
            z[s][1] = b[s][2] * x - a[s][1] * y;
            x = y;
        }
        power += x * x;
        if (i % step == step - 1) { out[made++] = sqrtf(power / step); power = 0; }
    }
    return made;
}

static float turns_at(const float *spins, float at) {
    float f = (at - when[0]) * RATE / HOP;
    if (f <= 0) return fmaxf(spins[0], 0.05f);
    if (f >= frames - 1) return fmaxf(spins[frames - 1], 0.05f);
    int i = (int)f;
    return fmaxf(spins[i] + (f - i) * (spins[i + 1] - spins[i]), 0.05f);
}

#define BLOCK 1024
#define PADDED 4096

static float highest(const float *level, const float *base, float from, float to, float order) {
    float most = 0;
    for (int k = (int)ceilf(fmaxf(from, 0) / order); k <= to / order && k < PADDED / 2; k++) most = fmaxf(most, level[k] - base[k]);
    return most;
}

/* Огибающая, развёрнутая по углу: сколько раз на оборот она бьёт. per_turn - точек на оборот. */
static void knocks(const float *env, int count, const float *spins, char who, int per_turn, int block, const float *wanted, int many) {
    static float even[PULSE * 70 * 8], re[PADDED], im[PADDED], level[PADDED / 2], base[PADDED / 2], power[PADDED / 2];
    int made = 0, room = (int)(sizeof even / sizeof even[0]), pieces = 0;
    float angle = 0, before = env[0];
    for (int i = 0; i < count; i++) { /* на каждую 1/per_turn оборота - отсчёт */
        float next = angle + turns_at(spins, (float)i / PULSE) / PULSE;
        for (int mark = (int)ceilf(angle * per_turn); mark < next * per_turn && made < room; mark++)
            if (mark == made) even[made++] = before + (env[i] - before) * (mark / (float)per_turn - angle) / fmaxf(next - angle, 1e-6f);
        angle = next;
        before = env[i];
    }
    if (made < 3 * block) return;
    memset(power, 0, sizeof power);
    for (int from = 0; from + block <= made; from += block / 2, pieces++) {
        float mean = 0;
        for (int i = 0; i < block; i++) mean += even[from + i] / block;
        memset(re, 0, sizeof re);
        memset(im, 0, sizeof im);
        for (int i = 0; i < block; i++) re[i] = (even[from + i] - mean) * (0.5f - 0.5f * cosf(TAU * i / (block - 1)));
        fft(re, im, PADDED);
        for (int k = 0; k < PADDED / 2; k++) power[k] += re[k] * re[k] + im[k] * im[k];
    }
    for (int k = 0; k < PADDED / 2; k++) level[k] = 10 * log10f(power[k] / pieces + 1e-12f);
    running_median(level, base, PADDED / 2, 80);
    float order = (float)per_turn / PADDED;
    for (int w = 0; w < many; w++) {
        /* Бьёт раз за оборот - линии на целых, а между ними пусто. Поворотник тоже бьёт ровно, но его линии - и между. */
        float total = 0;
        int harmonics = 0;
        for (int h = 1; h <= 4 && wanted[w] * h < per_turn / 2 - 1; h++, harmonics++) {
            float at = wanted[w] * h, reach = fmaxf(0.08f, 0.015f * at);
            total += highest(level, base, at - reach, at + reach, order);
            total -= highest(level, base, at - wanted[w] / 2 - reach, at - wanted[w] / 2 + reach, order);
        }
        if (harmonics && total / harmonics >= 2.5f) printf("knock %c %.1f %.1f\n", who, wanted[w], total / harmonics);
    }
}

/* ---------------------------------------------------------------- всё вместе */

int main(void) {
    static float sound[(long)MOST * HOP + SIZE], env[PULSE * 70], smooth[PULSE * 70];
    int rows = 0;
    long count = 0;
    char line[128];
    if (!fgets(line, sizeof line, stdin) || sscanf(line, "rows %d", &rows) != 1) return 2;
    for (int i = 0; i < rows; i++) {
        float at, turns, speed;
        if (!fgets(line, sizeof line, stdin) || sscanf(line, "%f %f %f", &at, &turns, &speed) != 3) return 2;
        tell(&rpm, at, turns);
        tell(&kmh, at, speed);
    }
    for (int16_t some[4096]; count < (long)(sizeof sound / sizeof sound[0]);) {
        size_t got = fread(some, 2, 4096, stdin);
        if (!got) break;
        for (size_t i = 0; i < got && count < (long)(sizeof sound / sizeof sound[0]); i++) sound[count++] = some[i] / 32768.0f;
    }
    if (count < SIZE + 60 * HOP) return 3; /* короче шести с половиной секунд судить не по чему */
    frames = (int)((count - SIZE) / HOP) + 1;
    if (frames > MOST) frames = MOST;
    spectra(sound);

    int known[WHO] = {1, 0, 1};
    if (rpm.count >= 5) follow_engine(); else known[ENGINE] = hear_engine();
    if (known[ENGINE] && rpm.count >= 5 && kmh.count >= 5) { follow_wheel(); known[WHEEL] = middle_hz(WHEEL, 1) > 0.5f; }
    if (!known[ENGINE]) for (int f = 0; f < frames; f++) crank[f] = 1;
    float low = 1e9f, high = 0;
    for (int f = 0; f < frames; f++) { low = fminf(low, crank[f]); high = fmaxf(high, crank[f]); }
    printf("engine %s %.2f %.0f %.0f %.0f\n", source, lag, low * 60, middle_hz(ENGINE, 1) * 60, high * 60);

    restore();
    for (int f = 0; f < frames; f++) memset(left_[f], 0, sizeof(float) * (int)(60 / STEP));
    if (known[ENGINE]) hide_engine();
    for (int w = 0; w < WHO; w++)
        for (float at = w == FIXED ? 70.0f : 0.9f; at < (w == FIXED ? 7600.0f : 260.0f) && places[w] < PLACES; at *= 1.0030045f) place[w][places[w]++] = at;
    for (int i = 0; i < TONES && one_tone(known); i++) {}
    if (kmh.count >= 5) brakes();

    int beats = envelope(sound, count, env);
    for (int i = 0; i < beats; i++) { /* к своему среднему за секунду */
        float total = 0;
        for (int j = i - 100; j <= i + 100; j++) total += env[j < 0 ? 0 : j >= beats ? beats - 1 : j];
        smooth[i] = fminf(env[i] / fmaxf(total / 201, 1e-9f), 6);
    }
    static const float round_[] = {1, 2, 3, 4, 5, 6, 7, 8}, stroke[] = {0.5f, 1};
    if (known[WHEEL] && middle_hz(WHEEL, 1) > 1) knocks(smooth, beats, wheel, 'w', 64, BLOCK, round_, 8);
    if (known[ENGINE]) knocks(smooth, beats, crank, 'e', 16, BLOCK / 4, stroke, 2);
    puts("done");
    return 0;
}
