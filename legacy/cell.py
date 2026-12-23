"""Sparse bottleneck that edits candidate logits using causal transformer features."""

import torch as t
import torch.nn.functional as F
from torch import nn
from torch.nn.functional import normalize as norm

K = 12
C = 160
R = 128
E = 768


def unit(x):
    return norm(x.float(), dim=-1)


def words(w):
    return unit(w[:, :R])


def representation(low, mid, h):
    running = unit(unit(low.float()).cumsum(1)[:, 2:])
    return t.cat([unit(mid)[..., :320], unit(h)[..., :320], running[..., :128]], -1)


def flat(d):
    return dict(
        x=representation(d["low"], d["mid"], d["h"]).flatten(0, 1),
        c=d["top"].flatten(0, 1)[:, :K].long(),
        logits=d["scores"].flatten(0, 1)[:, :K],
        y=d["y"].flatten(),
    )


class Concepts(nn.Module):
    def __init__(self):
        super().__init__()
        self.register_buffer("mean", t.zeros(E))
        self.gate = nn.Linear(E, C, bias=False)
        self.decoder = nn.Parameter(t.randn(C, R) * 0.03)

    def fire(self, x):
        h = self.gate(unit(x - self.mean) * 27)
        return F.relu(h - h.topk(9, dim=-1).values[:, -1:])

    def forward(self, x, options, logits):
        act = self.fire(x)
        delta = (act @ self.decoder).unsqueeze(-1)
        return logits + (options @ delta).squeeze(-1)

    def size(self):
        return sum(x.numel() * x.element_size() for x in self.state_dict().values())


def fit(m, d, v, mask=None, steps=250, monitor=None):
    a = flat(d)
    correct = a["y"][:, None] == a["c"]
    valid = correct.any(1)
    if mask is not None:
        valid &= mask.flatten()
    x = a["x"][valid]
    c = a["c"][valid]
    logits = a["logits"][valid]
    y = correct.int().argmax(1)[valid]
    m.mean.copy_(x.mean(0))
    opt = t.optim.AdamW(m.parameters(), lr=0.009)
    for it in range(steps):
        ix = t.randint(len(x), (384,))
        if it == int(0.8 * steps):
            opt.param_groups[0]["lr"] = 0.002
        pred = m(x[ix], v[c[ix]], logits[ix])
        loss = F.cross_entropy(pred, y[ix])
        opt.zero_grad()
        loss.backward()
        opt.step()
        if monitor is not None and it + 1 in [
            20,
            50,
            100,
            200,
            350,
            500,
            700,
            1000,
            1500,
        ]:
            monitor(m, it + 1)
    return m
