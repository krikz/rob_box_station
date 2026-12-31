/* fields — картинки, которым мало формулы: фракталы, странные аттракторы, жидкость, волны, колонии и светомузыка.
 *
 * Каждый кадр вырастает из прошлого, и на это у лампы нет ни памяти, ни процессора. Считает колонка, а лампа только
 * показывает: кадры 32×16 уходят ей по DDP двадцать пять раз в секунду, переходы между ними она рисует сама.
 *
 *   fields АДРЕС                  просьбы — строками на stdin: «имя зерно»; конец stdin — попрощаться и выйти. Новогоднему
 *                                 отсчёту нужны ещё полночь (секунды от 1970 года) и год: «newyear 7 1798750800 2027»,
 *                                 песочным часам — когда кончится таймер и на сколько он: «hourglass 7 1798750800 300»
 *                                 а танцу — картинка на Lux: «dance 7 /tmp/кот.lux»
 *   fields - ИМЯ ЗЕРНО СЕКУНД     те же кадры в stdout, по 1536 байт: проверки и предпросмотр. Светомузыке звук — на stdin,
 *                                 отсчёту — ещё сколько до полуночи и год: «fields - newyear 7 20 15 2027», танцу — файл
 *   fields both ИМЯ ЗЕРНО СЕКУНД  то же, но звука два, через отсчёт: что играет динамик и что слышно в комнате
 *   fields -                      имена
 *
 * Звук для светомузыки — s16le, 16 кГц, моно, пакетами на эту же машину. На 4049 — то, что играет динамик самой колонки:
 * шлют те, через кого идёт микрофон, tools/hearing и tools/echo. На 4050 — то, что слышно в комнате: шлёт хост, пока
 * микрофон не выключен. Молчит колонка сама — лампа танцует под чужую музыку: телевизор, другую колонку, гостей.
 *
 * Лампа — цилиндр: столбец 31 соседствует с нулевым, и всё здесь замкнуто по кругу. Сборка — build.sh.
 */
#include <complex.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { W = 32, H = 16, FPS = 25 };
enum { GW = 2 * W, GH = 2 * H };        /* сетка, на которой живут поля: вдвое чаще огоньков */
enum { FADE = FPS };                    /* столько кадров одна картинка тает в другой */
#define TURN 6.28318530717958647692
#define PI 3.14159265358979323846
/* Ограничителя тока у лампы нет: столько света в среднем на огонёк, если белый — это 3 (station_lux.LOAD_MAX — 0,8). */
#define LIGHT_MOST 0.72f

static float canvas[H][W][3];           /* свет, а не числа из палитры: 1 — огонёк на полную */

/* ------------------------------------------------------------------ случай и краски */

static uint32_t luck = 1;

static float chance(void) {
    luck ^= luck << 13;
    luck ^= luck >> 17;
    luck ^= luck << 5;
    return (float)(luck >> 8) * 0x1p-24f;
}

static float between(float low, float high) { return low + (high - low) * chance(); }

static float clamp(float value) { return value < 0 ? 0 : value > 1 ? 1 : value; }

static int around(int x, int size) { return ((x % size) + size) % size; }

enum { FIRE, SEA, AURORA, CANDY, SUNSET, ICE, LAGOON, EMBER, RAINBOW, PALETTES };
enum { SHADES = 512 };

static const struct { int count; uint32_t stop[7]; } palettes[PALETTES] = {
    [FIRE] = {6, {0x000000, 0x480000, 0xB01000, 0xFF4800, 0xFFA010, 0xFFE070}},
    [SEA] = {6, {0x00000C, 0x001058, 0x0048B0, 0x00A8C8, 0x50FFD0, 0xE0FFF0}},
    [AURORA] = {6, {0x000410, 0x00384C, 0x00B060, 0x60FF50, 0x9838FF, 0xFF40B0}},
    [CANDY] = {6, {0x140028, 0x7000C8, 0xFF0088, 0xFF5030, 0xFFC820, 0x20FFB0}},
    [SUNSET] = {6, {0x080020, 0x501078, 0xC81860, 0xFF5028, 0xFFB030, 0xFFF0A0}},
    [ICE] = {6, {0x000008, 0x100858, 0x3038D8, 0x3090FF, 0x90E8FF, 0xFFFFFF}},
    [LAGOON] = {6, {0x001870, 0x0060D0, 0x00C0B0, 0x30FF80, 0x00A8E8, 0x3020C8}},
    [EMBER] = {6, {0x600010, 0xD01800, 0xFF6000, 0xFFB818, 0xFF3868, 0x90006C}},
    [RAINBOW] = {6, {0xFF0000, 0xFFB000, 0x20FF00, 0x00FFC0, 0x2020FF, 0xFF00C0}},
};
static float shades[PALETTES][SHADES][3];

static float light_of(uint32_t stop, int shift) { return powf((float)((stop >> shift) & 255) / 255.0f, 2.2f); }

static void mix_paints(void) {
    for (int p = 0; p < PALETTES; p++)
        for (int i = 0; i < SHADES; i++) {
            float at = (float)i * (float)palettes[p].count / SHADES;
            int stop = (int)at, next = (stop + 1) % palettes[p].count;
            for (int c = 0; c < 3; c++) {
                float from = light_of(palettes[p].stop[stop], 16 - 8 * c), to = light_of(palettes[p].stop[next], 16 - 8 * c);
                shades[p][i][c] = from + (to - from) * (at - (float)stop);
            }
        }
}

/* По кругу: краска 1 — снова краска 0. */
static const float *paint(int palette, float at) {
    at -= floorf(at);
    return shades[palette][(int)(at * SHADES) & (SHADES - 1)];
}

/* По высоте: 0 — первая краска, 1 — последняя. */
static const float *rise(int palette, float at) {
    int count = palettes[palette].count;
    return shades[palette][(int)(clamp(at) * (float)(SHADES - 1) * (float)(count - 1) / (float)count)];
}

/* ------------------------------------------------------------------ кисти */

static void dim(float share) {
    for (int i = 0; i < W * H * 3; i++) (&canvas[0][0][0])[i] *= share;
}

/* Искра между огоньками: свет делится на четыре соседних. */
static void spark_on(float (*where)[W][3], float x, float y, const float *color, float power) {
    float left = floorf(x), top = floorf(y);
    float fx = x - left, fy = y - top;
    for (int dy = 0; dy < 2; dy++)
        for (int dx = 0; dx < 2; dx++) {
            int row = (int)top + dy, column = around((int)left + dx, W);
            if (row < 0 || row >= H) continue;
            float part = power * (dx ? fx : 1 - fx) * (dy ? fy : 1 - fy);
            for (int c = 0; c < 3; c++) where[row][column][c] += color[c] * part;
        }
}

static void spark(float x, float y, const float *color, float power) { spark_on(canvas, x, y, color, power); }

/* Четыре клетки поля — один огонёк. */
static void lay(float (*color)[GW][3]) {
    for (int y = 0; y < H; y++)
        for (int x = 0; x < W; x++)
            for (int c = 0; c < 3; c++)
                canvas[y][x][c] = 0.25f * (color[2 * y][2 * x][c] + color[2 * y][2 * x + 1][c]
                                           + color[2 * y + 1][2 * x][c] + color[2 * y + 1][2 * x + 1][c]);
}

static float cells[GH][GW][3];
static int palette;

/* ------------------------------------------------------------------ странные аттракторы */

/* Аттрактор висит внутри лампы и медленно поворачивается: на одной её стороне он виден спереди, на другой — сзади.
 * Тусклый силуэт — облако его точек, по нему бегут кометы. */
typedef enum { ALONG_Z, ALONG_DIAGONAL, ACROSS_DIAGONAL } Up;
typedef struct {
    void (*flow)(const double *p, double *d);
    double step;                        /* времени потока за кадр */
    Up up;
    double tilt;                        /* наклон к зрителю, радиан */
    int palette;
    double start[3];
} Attractor;

static void lorenz(const double *p, double *d) {
    d[0] = 10 * (p[1] - p[0]);
    d[1] = p[0] * (28 - p[2]) - p[1];
    d[2] = p[0] * p[1] - 8.0 / 3 * p[2];
}
static void rossler(const double *p, double *d) {
    d[0] = -p[1] - p[2];
    d[1] = p[0] + 0.2 * p[1];
    d[2] = 0.2 + p[2] * (p[0] - 5.7);
}
static void thomas(const double *p, double *d) {
    for (int i = 0; i < 3; i++) d[i] = sin(p[(i + 1) % 3]) - 0.19 * p[i];
}
static void aizawa(const double *p, double *d) {
    double x = p[0], y = p[1], z = p[2];
    d[0] = (z - 0.7) * x - 3.5 * y;
    d[1] = 3.5 * x + (z - 0.7) * y;
    d[2] = 0.6 + 0.95 * z - z * z * z / 3 - (x * x + y * y) * (1 + 0.25 * z) + 0.1 * z * x * x * x;
}
static void halvorsen(const double *p, double *d) {
    for (int i = 0; i < 3; i++) {
        double next = p[(i + 1) % 3], after = p[(i + 2) % 3];
        d[i] = -1.89 * p[i] - 4 * next - 4 * after - next * next;
    }
}
static void dadras(const double *p, double *d) {
    d[0] = p[1] - 3 * p[0] + 2.7 * p[1] * p[2];
    d[1] = 1.7 * p[1] - p[0] * p[2] + p[2];
    d[2] = 2 * p[0] * p[1] - 9 * p[2];
}

static const Attractor attractors[] = {
    {lorenz, 0.026, ALONG_Z, 0.1, CANDY, {1, 1, 20}},       {rossler, 0.150, ALONG_Z, 0.95, SUNSET, {1, 1, 0}},
    {thomas, 0.220, ALONG_DIAGONAL, 0.35, AURORA, {1.1, 0.3, -0.4}}, {aizawa, 0.050, ALONG_Z, 0.45, LAGOON, {0.1, 0, 0}},
    {halvorsen, 0.026, ACROSS_DIAGONAL, 0, EMBER, {-1.5, -0.6, 0.3}}, {dadras, 0.034, ALONG_Z, 0.5, RAINBOW, {1, 1, 0.5}},
};
/* Куда смотрит зритель: вправо, вглубь, вверх. */
static const double views[][3][3] = {
    [ALONG_Z] = {{1, 0, 0}, {0, 1, 0}, {0, 0, 1}},
    [ALONG_DIAGONAL] = {{0.70710678, -0.70710678, 0}, {0.40824829, 0.40824829, -0.81649658}, {0.57735027, 0.57735027, 0.57735027}},
    [ACROSS_DIAGONAL] = {{0.70710678, -0.70710678, 0}, {0.57735027, 0.57735027, 0.57735027}, {0.40824829, 0.40824829, -0.81649658}},
};

enum { CLOUD = 900, COMETS = 7, STROKES = 6 };
static const Attractor *attractor;
static double cloud[CLOUD][3], comets[COMETS][3], middle[3], wide, low, high;
static float tails[H][W][3];

static void flow_on(double *p, double step) {
    double a[3], b[3], c[3], d[3], q[3];
    attractor->flow(p, a);
    for (int i = 0; i < 3; i++) q[i] = p[i] + step / 2 * a[i];
    attractor->flow(q, b);
    for (int i = 0; i < 3; i++) q[i] = p[i] + step / 2 * b[i];
    attractor->flow(q, c);
    for (int i = 0; i < 3; i++) q[i] = p[i] + step * c[i];
    attractor->flow(q, d);
    for (int i = 0; i < 3; i++) p[i] += step / 6 * (a[i] + 2 * b[i] + 2 * c[i] + d[i]);
}

/* Точка глазами того, кто обошёл лампу на ``turn``: вправо, вглубь и вверх. */
static void look(const double *p, double turn, double *seen) {
    double side[3];
    for (int i = 0; i < 3; i++) {
        side[i] = 0;
        for (int k = 0; k < 3; k++) side[i] += (p[k] - middle[k]) * views[attractor->up][i][k];
    }
    double right = side[0] * cos(turn) + side[1] * sin(turn), deep = side[1] * cos(turn) - side[0] * sin(turn);
    seen[0] = right;
    seen[1] = deep * cos(attractor->tilt) - side[2] * sin(attractor->tilt);
    seen[2] = side[2] * cos(attractor->tilt) + deep * sin(attractor->tilt);
}

