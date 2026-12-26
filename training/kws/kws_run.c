/* kws_run — своё ухо колонки: «Игорёк» и слова команд без облака.
 *
 *   kws_run model.bin [2]  <звук s16le 16 кГц моно, подряд
 *   → раз в 0,1 с строка — насколько слышно каждое слово в последней секунде: "igorek 0.970 stop 0.012 louder 0.001 …\n"
 *   Второе слово — через сколько десятых отвечать: счёт почти весь в ответах, вдвое реже — вдвое дешевле.
 *
 * Слушает, пока не кончится вход: микрофон — без остановки, запись — до конца. Первая строка — через секунду звука.
 * Ответ — среднее двух последних окон: слово держится в них дольше, чем случайное созвучие. Тишину и чужое (метки с «_»)
 * не печатает: нет слова — все вероятности малы.
 *
 * Признаки — как torchaudio в train.py: окно Ханна (periodic), |rfft|², банк mel, log(x+1e-6), минус среднее по времени
 * в окне модели. Сеть — DS-CNN с BatchNorm, слитым в веса; её устройство и веса — в model.bin (train.py, export).
 * Внутренние циклы идут по числам, лежащим подряд, — компилятор раскладывает их на векторные команды.
 * Без зависимостей: cc -O3 -ffast-math -lm.
 */
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define PI 3.14159265358979323846

/* Блок сети: по каналам 3×3 (spread раздвигает ядро по времени), потом точечно */
typedef struct {
    int in, out, stride, spread;
    float *dw_w, *dw_b, *pw_w, *pw_b;
} Block;

static int C, NMEL, NFFT, HOP, FRAMES, SR, STEM, BLOCKS, NBIN;
static Block *blocks;
static float *hann, *bank, *stem_w, *stem_b, *fc_w, *fc_b;
static char **labels;

static void *memory(size_t n, size_t size) {
    void *p = calloc(n, size);
    if (!p) { fprintf(stderr, "не хватило памяти\n"); exit(2); }
    return p;
}

static float *take(float **p, size_t n) {
    float *r = *p;
    *p += n;
    return r;
}

static int load(const char *path) {
    FILE *f = fopen(path, "rb");
    if (!f) return -1;
    char magic[4];
    int32_t h[8], shape[3], len;
    if (fread(magic, 1, 4, f) != 4 || memcmp(magic, "KWS2", 4) || fread(h, 4, 8, f) != 8) return -2;
    C = h[0]; NMEL = h[1]; NFFT = h[2]; HOP = h[3]; FRAMES = h[4]; SR = h[5]; STEM = h[6]; BLOCKS = h[7];
    NBIN = NFFT / 2 + 1;
    blocks = memory(BLOCKS, sizeof(Block));
    size_t n = NFFT + (size_t)NBIN * NMEL + STEM * 26;
    int last = STEM;
    for (int k = 0; k < BLOCKS; k++) {
        if (fread(shape, 4, 3, f) != 3) return -3;
        blocks[k] = (Block){.in = last, .out = shape[0], .stride = shape[1], .spread = shape[2]};
        n += (size_t)last * 10 + (size_t)shape[0] * (last + 1);
        last = shape[0];
    }
    n += (size_t)C * (last + 1);
    float *p = memory(n, sizeof(float));
    if (fread(p, sizeof(float), n, f) != n) return -4;
    hann = take(&p, NFFT); bank = take(&p, (size_t)NBIN * NMEL);
    stem_w = take(&p, STEM * 25); stem_b = take(&p, STEM);
    for (Block *k = blocks; k < blocks + BLOCKS; k++) {
        k->dw_w = take(&p, k->in * 9); k->dw_b = take(&p, k->in);
        k->pw_w = take(&p, (size_t)k->out * k->in); k->pw_b = take(&p, k->out);
    }
    fc_w = take(&p, (size_t)C * last); fc_b = take(&p, C);
    if (fread(&len, 4, 1, f) != 1) return -5;
    char *text = memory(len + 1, 1);
    if (fread(text, 1, len, f) != (size_t)len) return -6;
    labels = memory(C, sizeof(char *));
    for (int k = 0; k < C; k++) labels[k] = strtok(k ? NULL : text, "\n");
    fclose(f);
    return 0;
}

/* Кадр [NFFT] → NMEL полос. ДПФ 400 точек считается прямо; кадр сложен пополам: у косинуса и синуса отсчёты n и N−n
 * отличаются только знаком. */
