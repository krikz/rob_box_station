/* hearing — заводской слух колонки: то, чем слушала Алиса, теперь слушает наш хост.
 *
 *   arecord -D multi_capture -f S16_LE -r 48000 -c 6 -t raw | hearing  →  s16le 16 кГц, три канала вперемешку
 *   hearing words  < три канала  →  строка на услышанное слово: «стоп», «хватит», «громче», «тише»…
 *   hearing check  →  код 0, если на этой прошивке всё это есть и работает
 *
 * На входе: 0–3 — микрофоны, 4–5 — то, что играет динамик. На выходе: обработанный (эхо вычтено, человек выбран по
 * направлению, шум тише), «без шума» (вычтено и то, что звучало последние секунды: телевизор, музыка) и сырой. То, что
 * играет динамик, уходит ещё и светомузыке (tools/fields): 16 кГц моно, пакетами на эту же машину.
 *
 * Всё считает библиотека прошивки libyandex_evil.so; здесь только вызовы. К себе мы её не кладём и никуда не выносим:
 * нет её на этой колонке — программа кончается с кодом 2, и хост слушает по-старому. Как к ней обратиться, узнали из
 * YaJarvis (station/jarvis_vqe.c и spotcmd.c, MIT, Copyright (c) 2026 newfpv). Сборка — build.sh.
 */
#include <arpa/inet.h>
#include <dlfcn.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>

#define FIRMWARE "/system/vendor/quasar/"
#define LIBS FIRMWARE "libs/"
/* Настройка обработки под эту колонку: так её зовёт прошивка (quasar.cfg, audiod.audioDevice.vqe) */
#define PRESET "yandexmicro"

enum { MICS = 4, PLAYED = 2, INPUTS = MICS + PLAYED, OUTPUTS = 3 };
enum { CLEAN = 6, CALM = 8, RAW = 2 };      /* виды выходов библиотеки */
enum { MOST = 4096, STEP = 160, TRACKS = 16 };

typedef void *Thing;

static void *lib;

static int missing(const char *what) {
    fprintf(stderr, "hearing: %s\n", what);
    return 2;
}

/* Ошибка библиотеки — словами; NULL — ошибки нет */
static int refused(const char *what, Thing error, const char *(*words)(Thing)) {
    if (!error) return 0;
    fprintf(stderr, "hearing: %s: %s\n", what, words ? words(error) : "отказ");
    return 1;
}

static int open_firmware(void) {
    /* свои зависимости библиотека рядом с собой не ищет */
    dlopen(LIBS "libiconv.so", RTLD_NOW | RTLD_GLOBAL);
    dlopen(LIBS "libtflite.so", RTLD_NOW | RTLD_GLOBAL);
    lib = dlopen(LIBS "libyandex_evil.so", RTLD_NOW | RTLD_GLOBAL);
    return lib ? 0 : missing(dlerror());
}

#define NEED(function, name) \
    *(void **)&function = dlsym(lib, name); \
    if (!function) return missing(name)

/* ------------------------------------------------------------------ звук */

static Thing (*process)(Thing, const float *, size_t, const float *, size_t);
static Thing (*output)(Thing, unsigned, unsigned, const float **, size_t *);
static const char *(*vqe_words)(Thing);
static Thing vqe;
static unsigned chunk;

static int open_vqe(void) {
    Thing (*preset)(const char *, Thing *), (*create)(Thing, const char *, size_t, const void *, Thing *);
    uint32_t (*mics)(Thing), (*rate)(Thing);
    int32_t (*played)(Thing), (*size)(Thing);
    NEED(preset, "YandexVqeC_Config_CreateFromPreset");
    NEED(mics, "YandexVqeC_Config_GetMicsCount");
    NEED(played, "YandexVqeC_Config_GetSpeakersCount");
    NEED(rate, "YandexVqeC_Config_GetInputSamplingRate");
    NEED(size, "YandexVqeC_Config_GetInputChunkSize");
    NEED(create, "YandexVqeC_Create");
    NEED(process, "YandexVqeC_Process");
    NEED(output, "YandexVqeC_GetOutputChannelData");
    *(void **)&vqe_words = dlsym(lib, "YandexVqeC_Error_GetMessage");
    Thing config = NULL;
    if (refused("настройка " PRESET, preset(PRESET, &config), vqe_words) || !config) return 2;
    chunk = size(config);
    if (mics(config) != MICS || played(config) != PLAYED || rate(config) != 48000 || !chunk || chunk > MOST)
        return missing("у этой колонки другие микрофоны");
    return refused("обработка", create(config, FIRMWARE "vqe_models", 0, NULL, &vqe), vqe_words) || !vqe ? 2 : 0;
}