static int by_size(const void *one_of, const void *other) {
    double a = *(const double *)one_of, b = *(const double *)other;
    return (a > b) - (a < b);
}

static void attractor_start(int which) {
    static double rights[CLOUD], ups[CLOUD];
    attractor = &attractors[which];
    palette = attractor->palette;
    double p[3], low_at[3], high_at[3], seen[3], step = attractor->step / STROKES;
    memcpy(p, attractor->start, sizeof p);
    p[0] += between(-0.05f, 0.05f);
    for (int i = 0; i < 4000; i++) flow_on(p, step);
    memcpy(low_at, p, sizeof p);
    memcpy(high_at, p, sizeof p);
    for (int n = 0; n < CLOUD; n++) {
        for (int i = 0; i < 9; i++) flow_on(p, step * 1.7);
        memcpy(cloud[n], p, sizeof p);
        for (int k = 0; k < 3; k++) low_at[k] = fmin(low_at[k], p[k]), high_at[k] = fmax(high_at[k], p[k]);
        if (n % (CLOUD / COMETS) == 0 && n / (CLOUD / COMETS) < COMETS) memcpy(comets[n / (CLOUD / COMETS)], p, sizeof p);
    }
    for (int k = 0; k < 3; k++) middle[k] = (low_at[k] + high_at[k]) / 2;
    for (int n = 0; n < CLOUD; n++) {   /* размер — по девяноста семи точкам из ста: редкий выброс уйдёт за край */
        look(cloud[n], n, seen);
        rights[n] = fabs(seen[0]);
        ups[n] = seen[2];
    }
    qsort(rights, CLOUD, sizeof *rights, by_size);
    qsort(ups, CLOUD, sizeof *ups, by_size);
    wide = rights[CLOUD * 97 / 100];
    low = ups[CLOUD * 3 / 200];
    high = ups[CLOUD * 197 / 200];
    memset(tails, 0, sizeof tails);
}

static void both_sides(float (*where)[W][3], const double *p, double turn, const float *color, float power) {
    double seen[3];
    look(p, turn, seen);
    float right = (float)(seen[0] / wide * 7.2), row = (float)(0.6 + (H - 2.2) * (high - seen[2]) / (high - low));
    if (fabsf(right) > 7.9f) return;    /* дальше — уже другая сторона лампы */
    float deep = clamp((float)(0.5 - 0.5 * seen[1] / wide));
    spark_on(where, 7.5f + right, row, color, power * (0.25f + 0.75f * deep));
    spark_on(where, 23.5f - right, row, color, power * (1 - 0.75f * deep));
}

static void attractor_step(float t) {
    double turn = 0.25 * t + 0.6;
    for (int i = 0; i < W * H * 3; i++) (&tails[0][0][0])[i] *= 0.87f;
    for (int n = 0; n < COMETS; n++)
        for (int i = 0; i < STROKES; i++) {
            flow_on(comets[n], attractor->step / STROKES);
            both_sides(tails, comets[n], turn, paint(palette, 0.3f + (float)n * 0.6f / COMETS + 0.02f * t), 0.32f);
        }
    memcpy(canvas, tails, sizeof canvas);
    for (int n = 0; n < CLOUD; n++) both_sides(canvas, cloud[n], turn, paint(palette, 0.35f + 0.25f * (float)n / CLOUD + 0.02f * t), 0.011f);
}

static void lorenz_start(void) { attractor_start(0); }
static void rossler_start(void) { attractor_start(1); }
static void thomas_start(void) { attractor_start(2); }
static void aizawa_start(void) { attractor_start(3); }
static void halvorsen_start(void) { attractor_start(4); }
static void dadras_start(void) { attractor_start(5); }

/* ------------------------------------------------------------------ Мандельброт и Жюлиа */

/* Множество развёрнуто вокруг точки: по кругу — угол, вверх — всё ближе к ней. Шаг вверх — во столько же раз ближе,
 * во сколько шире шаг по кругу, поэтому приближение — это просто езда вверх, а картинка нигде не рвётся. */
enum { RING = 2 * GH };
static float strip[RING][GW][3];
static double complex hub;
static int64_t deepest;
static double dive;

/* Точки Мисюревича: орбита нуля приходит в них на отталкивающий круг, и узор вокруг повторяет себя без конца, сколько ни
 * приближайся. Найдены методом Ньютона. */
static const double hubs[][2] = {
    {-0.10109636384562219, 0.9562865108091415},
    {-0.607031022616088, 0.6052513812789341},
    {-0.2906465509035142, 0.8586146809330573},
    {-0.5062944581958893, 0.683991968089373},
    {0.03713367232990377, 0.8063783164917658},
    {-0.38761191786866306, 0.6840034348551202},
    {-0.13299633215268952, 0.9876201025264011},
    {0.0256548492076612, 0.8733628229172309},
    {-0.1253259102118229, 1.0227520195027453},
    {-1.2463053347886526, 0.4145509895287247},
    {-1.2836575751682051, 0.34772469142135004},
    {0.013177803044809753, 0.736499684913964},
};

/* Цвет точки: сколько шагов до побега — краска, близко ли само множество — яркость. */
static void escape(double complex z, double complex c, double complex dz, double grow, double size, int limit, float hue,
                   float shift, float *out) {
    double zr = creal(z), zi = cimag(z), cr = creal(c), ci = cimag(c), dr = creal(dz), di = cimag(dz);
    int step = 0;
    double square = zr * zr + zi * zi;
    for (; step < limit && square < 1e6; step++) {
        double next = 2 * (zr * dr - zi * di) + grow;
        di = 2 * (zr * di + zi * dr);
        dr = next;
        next = zr * zr - zi * zi + cr;
        zi = 2 * zr * zi + ci;
        zr = next;
        square = zr * zr + zi * zi;
    }
    out[0] = out[1] = out[2] = 0;
    if (square < 1e6) return;
    double smooth = step + 1 - log2(0.5 * log(square));
    double far = 0.5 * log(square) * sqrt(square / (dr * dr + di * di)) / size;   /* в огоньках */
    const float *color = paint(palette, 0.2f + shift + hue * (float)smooth);
    float glow = 0.07f + 0.93f * expf(-0.55f * (float)far);
    if (far < 0.12) glow *= (float)(far / 0.12);
    for (int k = 0; k < 3; k++) out[k] = color[k] * glow;
}

static void mandelbrot_start(void) {
    int which = (int)(chance() * (float)(sizeof hubs / sizeof *hubs));
    palette = (int[]){LAGOON, CANDY, EMBER, AURORA, RAINBOW}[(int)(chance() * 5)];
    hub = hubs[which][0] + hubs[which][1] * I;
    dive = 0;
    deepest = 0;
}

static void mandelbrot_step(float t) {
    const double ratio = TURN / GW;
    dive += 2.6 / FPS;                  /* строк сетки за кадр */
    for (; deepest < (int64_t)dive + GH + 2; deepest++) {
        double far = 1.6 * exp(-ratio * (double)deepest);
        for (int x = 0; x < GW; x++)
            escape(0, hub + far * cexp(I * (ratio * x)), 0, 1, far * ratio * 2, 3000, 0.045f, 0, strip[deepest % RING][x]);
    }
    for (int y = 0; y < GH; y++) {
        double at = dive + (GH - 1 - y);
        int64_t low = (int64_t)at;
        float part = (float)(at - (double)low);
        for (int x = 0; x < GW; x++)
            for (int c = 0; c < 3; c++)
                cells[y][x][c] = strip[low % RING][x][c] * (1 - part) + strip[(low + 1) % RING][x][c] * part;
    }
    lay(cells);
    if (1.6 * exp(-ratio * dive) < 1e-11) mandelbrot_start();   /* глубже числам не хватает знаков */
    (void)t;
}

/* Жюлиа для точки, которая ползёт вдоль края Мандельброта. С другой стороны лампы — то же самое: у z и −z одна судьба. */
static float julia_turn;

static void julia_start(void) {
    palette = (int[]){CANDY, AURORA, LAGOON, EMBER, RAINBOW}[(int)(chance() * 5)];
    julia_turn = chance() * (float)TURN;
}

static void julia_step(float t) {
    enum { FINE = 3 };
    double complex edge = cexp(I * (julia_turn + 0.05 * t));
    double complex c = (edge / 2 - edge * edge / 4) * (1.02 + 0.03 * sin(0.23 * t));
    const double size = 3.1 / (W / 2);
    for (int y = 0; y < H; y++)
        for (int x = 0; x < W / 2; x++) {
            float sum[3] = {0, 0, 0}, part[3];
            for (int k = 0; k < FINE * FINE; k++) {
                double re = (x + (k % FINE + 0.5) / FINE - W / 4.0) * size, im = (H / 2.0 - y - (k / FINE + 0.5) / FINE) * size;
                escape(re + im * I, c, 1, 0, size, 90, 0.05f, 0.02f * t, part);
                for (int i = 0; i < 3; i++) sum[i] += part[i] / (FINE * FINE);
            }
            memcpy(canvas[y][x], sum, sizeof sum);
            memcpy(canvas[y][x + W / 2], sum, sizeof sum);
        }
}

/* ------------------------------------------------------------------ поля на сетке */

static float one[GH][GW], two[GH][GW], spare[GH][GW], spare_too[GH][GW];

static float cross(float (*field)[GW], int y, int x) {
    int up = y ? y - 1 : 0, down = y < GH - 1 ? y + 1 : GH - 1;
    return field[up][x] + field[down][x] + field[y][(x + GW - 1) % GW] + field[y][(x + 1) % GW];
}

static float corners(float (*field)[GW], int y, int x) {
    int up = y ? y - 1 : 0, down = y < GH - 1 ? y + 1 : GH - 1, left = (x + GW - 1) % GW, right = (x + 1) % GW;
    return field[up][left] + field[up][right] + field[down][left] + field[down][right];
}

/* Кораллы: реакция Грея — Скотта. Пищу и убыль ведём от узора к узору. */
static const float diets[][2] = {
    {0.0545f, 0.0620f}, {0.0367f, 0.0649f}, {0.0300f, 0.0570f}, {0.0460f, 0.0594f}, {0.0260f, 0.0510f}, {0.0390f, 0.0580f},
};

static void sow(int count) {
    for (int n = 0; n < count; n++) {
        int cy = (int)(chance() * GH), cx = (int)(chance() * GW);
        for (int y = cy - 3; y <= cy + 3; y++)
            for (int x = cx - 3; x <= cx + 3; x++)
                if (y >= 0 && y < GH) one[y][around(x, GW)] = 0.4f, two[y][around(x, GW)] = 0.35f + 0.1f * chance();
    }
}

static void coral_start(void) {
    palette = (int[]){EMBER, LAGOON, AURORA, CANDY}[(int)(chance() * 4)];
    for (int y = 0; y < GH; y++)
        for (int x = 0; x < GW; x++) one[y][x] = 1, two[y][x] = 0;
    sow(9);
}

static void coral_step(float t) {
    enum { DIETS = sizeof diets / sizeof *diets };
    float at = t / 16;
    int from = (int)at % DIETS, to = (from + 1) % DIETS;
    float part = clamp((at - floorf(at)) * 3 - 2), most = 0;
    float feed = diets[from][0] + (diets[to][0] - diets[from][0]) * part;
    float kill = diets[from][1] + (diets[to][1] - diets[from][1]) * part;
    for (int turn = 0; turn < 10; turn++) {
        for (int y = 0; y < GH; y++)
            for (int x = 0; x < GW; x++) {
                float u = one[y][x], v = two[y][x], eaten = u * v * v;
                spare[y][x] = u + 0.92f * (0.2f * cross(one, y, x) + 0.05f * corners(one, y, x) - u) - eaten + feed * (1 - u);
                spare_too[y][x] = v + 0.46f * (0.2f * cross(two, y, x) + 0.05f * corners(two, y, x) - v) + eaten - (feed + kill) * v;
            }
        memcpy(one, spare, sizeof one);
        memcpy(two, spare_too, sizeof two);
    }
    for (int y = 0; y < GH; y++)
        for (int x = 0; x < GW; x++) {
            float v = two[y][x];
            most = fmaxf(most, v);
            const float *color = paint(palette, 0.22f + 1.1f * v + 0.13f * sinf((float)TURN * x / GW + 0.1f * t) + 0.01f * t);
            float full = clamp(v * 4.5f - 0.25f);
            for (int c = 0; c < 3; c++) cells[y][x][c] = color[c] * full * full;
        }
    if (most < 0.12f || chance() < 0.004f) sow(most < 0.12f ? 9 : 1);
    lay(cells);
}