static void logmel(const float *x, float *out) {
    static float *cosv, *sinv, *even, *odd, *power;
    int half = NFFT / 2;
    if (!cosv) {
        cosv = memory((size_t)NBIN * NBIN, sizeof(float)); sinv = memory((size_t)NBIN * NBIN, sizeof(float));
        even = memory(NBIN, sizeof(float)); odd = memory(NBIN, sizeof(float)); power = memory(NBIN, sizeof(float));
        for (int k = 0; k < NBIN; k++)
            for (int t = 0; t < NBIN; t++) {
                double a = 2 * PI * (double)((long)k * t % NFFT) / NFFT;
                cosv[(size_t)k * NBIN + t] = (float)cos(a);
                sinv[(size_t)k * NBIN + t] = (float)sin(a);
            }
    }
    even[0] = x[0] * hann[0];
    even[half] = x[half] * hann[half];
    for (int t = 1; t < half; t++) {
        float a = x[t] * hann[t], b = x[NFFT - t] * hann[NFFT - t];
        even[t] = a + b;
        odd[t] = a - b;
    }
    for (int k = 0; k < NBIN; k++) {
        float re = 0, im = 0;
        const float *c = cosv + (size_t)k * NBIN, *s = sinv + (size_t)k * NBIN;
        for (int t = 0; t < NBIN; t++) re += even[t] * c[t];
        for (int t = 0; t < NBIN; t++) im += odd[t] * s[t];
        power[k] = re * re + im * im;
    }
    for (int m = 0; m < NMEL; m++) {
        float acc = 0;
        for (int k = 0; k < NBIN; k++) acc += power[k] * bank[(size_t)k * NMEL + m];
        out[m] = logf(acc + 1e-6f);
    }
}

/* y[o][p] = max(0, b[o] + Σ w[o][i]·x[i][p]): и первый слой (25 сдвигов входа), и точечная свёртка */
static void mix(int outs, int ins, int n, const float *w, const float *b, const float *restrict x, float *restrict y) {
    for (int o = 0; o < outs; o++) {
        float *restrict out = y + (size_t)o * n;
        const float *row = w + (size_t)o * ins;
        int i = 0;
        for (int p = 0; p < n; p++) out[p] = b[o];
        for (; i + 4 <= ins; i += 4) {
            const float w0 = row[i], w1 = row[i + 1], w2 = row[i + 2], w3 = row[i + 3];
            const float *a0 = x + (size_t)i * n, *a1 = a0 + n, *a2 = a1 + n, *a3 = a2 + n;
            for (int p = 0; p < n; p++) out[p] += w0 * a0[p] + w1 * a1[p] + w2 * a2[p] + w3 * a3[p];
        }
        for (; i < ins; i++) {
            const float *a = x + (size_t)i * n;
            for (int p = 0; p < n; p++) out[p] += row[i] * a[p];
        }
        for (int p = 0; p < n; p++) out[p] = out[p] > 0 ? out[p] : 0;
    }
}

/* Свёртка 3×3 отдельно по каждому каналу [height × width] → [high × wide]; framed — место под канал с рамкой нулей */
static void depthwise(const Block *k, int height, int width, int high, int wide, const float *x, float *y, float *framed) {
    int s = k->spread, d = k->stride, line = width + 2 * s;
    memset(framed, 0, (size_t)(height + 2) * line * sizeof(float));
    for (int c = 0; c < k->in; c++) {
        const float *w = k->dw_w + c * 9, b = k->dw_b[c];
        for (int r = 0; r < height; r++)
            memcpy(framed + (size_t)(r + 1) * line + s, x + ((size_t)c * height + r) * width, width * sizeof(float));
        for (int r = 0; r < high; r++) {
            const float *u = framed + (size_t)r * d * line, *v = u + line, *z = v + line;
            float *restrict out = y + ((size_t)c * high + r) * wide;
            for (int t = 0; t < wide; t++) {
                int a = t * d;
                float acc = b + u[a] * w[0] + u[a + s] * w[1] + u[a + 2 * s] * w[2] + v[a] * w[3] + v[a + s] * w[4]
                          + v[a + 2 * s] * w[5] + z[a] * w[6] + z[a + s] * w[7] + z[a + 2 * s] * w[8];
                out[t] = acc > 0 ? acc : 0;
            }
        }
    }
}

