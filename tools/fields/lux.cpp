/* Картинка на Lux — кадрами: ею fields танцует (dance в fields.c).
 *
 * Движок — самой лампы, строка в строку: исходники её выпуска, номер которого записан в build.sh. Поэтому картинка,
 * которую показывает лампа, и та, что пляшет, — одна и та же. */
#include <string>
#include <utility>
#include <vector>

#include "FrameBuffer.h"
#include "MatrixLayout.h"
#include "live/dsl/Parser.h"
#include "live/runtime/Compiler.h"
#include "live/runtime/Executor.h"

using namespace lamp;

static const MatrixLayout layout;
static FrameBuffer board(layout);
static live::runtime::CompiledProgram program;
static live::runtime::Executor executor;

extern "C" int lux_load(const char *source) {
    std::vector<live::Diagnostic> faults;
    live::dsl::Program parsed;
    live::runtime::CompiledProgram compiled;
    if (!live::dsl::parseProgram(source, parsed, faults) || !live::runtime::Compiler().compile(parsed, compiled, faults))
        return 0;
    program = std::move(compiled);
    board.clear();
    return 1;
}

extern "C" void lux_draw(float time, float delta, float light[16][32][3]) {
    live::runtime::ExecutionContext context;
    context.timeSeconds = time;
    context.deltaSeconds = delta;
    executor.render(program, context, board);
    for (int y = 0; y < 16; y++)
        for (int x = 0; x < 32; x++) {
            const Rgb cell = board.getPixel(static_cast<int16_t>(y), static_cast<int16_t>(x));
            light[y][x][0] = static_cast<float>(cell.r) / 255;
            light[y][x][1] = static_cast<float>(cell.g) / 255;
            light[y][x][2] = static_cast<float>(cell.b) / 255;
        }
}