/* Спиральные волны: возбудимая среда Баркли, как в реакции Белоусова — Жаботинского и в сердце. */
static void spirals_start(void) {
    palette = (int[]){CANDY, AURORA, EMBER, LAGOON}[(int)(chance() * 4)];
    int shift = (int)(chance() * GW);
    for (int y = 0; y < GH; y++)
        for (int x = 0; x < GW; x++) {
            int at = around(x + shift, GW);
            one[y][at] = x > 8 && x < 14 && y < GH * 2 / 3;
            two[y][at] = x <= 8 && y < GH * 2 / 3 ? 0.4f : x > 38 && x < 46 && y > GH / 3 ? 0.35f : 0;
            if (x >= 46 && x < 52 && y > GH / 3) one[y][at] = 1;
        }
}

static void spirals_step(float t) {
    float most = 0;
    for (int turn = 0; turn < 5; turn++) {
        for (int y = 0; y < GH; y++)
            for (int x = 0; x < GW; x++) {
                float u = one[y][x], v = two[y][x];
                float spread = (cross(one, y, x) * 4 + corners(one, y, x) - 20 * u) / 6 / 0.42f;
                spare[y][x] = clamp(u + 0.022f * (u * (1 - u) * (u - (v + 0.045f) / 0.72f) / 0.022f + spread));
                spare_too[y][x] = v + 0.022f * (u - v);
            }
        memcpy(one, spare, sizeof one);
        memcpy(two, spare_too, sizeof two);
    }
    for (int y = 0; y < GH; y++)
        for (int x = 0; x < GW; x++) {
            float u = one[y][x], v = two[y][x], phase = atan2f(v - 0.28f, u - 0.45f) / (float)TURN;
            float glow = clamp(0.9f * u + 0.75f * v - 0.03f);
            const float *color = paint(palette, 0.52f + phase * 0.55f + 0.012f * t);
            most = fmaxf(most, u);
            for (int c = 0; c < 3; c++) cells[y][x][c] = color[c] * glow;
        }
    if (most < 0.3f) spirals_start();
    if (chance() < 0.0025f) {           /* порвать волну: из обрыва вырастет новая спираль */
        int x = (int)(chance() * GW), low = (int)(chance() * GH / 2);
        for (int y = low; y < low + GH / 2; y++)
            for (int k = 0; k < 6; k++) one[y][(x + k) % GW] = 0, two[y][(x + k) % GW] = 0.3f;
    }
    lay(cells);
}

/* Пруд: волны от капель. Свет — по наклону воды. */
static void pond_start(void) {
    palette = SEA;
    memset(one, 0, sizeof one);
    memset(two, 0, sizeof two);
}

static void pond_step(float t) {
    if (chance() < 0.030f || t == 0) {
        float cx = chance() * GW, cy = chance() * GH, size = between(2.4f, 3.8f), power = between(1.5f, 3.2f);
        for (int y = 0; y < GH; y++)
            for (int x = 0; x < GW; x++) {
                float dx = fabsf((float)x - cx);
                if (dx > GW / 2.0f) dx = GW - dx;
                one[y][x] -= power * expf(-(dx * dx + ((float)y - cy) * ((float)y - cy)) / (size * size));
            }
    }
    for (int turn = 0; turn < 2; turn++) {
        for (int y = 0; y < GH; y++)
            for (int x = 0; x < GW; x++) {
                float bend = cross(one, y, x) - 4 * one[y][x], drag = cross(two, y, x) - 4 * two[y][x];
                spare[y][x] = (two[y][x] + 0.12f * bend + 0.05f * drag) * 0.986f;
            }
        memcpy(two, spare, sizeof two);
        for (int i = 0; i < GW * GH; i++) (&one[0][0])[i] = ((&one[0][0])[i] + (&two[0][0])[i]) * 0.9985f;
    }
    for (int y = 0; y < GH; y++)
        for (int x = 0; x < GW; x++) {
            int down = y < GH - 1 ? y + 1 : y, right = (x + 1) % GW;
            float slope = one[y][x] - one[y][right] + one[y][x] - one[down][x];
            memcpy(cells[y][x], rise(SEA, 0.26f + 0.10f * one[y][x] + 3.2f * slope), sizeof cells[y][x]);
        }
    lay(cells);
}

/* ------------------------------------------------------------------ дым */

static float vx[GH][GW], vy[GH][GW], smoke[3][GH][GW], press[GH][GW], curl[GH][GW];

static float sample(float (*field)[GW], float y, float x) {
    y = y < 0 ? 0 : y > GH - 1 ? GH - 1 : y;
    int top = (int)y, bottom = top < GH - 1 ? top + 1 : top, left = (int)floorf(x);
    float fy = y - (float)top, fx = x - (float)left;
    int a = around(left, GW), b = around(left + 1, GW);
    return (field[top][a] * (1 - fx) + field[top][b] * fx) * (1 - fy) + (field[bottom][a] * (1 - fx) + field[bottom][b] * fx) * fy;
}

static void carry(float (*field)[GW], float keep) {
    for (int y = 0; y < GH; y++)
        for (int x = 0; x < GW; x++) spare[y][x] = keep * sample(field, (float)y - vy[y][x] / FPS, (float)x - vx[y][x] / FPS);
    memcpy(field, spare, sizeof spare);
}

static void smoke_start(void) {
    palette = (int[]){RAINBOW, CANDY, EMBER, LAGOON}[(int)(chance() * 4)];
    memset(vx, 0, sizeof vx);
    memset(vy, 0, sizeof vy);
    memset(smoke, 0, sizeof smoke);
    memset(press, 0, sizeof press);
}

static void stir(float keep);

static void smoke_step(float t) {
    for (int jet = 0; jet < 3; jet++) {
        float cx = GW * (0.02f * t * (jet == 1 ? -1.6f : 1) + (float)jet / 3) + 5 * sinf(0.7f * t + 2 * (float)jet);
        float lean = 20 * sinf(0.9f * t + 2.1f * (float)jet), power = 34 + 14 * sinf(0.53f * t + (float)jet);
        const float *color = paint(palette, 0.045f * t + (float)jet / 3);
        for (int y = GH - 4; y < GH; y++)
            for (int dx = -2; dx <= 2; dx++) {
                int x = around((int)cx + dx, GW);
                vx[y][x] += (lean - vx[y][x]) * 0.35f;
                vy[y][x] += (-power - vy[y][x]) * 0.35f;
                for (int c = 0; c < 3; c++) smoke[c][y][x] += (color[c] * 1.25f - smoke[c][y][x]) * 0.4f;
            }
    }
    stir(0.980f);
}

/* Шаг жидкости; ``keep`` — сколько краски доживает до следующего кадра. */
static void stir(float keep) {
    for (int y = 0; y < GH; y++)        /* завитки сетка съедает — вернуть им силу */
        for (int x = 0; x < GW; x++) {
            int up = y ? y - 1 : 0, down = y < GH - 1 ? y + 1 : y;
            curl[y][x] = 0.5f * (vy[y][(x + 1) % GW] - vy[y][(x + GW - 1) % GW] - vx[down][x] + vx[up][x]);
        }
    for (int y = 1; y < GH - 1; y++)
        for (int x = 0; x < GW; x++) {
            float gx = fabsf(curl[y][(x + 1) % GW]) - fabsf(curl[y][(x + GW - 1) % GW]);
            float gy = fabsf(curl[y + 1][x]) - fabsf(curl[y - 1][x]), size = sqrtf(gx * gx + gy * gy) + 1e-3f;
            vx[y][x] += 0.42f * gy / size * curl[y][x];
            vy[y][x] -= 0.42f * gx / size * curl[y][x];
        }
    memcpy(spare_too, vx, sizeof vx);
    carry(vy, 0.995f);
    memcpy(one, vy, sizeof vy);
    memcpy(vx, spare_too, sizeof vx);
    carry(vx, 0.995f);
    memcpy(vy, one, sizeof vy);
    for (int turn = 0; turn < 24; turn++)       /* вода и дым не сжимаются */
        for (int y = 0; y < GH; y++)
            for (int x = turn & 1 ? (y + 1) % 2 : y % 2; x < GW; x += 2) {
                float in = vx[y][(x + 1) % GW] - vx[y][(x + GW - 1) % GW] + (y < GH - 1 ? vy[y + 1][x] : 0) - (y ? vy[y - 1][x] : 0);
                press[y][x] = 0.25f * (cross(press, y, x) - 0.5f * in);
            }
    for (int y = 0; y < GH; y++)
        for (int x = 0; x < GW; x++) {
            int up = y ? y - 1 : 0, down = y < GH - 1 ? y + 1 : y;
            vx[y][x] -= 0.5f * (press[y][(x + 1) % GW] - press[y][(x + GW - 1) % GW]);
            vy[y][x] -= 0.5f * (press[down][x] - press[up][x]);
        }
    for (int c = 0; c < 3; c++) {
        carry(smoke[c], keep);
        for (int y = 0; y < GH; y++)
            for (int x = 0; x < GW; x++) cells[y][x][c] = smoke[c][y][x];
    }
    for (int y = 0; y < GH; y++)
        for (int x = 0; x < GW; x++) {
            float *cell = cells[y][x], dense = fmaxf(cell[0], fmaxf(cell[1], cell[2]));
            for (int c = 0; c < 3; c++) cell[c] *= 0.45f + 1.2f * dense;
        }
    lay(cells);
}

/* ------------------------------------------------------------------ живое */

static uint8_t alive[H][W], born[H][W];
static float hue[H][W], glow[H][W], fresh[H][W];
static uint32_t past[12];
static int dull;

static void seed_life(int size) {
    int cy = (int)(chance() * H), cx = (int)(chance() * W);
    float tint = chance();
    for (int y = 0; y < size; y++)
        for (int x = 0; x < size; x++)
            if (chance() < 0.42f) {
                int row = around(cy + y, H), column = around(cx + x, W);
                alive[row][column] = 1;
                hue[row][column] = tint + 0.1f * chance();
                fresh[row][column] = 1;
            }
}

static void life_start(void) {
    memset(alive, 0, sizeof alive);
    memset(glow, 0, sizeof glow);
    memset(fresh, 0, sizeof fresh);
    for (int n = 0; n < 5; n++) seed_life(8);
    dull = 0;
}

static void life_grow(void) {
    uint32_t mark = 2166136261u;
    int count = 0;
    for (int y = 0; y < H; y++)
        for (int x = 0; x < W; x++) {
            int near = 0;
            float cosine = 0, sine = 0;
            for (int dy = -1; dy <= 1; dy++)
                for (int dx = -1; dx <= 1; dx++) {
                    int row = around(y + dy, H), column = around(x + dx, W);
                    if ((dx || dy) && alive[row][column]) {
                        near++;
                        cosine += cosf((float)TURN * hue[row][column]);
                        sine += sinf((float)TURN * hue[row][column]);
                    }
                }
            born[y][x] = near == 3 || (alive[y][x] && near == 2);
            if (born[y][x] && !alive[y][x]) {   /* цвет — от родителей */
                hue[y][x] = atan2f(sine, cosine) / (float)TURN + 0.02f;
                fresh[y][x] = 1;
            }
            mark = (mark ^ born[y][x]) * 16777619u;
            count += born[y][x];
        }
    memcpy(alive, born, sizeof alive);
    int same = 0;
    for (int i = 0; i < 12; i++) same |= past[i] == mark;
    memmove(past + 1, past, sizeof past - sizeof *past);
    past[0] = mark;
    dull = same ? dull + 1 : 0;
    if (dull > 14 || count < 14) {
        seed_life(count < 14 ? 9 : 6);
        seed_life(7);
        dull = 0;
    }
}

static void life_step(float t) {
    static int frame;
    if (frame++ % 6 == 0) life_grow();
    for (int y = 0; y < H; y++)
        for (int x = 0; x < W; x++) {
            glow[y][x] += (float)(alive[y][x] ? 0.45f * (1 - glow[y][x]) : -0.16f * glow[y][x]);
            fresh[y][x] *= 0.93f;
            const float *color = paint(RAINBOW, hue[y][x] + 0.004f * t);
            for (int c = 0; c < 3; c++) canvas[y][x][c] = glow[y][x] * (color[c] * (0.30f + 0.55f * fresh[y][x]) + 0.10f * fresh[y][x]);
        }
}