/* окно [FRAMES кадров] → вероятности C классов */
static void infer(const float *mel, float *prob) {
    static float *in, *shifts, *a, *b, *framed;
    int height = (NMEL - 1) / 2 + 1, width = (FRAMES - 1) / 2 + 1, last = STEM;  /* первый слой: шаг 2, поле 2 */
    if (!in) {
        size_t most = STEM;
        int spread = 0;
        for (int k = 0; k < BLOCKS; k++) {
            if ((size_t)blocks[k].out > most) most = blocks[k].out;
            if (blocks[k].spread > spread) spread = blocks[k].spread;
        }
        in = memory((size_t)NMEL * FRAMES, sizeof(float));
        shifts = memory((size_t)25 * height * width, sizeof(float));
        a = memory(most * height * width, sizeof(float));
        b = memory(most * height * width, sizeof(float));
        framed = memory((size_t)(height + 2) * (width + 2 * spread), sizeof(float));
    }
    for (int m = 0; m < NMEL; m++) {  /* [mel][время] минус среднее по времени */
        float mean = 0;
        for (int t = 0; t < FRAMES; t++) mean += mel[(size_t)t * NMEL + m];
        mean /= FRAMES;
        for (int t = 0; t < FRAMES; t++) in[(size_t)m * FRAMES + t] = mel[(size_t)t * NMEL + m] - mean;
    }
    for (int k = 0; k < 25; k++) {  /* 25 сдвигов входа под ядро 5×5: первый слой становится той же суммой, что точечный */
        int up = k / 5 - 2, side = k % 5 - 2;
        for (int y = 0; y < height; y++)
            for (int x = 0; x < width; x++) {
                int m = y * 2 + up, t = x * 2 + side;
                shifts[((size_t)k * height + y) * width + x] =
                    m < 0 || m >= NMEL || t < 0 || t >= FRAMES ? 0 : in[(size_t)m * FRAMES + t];
            }
    }
    mix(STEM, 25, height * width, stem_w, stem_b, shifts, a);
    for (const Block *k = blocks; k < blocks + BLOCKS; k++) {
        int high = (height - 1) / k->stride + 1, wide = (width - 1) / k->stride + 1;
        depthwise(k, height, width, high, wide, a, b, framed);
        mix(k->out, k->in, high * wide, k->pw_w, k->pw_b, b, a);
        height = high; width = wide; last = k->out;
    }
    int n = height * width;
    float top = -1e30f, sum = 0;
    for (int o = 0; o < C; o++) prob[o] = fc_b[o];
    for (int c = 0; c < last; c++) {
        float mean = 0;
        for (int p = 0; p < n; p++) mean += a[(size_t)c * n + p];
        mean /= n;
        for (int o = 0; o < C; o++) prob[o] += fc_w[(size_t)o * last + c] * mean;
    }
    for (int o = 0; o < C; o++) if (prob[o] > top) top = prob[o];
    for (int o = 0; o < C; o++) { prob[o] = expf(prob[o] - top); sum += prob[o]; }
    for (int o = 0; o < C; o++) prob[o] /= sum;
}

int main(int argc, char **argv) {
    int every = argc > 2 ? atoi(argv[2]) : 1;
    if (argc < 2 || every < 1 || every > 5) { fprintf(stderr, "kws_run model.bin [1–5] <pcm\n"); return 2; }
    int rc = load(argv[1]);
    if (rc) { fprintf(stderr, "модель не загружена (%d)\n", rc); return 2; }
    int step = SR / 10 / HOP * every, heard = 0, frames = 0;
    int16_t *pcm = memory(HOP, sizeof(int16_t));
    float *x = memory(NFFT, sizeof(float)), *mel = memory((size_t)FRAMES * NMEL, sizeof(float));
    float *prob = memory(C, sizeof(float)), *before = NULL;
    while (fread(pcm, sizeof(int16_t), HOP, stdin) == (size_t)HOP) {
        memmove(x, x + HOP, (NFFT - HOP) * sizeof(float));
        for (int i = 0; i < HOP; i++) x[NFFT - HOP + i] = pcm[i] / 32768.0f;
        if ((heard += HOP) < NFFT) continue;
        heard = NFFT;  /* на кадр хватает — дальше не считаем: слушать сутками */
        memmove(mel, mel + NMEL, (size_t)(FRAMES - 1) * NMEL * sizeof(float));
        logmel(x, mel + (size_t)(FRAMES - 1) * NMEL);
        if (++frames < FRAMES) continue;
        frames = FRAMES - step;  /* следующий ответ — через step кадров */
        infer(mel, prob);
        if (!before) memcpy(before = memory(C, sizeof(float)), prob, C * sizeof(float));
        for (int c = 0; c < C; c++) {
            if (labels[c][0] != '_') printf("%s %.3f ", labels[c], (prob[c] + before[c]) / 2);
            before[c] = prob[c];
        }
        printf("\n");
        fflush(stdout);
    }
    return 0;
}
