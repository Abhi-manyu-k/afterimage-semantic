"""Competitive semantic dictionary of fixed width. No labels enter observe()."""

import torch as t
from torch import nn
from features import unit
from prefixes import semantic

D = 576
N = 640


def pool(v):
    return semantic(v[:, 0], v[:, 1], v[:, 2])


class Dictionary(nn.Module):
    def __init__(self):
        super().__init__()
        self.register_buffer("proto", t.zeros(N, D, dtype=t.float16))
        self.register_buffer("mass", t.zeros(N))
        self.register_buffer("center", t.zeros(D))

    def scores(self, x):
        return unit(x.float() - self.center) @ self.proto.float().T

    @t.no_grad()
    def observe(self, x):
        if self.mass.sum() == 0:
            assert len(x) >= N
            self.center.copy_(x.mean(0))
            self.proto.copy_(unit(x[:N] - self.center))
        z = unit(x - self.center)
        a = self.scores(x)
        val, idx = a.topk(4, dim=1)
        p = t.zeros_like(a).scatter_(1, idx, (val * 20).softmax(1))
        count = p.sum(0)
        new = self.proto.float() * self.mass[:, None] + p.T @ z
        self.proto.copy_(unit(new))
        self.mass.add_(count)

    def project(self, x, temp=12):
        return unit(t.softmax(temp * self.scores(x), 1).sqrt())