/* Светлячки: каждый мигает сам по себе, но чужая вспышка его торопит — и через минуту мигают все разом. */
enum { FLIES = 120 };
static struct { float x, y, phase, pace, tint; } flies[FLIES];
static float together;

static void fireflies_start(void) {
    for (int n = 0; n < FLIES; n++) {
        flies[n].x = chance() * W;
        flies[n].y = 1 + chance() * (H - 2);
        flies[n].phase = chance();
        flies[n].pace = between(0.42f, 0.50f);
        flies[n].tint = chance();
    }
    together = 0;
}

static void fireflies_step(float t) {
    int flashes = 0;
    for (int n = 0; n < FLIES; n++) {
        flies[n].phase += flies[n].pace / FPS;
        flies[n].x += 0.25f * sinf(0.4f * t + 9 * flies[n].tint) / FPS * 4;
        flies[n].y += 0.2f * cosf(0.5f * t + 17 * flies[n].tint) / FPS * 3;
        if (flies[n].phase >= 1) flies[n].phase -= 1, flashes++;
    }
    float pull = 0.055f * (float)flashes / FLIES * 10;
    for (int n = 0; n < FLIES; n++)
        if (flies[n].phase > 0.3f) flies[n].phase = fminf(1, flies[n].phase + pull * flies[n].phase);
    together = flashes > FLIES * 2 / 3 ? together + 1 : together;
    if (together > 9) {                 /* помигали разом — и разбрелись */
        for (int n = 0; n < FLIES; n++) flies[n].phase = chance(), flies[n].pace = between(0.38f, 0.54f);
        together = 0;
    }
    for (int y = 0; y < H; y++)
        for (int x = 0; x < W; x++) {
            float low = (float)y / H;
            canvas[y][x][0] = 0.0008f;
            canvas[y][x][1] = 0.002f + 0.010f * low * low;
            canvas[y][x][2] = 0.012f * (1 - low) + 0.002f;
        }
    for (int n = 0; n < FLIES; n++) {
        float power = expf(-6.5f * flies[n].phase) * 0.85f;
        float color[3] = {0.45f + 0.4f * flies[n].tint, 0.95f, 0.05f};
        spark(flies[n].x, flies[n].y, color, power);
    }
}

/* Три стаи: держаться своих и лететь, как они, а сталкиваться нельзя ни с кем. */
enum { BIRDS = 36, FLOCKS = 3 };
static struct { float x, y, vx, vy; } birds[BIRDS];

static void flock_start(void) {
    palette = (int[]){RAINBOW, CANDY, AURORA}[(int)(chance() * 3)];
    for (int n = 0; n < BIRDS; n++) {
        float way = chance() * (float)TURN;
        birds[n].x = chance() * W;
        birds[n].y = chance() * H;
        birds[n].vx = 7 * cosf(way);
        birds[n].vy = 7 * sinf(way);
    }
}

static void flock_step(float t) {
    dim(0.74f);
    for (int n = 0; n < BIRDS; n++) {
        float cx = 0, cy = 0, ax = 0, ay = 0, px = 0, py = 0;
        int near = 0;
        for (int k = 0; k < BIRDS; k++) {
            float dx = birds[k].x - birds[n].x, dy = birds[k].y - birds[n].y;
            dx -= W * roundf(dx / W);
            float square = dx * dx + dy * dy;
            if (k == n || square > 36) continue;
            if (square < 5) px -= dx / (square + 0.1f), py -= dy / (square + 0.1f);
            if (k % FLOCKS != n % FLOCKS) continue;
            near++;
            cx += dx, cy += dy;
            ax += birds[k].vx, ay += birds[k].vy;
        }
        if (near) {
            birds[n].vx += (0.9f * cx / (float)near + 1.7f * (ax / (float)near - birds[n].vx)) / FPS;
            birds[n].vy += (0.9f * cy / (float)near + 1.7f * (ay / (float)near - birds[n].vy)) / FPS;
        }
        float wind = 0.23f * t + 2.1f * (float)(n % FLOCKS);
        birds[n].vx += (13 * px + 7 * sinf(wind + sinf(0.7f * wind)) + between(-16, 16)) / FPS;
        birds[n].vy += (13 * py + 3 * sinf(1.7f * wind) - 1.7f * (birds[n].y - (H - 1) / 2.0f) + between(-16, 16)) / FPS;
        if (birds[n].y < 1) birds[n].vy = fabsf(birds[n].vy);
        if (birds[n].y > H - 2) birds[n].vy = -fabsf(birds[n].vy);
        float fast = hypotf(birds[n].vx, birds[n].vy) + 1e-3f, keep = fast > 9 ? 9 / fast : fast < 5 ? 5 / fast : 1;
        birds[n].vx *= keep;
        birds[n].vy *= keep;
        for (int part = 0; part < 2; part++) {
            birds[n].x += birds[n].vx / FPS / 2;
            birds[n].y += birds[n].vy / FPS / 2;
            spark(birds[n].x, birds[n].y, paint(palette, 0.2f + (float)(n % FLOCKS) / FLOCKS + 0.01f * t), 0.34f);
        }
        birds[n].x -= W * floorf(birds[n].x / W);
    }
}

/* ------------------------------------------------------------------ песок и туманность */

/* Фигуры Хладни: песок сбегает оттуда, где пластина дрожит, и лежит там, где она спокойна. */
enum { GRAINS = 1500 };
static float grains[GRAINS][2];
static int tone[4];
static float turned[2], until;

static void new_tone(float t) {
    for (int i = 0; i < 4; i++) tone[i] = 1 + (int)(chance() * 4);
    if (tone[0] == tone[2]) tone[2] = tone[2] % 4 + 1;
    turned[0] = chance() * (float)TURN;
    turned[1] = chance() * (float)TURN;
    until = t + between(7, 10);
}

static void sand_start(void) {
    palette = (int[]){SUNSET, FIRE, ICE}[(int)(chance() * 3)];
    for (int n = 0; n < GRAINS; n++) grains[n][0] = chance() * W, grains[n][1] = chance() * (H - 1);
    new_tone(0);
}

static float shake(float x, float y) {
    float way = (float)TURN * x / W, up = (float)PI * (y + 0.5f) / H;
    return 0.5f * (cosf((float)tone[0] * way + turned[0]) * cosf((float)tone[1] * up)
                   + cosf((float)tone[2] * way + turned[1]) * cosf((float)tone[3] * up));
}

static void sand_step(float t) {
    if (t > until) new_tone(t);
    dim(0.72f);
    for (int n = 0; n < GRAINS; n++) {
        float jump = 2.6f * fabsf(shake(grains[n][0], grains[n][1])) + 0.05f;
        grains[n][0] += between(-jump, jump);
        grains[n][1] += between(-jump, jump) * 0.8f;
        grains[n][0] -= W * floorf(grains[n][0] / W);
        if (grains[n][1] < 0) grains[n][1] = -grains[n][1];
        if (grains[n][1] > H - 1) grains[n][1] = 2 * (H - 1) - grains[n][1];
        spark(grains[n][0], grains[n][1], rise(palette, 0.45f + 0.5f * clamp(1 - 2.2f * jump)), 0.034f);
    }
}

/* Туманность: точка скачет по отображению де Йонга, и где бывает чаще, там ярче. Вторая половина — отражение первой. */
static double leap[2];
static float shape[4], ahead;

static void nebula_start(void) {
    ahead = 0;
    palette = (int[]){AURORA, CANDY, LAGOON, EMBER}[(int)(chance() * 4)];
    for (int i = 0; i < 4; i++) shape[i] = chance() * (float)TURN;
    leap[0] = leap[1] = 0.1;
}

static void nebula_step(float t) {
    uint8_t seen[H][W / 2] = {{0}};
    int places = 0;
    float at = t + ahead;
    double a = 1.6 + 0.7 * sin(0.061 * at + shape[0]), b = -2.2 + 0.5 * sin(0.047 * at + shape[1]);
    double c = 2.1 + 0.6 * sin(0.053 * at + shape[2]), d = -1.9 + 0.6 * sin(0.071 * at + shape[3]);
    dim(0.86f);
    for (int n = 0; n < 3200; n++) {
        double x = sin(a * leap[1]) - cos(b * leap[0]), y = sin(c * leap[0]) - cos(d * leap[1]);
        float far = (float)hypot(x - leap[0], y - leap[1]);
        leap[0] = x, leap[1] = y;
        float column = (float)((x + 2) / 4 * (H - 1)), row = (float)((y + 2) / 4 * (H - 1));
        uint8_t *place = &seen[(int)row][(int)column];
        places += !*place;
        *place = 1;
        const float *color = paint(palette, 0.25f + 0.16f * far + 0.01f * t);
        spark(column, row, color, 0.019f);
        spark(W - 1 - column, row, color, 0.019f);
    }
    if (places < 90) ahead += 0.5f;     /* скачет по кругу из нескольких точек — скорее дальше, к туманности */
}

/* ------------------------------------------------------------------ светомузыка */

enum { HZ = 16000, HOP = HZ / FPS, LONG = 1024, BANDS = 16 };
static float played[LONG], room[LONG];  /* последние 64 мс: что играет сама колонка и что слышно вокруг */
static const float *heard = played;     /* под что танцуем сейчас */
static float bands[BANDS], caps[BANDS], own[BANDS], usual[BANDS], loudest, bass_usual, kick, quiet;
static float story[2 * H][BANDS], risen;    /* водопаду: что было слышно раньше */
static long kicks;

static void listen_to(float *where, const int16_t *sound, int count) {
    if (count > LONG) sound += count - LONG, count = LONG;
    memmove(where, where + count, sizeof *where * (size_t)(LONG - count));
    for (int i = 0; i < count; i++) where[LONG - count + i] = (float)sound[i] / 32768.0f;
}

/* Колонка играет сама — под это и танцуем; молчит больше секунды — под то, что слышно вокруг. Громкость у них разная:
 * к новому звуку привыкаем заново. */
static void turn_the_ear(void) {
    static float silent = 9;
    float most = 0;
    for (int i = LONG - HOP; i < LONG; i++) most = fmaxf(most, fabsf(played[i]));
    silent = most > 0.0012f ? 0 : silent + 1.0f / FPS;
    const float *wanted = silent > 1.2f ? room : played;
    if (wanted == heard) return;
    heard = wanted;
    loudest = bass_usual = 0;
    memset(own, 0, sizeof own);
}

/* Музыка ли это или просто шумит комната. Вентилятор, вытяжка и тишина ровные, а песня и речь всё время то громче, то
 * тише. От нуля до единицы. */
static float lively(const float *re, const float *im) {
    static const int edges[] = {4, 16, 128, 416};           /* 60 Гц, 250 Гц, 2 кГц, 6,5 кГц */
    static const float worth[] = {0.4f, 1, 1};              /* внизу полос мало: там и ровный шум прыгает сам */
    static float level[3], stir;
    float jump = 0;
    for (int k = 0; k < 3; k++) {
        float power = 1e-9f;
        for (int i = edges[k]; i < edges[k + 1]; i++) power += re[i] * re[i] + im[i] * im[i];
        float now = 10 * log10f(power);
        jump = fmaxf(jump, worth[k] * fabsf(now - level[k]));
        level[k] += 0.08f * (now - level[k]);
    }
    stir += (jump > stir ? 0.12f : 0.015f) * (jump - stir);
    return clamp((stir - 1.5f) / 1.5f);
}

static void fourier(float *re, float *im) {
    for (int i = 1, j = 0; i < LONG; i++) {
        int bit = LONG >> 1;
        for (; j & bit; bit >>= 1) j ^= bit;
        j ^= bit;
        if (i < j) {
            float a = re[i], b = im[i];
            re[i] = re[j], im[i] = im[j];
            re[j] = a, im[j] = b;
        }
    }
    for (int size = 2; size <= LONG; size <<= 1)
        for (int k = 0; k < size / 2; k++) {
            float cosine = cosf((float)TURN * (float)k / (float)size), sine = -sinf((float)TURN * (float)k / (float)size);
            for (int i = k; i < LONG; i += size) {
                int j = i + size / 2;
                float a = re[j] * cosine - im[j] * sine, b = re[j] * sine + im[j] * cosine;
                re[j] = re[i] - a, im[j] = im[i] - b;
                re[i] += a, im[i] += b;
            }
        }
}