/* Кусок звука: шесть каналов 48 кГц → три канала 16 кГц. Сколько отсчётов вышло; меньше нуля — сбой */
static int hear(const int16_t *in, int16_t *out) {
    static float mic[MOST * MICS], played[MOST * PLAYED];
    static const unsigned kinds[OUTPUTS] = {CLEAN, CALM, RAW};
    for (unsigned i = 0; i < chunk; i++) {
        for (int c = 0; c < MICS; c++) mic[i * MICS + c] = in[i * INPUTS + c] / 32768.0f;
        for (int c = 0; c < PLAYED; c++) played[i * PLAYED + c] = in[i * INPUTS + MICS + c] / 32768.0f;
    }
    if (refused("обработка", process(vqe, mic, chunk * MICS, played, chunk * PLAYED), vqe_words)) return -1;
    size_t made = 0;
    for (int k = 0; k < OUTPUTS; k++) {
        const float *sound = NULL;
        size_t count = 0;
        if (refused("выход", output(vqe, kinds[k], 0, &sound, &count), vqe_words) || !sound || count > chunk) return -1;
        if (k && count != made) return -1;
        made = count;
        for (size_t i = 0; i < count; i++) {
            float value = sound[i] * 32768.0f;
            out[i * OUTPUTS + k] = value > 32767 ? 32767 : value < -32768 ? -32768 : (int16_t)value;
        }
    }
    return (int)made;
}

/* Никто не танцует — пакет пропадёт, и ладно: микрофон из-за этого не ждёт и не падает. */
static void tell_dancer(const int16_t *in) {
    static int link = -1;
    static int16_t sound[MOST / 3];
    if (link == -1) {
        struct sockaddr_in to = {.sin_family = AF_INET, .sin_port = htons(4049), .sin_addr.s_addr = htonl(INADDR_LOOPBACK)};
        link = socket(AF_INET, SOCK_DGRAM, 0);
        if (link < 0 || connect(link, (struct sockaddr *)&to, sizeof to)) link = -2;
    }
    if (link < 0) return;
    unsigned made = chunk / 3;
    for (unsigned i = 0; i < made; i++) {
        int sum = 0;
        for (int k = 0; k < 3; k++)
            for (int c = 0; c < PLAYED; c++) sum += in[(3 * i + k) * INPUTS + MICS + c];
        sound[i] = (int16_t)(sum / (3 * PLAYED));
    }
    if (send(link, sound, made * sizeof *sound, MSG_DONTWAIT) < 0) return;
}

static int listen_on(void) {
    static int16_t in[MOST * INPUTS], out[MOST * OUTPUTS];
    while (fread(in, sizeof *in * INPUTS, chunk, stdin) == chunk) {
        tell_dancer(in);
        int made = hear(in, out);
        if (made < 0) return 3;
        if (fwrite(out, sizeof *out * OUTPUTS, made, stdout) != (size_t)made || fflush(stdout)) return 1;
    }
    return 0;
}

static int check(void) {
    static int16_t silence[MOST * INPUTS], out[MOST * OUTPUTS];
    return hear(silence, out) > 0 ? 0 : 3;
}

/* ------------------------------------------------------------------ слова */

static int spot(void) {
    Thing (*read_model)(const char *, Thing *), (*create)(Thing, int, int, const int *, bool, Thing *);
    long (*wants)(Thing, long, Thing *);
    void (*submit)(Thing, const void *, size_t, Thing *);
    int (*next)(Thing, Thing *);
    const char *(*phrase)(Thing, Thing *), *(*words)(Thing);
    NEED(read_model, "spotter_conf_read");
    NEED(wants, "spotter_conf_get_required_channel_count");
    NEED(create, "spotter_create_multichannel");
    NEED(submit, "spotter_submit_raw_data");
    NEED(next, "spotter_get_next_event");
    NEED(phrase, "spotter_get_current_phrase");
    *(void **)&words = dlsym(lib, "spotter_error_get_message");
    Thing error = NULL, model = read_model(FIRMWARE "spotter_models/command", &error);
    if (refused("модель слов", error, words) || !model) return 2;
    /* модель сама говорит, каналы какого вида ей нужны: 3 — без шума, 4 — сырой, остальные — обработанный */
    int kinds[TRACKS], from[TRACKS], tracks = 0;
    for (int kind = 0; kind < 6; kind++) {
        error = NULL;
        long count = wants(model, kind, &error);
        for (long i = 0; !error && i < count && tracks < TRACKS; i++) {
            from[tracks] = kind == 3 ? 1 : kind == 4 ? 2 : 0;
            kinds[tracks++] = kind;
        }
    }
    if (!tracks) kinds[tracks++] = from[0] = 0;
    error = NULL;
    Thing spotter = create(model, 16000, tracks, kinds, false, &error);
    if (refused("слова", error, words) || !spotter) return 2;
    int16_t in[STEP * OUTPUTS], out[STEP * TRACKS];
    size_t got;
    while ((got = fread(in, sizeof *in * OUTPUTS, STEP, stdin)) > 0) {
        for (size_t i = 0; i < got; i++)
            for (int c = 0; c < tracks; c++) out[i * tracks + c] = in[i * OUTPUTS + from[c]];
        error = NULL;
        submit(spotter, out, got * tracks * sizeof *out, &error);
        if (refused("звук", error, words)) return 3;
        for (;;) {
            error = NULL;
            int event = next(spotter, &error);
            if (error || event <= 0 || event > 9 || event == 4 || event == 7 || event == 9) break;
            const char *said = event == 2 || event == 5 ? phrase(spotter, &error) : NULL;
            if (said && (printf("%s\n", said) < 0 || fflush(stdout))) return 1;
        }
    }
    return 0;
}

int main(int count, char **words) {
    const char *task = count > 1 ? words[1] : "";
    if (open_firmware()) return 2;
    if (!strcmp(task, "words")) return spot();
    if (open_vqe()) return 2;
    return strcmp(task, "check") ? listen_on() : check();
}
