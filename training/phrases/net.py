"""Сеть «звук → буквы»: свёртки по времени, раздельные по полосам, и взгляд на всю фразу разом (как Citrinet, но мала).

Фраза к разбору уже записана целиком, поэтому свёртки смотрят в обе стороны."""
import torch
import torch.nn as nn

from letters import LETTERS
from sound import BANDS

WIDTH, KERNELS, REPEATS, STRIDE, FIRST = 256, (11, 13, 15, 17, 19, 21, 25, 29), 3, 3, 11
SIGNS = len(LETTERS) + 1


def masked(x: torch.Tensor, frames: torch.Tensor) -> torch.Tensor:
    return x * (torch.arange(x.shape[2], device=x.device)[None] < frames[:, None])[:, None]


class Layer(nn.Module):
    """Вдоль времени — каждая полоса своей свёрткой, потом полосы — между собой."""

    def __init__(self, width: int, kernel: int, dilation: int = 1) -> None:
        super().__init__()
        self.along = nn.Conv1d(width, width, kernel, padding=kernel // 2 * dilation, dilation=dilation, groups=width, bias=False)
        self.across = nn.Conv1d(width, width, 1, bias=False)
        self.norm = nn.BatchNorm1d(width, eps=1e-3, momentum=0.05)

    def forward(self, x: torch.Tensor, frames: torch.Tensor) -> torch.Tensor:
        return self.norm(self.across(self.along(masked(x, frames))))


class Block(nn.Module):
    """Три слоя, взгляд на всю фразу и обходной путь."""

    def __init__(self, width: int, kernel: int) -> None:
        super().__init__()
        self.layers = nn.ModuleList(Layer(width, kernel) for _ in range(REPEATS))
        self.narrow, self.wide = nn.Linear(width, width // 8), nn.Linear(width // 8, width)

    def forward(self, x: torch.Tensor, frames: torch.Tensor) -> torch.Tensor:
        y = x
        for number, layer in enumerate(self.layers):
            y = layer(torch.relu(y) if number else y, frames)
        whole = masked(y, frames).sum(2) / frames[:, None]
        y = y * torch.sigmoid(self.wide(torch.relu(self.narrow(whole))))[:, :, None]
        return torch.relu(x + y)


class Net(nn.Module):
    def __init__(self, width: int = WIDTH, kernels: tuple = KERNELS) -> None:
        super().__init__()
        self.first = nn.Conv1d(BANDS, width, FIRST, stride=STRIDE, padding=FIRST // 2, bias=False)
        self.first_norm = nn.BatchNorm1d(width, eps=1e-3, momentum=0.05)
        self.blocks = nn.ModuleList(Block(width, kernel) for kernel in kernels)
        self.last = Layer(width, 15, dilation=2)
        self.signs = nn.Conv1d(width, SIGNS, 1)

    @staticmethod
    def shrunk(frames: torch.Tensor) -> torch.Tensor:
        return torch.div(frames + 2 * (FIRST // 2) - FIRST, STRIDE, rounding_mode="floor") + 1

    def forward(self, picture: torch.Tensor, frames: torch.Tensor) -> tuple:
        x, frames = torch.relu(self.first_norm(self.first(picture))), self.shrunk(frames)
        for block in self.blocks:
            x = block(x, frames)
        x = torch.relu(self.last(x, frames))
        return self.signs(x), frames


if __name__ == "__main__":
    net = Net()
    print("весов", sum(one.numel() for one in net.parameters()))