/* Что слышно в этом кадре: шестнадцать полос от баса до тарелок, каждая — от нуля до единицы, и удар ли это. Громкость
 * подстраивается сама: тихая песня танцует так же, как громкая, а тишина — не танцует. */
static void attend(void) {
    static float re[LONG], im[LONG];
    turn_the_ear();
    for (int i = 0; i < LONG; i++) re[i] = heard[i] * (0.5f - 0.5f * cosf((float)TURN * (float)i / LONG)), im[i] = 0;
    fourier(re, im);
    float now[BANDS], most = 0, alive = heard == room ? lively(re, im) : 1;
    for (int b = 0; b < BANDS; b++) {
        float low = 60 * powf(6500.0f / 60, (float)b / BANDS), high = 60 * powf(6500.0f / 60, (float)(b + 1) / BANDS);
        int from = (int)(low * LONG / HZ), to = (int)(high * LONG / HZ) + 1;
        float power = 0;
        for (int i = from; i < to; i++) power = fmaxf(power, re[i] * re[i] + im[i] * im[i]);
        now[b] = alive * powf(sqrtf(power) * powf(low / 60, 0.45f), 0.65f); /* верхи слабее, а глазу они так же важны */
        most = fmaxf(most, now[b]);
    }
    loudest = most > loudest ? loudest + 0.35f * (most - loudest) : loudest * 0.9965f;
    float scale = 1 / fmaxf(loudest, 0.20f);
    quiet = most < 0.08f ? quiet + 1.0f / FPS : 0;
    for (int b = 0; b < BANDS; b++) {   /* наполовину — против самой громкой полосы, наполовину — против себя же обычной */
        own[b] = now[b] > own[b] ? own[b] + 0.3f * (now[b] - own[b]) : own[b] * 0.996f;
        float value = clamp((0.55f * now[b] * scale + 0.55f * now[b] / fmaxf(own[b], 0.25f * fmaxf(loudest, 0.20f))) * 1.15f - 0.22f);
        bands[b] += (value > bands[b] ? 0.70f : 0.22f) * (value - bands[b]);
        caps[b] = fmaxf(caps[b] - 0.022f, bands[b]);
        usual[b] += 0.03f * (bands[b] - usual[b]);
    }
    float bass = fmaxf(now[0], fmaxf(now[1], now[2])) * scale;
    kick *= 0.80f;
    if (bass > 0.5f && bass > bass_usual * 1.28f && kick < 0.35f) kick = 1, kicks++;
    bass_usual += (bass > bass_usual ? 0.18f : 0.06f) * (bass - bass_usual);
}

/* Полоса столбца: лампа круглая, поэтому бас — в середине каждой стороны, а верхи сходятся у краёв. */
static int band_of(int x) {
    int at = around(x, W / 2);
    return at < W / 4 ? BANDS - 1 - 2 * at : 2 * (at - W / 4);
}

/* Тишина: не темнота, а медленное дыхание — видно, что лампа ждёт музыку. */
static void breathe(float t) {
    float power = clamp((quiet - 1.5f) / 2) * 0.10f;
    if (power <= 0) return;
    for (int y = 0; y < H; y++)
        for (int x = 0; x < W; x++) {
            float wave = 0.5f + 0.5f * sinf((float)TURN * ((float)x / W + (float)y / 24) + 0.8f * t) * sinf(0.5f * t + 0.3f * (float)y);
            const float *color = paint(palette, (float)x / W + 0.03f * t);
            for (int c = 0; c < 3; c++) canvas[y][x][c] = fmaxf(canvas[y][x][c], color[c] * wave * power);
        }
}

static void music_start(void) {
    memset(bands, 0, sizeof bands);
    memset(caps, 0, sizeof caps);
    memset(story, 0, sizeof story);
    kick = 0;
    palette = (int[]){RAINBOW, CANDY, EMBER, LAGOON, AURORA}[(int)(chance() * 5)];
}

/* Столбики: выше — громче, над каждым висит и медленно падает огонёк. */
static void spectrum_step(float t) {
    attend();
    memset(canvas, 0, sizeof canvas);
    for (int x = 0; x < W; x++) {
        int band = band_of(x);
        float high = bands[band] * H, cap = caps[band] * (H - 1);
        for (int y = 0; y < H; y++) {
            float up = (float)(H - 1 - y), full = clamp(high - up);
            const float *color = paint(palette, 0.10f + 0.040f * up + 0.012f * (float)band + 0.02f * t);
            for (int c = 0; c < 3; c++) canvas[y][x][c] = color[c] * full * (0.42f + 0.40f * kick);
        }
        if (caps[band] > 0.04f) spark((float)x, (float)(H - 1) - cap, (float[]){1, 0.95f, 0.85f}, 0.55f);
    }
    breathe(t);
}

/* Водопад: каждый миг — строка, строки уходят вверх. */
static void waterfall_step(float t) {
    attend();
    for (risen += 0.55f; risen >= 1; risen -= 1) {
        memmove(story[1], story[0], sizeof story - sizeof *story);
        memset(story[0], 0, sizeof *story);
    }
    for (int b = 0; b < BANDS; b++) /* видно то, что меняется: тянущаяся нота гаснет до полоски */
        story[0][b] = fmaxf(story[0][b], clamp(1.5f * bands[b] - 0.75f * usual[b]));
    for (int y = 0; y < H; y++) {
        float back = (float)(H - 1 - y) + risen;
        int row = (int)back;
        for (int x = 0; x < W; x++) {
            int band = band_of(x);
            float value = story[row][band] + (story[row + 1][band] - story[row][band]) * (back - (float)row);
            const float *color = paint(palette, 0.55f * value + 0.03f * (float)band + 0.02f * t);
            float full = value * value * (1 - 0.55f * back / H) * 1.6f;
            for (int c = 0; c < 3; c++) canvas[y][x][c] = color[c] * full;
        }
    }
    breathe(t);
}

/* Волна: сам звук, строкой вокруг лампы. */
static void scope_step(float t) {
    attend();
    dim(0.62f);
    int start = LONG / 4;
    while (start < LONG / 2 && !(heard[start - 1] < 0 && heard[start] >= 0)) start++;   /* с одного места, чтобы не дрожала */
    float most = heard == room ? 0.004f : 0.02f;    /* издалека слышно тише */
    for (int i = 0; i < LONG; i++) most = fmaxf(most, fabsf(heard[i]));
    float last = 0, bright = 1 - 0.8f * clamp(2 * quiet - 0.5f);    /* в тишине — бледная черта */
    for (int i = 0; i <= 4 * W; i++) {          /* туда и обратно: концы сходятся */
        int at = i <= 2 * W ? i : 4 * W - i;
        float value = quiet > 0.3f ? 0 : heard[start + at * 4] / most;
        float row = (H - 1) / 2.0f - value * (H - 2) / 2.0f;
        if (i == 0) last = row;
        int strokes = 1 + (int)(fabsf(row - last) * 1.5f);
        const float *color = paint(palette, 0.35f * fabsf(value) + 0.25f * (float)i / (4 * W) + 0.05f * t);
        for (int k = 1; k <= strokes; k++)
            spark((float)i / 4, last + (row - last) * (float)k / (float)strokes, color,
                  bright * (0.30f / (float)strokes + 0.03f + 0.10f * kick));
        last = row;
    }
    breathe(t);
}

/* Брызги: на каждый удар — вспышка, искры разлетаются и падают. */
enum { DROPS = 260 };
static struct { float x, y, vx, vy, life, tint; } drops[DROPS];

static void bursts_start(void) {
    music_start();
    memset(drops, 0, sizeof drops);
}

static void burst(float x, float y, float force, int count) {
    float tint = chance();
    for (int n = 0; n < DROPS && count > 0; n++) {
        if (drops[n].life > 0) continue;
        float way = chance() * (float)TURN, fast = force * between(0.35f, 1);
        drops[n].x = x, drops[n].y = y;
        drops[n].vx = fast * cosf(way), drops[n].vy = fast * sinf(way);
        drops[n].life = between(0.7f, 1);
        drops[n].tint = tint + between(-0.05f, 0.05f);
        count--;
    }
}

static void fly(float t) {
    for (int n = 0; n < DROPS; n++) {
        if (drops[n].life <= 0) continue;
        drops[n].x += drops[n].vx / FPS;
        drops[n].y += drops[n].vy / FPS;
        drops[n].vx *= 0.94f;
        drops[n].vy = drops[n].vy * 0.94f + 7.0f / FPS;
        drops[n].life -= 1.1f / FPS;
        spark(drops[n].x, drops[n].y, paint(palette, drops[n].tint + 0.01f * t), 0.55f * clamp(drops[n].life));
    }
}

static void bursts_step(float t) {
    static long seen;
    attend();
    dim(0.80f);
    if (kicks != seen) {
        seen = kicks;
        float x = chance() * W, y = between(3, H - 5);
        burst(x, y, 13, 34);
        burst(x + W / 2.0f, y, 13, 34);
    }
    float high = (bands[11] + bands[12] + bands[13] + bands[14]) / 4;
    if (chance() < high * 1.3f) burst(chance() * W, between(0, H - 1), 3, 4);     /* тарелки — мелкие искры */
    fly(t);
    breathe(t);
}

/* Краски: три струи — бас, голос и верхи. */
static void liquid_start(void) {
    int kept;
    smoke_start();
    kept = palette;
    music_start();
    palette = kept;
}

static void liquid_step(float t) {
    attend();
    for (int jet = 0; jet < 6; jet++) {         /* по три на каждую сторону */
        int voice = jet % 3;
        float power = voice == 0 ? fmaxf(bands[0], fmaxf(bands[1], bands[2])) : voice == 1
            ? (bands[5] + bands[6] + bands[7] + bands[8]) / 4 : (bands[11] + bands[12] + bands[13]) / 3;
        float cx = GW * ((float)jet / 6 + 0.015f * t) + 4 * sinf(0.8f * t + 2 * (float)jet);
        const float *color = paint(palette, 0.03f * t + (float)voice / 3);
        float push = 70 * power * power + (voice ? 0 : 40 * kick), lean = 36 * power * sinf(1.3f * t + 2.1f * (float)jet);
        for (int y = GH - 5; y < GH; y++)
            for (int dx = -2; dx <= 2; dx++) {
                int x = around((int)cx + dx, GW);
                vx[y][x] += (lean - vx[y][x]) * 0.4f;
                vy[y][x] += (-push - vy[y][x]) * 0.4f;
                for (int c = 0; c < 3; c++) smoke[c][y][x] += (color[c] * 2.6f * power - smoke[c][y][x]) * 0.5f;
            }
    }
    stir(0.972f);
    breathe(t);
}

/* ------------------------------------------------------------------ отсчёт */

/* Сколько секунд до срока, говорит перед каждым кадром тот, кто знает время; меньше нуля — срок уже наступил. ``given`` —
 * второе число просьбы: какой год встречаем или на сколько секунд поставлен таймер. */
static double left;
static int given;

