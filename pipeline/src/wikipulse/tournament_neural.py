"""Small CPU-only global networks, shared across all article histories."""

from collections.abc import Callable
from typing import Literal, cast

import numpy as np
from numpy.typing import NDArray
from torch import Tensor, from_numpy, inference_mode, manual_seed, nn, optim, randperm, stack
from torch.random import fork_rng

Sequence = NDArray[np.float32]
Network = Literal["GRU", "N-BEATS"]


def _network(name: Network, length: int) -> tuple[nn.ModuleList, Callable[[Tensor], Tensor]]:
    if name == "GRU":
        encoder = nn.GRU(2, 16, batch_first=True)
        output = nn.Linear(16, 1)

        def recurrent(x: Tensor) -> Tensor:
            _, hidden = encoder(x)
            return cast(Tensor, output(hidden[0]).flatten())

        return nn.ModuleList([encoder, output]), recurrent

    # Generic N-BEATS: each block subtracts a backcast and adds to the forecast.
    # The observation mask is context, not a series to reconstruct.
    blocks = nn.ModuleList(
        nn.Sequential(
            nn.Linear(2 * length, 64),
            nn.ReLU(),
            nn.Linear(64, 64),
            nn.ReLU(),
            nn.Linear(64, length + 1 if i < 2 else 1),
        )
        for i in range(3)
    )

    def residual(x: Tensor) -> Tensor:
        history, observed = x.unbind(dim=2)
        forecast = x.new_zeros(x.shape[0])
        for i, block in enumerate(blocks):
            terms = block(stack((history, observed), dim=2).flatten(1))
            forecast = forecast + terms[:, 0]
            if i < len(blocks) - 1:
                history = history - terms[:, 1:] * observed
        return forecast

    return blocks, residual


def _tensor(sequence: Sequence) -> Tensor:
    history = from_numpy(sequence)
    return stack((history.nan_to_num(), history.isfinite()), dim=2)


def fit(
    name: Network, train: Sequence, changes: Sequence, seed: int
) -> Callable[[Sequence], Sequence]:
    """Estimate log change from oldest-to-newest centered log histories."""
    with fork_rng(devices=[]):
        manual_seed(seed)
        modules, forward = _network(name, train.shape[1])
        optimizer = optim.AdamW(modules.parameters(), lr=0.004)
        history, target = _tensor(train), from_numpy(changes)
        for _ in range(4):
            order = randperm(len(train))
            for start in range(0, len(train), 1024):
                batch = order[start : start + 1024]
                optimizer.zero_grad(set_to_none=True)
                loss = nn.functional.smooth_l1_loss(
                    forward(history[batch]), target[batch], beta=0.04
                )
                backward: Callable[[], None] = loss.backward
                backward()
                optimizer.step()
        modules.eval()

    def predict(evaluation: Sequence) -> Sequence:
        result = np.empty(len(evaluation), dtype=np.float32)
        with inference_mode():
            for start in range(0, len(evaluation), 4096):
                rows = slice(start, start + 4096)
                result[rows] = forward(_tensor(evaluation[rows])).numpy()
        return result

    return predict
