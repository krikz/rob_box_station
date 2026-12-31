/* phrases_run — своё распознавание колонки: какая из известных фраз сказана, без облака.
 *
 *   phrases_run phrases.bin [сколько [плата]]  <список, нулевой байт, звук s16le 16 кГц моно — вся фраза разом
 *   → лучшие фразы списка: "цена номер\n", от вероятной к невероятной; номер — строка списка, с нуля.
 *   Последней строкой — насколько сеть уверена в буквах (ноль — совсем) и сами они, как есть: "= -0.21 игорек какой расход".
 *
 * Список: фраза — строка русскими буквами в cp1251, нижним регистром, без «ё». Строка с «+» в начале — не фраза, а слово,
 * которое вокруг фразы ничего не значит: имя колонки, «пожалуйста».
 *
 * Как выбирает. Сеть говорит о каждых 30 мс, насколько вероятна каждая буква. Для фразы ищется лучший путь по её буквам через
 * всю запись; цена — на сколько он невероятнее самого лучшего пути без всяких слов, на одну букву фразы. Точное совпадение —
 * ноль. За каждую лишнюю букву вокруг фразы берётся плата: «сказка про машину» — не «машина».
 *
 * Сеть (net.py): свёртка по полосам, потом блоки «вдоль времени — между полосами» со взглядом на всю фразу. Веса — по байту,
 * строка матрицы раскладывается в числа на ходу: в памяти вся сеть занимает столько же, сколько на флешке.
 * Без зависимостей: cc -O3 -ffast-math -lm.
 */
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define PI 3.14159265358979323846
enum { MOST_LETTERS = 80, MOST_WORDS = 16 };

typedef struct { int out, in; const float *step, *bias; const int8_t *w; } Table;

static int BANDS, FFT, HOP, WINDOW, WIDTH, BLOCKS, REPEATS, FIRST, STRIDE, SIGNS, LAST, SPREAD;
static const int32_t *kernels;
static float FLOOR_;
static const float *bank;

static void *memory(size_t n, size_t size) {
    void *p = calloc(n, size);
    if (!p) { fprintf(stderr, "не хватило памяти\n"); exit(2); }
    return p;
}

static uint8_t *whole(FILE *f, size_t *size) {
    size_t room = 1 << 16, n = 0, got;
    uint8_t *data = memory(room, 1);
    while ((got = fread(data + n, 1, room - n, f)) > 0) {
        n += got;
        if (n == room && !(data = realloc(data, room *= 2))) { fprintf(stderr, "не хватило памяти\n"); exit(2); }
    }
    *size = n;
    return data;
}

/* ------------------------------------------------------------------ звук → полосы */

/* ``turn`` — пол-оборота косинусов и синусов: один раз на всю запись */
static void fourier(float *re, float *im, int n, const float *turn) {
    for (int i = 1, j = 0; i < n; i++) {
        int bit = n >> 1;
        for (; j & bit; bit >>= 1) j ^= bit;
        j ^= bit;
        if (i < j) {
            float t = re[i]; re[i] = re[j]; re[j] = t;
            t = im[i]; im[i] = im[j]; im[j] = t;
        }
    }
    for (int len = 2; len <= n; len <<= 1) {
        for (int k = 0; k < len / 2; k++) {
            float c = turn[k * (n / len)], s = turn[n / 2 + k * (n / len)];
            for (int i = k; i < n; i += len) {
                int j = i + len / 2;
                float a = re[j] * c - im[j] * s, b = re[j] * s + im[j] * c;
                re[j] = re[i] - a; im[j] = im[i] - b;
                re[i] += a; im[i] += b;
            }
        }
    }
}