/* Знаки: строка — число, старший бит — слева. */
static const uint8_t small[10][5] = {       /* 3×5 */
    {7, 5, 5, 5, 7}, {2, 6, 2, 2, 7}, {7, 1, 7, 4, 7}, {7, 1, 3, 1, 7}, {5, 5, 7, 1, 1},
    {7, 4, 7, 1, 7}, {7, 4, 7, 5, 7}, {7, 1, 2, 2, 2}, {7, 5, 7, 5, 7}, {7, 5, 7, 1, 7},
};
static const uint8_t slim[10][7] = {        /* 4×7 */
    {6, 9, 9, 9, 9, 9, 6}, {2, 6, 2, 2, 2, 2, 7}, {6, 9, 1, 2, 4, 8, 15}, {14, 1, 1, 6, 1, 1, 14}, {9, 9, 9, 15, 1, 1, 1},
    {15, 8, 8, 14, 1, 1, 14}, {6, 8, 8, 14, 9, 9, 6}, {15, 1, 1, 2, 2, 4, 4}, {6, 9, 9, 6, 9, 9, 6}, {6, 9, 9, 7, 1, 1, 6},
};
static const uint8_t broad[10][7] = {       /* 5×7 */
    {14, 17, 17, 17, 17, 17, 14}, {4, 12, 4, 4, 4, 4, 14}, {14, 17, 1, 2, 4, 8, 31}, {31, 2, 4, 2, 1, 17, 14},
    {2, 6, 10, 18, 31, 2, 2}, {31, 16, 30, 1, 1, 17, 14}, {6, 8, 16, 30, 17, 17, 14}, {31, 1, 2, 4, 8, 8, 8},
    {14, 17, 17, 14, 17, 17, 14}, {14, 17, 17, 15, 1, 2, 12},
};
static const uint8_t day_sign[5] = {14, 10, 10, 31, 17}, hour_sign[5] = {5, 5, 7, 1, 1};     /* «д» 5×5, «ч» 3×5 */
static const uint8_t greeting[14][7] = {    /* «С НОВЫМ ГОДОМ!», 5×7 */
    {14, 17, 16, 16, 16, 17, 14}, {0}, {17, 17, 17, 31, 17, 17, 17}, {14, 17, 17, 17, 17, 17, 14},
    {30, 17, 17, 30, 17, 17, 30}, {17, 17, 17, 25, 21, 21, 25}, {17, 27, 21, 21, 17, 17, 17}, {0},
    {31, 16, 16, 16, 16, 16, 16}, {14, 17, 17, 17, 17, 17, 14}, {6, 10, 10, 10, 10, 31, 17}, {14, 17, 17, 17, 17, 17, 14},
    {17, 27, 21, 21, 17, 17, 17}, {4, 4, 4, 4, 4, 0, 4},
};
enum { SIGNS = sizeof greeting / sizeof *greeting, LINE = SIGNS * 6 };

static float ink[H][W];                 /* что написано поверх картинки */

static int dot(const uint8_t *sign, int wide_, int high_, int x, int y) {
    return x >= 0 && y >= 0 && x < wide_ && y < high_ && sign[y] >> (wide_ - 1 - x) & 1;
}

/* Знак — на обе стороны лампы. Вдвое крупнее — со срезанными углами: клетка четвертями, как у Scale2x. */
static void put_sign(const uint8_t *sign, int wide_, int high_, int scale, int column, int row, float power) {
    for (int y = 0; y < high_ * scale; y++)
        for (int x = 0; x < wide_ * scale; x++) {
            int at = x / scale, up = y / scale, on = dot(sign, wide_, high_, at, up);
            if (scale == 2) {
                int aside = x & 1 ? 1 : -1, above = y & 1 ? 1 : -1;
                int beside = dot(sign, wide_, high_, at + aside, up), over = dot(sign, wide_, high_, at, up + above);
                if (beside == over && beside != dot(sign, wide_, high_, at - aside, up)
                    && over != dot(sign, wide_, high_, at, up - above)) on = beside;
            }
            if (!on || row + y < 0 || row + y >= H) continue;
            ink[row + y][around(column + x, W)] = ink[row + y][around(column + x + W / 2, W)] = power;
        }
}

/* Число цифрами одного размера; отдаёт столбец за ним. */
static int put_number(const uint8_t *font, int wide_, int high_, int scale, long value, int digits, int column, int row) {
    for (int n = digits - 1; n >= 0; n--, value /= 10)
        put_sign(font + (size_t)(value % 10) * (size_t)high_, wide_, high_, scale, column + n * (wide_ * scale + 1), row, 1);
    return column + digits * (wide_ * scale + 1);
}

/* Написанное: вокруг знаков картинка гаснет, сами они горят, а рядом — отсвет. */
static void show_ink(const float *above, const float *below, float power, float halo) {
    for (int y = 0; y < H; y++)
        for (int x = 0; x < W; x++) {
            float close = 0, sum = 0;
            for (int dy = -1; dy <= 1; dy++)
                for (int dx = -1; dx <= 1; dx++)
                    if (y + dy >= 0 && y + dy < H) {
                        float near = ink[y + dy][around(x + dx, W)];
                        close = fmaxf(close, near);
                        sum += near;
                    }
            const float *color = y < H / 2 ? above : below;
            float light = ink[y][x] + (1 - ink[y][x]) * halo * sum / 9, dark = 1 - 0.92f * close * fminf(1, 2 * power);
            for (int c = 0; c < 3; c++) canvas[y][x][c] = canvas[y][x][c] * dark + color[c] * power * light;
        }
}

enum { FLAKES = 26 };
static float flakes[FLAKES][3];
static float salute_at;

static void newyear_start(void) {
    for (int n = 0; n < FLAKES; n++) flakes[n][0] = chance() * W, flakes[n][1] = chance() * H, flakes[n][2] = between(1.2f, 2.6f);
    memset(drops, 0, sizeof drops);
    salute_at = 0;
    palette = CANDY;
}

static void snow(float t) {
    for (int n = 0; n < FLAKES; n++) {
        flakes[n][1] += flakes[n][2] / FPS;
        if (flakes[n][1] > H) flakes[n][0] = chance() * W, flakes[n][1] = -1;
        spark(flakes[n][0] + 0.9f * sinf(0.8f * t + 2.1f * (float)n), flakes[n][1], (float[]){0.45f, 0.70f, 1}, 0.10f * flakes[n][2]);
    }
}

static const float bulbs[4][3] = {{1, 0.03f, 0.01f}, {0.02f, 0.75f, 0.05f}, {0.06f, 0.22f, 1}, {1, 0.42f, 0.02f}};

/* Гирлянда между строками: огоньки через один, меняются с каждой секундой. */
static void garland(long second, float part) {
    for (int x = 0; x < W; x += 2) {
        int bulb = x / 2, on = (int)((bulb / 2 + second) & 1);
        float change = 0.43f * expf(-6 * part), power = on ? 0.55f - change : 0.12f + change;
        for (int c = 0; c < 3; c++) canvas[H / 2 - 1 + (bulb & 1)][x][c] = bulbs[bulb % 4][c] * power;
    }
}

/* Больше суток — дни и часы, больше часа — часы и минуты, последний час — минуты и секунды. */
static void write_time(long whole, float power) {
    static const float gold[3] = {1, 0.42f, 0.04f}, frost[3] = {0.40f, 0.68f, 1};
    long days = whole / 86400, hours = whole / 3600, minutes = whole / 60;
    if (days) {
        int digits = days > 99 ? 3 : days > 9 ? 2 : 1, column = digits == 3 ? 1 : digits == 2 ? 0 : 3;
        column = put_number(*slim, 4, 7, 1, days, digits, column, 0);
        if (digits < 3) put_sign(day_sign, 5, 5, 1, column, 2, 0.45f);
        put_sign(hour_sign, 3, 5, 1, put_number(*slim, 4, 7, 1, hours % 24, 2, 1, 9), 11, 0.45f);
    } else if (hours) {
        put_sign(hour_sign, 3, 5, 1, put_number(*slim, 4, 7, 1, hours, 2, 1, 0), 2, 0.45f);
        put_number(*slim, 4, 7, 1, minutes % 60, 2, 3, 9);
    } else {
        put_number(*broad, 5, 7, 1, minutes, 2, 2, 0);
        put_number(*broad, 5, 7, 1, whole % 60, 2, 2, 9);
    }
    show_ink(gold, frost, 0.8f * power, 0);
}

/* Последняя минута: крупные секунды, а сверху и снизу догорает фитиль. */
static void last_minute(long whole, float part) {
    float color[3], heat = clamp((float)left / 60);
    memcpy(color, rise(FIRE, 0.95f - 0.35f * (1 - heat)), sizeof color);
    put_number(*small, 3, 5, 2, whole, 2, 1, 3);
    show_ink(color, color, 0.75f + 0.25f * expf(-5 * part), 0.25f);
    float half = 8 * heat;
    for (int x = 0; x < W; x++) {
        float full = clamp(half - fabsf((float)(x % (W / 2)) - 7.5f) + 0.5f), hot = full * (1 - full) * 4;
        if (hot > 0) full = fmaxf(full, hot * between(0.4f, 1));
        const float *fuse = rise(FIRE, 0.45f + 0.5f * hot);
        for (int c = 0; c < 3; c++) canvas[0][x][c] = canvas[H - 1][x][c] = fuse[c] * full * 0.7f;
    }
}

/* Последние десять — во весь рост: удар, вспышка и круг от цифры. */
static void last_ten(long whole, float part) {
    float color[3], beat = expf(-4 * part);
    memcpy(color, paint(RAINBOW, 0.066f * (float)(whole - 1)), sizeof color);
    for (int y = 0; y < H; y++)
        for (int x = 0; x < W; x++) {
            float dx = (float)(x % (W / 2)) - 7.5f, dy = (float)y - 7.5f, far = hypotf(dx, dy) - 15 * part;
            float ring = expf(-far * far / 2.5f) * (1 - part) * 0.55f + 0.16f * beat;
            for (int c = 0; c < 3; c++) canvas[y][x][c] = color[c] * ring;
        }
    if (whole > 9) put_number(*small, 3, 5, 2, whole, 2, 1, 3);
    else put_sign(broad[whole], 5, 7, 2, 3, 1, 1);
    for (int c = 0; c < 3; c++) color[c] = color[c] * 0.75f + 0.25f;
    show_ink(color, color, 0.55f + 0.45f * beat, 0.2f);
}

/* Ёлка: полуширина по строкам, звезда сверху и огоньки. */
static void fir(float t, float power) {
    static const float spread[H] = {0.6f, 1.6f, 0.6f, 1.6f, 2.6f, 3.6f, 2.6f, 3.6f, 4.6f, 5.6f, 4.6f, 5.6f, 6.6f, 7.6f, 1.6f, 1.6f};
    for (int y = 0; y < H; y++)
        for (int x = 0; x < W; x++) {
            int column = x % (W / 2), lamp = (column * 7 + y * 5) % 9;
            if (fabsf((float)column - 7.5f) >= spread[y]) continue;
            float color[3] = {0.01f, 0.13f + 0.03f * (float)(lamp & 1), 0.02f};
            if (y < 3) color[0] = 1, color[1] = 0.6f, color[2] = 0.08f;
            else if (y > 13) color[0] = 0.12f, color[1] = 0.04f, color[2] = 0.005f;
            else if (!lamp) {
                float blink = 0.3f + 0.7f * powf(0.5f + 0.5f * sinf(2.6f * t + 1.9f * (float)(column + 3 * y)), 2);
                for (int c = 0; c < 3; c++) color[c] = (float[3][3]){{1, 0.03f, 0.01f}, {1, 0.45f, 0.02f}, {0.1f, 0.3f, 1}}[(column + y) % 3][c] * blink;
            }
            float shine = y < 3 ? 0.55f + 0.45f * sinf(4 * t) * sinf(4 * t) : 1;
            for (int c = 0; c < 3; c++) canvas[y][x][c] += (color[c] * shine - canvas[y][x][c]) * power;
        }
}

/* Плавно войти в свою часть круга и выйти: ``from`` и ``to`` — секунды круга. */
static float turn_of(float at, float from, float to) { return clamp((at - from) / 0.6f) * clamp((to - at) / 0.6f); }

/* Наступил: вспышка, салют, а потом по кругу — год, поздравление и ёлка. Салют гремит, пока на лампе не покажут другое. */
static void feast(float t, float since) {
    enum { YEAR_S = 9, LINE_S = 11, FIR_S = 9 };
    static const float gold[3] = {1, 0.45f, 0.05f};
    dim(0.84f);
    if (t >= salute_at) {
        float x = chance() * W, y = between(2, 9);
        burst(x, y, between(9, 14), 26);
        burst(x + W / 2.0f, y, between(9, 14), 26);
        salute_at = t + (since < 12 ? between(0.18f, 0.5f) : between(0.35f, 0.9f));
    }
    fly(t);
    for (int i = 0; i < W * H * 3; i++) (&canvas[0][0][0])[i] = fmaxf((&canvas[0][0][0])[i], 0.9f * expf(-3 * since));
    if (since < 3) return;
    float at = fmodf(since - 3, YEAR_S + LINE_S + FIR_S), power = turn_of(at, 0, YEAR_S);
    if (power > 0 && given > 0) {
        put_number(*broad, 5, 7, 1, given / 100, 2, 2, 0);
        put_number(*broad, 5, 7, 1, given % 100, 2, 2, 9);
        show_ink(gold, gold, power * (0.75f + 0.2f * sinf(5 * t)), 0.1f);
    }
    if (at > YEAR_S && at < YEAR_S + LINE_S) {      /* бежит вокруг лампы: видно отовсюду. Буквы — цветов гирлянды */
        int start = (int)((at - YEAR_S) * (LINE + W) / LINE_S) - W;
        for (int y = 0; y < 7; y++)
            for (int x = 0; x < W; x++)
                ink[y + 4][x] = start + x >= 0 && start + x < LINE && dot(greeting[(start + x) / 6], 5, 7, (start + x) % 6, y);
        show_ink(gold, gold, 1, 0);
        for (int y = 4; y < 11; y++)
            for (int x = 0; x < W; x++)
                if (ink[y][x] > 0)
                    for (int c = 0; c < 3; c++) canvas[y][x][c] = 0.12f + 0.8f * bulbs[(start + x) / 6 % 4][c];
    }
    power = turn_of(at, YEAR_S + LINE_S, YEAR_S + LINE_S + FIR_S);
    if (power > 0) fir(t, power);
}

