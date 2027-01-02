/* voice — голосовые сообщения Telegram (Ogg Opus) и речь из облака (MP3): из сжатого вида в звук, а сообщения и обратно.
 *
 *   voice open < сообщение > звук      s16le, 24 кГц, моно — так звук играет колонка
 *   voice pack [бит/с] < звук > сообщение    звук — s16le, 16 кГц, моно: так пишет микрофон
 *   voice speech < MP3 > звук          4 байта — частота, дальше s16le, моно. Поток: кадр дошёл — кадр звучит
 *
 * Сжимает и разжимает libopus, а Ogg — страницы, на которых лежат пакеты, — разбирается и складывается здесь. MP3 разбирает
 * minimp3 (CC0, https://github.com/lieff/minimp3). Не вышло — строка в stderr и код 1. Сообщение или речь оборваны на
 * середине — звучит то, что дошло. Сборка — build.sh.
 */
#include <opus.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define MINIMP3_IMPLEMENTATION
#define MINIMP3_ONLY_MP3
#include "minimp3.h"

enum { OPEN_RATE = 24000, PACK_RATE = 16000, CLOCK = 48000 };  /* время в Ogg считают в сорока восьми тысячах */
enum { MOST = 16 << 20 };                  /* столько байт прочтём самое большее: восемь минут речи без сжатия */
enum { FRAME = PACK_RATE / 50, BITRATE = 32000 };              /* пакет — двадцать миллисекунд */
enum { PAGE_PACKETS = 50, PACKET_MOST = 1000, HEAD = 27 };     /* страница — секунда; пакет — не больше четырёх «255» */

static int fail(const char *what) {
    fprintf(stderr, "voice: %s\n", what);
    return 1;
}

static uint8_t *read_all(size_t *size) {
    uint8_t *raw = malloc(MOST);
    *size = raw ? fread(raw, 1, MOST, stdin) : 0;
    return raw;
}

static uint64_t number_at(const uint8_t *from, int bytes) {
    uint64_t value = 0;
    while (bytes--) value = value << 8 | from[bytes];
    return value;
}

static void put_number(uint8_t *to, uint64_t value, int bytes) {
    for (int i = 0; i < bytes; i++) to[i] = (uint8_t)(value >> 8 * i);
}

/* ------------------------------------------------------------------ сообщение → звук */

static OpusDecoder *decoder;
static int64_t skip, played, end = INT64_MAX;                  /* сколько пропустить, сыграно и где кончается звук */

/* Пакет целиком: первый — заголовок, второй — подписи, дальше звук. */
static int take(int number, const uint8_t *packet, size_t size) {
    static opus_int16 sound[OPEN_RATE * 120 / 1000];
    if (number == 0) {
        int error;
        if (size < 19 || memcmp(packet, "OpusHead", 8)) return fail("в Ogg лежит не Opus");
        skip = (int64_t)number_at(packet + 10, 2) * OPEN_RATE / CLOCK;
        decoder = opus_decoder_create(OPEN_RATE, 1, &error);
        if (!decoder) return fail(opus_strerror(error));
        opus_decoder_ctl(decoder, OPUS_SET_GAIN((int16_t)number_at(packet + 16, 2)));
    } else if (number > 1 && size) {
        int count = opus_decode(decoder, packet, (opus_int32)size, sound, sizeof sound / sizeof *sound, 0);
        int from = 0;
        if (count < 0) return 0;                               /* битый пакет — двадцать миллисекунд тишины не беда */
        if (skip) {
            from = skip < count ? (int)skip : count;
            skip -= from;
        }
        if (played + count - from > end) count = (int)(end - played) + from;
        if (count > from) played += (int64_t)fwrite(sound + from, sizeof *sound, (size_t)(count - from), stdout);
    }
    return 0;
}

