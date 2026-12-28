"""Скользящее окно завершённых проб одного адреса узла."""

from dataclasses import dataclass, replace
from statistics import fmean
from typing import Literal


@dataclass(frozen=True)
class IcmpWindow:
    samples: tuple[float | None, ...] = ()

    def append(self, rtt_ms: float | None, size: int) -> "IcmpWindow":
        return IcmpWindow((*self.samples, rtt_ms)[-size:])

    @property
    def mean_rtt_ms(self) -> float | None:
        replies = [rtt for rtt in self.samples if rtt is not None]
        return fmean(replies) if replies else None

    @property
    def loss_ratio(self) -> float | None:
        if not self.samples:
            return None
        return self.samples.count(None) / len(self.samples)


LossAction = Literal["admit", "hold", "discard", "down", "up"]


@dataclass(frozen=True)
class LossWindow:
    samples: tuple[float | None, ...] = ()
    pending: tuple[float | None, ...] = ()
    display_override: float | None = None

    @property
    def ratio(self) -> float | None:
        if self.display_override is not None:
            return self.display_override
        return IcmpWindow(self.samples).loss_ratio

    def advance(
        self, action: LossAction, fresh: tuple[float | None, ...], size: int
    ) -> "LossWindow":
        if action == "up":
            return LossWindow(display_override=0)
        if action == "down" or self.display_override == 1:
            return LossWindow(display_override=1)
        if action == "discard":
            return LossWindow()
        queued = (*self.pending, *fresh)
        if action == "hold":
            return replace(self, pending=queued[-size:])
        if queued:
            return LossWindow(samples=(*self.samples, *queued)[-size:])
        return self