static void newyear_step(float t) {
    long whole = (long)ceil(left);      /* «1» горит всю последнюю секунду */
    float part = (float)((double)whole - left);
    memset(ink, 0, sizeof ink);
    if (left <= 0) {
        feast(t, (float)-left);
        return;
    }
    memset(canvas, 0, sizeof canvas);
    if (whole <= 10) {
        last_ten(whole, part);
        return;
    }
    snow(t);
    if (whole < 60) {
        last_minute(whole, part);
        return;
    }
    write_time(whole, 1);
    garland(whole, part);
}

/* Песочные часы, по одним на каждую сторону. Полуширина колбы по строкам, сверху вниз; крышка и дно — деревянные. */
static const uint8_t bulb[H] = {0, 5, 5, 5, 4, 3, 2, 1, 1, 2, 3, 4, 5, 5, 5, 0};
enum { CELLS = 50, SAND = 44 };
typedef struct { int x, y; float order; } Cell;
static Cell upper[CELLS], lower[CELLS];

static int by_order(const void *one_of, const void *other) {
    float a = ((const Cell *)one_of)->order, b = ((const Cell *)other)->order;
    return (a > b) - (a < b);
}

/* Наверху песок уходит воронкой, внизу ложится горкой: клетки — в том порядке, в каком пустеют и заполняются. */
static void hourglass_start(void) {
    int above = 0, below = 0;
    for (int y = 1; y < H - 1; y++)
        for (int x = 8 - bulb[y]; x < 8 + bulb[y]; x++) {
            float aside = fabsf((float)x - 7.5f), uneven = between(0, 0.05f);
            if (y < H / 2) upper[above++] = (Cell){x, y, (float)y + 0.40f * aside + uneven};
            else lower[below++] = (Cell){x, y, -(float)y + 0.55f * aside + uneven};
        }
    qsort(upper, CELLS, sizeof *upper, by_order);
    qsort(lower, CELLS, sizeof *lower, by_order);
}

static void grain(int x, int y, const float *color, float power) {
    for (int c = 0; c < 3; c++) canvas[y][x][c] += color[c] * power, canvas[y][x + W / 2][c] += color[c] * power;
}

/* ``share`` — сколько песка ещё наверху. */
static void glass(float t, float share, float power) {
    static const float wood[3] = {0.36f, 0.12f, 0.02f}, edge[3] = {0.10f, 0.20f, 0.32f};
    float high = SAND * share, low_ = SAND - high, top = H - 2;
    for (int y = 0; y < H; y++) {
        if (!bulb[y])
            for (int x = 2; x < 14; x++) grain(x, y, wood, power);
        else grain(7 - bulb[y], y, edge, power), grain(8 + bulb[y], y, edge, power);
    }
    for (int n = 0; n < CELLS; n++) {
        const float *color = rise(FIRE, 0.86f - 0.10f * (1 - share) + 0.10f * (float)((upper[n].x * 5 + upper[n].y * 3) % 4) / 3);
        grain(upper[n].x, upper[n].y, color, 0.62f * power * clamp(high - (float)(CELLS - 1 - n)));
        float full = clamp(low_ - (float)n);
        color = rise(FIRE, 0.80f + 0.10f * (float)((lower[n].x * 5 + lower[n].y * 3) % 4) / 3);
        grain(lower[n].x, lower[n].y, color, 0.62f * power * full);
        if (full > 0.5f && abs(2 * lower[n].x - 15) < 2) top = fminf(top, (float)lower[n].y - 1);
    }
    for (int n = 0; n < 4 && share > 0; n++) {     /* струйка — от горлышка до горки */
        float y = 7 + fmodf(9 * t + 2.3f * (float)n, 9.2f);
        if (y > top + 0.5f) continue;
        for (int side = 0; side < 2; side++) spark((float)(7 + (n & 1) + side * W / 2), y, rise(FIRE, 0.95f), 0.5f * power);
    }
}

/* Время вышло: колокольчик, пока таймер звонит. */
static void ring(float t) {
    static const uint16_t bell[12] = {0x010, 0x038, 0x07C, 0x07C, 0x07C, 0x07C, 0x07C, 0x0FE, 0x1FF, 0x000, 0x000, 0x000};
    static const float gold[3] = {1, 0.40f, 0.03f};
    float beat = expf(-4 * fmodf(t, 1));
    int swing = (int)lroundf(1.4f * sinf((float)TURN * 3 * t) * (0.3f + beat));
    for (int y = 0; y < H; y++)
        for (int x = 0; x < W; x++) {
            const float *color = rise(FIRE, 0.45f);
            float far = hypotf((float)(x % (W / 2)) - 7.5f, (float)y - 7.5f) - 12 * fmodf(t, 1);
            for (int c = 0; c < 3; c++) canvas[y][x][c] = color[c] * (0.55f * expf(-far * far / 3) + 0.10f * beat);
        }
    for (int y = 0; y < 9; y++)
        for (int x = 0; x < 9; x++)
            if (bell[y] >> (8 - x) & 1) ink[y + 2][around(x + 3 + swing * (y < 5 ? 1 : 0), W / 2)] = ink[y + 2][W / 2 + around(x + 3 + swing * (y < 5 ? 1 : 0), W / 2)] = 1;
    ink[12][7 - swing] = ink[12][7 - swing + W / 2] = 1;
    show_ink(gold, gold, 0.6f + 0.4f * beat, 0.15f);
}

/* Таймер: песок и — каждые десять секунд — время цифрами. Без таймера часы просто текут, минуту за минутой. */
static void hourglass_step(float t) {
    float at = fmodf(t, 10), digits = given > 0 ? turn_of(at, 6.5f, 9.7f) : 0, minute = fmodf(t, 60);
    long whole = (long)ceil(left);
    memset(ink, 0, sizeof ink);
    memset(canvas, 0, sizeof canvas);
    if (given <= 0) glass(t, 1 - minute / 59, 1);
    else if (left <= 0) ring(t);
    else if (whole <= 10) last_ten(whole, (float)((double)whole - left));
    else if (whole < 60 && given > 90) last_minute(whole, (float)((double)whole - left));
    else {
        glass(t, clamp((float)(left / given)), 1 - digits);
        if (digits > 0) write_time(whole, digits);
    }
}

/* ------------------------------------------------------------------ картинка танцует */

/* Рисует картинку движок самой лампы (lux.cpp), а пляшет она здесь: на каждую долю приседает и тянется, качается, раз
 * влево, раз вправо, и время в ней бежит вместе с песней, а позади, где темно, — столбики. Ритма не слышно — речь,
 * тишина, — и картинка просто идёт, как шла бы на лампе. */
int lux_load(const char *source);
void lux_draw(float time, float delta, float light[H][W][3]);

enum { MEMORY = 8 * FPS, QUICK = 8, SLOW = 25 };        /* доля длится 0,3–1 с; судим по последним восьми секундам */
static char picture_file[80];
static float bursts_of[MEMORY], felt[BANDS], groove, period, phase, picture_time, own_tone;
static float scene[H][W][3];
static int awake;       /* столько кадров танцору ещё не спать: ритма не слышно — картинку лампа покажет и сама */

/* Повторяются ли всплески через столько кадров: 1 — каждый раз. */
static float again(int lag, float mean, float whole) {
    float same = 0;
    for (int i = lag; i < MEMORY; i++) same += (bursts_of[i] - mean) * (bursts_of[i - lag] - mean);
    return same / whole * MEMORY / (float)(MEMORY - lag);
}

/* Слышен ли ритм, какой длины доля и где мы в ней. Ритм — это когда всплески повторяются и через долю, и через две:
 * середина за минуту у музыки — 0,28–0,81, у речи — 0,13–0,17 (28.12, восемь станций и четыре записи речи). */
static void feel_rhythm(void) {
    static float same[2 * SLOW + 2];
    float burst = 0, mean = 0, whole = 1e-6f, best = 0, liked = 0, most = -1;
    int beat = 0, ago = 0;
    for (int b = 0; b < BANDS; b++) {
        burst += fmaxf(0, bands[b] - felt[b]) * (b < 4 ? 2 : 1);
        felt[b] = bands[b];
    }
    memmove(bursts_of, bursts_of + 1, sizeof bursts_of - sizeof *bursts_of);
    bursts_of[MEMORY - 1] = burst;
    bursts_of[MEMORY - 2] += 0.5f * burst;      /* доля в 12,5 кадра видна и на 12-м, и на 13-м */
    for (int i = 0; i < MEMORY; i++) mean += bursts_of[i] / MEMORY;
    for (int i = 0; i < MEMORY; i++) whole += (bursts_of[i] - mean) * (bursts_of[i] - mean);
    for (int lag = QUICK; lag <= 2 * SLOW + 1; lag++) same[lag] = again(lag, mean, whole);
    for (int lag = QUICK; lag <= SLOW; lag++) {
        float twice = fmaxf(same[2 * lag], fmaxf(same[2 * lag - 1], same[2 * lag + 1])), score = (same[lag] + twice) / 2;
        float usual_one = log2f((float)lag / 13);       /* пляшут охотнее всего под две доли в секунду */
        float like = score * expf(-0.7f * usual_one * usual_one);
        if (fabsf((float)lag - period) < 1.5f) like *= 1.15f;   /* с доли на полдоли и обратно не прыгаем */
        best = fmaxf(best, score);
        if (like > liked) liked = like, beat = lag;
    }
    float wanted = quiet > 1 ? 0 : clamp((best - 0.21f) / 0.12f);
    groove += 0.04f * (wanted - groove);
    if (!beat) return;
    float left = same[beat - (beat > QUICK)], right = same[beat + 1], bend = left - 2 * same[beat] + right;
    float exact = (float)beat + (bend < -1e-6f ? fmaxf(-0.5f, fminf(0.5f, 0.5f * (left - right) / bend)) : 0);
    period = fabsf(exact - period) < 2 ? period + 0.1f * (exact - period) : exact;
    for (int back = 0; back < beat; back++) {   /* сколько кадров назад была последняя доля */
        float sum = 0;
        for (int k = 0; k < 6; k++) {
            int at = MEMORY - 1 - back - (int)lroundf((float)k * period);
            if (at >= 0) sum += bursts_of[at];
        }
        if (sum > most) most = sum, ago = back;
    }
    float off = (float)ago / period - (phase - floorf(phase));
    phase += 1 / period + 0.08f * (off - floorf(off + 0.5f));
}

/* Какого цвета картинка: столбики за ней — другого, чтобы не сливались. */
static float tone_of(float (*light)[W][3]) {
    float x = 0, y = 0;
    for (int i = 0; i < W * H; i++) {
        const float *cell = light[i / W][i % W];
        float most = fmaxf(cell[0], fmaxf(cell[1], cell[2])), least = fminf(cell[0], fminf(cell[1], cell[2]));
        float wide = most - least, hue;
        if (wide < 0.05f) continue;
        hue = most == cell[0] ? (cell[1] - cell[2]) / wide : most == cell[1] ? 2 + (cell[2] - cell[0]) / wide
                                                                            : 4 + (cell[0] - cell[1]) / wide;
        x += wide * cosf(hue * (float)TURN / 6), y += wide * sinf(hue * (float)TURN / 6);
    }
    return atan2f(y, x) / (float)TURN;
}

static int take_picture(const char *path) {
    static char source[1 << 16];
    FILE *file = fopen(path, "rb");
    size_t size = file ? fread(source, 1, sizeof source - 1, file) : 0;
    if (file) fclose(file);
    source[size] = 0;
    return size > 0 && lux_load(source);
}