static int open_message(const uint8_t *raw, size_t size) {
    uint8_t *packet = malloc(size + 1);
    size_t have = 0;
    int number = 0;
    int64_t lead = 0;
    if (!packet || size < HEAD || memcmp(raw, "OggS", 4)) return fail("это не Ogg");
    for (const uint8_t *page = raw, *stop = raw + size; stop - page >= HEAD && !memcmp(page, "OggS", 4);) {
        int laces = page[26];
        const uint8_t *body = page + HEAD + laces;
        if (body > stop) break;
        if (page[5] & 4) end = ((int64_t)number_at(page + 6, 8) - lead) * OPEN_RATE / CLOCK;  /* последняя */
        for (int i = 0; i < laces; i++) {
            size_t piece = page[HEAD + i];
            if (piece > (size_t)(stop - body)) return number > 2 ? 0 : fail("сообщение пустое");
            memcpy(packet + have, body, piece);
            have += piece;
            body += piece;
            if (piece == 255) continue;                        /* пакет продолжится */
            if (number == 0 && have >= 19) lead = (int64_t)number_at(packet + 10, 2);
            if (take(number++, packet, have)) return 1;
            have = 0;
        }
        page = body;
    }
    return number > 2 ? 0 : fail("сообщение пустое");
}

/* ------------------------------------------------------------------ звук → сообщение */

static uint8_t page[HEAD + 255 + PAGE_PACKETS * PACKET_MOST], laces[255];
static int laced, filled, pages;
static uint8_t body[PAGE_PACKETS * PACKET_MOST];

static void add_packet(const uint8_t *packet, int size) {
    memcpy(body + filled, packet, (size_t)size);
    filled += size;
    for (; size >= 255; size -= 255) laces[laced++] = 255;
    laces[laced++] = (uint8_t)size;
}

static void put_page(int flags, int64_t clock) {
    uint32_t sum = 0;
    int size = HEAD + laced + filled;
    memcpy(page, "OggS", 4);
    page[4] = 0;
    page[5] = (uint8_t)flags;
    put_number(page + 6, (uint64_t)clock, 8);
    put_number(page + 14, 1, 4);
    put_number(page + 18, (uint64_t)pages++, 4);
    put_number(page + 22, 0, 4);
    page[26] = (uint8_t)laced;
    memcpy(page + HEAD, laces, (size_t)laced);
    memcpy(page + HEAD + laced, body, (size_t)filled);
    for (int i = 0; i < size; i++) {
        sum ^= (uint32_t)page[i] << 24;
        for (int bit = 0; bit < 8; bit++) sum = sum << 1 ^ (sum >> 31 ? 0x04c11db7u : 0);
    }
    put_number(page + 22, sum, 4);
    fwrite(page, 1, (size_t)size, stdout);
    laced = filled = 0;
}

static int pack_message(const uint8_t *raw, size_t size, int bitrate) {
    static const char maker[] = "rob_box_station";
    uint8_t head[19] = "OpusHead", tags[8 + 4 + sizeof maker - 1 + 4] = "OpusTags", packet[PACKET_MOST];
    opus_int16 frame[FRAME];
    int64_t samples = (int64_t)size / 2, whole;
    opus_int32 delay = 0;
    int error;
    OpusEncoder *encoder = opus_encoder_create(PACK_RATE, 1, OPUS_APPLICATION_VOIP, &error);
    if (!encoder) return fail(opus_strerror(error));
    if (!samples) return fail("звука нет");
    opus_encoder_ctl(encoder, OPUS_SET_BITRATE(bitrate));
    opus_encoder_ctl(encoder, OPUS_SET_SIGNAL(OPUS_SIGNAL_VOICE));
    opus_encoder_ctl(encoder, OPUS_GET_LOOKAHEAD(&delay));

    head[8] = head[9] = 1;                                     /* версия и число каналов */
    put_number(head + 10, (uint64_t)delay * (CLOCK / PACK_RATE), 2);
    put_number(head + 12, PACK_RATE, 4);
    put_number(head + 16, 0, 3);
    add_packet(head, sizeof head);
    put_page(2, 0);
    put_number(tags + 8, sizeof maker - 1, 4);
    memcpy(tags + 12, maker, sizeof maker - 1);
    put_number(tags + 12 + sizeof maker - 1, 0, 4);
    add_packet(tags, sizeof tags);
    put_page(0, 0);

    whole = (samples + delay + FRAME - 1) / FRAME;             /* хвост кодировщик отдаёт с опозданием */
    for (int64_t at = 0; at < whole; at++) {
        for (int i = 0; i < FRAME; i++) {
            int64_t spot = at * FRAME + i;
            frame[i] = spot < samples ? (opus_int16)number_at(raw + spot * 2, 2) : 0;
        }
        int got = opus_encode(encoder, frame, FRAME, packet, sizeof packet);
        if (got < 0) return fail(opus_strerror(got));
        add_packet(packet, got);
        if (at + 1 == whole) put_page(4, (samples + delay) * (CLOCK / PACK_RATE));
        else if ((at + 1) % PAGE_PACKETS == 0) put_page(0, (at + 1) * FRAME * (CLOCK / PACK_RATE));
    }
    return 0;
}