/* Кадры в 10 мс, [полосы][кадры]: логарифм силы, минус среднее полосы за фразу, делить на её размах */
static float *picture(const int16_t *pcm, int n, int *frames) {
    int T = n < WINDOW ? 1 : 1 + (n - WINDOW) / HOP;
    float *x = memory((size_t)BANDS * T, sizeof(float));
    float *re = memory(FFT, sizeof(float)), *im = memory(FFT, sizeof(float)), *hann = memory(WINDOW, sizeof(float));
    float *turn = memory(FFT, sizeof(float));
    for (int i = 0; i < WINDOW; i++) hann[i] = (0.5 - 0.5 * cos(2 * PI * i / WINDOW)) / 32768;
    for (int k = 0; k < FFT / 2; k++) {
        turn[k] = cos(-2 * PI * k / FFT);
        turn[FFT / 2 + k] = sin(-2 * PI * k / FFT);
    }
    for (int t = 0; t < T; t++) {
        for (int i = 0; i < FFT; i++) {
            int at = t * HOP + i;
            re[i] = i < WINDOW && at < n ? pcm[at] * hann[i] : 0;
            im[i] = 0;
        }
        fourier(re, im, FFT, turn);
        for (int b = 0; b < BANDS; b++) {
            float sum = 0;
            const float *row = bank + (size_t)b * (FFT / 2 + 1);
            for (int k = 0; k <= FFT / 2; k++) sum += row[k] * (re[k] * re[k] + im[k] * im[k]);
            x[(size_t)b * T + t] = logf(sum + FLOOR_);
        }
    }
    for (int b = 0; b < BANDS; b++) {
        float *row = x + (size_t)b * T, mean = 0, wide = 0;
        for (int t = 0; t < T; t++) mean += row[t];
        mean /= T;
        for (int t = 0; t < T; t++) wide += (row[t] - mean) * (row[t] - mean);
        wide = sqrtf(wide / T) + 0.1f;
        for (int t = 0; t < T; t++) row[t] = (row[t] - mean) / wide;
    }
    free(re); free(im); free(hann); free(turn);
    *frames = T;
    return x;
}

/* ------------------------------------------------------------------ сеть */

static const uint8_t *place;

static Table take(int out, int in) {
    Table t = {out, in, (const float *)place, (const float *)place + out, (const int8_t *)(place + 8 * (size_t)out)};
    place += (size_t)out * (8 + in);
    return t;
}

/* Полосы — между собой: y[out][T] = w · x[in][T] + b. Здесь почти всё время счёта, потому — плитками, четыре выхода на
 * восемь кадров: суммы не покидают регистров. Кадры идут кусками: кусок входа умещается в быстрой памяти процессора. */
typedef float Four __attribute__((vector_size(16)));
enum { ROWS = 4, TILE = 8, PIECE = 96 };

static void across(const Table *t, const float *const *x, float *y, int T) {
    int in = t->in;
    Four *part = memory((size_t)in * PIECE, sizeof(float));
    float *w = memory((size_t)in * ROWS, sizeof(float));
    for (int from = 0; from < T; from += PIECE) {
        int size = T - from < PIECE ? T - from : PIECE;
        memset(part, 0, (size_t)in * PIECE * sizeof(float));
        for (int at = 0; at < size; at += TILE)
            for (int i = 0; i < in; i++)
                memcpy(part + (size_t)at * in / 4 + 2 * i, x[i] + from + at, (size - at < TILE ? size - at : TILE) * sizeof(float));
        for (int o = 0; o < t->out; o += ROWS) {
            int rows = t->out - o < ROWS ? t->out - o : ROWS;
            const int8_t *row = t->w + (size_t)o * in;
            const float *step = t->step + o;
            if (rows == ROWS)  /* отдельно и по-простому: так компилятор раскладывает веса помногу за раз */
                for (int i = 0; i < in; i++) {
                    w[4 * i] = row[i] * step[0];
                    w[4 * i + 1] = row[in + i] * step[1];
                    w[4 * i + 2] = row[2 * in + i] * step[2];
                    w[4 * i + 3] = row[3 * in + i] * step[3];
                }
            else
                for (int r = 0; r < rows; r++)
                    for (int i = 0; i < in; i++) w[ROWS * i + r] = row[r * in + i] * step[r];
            for (int at = 0; at < size; at += TILE) {
                const Four *v = part + (size_t)at * in / 4;
                Four a = {0}, b = {0}, c = {0}, d = {0}, e = {0}, f = {0}, g = {0}, h = {0};
                for (int i = 0; i < in; i++, v += 2) {
                    const float *q = w + ROWS * i;
                    a += v[0] * q[0]; b += v[1] * q[0];
                    c += v[0] * q[1]; d += v[1] * q[1];
                    e += v[0] * q[2]; f += v[1] * q[2];
                    g += v[0] * q[3]; h += v[1] * q[3];
                }
                Four sums[ROWS][2] = {{a, b}, {c, d}, {e, f}, {g, h}};
                for (int r = 0; r < rows; r++) {
                    const float *sum = (const float *)sums[r];
                    float *z = y + (size_t)(o + r) * T + from + at;
                    for (int k = 0; k < TILE && at + k < size; k++) z[k] = sum[k] + t->bias[o + r];
                }
            }
        }
    }
    free(part); free(w);
}

