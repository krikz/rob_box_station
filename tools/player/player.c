/* player — поток из интернета в звук: радио, подкаст, книга.
 *
 *   player < поток  →  записи по 0,1 с: 8 байт — сколько байт потока уже прочитано, 9600 — звук 48 кГц, моно, s16le
 *
 * По месту в потоке хост потом продолжает с того же слова. Громкость у передач разная: радио почти вплотную к пределу,
 * книга, начитанная дома, вчетверо тише речи колонки. Программа ведёт её ровно — к LEVEL, медленно: пауза между фразами
 * шума не поднимет, а музыка не «дышит».
 *
 * MP3 — это все подкасты и книги и две трети радиостанций мира; его разбирает minimp3 (CC0,
 * https://github.com/lieff/minimp3). Остальное — AAC, Ogg, Opus, FLAC и куски HLS — libavformat и libavcodec (FFmpeg,
 * LGPL 2.1+, https://ffmpeg.org), собранные только с этими разборщиками. Сборка — build.sh.
 *
 * Коды: 0 — поток кончился, 3 — звука в нём нет.
 */
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#include <libavcodec/avcodec.h>
#include <libavformat/avformat.h>
#include <libavutil/mem.h>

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

static uint8_t stream[ROOM]; /* прочитано, но ещё не разобрано */
static size_t have;
static int over;

static void fill(size_t enough) {
    while (!over && have < enough) {
        ssize_t got = read(STDIN_FILENO, stream + have, ROOM - have);
        if (got <= 0) over = 1;
        else have += (size_t)got;
    }
}

static void drop(size_t count) {
    count = count < have ? count : have;
    memmove(stream, stream + count, have -= count);
    passed += count;
}

/* Метка ID3 в начале: в ней бывает обложка на сотни килобайт, а в обложке — байты, похожие на начало кадра */
static void skip_tag(void) {
    for (fill(ENOUGH); have > 10 && !memcmp(stream, "ID3", 3); fill(ENOUGH)) {
        size_t left = 10 + ((size_t)(stream[6] & 127) << 21 | (size_t)(stream[7] & 127) << 14 |
                            (size_t)(stream[8] & 127) << 7 | (size_t)(stream[9] & 127));
        while (left && have) {
            size_t away = left < have ? left : have;
            drop(away), left -= away;
            fill(1);
        }
    }
}

/* Длина кадра ADTS, если он начинается здесь; иначе 0. От MP3 его отличают два нуля на месте слоя */
static size_t adts(size_t at) {
    const uint8_t *p = stream + at;
    if (at + 7 > have || p[0] != 0xFF || (p[1] & 0xF6) != 0xF0 || (p[2] >> 2 & 15) > 12) return 0;
    size_t length = (size_t)(p[3] & 3) << 11 | (size_t)p[4] << 3 | p[5] >> 5;
    return length > 7 ? length : 0;
}

/* Чем это разбирать: имя разборщика libavformat, NULL — это MP3. Эфир начинается с любого места, поэтому AAC ищем по
 * трём кадрам подряд */
static const char *kind(void) {
    static const char boxes[][5] = {"ftyp", "styp", "moov", "moof", "sidx"};
    if (have > 8 && !memcmp(stream, "OggS", 4)) return "ogg";
    if (have > 8 && !memcmp(stream, "fLaC", 4)) return "flac";
    for (size_t i = 0; have > 8 && i < sizeof boxes / sizeof *boxes; i++)
        if (!memcmp(stream + 4, boxes[i], 4)) return "mov,mp4,m4a,3gp,3g2,mj2";
    for (size_t at = 0; at < 188 && at + 377 < have; at++)
        if (stream[at] == 0x47 && stream[at + 188] == 0x47 && stream[at + 376] == 0x47) return "mpegts";
    for (size_t at = 0; at + 7 < have; at++) {
        size_t one = adts(at), two = one ? adts(at + one) : 0;
        if (two && adts(at + one + two)) return "aac";
    }
    return NULL;
}

/* Кадр разобран: частота и отсчёты вперемешку по каналам */
static int play(const float *sound, int count, int channels, int hz) {
    if (hz != from) tune(hz);
    for (int i = 0; i < count; i++) {
        float value = 0;
        for (int c = 0; c < channels && c < 2; c++) value += sound[i * channels + c];
        if (!hear(channels > 1 ? value / 2 : value)) return 0;
    }
    return 1;
}

static int play_mp3(void) {
    static float pcm[MINIMP3_MAX_SAMPLES_PER_FRAME];
    static mp3dec_t decoder;
    int any = 0;
    mp3dec_init(&decoder);
    for (fill(ENOUGH); have; fill(ENOUGH)) {
        mp3dec_frame_info_t info = {0};
        int count = mp3dec_decode_frame(&decoder, stream, (int)have, pcm, &info);
        drop(info.frame_bytes ? (size_t)info.frame_bytes : over ? have : have / 2);
        if (!count || info.hz < 8000) continue;
        any = 1;
        if (!play(pcm, count, info.channels, info.hz)) return -1;
    }
    return any;
}