/* ------------------------------------------------------------------ речь из облака → звук */

enum { ROOM = 32 * 1024, TAG = 10 };                           /* прочитано, но не разобрано; заголовок метки ID3 */

static size_t frame_at(const uint8_t *from) {
    return hdr_valid(from) ? (size_t)(hdr_frame_bytes(from, 0) + hdr_padding(from)) : 0;
}

/* Кадр MP3 → отсчёты, каналы — в один. Перед первым звуком — частота: её назначает облако. */
static int say(mp3dec_t *mp3, const uint8_t *frame, size_t size) {
    static mp3d_sample_t sound[MINIMP3_MAX_SAMPLES_PER_FRAME];
    static int rate;
    mp3dec_frame_info_t about = {0};
    int count = mp3dec_decode_frame(mp3, frame, (int)size, sound, &about);
    if (!count) return rate;                                   /* кадру не хватило предыдущих — так бывает в начале */
    if (!rate) {
        uint8_t head[4];
        put_number(head, (uint64_t)(rate = about.hz), 4);
        fwrite(head, 1, sizeof head, stdout);
    }
    if (about.channels == 2)
        for (int i = 0; i < count; i++) sound[i] = (mp3d_sample_t)((sound[2 * i] + sound[2 * i + 1]) / 2);
    fwrite(sound, sizeof *sound, (size_t)count, stdout);
    return rate;
}

/* Облако шлёт метку ID3, а за ней кадры подряд. Кадр разбираем, как только он здесь весь: следующего можно ждать секунду. */
static int unpack_speech(void) {
    static uint8_t stream[ROOM];
    static char heard[2 * ROOM];                               /* наружу — по разу на кусок из сети, а не на каждый кадр */
    static mp3dec_t mp3;
    size_t have = 0, past = 0;                                 /* past — сколько ещё пройти мимо: это метка */
    ssize_t got;
    int rate = 0;
    setvbuf(stdout, heard, _IOFBF, sizeof heard);
    mp3dec_init(&mp3);
    while ((got = read(STDIN_FILENO, stream + have, ROOM - have)) > 0) {
        size_t at = 0, size;
        have += (size_t)got;
        for (;; at += size) {
            size_t left = have - at;
            if (past) {
                size = past < left ? past : left;
                past -= size;
                if (size) continue;
            }
            if (left < TAG) break;
            if (!memcmp(stream + at, "ID3", 3)) {
                const uint8_t *tag = stream + at;
                past = TAG + ((size_t)(tag[6] & 127) << 21 | (size_t)(tag[7] & 127) << 14 | (size_t)(tag[8] & 127) << 7 |
                              (size_t)(tag[9] & 127));
                size = 0;
                continue;
            }
            size = frame_at(stream + at);
            if (size > left) break;                            /* остальное ещё в пути */
            if (size) rate = say(&mp3, stream + at, size);
            else size = 1;                                     /* не кадр: ищем его дальше */
        }
        memmove(stream, stream + at, have -= at);
        if (fflush(stdout)) return 1;                          /* слушать перестали */
    }
    return rate ? 0 : fail("в потоке нет речи");
}

int main(int count, char **words) {
    size_t size;
    int broken, packs = count > 1 && !strcmp(words[1], "pack");
    uint8_t *raw;
    if (count == 2 && !strcmp(words[1], "speech")) return unpack_speech();
    if (count != 2 + (packs && count == 3) || (strcmp(words[1], "open") && !packs))
        return fail("voice open | pack [бит/с] | speech, звук — через stdin и stdout");
    raw = read_all(&size);
    if (!raw) return fail("нет памяти");
    broken = packs ? pack_message(raw, size, count > 2 ? atoi(words[2]) : BITRATE) : open_message(raw, size);
    return broken || fflush(stdout) ? 1 : 0;
}