/* Каждая полоса — вдоль времени, своей свёрткой; за краями — тишина */
static void along(const Table *t, const float *restrict x, float *restrict y, int T, int spread) {
    int K = t->in, side = K / 2 * spread;
    float *line = memory(T + 2 * side, sizeof(float));
    for (int c = 0; c < t->out; c++) {
        const int8_t *row = t->w + (size_t)c * K;
        float *restrict z = y + (size_t)c * T;
        memcpy(line + side, x + (size_t)c * T, T * sizeof(float));
        memset(z, 0, T * sizeof(float));
        for (int i = 0; i < K; i++) {
            float w = row[i] * t->step[c];
            const float *restrict a = line + i * spread;
            for (int k = 0; k < T; k++) z[k] += w * a[k];
        }
    }
    free(line);
}

static void rectified(float *x, size_t n) {
    for (size_t i = 0; i < n; i++) x[i] = x[i] > 0 ? x[i] : 0;
}

/* Полосы звука → логарифмы вероятностей [кадры][знаки] */
static float *net(const float *x, int T0, int *frames) {
    int T = (T0 + 2 * (FIRST / 2) - FIRST) / STRIDE + 1;
    size_t size = (size_t)WIDTH * T;
    float *y = memory(size, sizeof(float)), *z = memory(size, sizeof(float)), *keep = memory(size, sizeof(float));
    const float **rows = memory(WIDTH, sizeof(*rows)), **heard = memory(BANDS * FIRST, sizeof(*heard));
    for (int c = 0; c < WIDTH; c++) rows[c] = z + (size_t)c * T;
    /* Первая свёртка шагает по ``STRIDE`` кадров: полоса раскладывается на столько же строк, и дальше это обычные «полосы —
     * между собой», где вход — полоса со сдвигом. По краям — запас тишины. */
    int room = T + FIRST / STRIDE + 2;
    float *split = memory((size_t)BANDS * STRIDE * room, sizeof(float));
    for (int b = 0; b < BANDS; b++) {
        for (int at = 0; at < STRIDE * room && at < T0 + FIRST / 2; at++)
            if (at >= FIRST / 2) split[(size_t)(b * STRIDE + at % STRIDE) * room + at / STRIDE] = x[(size_t)b * T0 + at - FIRST / 2];
        for (int k = 0; k < FIRST; k++) heard[b * FIRST + k] = split + (size_t)(b * STRIDE + k % STRIDE) * room + k / STRIDE;
    }
    Table first = take(WIDTH, BANDS * FIRST);
    across(&first, heard, y, T);
    free(split); free(heard);
    rectified(y, size);
    float *mean = memory(WIDTH, sizeof(float)), *few = memory(WIDTH, sizeof(float));
    for (int block = 0; block < BLOCKS; block++) {
        memcpy(keep, y, size * sizeof(float));
        for (int layer = 0; layer < REPEATS; layer++) {
            if (layer) rectified(y, size);
            Table a = take(WIDTH, kernels[block]), b = take(WIDTH, WIDTH);
            along(&a, y, z, T, 1);
            across(&b, rows, y, T);
        }
        Table narrow = take(WIDTH / 8, WIDTH), wide = take(WIDTH, WIDTH / 8);
        for (int c = 0; c < WIDTH; c++) {
            mean[c] = 0;
            for (int t = 0; t < T; t++) mean[c] += y[(size_t)c * T + t];
            mean[c] /= T;
        }
        for (int o = 0; o < narrow.out; o++) {
            float sum = 0;
            for (int i = 0; i < narrow.in; i++) sum += narrow.w[(size_t)o * narrow.in + i] * mean[i];
            few[o] = fmaxf(sum * narrow.step[o] + narrow.bias[o], 0);
        }
        for (int c = 0; c < WIDTH; c++) {
            float sum = 0, *row = y + (size_t)c * T;
            const float *old = keep + (size_t)c * T;
            for (int i = 0; i < wide.in; i++) sum += wide.w[(size_t)c * wide.in + i] * few[i];
            float gain = 1 / (1 + expf(-(sum * wide.step[c] + wide.bias[c])));
            for (int t = 0; t < T; t++) row[t] = fmaxf(old[t] + row[t] * gain, 0);
        }
    }
    Table a = take(WIDTH, LAST), b = take(WIDTH, WIDTH);
    along(&a, y, z, T, SPREAD);
    across(&b, rows, y, T);
    rectified(y, size);
    Table signs = take(SIGNS, WIDTH);
    for (int c = 0; c < WIDTH; c++) rows[c] = y + (size_t)c * T;
    float *told = memory((size_t)SIGNS * T, sizeof(float)), *out = memory((size_t)SIGNS * T, sizeof(float));
    across(&signs, rows, told, T);
    for (int t = 0; t < T; t++) {
        float top = -1e30f, sum = 0;
        for (int s = 0; s < SIGNS; s++) top = fmaxf(top, told[(size_t)s * T + t]);
        for (int s = 0; s < SIGNS; s++) sum += expf(told[(size_t)s * T + t] - top);
        for (int s = 0; s < SIGNS; s++) out[(size_t)t * SIGNS + s] = told[(size_t)s * T + t] - top - logf(sum);
    }
    free(y); free(z); free(keep); free(mean); free(few); free(told); free(rows);
    *frames = T;
    return out;
}

