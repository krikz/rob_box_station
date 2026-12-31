"""Обученная сеть → ``phrases.bin`` для ``phrases_run``: нормировка слита в веса, веса — по восемь бит, у каждого выхода свой
шаг.

    python export.py run1/last.pt phrases.bin"""
import struct
import sys

import numpy as np
import torch

from net import FIRST, KERNELS, REPEATS, SIGNS, STRIDE, WIDTH, Net
from sound import BANDS, FFT, FLOOR, HOP, WINDOW, bank

MAGIC = b"RBXPHRS1"


def main() -> None:
    state = torch.load(sys.argv[1], map_location="cpu", weights_only=True)
    net = Net().eval()
    net.load_state_dict(state["calm"])
    out = bytearray(MAGIC + bytes(4))
    out += struct.pack("<11i", BANDS, FFT, HOP, WINDOW, WIDTH, len(KERNELS), REPEATS, FIRST, STRIDE, SIGNS, net.last.along.kernel_size[0])
    out += struct.pack("<i", net.last.along.dilation[0]) + struct.pack(f"<{len(KERNELS)}i", *KERNELS)
    out += np.float32(FLOOR).tobytes()

    def exact(table) -> None:
        nonlocal out
        out += np.asarray(table.detach() if isinstance(table, torch.Tensor) else table, dtype="<f4").tobytes()

    def packed(weight: torch.Tensor, bias: torch.Tensor) -> None:
        """Веса [выходы, …] → шаг каждого выхода, добавка, байты."""
        nonlocal out
        flat = weight.detach().reshape(len(weight), -1)
        step = flat.abs().amax(1).clamp(min=1e-9) / 127
        exact(step)
        exact(bias)
        out += torch.round(flat / step[:, None]).clamp(-127, 127).to(torch.int8).numpy().tobytes()

    def fused(weight: torch.Tensor, norm: torch.nn.BatchNorm1d) -> tuple:
        """Свёртка без добавки и нормировка за ней → одна свёртка."""
        gain = norm.weight / torch.sqrt(norm.running_var + norm.eps)
        return weight * gain.reshape(-1, *[1] * (weight.ndim - 1)), norm.bias - norm.running_mean * gain

    def layer(one) -> None:
        packed(one.along.weight[:, 0], torch.zeros(WIDTH))
        packed(*fused(one.across.weight[:, :, 0], one.norm))

    exact(bank())
    packed(*fused(net.first.weight, net.first_norm))
    for block in net.blocks:
        for one in block.layers:
            layer(one)
        packed(block.narrow.weight, block.narrow.bias)
        packed(block.wide.weight, block.wide.bias)
    layer(net.last)
    packed(net.signs.weight[:, :, 0], net.signs.bias)
    out[len(MAGIC):len(MAGIC) + 4] = struct.pack("<i", len(out))
    open(sys.argv[2], "wb").write(out)
    print(f"{sys.argv[2]}: {len(out) / 1e6:.2f} МБ, шаг обучения {state['step']}")


if __name__ == "__main__":
    main()