static void dance_start(void) {
    music_start();
    memset(bursts_of, 0, sizeof bursts_of);
    memset(felt, 0, sizeof felt);
    groove = period = phase = picture_time = 0;
    awake = 0;
    lux_draw(0, 0, scene);
    own_tone = tone_of(scene);
}

static void dance_step(float t) {
    static float lit[H][W], near_by[H][W];
    attend();
    feel_rhythm();
    if (groove > 0.35f && t > 4) awake = 15 * FPS;      /* первые секунды лампе не до чужих кадров: ей дали картинку */
    else awake -= awake > 0;
    float energy = 0, part = phase - floorf(phase), hit = expf(-4 * part);      /* hit — доля началась только что */
    for (int b = 0; b < BANDS / 2; b++) energy += bands[b] / (BANDS / 2);
    float power = groove * (0.55f + 0.45f * clamp(2 * energy));
    float pace = 1 + power * (1.6f * hit + 0.5f * energy - 0.55f), glow = 1 + power * (0.45f * hit - 0.22f);
    float tall = 1 + power * (0.26f * sinf((float)PI * part) - 0.11f), sway = 2.3f * power * cosf((float)PI * phase);
    picture_time += pace / FPS;
    lux_draw(picture_time, pace / FPS, scene);
    memset(canvas, 0, sizeof canvas);
    for (int y = 0; y < H; y++) {
        float up = (float)(H - 1 - y);
        int row = H - 1 - (int)lroundf(up / tall), lean = (int)lroundf(sway * up / (H - 1));
        for (int x = 0; x < W; x++) {
            const float *cell = row >= 0 ? scene[row][around(x - lean, W)] : (float[]){0, 0, 0};
            for (int c = 0; c < 3; c++) canvas[y][x][c] = cell[c] * glow;
            lit[y][x] = clamp(fmaxf(cell[0], fmaxf(cell[1], cell[2])) / 0.12f);
        }
    }
    for (int y = 0; y < H; y++)     /* вплотную к картинке столбиков нет: так видно, где она */
        for (int x = 0; x < W; x++)
            near_by[y][x] = fmaxf(fmaxf(lit[y][x], fmaxf(lit[y][around(x - 1, W)], lit[y][around(x + 1, W)])),
                                  fmaxf(y ? lit[y - 1][x] : 0, y < H - 1 ? lit[y + 1][x] : 0));
    for (int x = 0; x < W; x++) {
        float high = bands[band_of(x)] * H;
        for (int y = 0; y < H; y++) {
            float up = (float)(H - 1 - y), full = clamp(high - up) * (1 - near_by[y][x]) * groove;
            const float *color = paint(RAINBOW, own_tone + 0.45f + 0.015f * up);
            for (int c = 0; c < 3; c++) canvas[y][x][c] += color[c] * full * (0.22f + 0.22f * hit);
        }
    }
}

/* ------------------------------------------------------------------ показ */

static const struct { const char *name; void (*start)(void); void (*step)(float); } fields[] = {
    {"lorenz", lorenz_start, attractor_step},     {"rossler", rossler_start, attractor_step},
    {"thomas", thomas_start, attractor_step},     {"aizawa", aizawa_start, attractor_step},
    {"halvorsen", halvorsen_start, attractor_step}, {"dadras", dadras_start, attractor_step},
    {"mandelbrot", mandelbrot_start, mandelbrot_step}, {"julia", julia_start, julia_step},
    {"coral", coral_start, coral_step},           {"spirals", spirals_start, spirals_step},
    {"pond", pond_start, pond_step},              {"smoke", smoke_start, smoke_step},
    {"life", life_start, life_step},              {"fireflies", fireflies_start, fireflies_step},
    {"flock", flock_start, flock_step},           {"sand", sand_start, sand_step},
    {"nebula", nebula_start, nebula_step},       {"newyear", newyear_start, newyear_step},
    {"hourglass", hourglass_start, hourglass_step},
    {"spectrum", music_start, spectrum_step},  {"waterfall", music_start, waterfall_step},
    {"scope", music_start, scope_step},        {"bursts", bursts_start, bursts_step},
    {"liquid", liquid_start, liquid_step},     {"dance", dance_start, dance_step},
};
enum { FIELDS = sizeof fields / sizeof *fields, HEARING = 6 };     /* столько последних танцуют под звук */

static int shown = -1, melting;
static long frames;
static float before[H][W][3], owed[H][W][3], calm = 1;

static int choose(const char *name, unsigned seed) {
    for (int n = 0; n < FIELDS; n++)
        if (!strcmp(fields[n].name, name)) {
            if (fields[n].step == dance_step && !take_picture(picture_file)) return 0;
            if (shown >= 0) memcpy(before, canvas, sizeof before), melting = FADE;
            shown = n;
            frames = 0;
            luck = seed * 2654435761u | 1;
            for (int i = 0; i < 8; i++) chance();
            memset(canvas, 0, sizeof canvas);
            fields[n].start();
            return 1;
        }
    return 0;
}

/* Следующий кадр. Слишком яркое — тусклее, но того же цвета; чего не хватает до целого числа, помним до следующего
 * кадра: иначе тёмные места пошли бы ступенями. */
static void render(uint8_t *out) {
    static float mixed[H][W][3];
    fields[shown].step((float)frames++ / FPS);
    float share = melting ? (float)melting-- / FADE : 0, total = 0;
    for (int y = 0; y < H; y++)
        for (int x = 0; x < W; x++) {
            float *cell = mixed[y][x], most = 0;
            for (int c = 0; c < 3; c++) {
                float value = canvas[y][x][c];
                cell[c] = isfinite(value) && value > 0 ? value : 0;
                most = fmaxf(most, cell[c]);
            }
            float keep = most > 0.6f ? (1 - 0.4f * expf((0.6f - most) / 0.4f)) / most : 1;
            for (int c = 0; c < 3; c++) {
                cell[c] = cell[c] * keep * (1 - share) + fminf(1, before[y][x][c]) * share;
                total += cell[c];
            }
        }
    float needed = total > LIGHT_MOST * W * H ? LIGHT_MOST * W * H / total : 1;
    calm = needed < calm ? needed : calm + 0.05f * (needed - calm);
    for (int y = 0; y < H; y++)
        for (int x = 0; x < W; x++)
            for (int c = 0; c < 3; c++) {
                float exact = 255 * calm * mixed[y][x][c] + owed[y][x][c];
                int level = exact < 0 ? 0 : exact > 255 ? 255 : (int)exact;
                owed[y][x][c] = clamp(exact - (float)level);
                *out++ = (uint8_t)level;
            }
}

enum { FRAME = W * H * 3 };

#ifndef FIELDS_ONLY_FILES
#include <arpa/inet.h>
#include <netdb.h>
#include <poll.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

enum { PART = 1440, HEAD = 10 };        /* столько байт света в пакете — как у WLED */

static void send_part(int link, const uint8_t *light, int offset, int size, int last) {
    uint8_t packet[HEAD + PART] = {(uint8_t)(0x40 | last), 0, 0x0B, 1, 0, 0, (uint8_t)(offset >> 8), (uint8_t)offset,
                                   (uint8_t)(size >> 8), (uint8_t)size};
    if (size) memcpy(packet + HEAD, light, (size_t)size);
    if (send(link, packet, (size_t)(HEAD + size), 0) < 0) return;       /* лампу унесли — это узнает колонка */
}

static double told_by(clockid_t clock) {
    struct timespec moment;
    clock_gettime(clock, &moment);
    return (double)moment.tv_sec + (double)moment.tv_nsec * 1e-9;
}
static double now(void) { return told_by(CLOCK_MONOTONIC); }

/* Порт занят — светомузыка промолчит, остальное покажем. */
static int open_ear(int port) {
    struct sockaddr_in here = {.sin_family = AF_INET, .sin_port = htons((uint16_t)port), .sin_addr.s_addr = htonl(INADDR_LOOPBACK)};
    int ear = socket(AF_INET, SOCK_DGRAM, 0);
    if (ear >= 0 && bind(ear, (struct sockaddr *)&here, sizeof here)) close(ear), ear = -1;
    return ear;
}

static int perform(const char *host) {
    struct addrinfo wanted = {.ai_family = AF_INET, .ai_socktype = SOCK_DGRAM}, *found = NULL;
    if (getaddrinfo(host, "4048", &wanted, &found) || !found) return 3;
    int link = socket(found->ai_family, found->ai_socktype, 0);
    if (link < 0 || connect(link, found->ai_addr, found->ai_addrlen)) return 3;
    freeaddrinfo(found);
    static uint8_t light[FRAME];
    static int16_t sound[2048];
    char line[120];
    size_t length = 0;
    double due = now(), moment = 0;
    int sent = 0;
    struct pollfd ask[] = {{.fd = 0, .events = POLLIN}, {.fd = open_ear(4049), .events = POLLIN},
                           {.fd = open_ear(4050), .events = POLLIN}};
    for (;;) {
        double idle = shown < 0 ? 1 : due - now();
        int ready = poll(ask, 3, idle > 0 ? (int)(idle * 1000) + 1 : 0);
        for (int ear = 1; ear < 3 && ready > 0; ear++) {
            if (!ask[ear].revents) continue;
            ssize_t size = recv(ask[ear].fd, sound, sizeof sound, MSG_DONTWAIT);
            if (size > 0) listen_to(ear == 1 ? played : room, sound, (int)(size / (ssize_t)sizeof *sound));
        }
        if (ready > 0 && ask[0].revents) {
            char letter;
            if (read(0, &letter, 1) != 1) break;
            if (letter != '\n') {
                if (length < sizeof line - 1) line[length++] = letter;
                continue;
            }
            line[length] = 0;
            length = 0;
            char name[24] = "";
            unsigned seed = 1;
            moment = given = 0;
            sscanf(line, "%23s %u %lf %d", name, &seed, &moment, &given);
            sscanf(line, "%*s %*u %79s", picture_file);
            printf(choose(name, seed) ? "+%s\n" : "?%s\n", name);
            fflush(stdout);
            continue;
        }
        if (shown < 0 || now() < due) continue;
        left = moment - told_by(CLOCK_REALTIME);
        render(light);
        int asleep = fields[shown].step == dance_step && !awake;
        if (asleep && sent) send_part(link, NULL, 0, 0, 1);
        for (int offset = 0; offset < FRAME && !asleep; offset += PART) {
            int size = FRAME - offset < PART ? FRAME - offset : PART;
            send_part(link, light + offset, offset, size, offset + size == FRAME);
        }
        sent = !asleep;
        due = fmax(due + 1.0 / FPS, now() - 0.2);       /* отстали — не догоняем рывком */
    }
    send_part(link, NULL, 0, 0, 1);
    return 0;
}
#else
#include <fcntl.h>
#include <io.h>
static int perform(const char *host) {
    (void)host;
    return 3;
}
#endif

int main(int count, char **words) {
    mix_paints();
    if (count == 2 && strcmp(words[1], "-")) return perform(words[1]);
    if (count == 2) {
        for (int n = 0; n < FIELDS; n++) puts(fields[n].name);
        return 0;
    }
    if (count == 6) snprintf(picture_file, sizeof picture_file, "%s", words[5]);
    if (count < 5 || count > 7 || !choose(words[2], (unsigned)atoi(words[3]))) return 2;
    double ahead_of = count == 7 ? atof(words[5]) : 0;
    if (count == 7) given = atoi(words[6]);
#ifdef FIELDS_ONLY_FILES
    _setmode(0, _O_BINARY);
    _setmode(1, _O_BINARY);
#endif
    static uint8_t light[FRAME];
    static int16_t sound[2 * HOP], one[HOP];
    const int ears = strcmp(words[1], "both") ? 1 : 2;
    for (long more = lround(atof(words[4]) * FPS); more > 0; more--) {
        if (shown >= FIELDS - HEARING) {
            size_t got = fread(sound, sizeof *sound, (size_t)ears * HOP, stdin);
            memset(sound + got, 0, ((size_t)ears * HOP - got) * sizeof *sound);
            for (int ear = 0; ear < ears; ear++) {
                for (int i = 0; i < HOP; i++) one[i] = sound[ears * i + ear];
                listen_to(ear ? room : played, one, HOP);
            }
        }
        left = ahead_of - (double)frames / FPS;
        render(light);
        if (fwrite(light, FRAME, 1, stdout) != 1) return 1;
    }
    return 0;
}