/* ------------------------------------------------------------------ буквы */

/* Буква cp1251 → знак сети: пробел — 1, «а» — 2 … «я» — 33; прочее — 0 */
static int sign_of(uint8_t c) { return c == ' ' ? 1 : c >= 0xE0 ? c - 0xE0 + 2 : 0; }

/* Насколько сеть уверена в услышанных буквах (средний логарифм вероятности, ноль — уверена) — и сами буквы */
static void print_heard(const float *p, int T) {
    char *heard = memory(2 * T + 1, 1), *to = heard;
    float sure = 0;
    int letters = 0;
    for (int t = 0, before = 0; t < T; t++) {
        const float *q = p + (size_t)t * SIGNS;
        int best = 0;
        for (int s = 1; s < SIGNS; s++) if (q[s] > q[best]) best = s;
        if (best && best != before) {
            int code = 0x430 + best - 2;
            if (best == 1) *to++ = ' ';
            else { *to++ = 0xC0 | code >> 6; *to++ = 0x80 | (code & 63); }
        }
        if (best > 1) { sure += q[best]; letters++; }
        before = best;
    }
    printf("= %.3f %s\n", letters ? sure / letters : -99, heard);
    free(heard);
}

typedef struct { float price; int number; } Found;

/* Слово или фраза на пути: чего стоит дойти до каждой буквы и до пустых знаков перед ней. Кадр — один вызов ``step``. */
typedef struct {
    int n, now;
    uint8_t sign[MOST_LETTERS];
    float letter[2][MOST_LETTERS + 1], gap[2][MOST_LETTERS + 1], twice[MOST_LETTERS];  /* буква с номером i лежит в letter[][i + 1] */
} Path;

#define NONE (-1e30f)
static float per_letter = 1.6f;  /* плата за лишнюю букву вокруг фразы */

static void ready(Path *path) {
    path->now = 0;
    for (int i = 0; i <= path->n; i++) path->letter[0][i] = path->gap[0][i] = NONE;
    for (int i = 0; i < path->n; i++) path->twice[i] = i && path->sign[i] == path->sign[i - 1] ? NONE : 0;
}

/* Следующий кадр: ``enter`` — чего стоило всё до фразы. Отдаёт цену пути, где на этом кадре — последняя буква. Одинаковые
 * буквы подряд разделяет хотя бы один пустой знак. */
static float step(Path *path, const float *restrict q, float best, float enter) {
    int n = path->n;
    float *restrict old = path->letter[path->now], *restrict gap = path->gap[path->now], heard[MOST_LETTERS], blank = q[0] - best;
    path->now ^= 1;
    float *restrict fresh = path->letter[path->now], *restrict after = path->gap[path->now];
    old[0] = enter;
    for (int i = 0; i < n; i++) heard[i] = q[path->sign[i]] - best;
    for (int i = 0; i < n; i++) {
        float from = old[i] + path->twice[i];
        from = from > old[i + 1] ? from : old[i + 1];
        fresh[i + 1] = (from > gap[i] ? from : gap[i]) + heard[i];
        after[i] = (old[i] > gap[i] ? old[i] : gap[i]) + blank;
    }
    return fresh[n];
}

/* Чего стоит всё, что не фраза, от края записи до кадра t: тишина и слова из ``words`` бесплатны, прочие буквы — за плату.
 * От начала к концу и (``back``) от конца к началу: во втором случае слова записаны задом наперёд. */
static void around(const float *p, int T, const float *best, const float *waste, Path *words, int count, int back, float *cost) {
    float so_far = 0;
    for (int w = 0; w < count; w++) ready(&words[w]);
    for (int k = 0; k < T; k++) {
        int t = back ? T - 1 - k : k;
        float next = so_far + waste[t];
        cost[t] = so_far;
        for (int w = 0; w < count; w++) next = fmaxf(next, step(&words[w], p + (size_t)t * SIGNS, best[t], so_far));
        so_far = next;
    }
}