/* ------------------------------------------------------------------ всё, что не MP3: libav */

static int feed(void *nobody, uint8_t *to, int room) {
    (void)nobody;
    fill(1);
    size_t part = have < (size_t)room ? have : (size_t)room;
    if (!part) return AVERROR_EOF;
    memcpy(to, stream, part);
    drop(part);
    return (int)part;
}

/* Кадр libav → отсчёты вперемешку; вид, которого не бывает у этих разборщиков, — тишина не нужна, кадр пропускаем */
static int play_frame(const AVFrame *frame) {
    static float mixed[2 * 8192];
    const int channels = frame->ch_layout.nb_channels, two = channels > 1 ? 2 : 1;
    const enum AVSampleFormat format = frame->format;
    const int flat = !av_sample_fmt_is_planar(format), wide = flat ? channels : 1;
    if (frame->sample_rate < 8000 || channels < 1) return 1;
    for (int from_i = 0; from_i < frame->nb_samples; from_i += 8192) {
        int count = frame->nb_samples - from_i < 8192 ? frame->nb_samples - from_i : 8192;
        for (int c = 0; c < two; c++) {
            const uint8_t *data = frame->extended_data[flat ? 0 : c];
            for (int i = 0; i < count; i++) {
                int at = (from_i + i) * wide + (flat ? c : 0);
                float value;
                switch (av_get_packed_sample_fmt(format)) {
                    case AV_SAMPLE_FMT_FLT: value = ((const float *)data)[at]; break;
                    case AV_SAMPLE_FMT_S16: value = ((const int16_t *)data)[at] / 32768.0f; break;
                    case AV_SAMPLE_FMT_S32: value = (float)((const int32_t *)data)[at] / 2147483648.0f; break;
                    default: return 1;
                }
                mixed[two * i + c] = value;
            }
        }
        if (!play(mixed, count, two, frame->sample_rate)) return 0;
    }
    return 1;
}

static AVCodecContext *decoder_for(const AVStream *track) {
    const AVCodec *codec = avcodec_find_decoder(track->codecpar->codec_id);
    AVCodecContext *decoder = codec ? avcodec_alloc_context3(codec) : NULL;
    if (decoder && (avcodec_parameters_to_context(decoder, track->codecpar) < 0 ||
                    avcodec_open2(decoder, codec, NULL) < 0))
        avcodec_free_context(&decoder);
    return decoder;
}

static int play_other(const char *format) {
    enum { AHEAD = 256 * 1024 }; /* разборщик TS возвращается к началу: оно должно быть ещё в памяти */
    AVFormatContext *input = avformat_alloc_context();
    AVPacket *packet = av_packet_alloc();
    AVFrame *frame = av_frame_alloc();
    AVCodecContext *decoder = NULL;
    int any = 0, track = -1, silent = 0, broken = 0;
    av_log_set_level(AV_LOG_QUIET);
    input->pb = avio_alloc_context(av_malloc(AHEAD), AHEAD, 0, NULL, feed, NULL, NULL);
    input->pb->seekable = 0;
    input->probesize = 64 * 1024;
    input->flags |= AVFMT_FLAG_NOBUFFER;
    if (avformat_open_input(&input, "", av_find_input_format(format), NULL) < 0) return 0;
    while (broken < 100) {
        int got = av_read_frame(input, packet);
        if (got < 0 && (got == AVERROR_EOF || input->pb->eof_reached)) break;
        if (got < 0) {
            broken++;
            continue;
        }
        const AVStream *now = input->streams[packet->stream_index];
        if (now->codecpar->codec_type == AVMEDIA_TYPE_AUDIO) {
            /* дорожек бывает несколько, и с новой песней иногда приходит новая: слушаем первую, пока не замолчит */
            silent = packet->stream_index == track ? 0 : silent + 1;
            if (!decoder || silent > 50) {
                avcodec_free_context(&decoder);
                decoder = decoder_for(now);
                track = packet->stream_index, silent = 0;
            }
            if (decoder && packet->stream_index == track && avcodec_send_packet(decoder, packet) >= 0) {
                while (avcodec_receive_frame(decoder, frame) >= 0) {
                    any = 1, broken = 0;
                    if (!play_frame(frame)) return -1;
                }
            }
        }
        av_packet_unref(packet);
    }
    return any;
}

int main(void) {
    skip_tag();
    const char *format = kind();
    int any = format ? play_other(format) : play_mp3();
    if (any < 0) return 1;
    while (filled)
        if (!put(0)) return 1;
    return waiting && !send_ready(1) ? 1 : any ? 0 : 3;
}