static void backwards(Path *path) {
    for (int i = 0; i < path->n / 2; i++) {
        uint8_t keep = path->sign[i];
        path->sign[i] = path->sign[path->n - 1 - i];
        path->sign[path->n - 1 - i] = keep;
    }
}

static int by_price(const void *a, const void *b) {
    float x = ((const Found *)a)->price, y = ((const Found *)b)->price;
    return x < y ? 1 : x > y ? -1 : 0;
}

static void choose(const float *p, int T, const uint8_t *text, size_t bytes, int most) {
    float *best = memory(T, sizeof(float)), *waste = memory(T, sizeof(float));
    float *before = memory(T, sizeof(float)), *rest = memory(T, sizeof(float));
    for (int t = 0, last = 0; t < T; t++) {
        const float *q = p + (size_t)t * SIGNS;
        int top = 0;
        for (int s = 1; s < SIGNS; s++) if (q[s] > q[top]) top = s;
        best[t] = q[top];
        waste[t] = top > 1 && top != last ? fmaxf(-per_letter, q[0] - q[top]) : 0;
        last = top;
    }
    Path words[MOST_WORDS], *path = memory(1, sizeof(Path));
    Found *found = memory(bytes / 2 + 1, sizeof(Found));  /* короче буквы с переводом строки фраз не бывает */
    int free_ = 0, count = 0, number = 0;
    for (int phrases = 0; phrases < 2; phrases++) {  /* сперва — слова вокруг, потом — сами фразы */
        number = 0;
        for (size_t at = 0; at < bytes; at++, number++) {
            int around_ = text[at] == '+';
            path->n = 0;
            for (; at < bytes && text[at] != '\n'; at++) {
                int sign = sign_of(text[at]);
                if (sign && path->n < MOST_LETTERS) path->sign[path->n++] = sign;
            }
            if (!path->n || around_ == phrases) continue;
            if (around_) {
                if (free_ < MOST_WORDS) words[free_++] = *path;
                continue;
            }
            float price = NONE;
            ready(path);
            for (int t = 0; t < T; t++) price = fmaxf(price, step(path, p + (size_t)t * SIGNS, best[t], before[t]) + rest[t]);
            found[count++] = (Found){price / path->n, number};
        }
        if (phrases) break;
        around(p, T, best, waste, words, free_, 0, before);
        for (int w = 0; w < free_; w++) backwards(&words[w]);
        around(p, T, best, waste, words, free_, 1, rest);
    }
    qsort(found, count, sizeof(Found), by_price);
    for (int i = 0; i < count && i < most; i++) printf("%.3f %d\n", found[i].price, found[i].number);
    free(best); free(waste); free(before); free(rest); free(path); free(found);
}

int main(int argc, char **argv) {
    if (argc < 2) { fprintf(stderr, "phrases_run phrases.bin [сколько [плата]] <список, нулевой байт, звук s16le 16 кГц\n"); return 1; }
    size_t size, bytes;
    FILE *f = fopen(argv[1], "rb");
    if (!f) { fprintf(stderr, "нет файла %s\n", argv[1]); return 1; }
    uint8_t *model = whole(f, &size);
    fclose(f);
    const int32_t *head = (const int32_t *)(model + 8);  /* первым — сколько в файле байт: докачан ли он */
    if (size < 64 || memcmp(model, "RBXPHRS1", 8) || (size_t)*head++ != size) { fprintf(stderr, "это не веса phrases_run\n"); return 1; }
    int *into[] = {&BANDS, &FFT, &HOP, &WINDOW, &WIDTH, &BLOCKS, &REPEATS, &FIRST, &STRIDE, &SIGNS, &LAST, &SPREAD};
    for (int i = 0; i < 12; i++) *into[i] = head[i];
    kernels = head + 12;
    FLOOR_ = *(const float *)(kernels + BLOCKS);
    bank = (const float *)(kernels + BLOCKS + 1);
    place = (const uint8_t *)(bank + (size_t)BANDS * (FFT / 2 + 1));

    uint8_t *given = whole(stdin, &bytes), *end = memchr(given, 0, bytes);
    if (!end) { fprintf(stderr, "нет нулевого байта между списком и звуком\n"); return 1; }
    size_t listed = end - given, n = (bytes - listed - 1) / 2;
    int16_t *pcm = memory(n + 1, 2);
    memcpy(pcm, end + 1, n * 2);
    int T0, T;
    float *x = picture(pcm, n, &T0), *p = net(x, T0, &T);
    if (argc > 3) per_letter = atof(argv[3]);
    choose(p, T, given, listed, argc > 2 ? atoi(argv[2]) : 3);
    print_heard(p, T);
    return 0;
}
