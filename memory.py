"""One fixed layer shared by a causal word predictor and a few-example readout."""

import torch as t
from torch import nn
from dictionary import Dictionary, D, N
from features import unit

V = 49152
WIDTH = 64
INTENTS = 150


def size(module):
    return sum(a.numel() * a.element_size() for a in module.state_dict().values())


class Memory(nn.Module):
    def __init__(self):
        super().__init__()
        self.book = Dictionary()
        self.register_buffer("mean", t.zeros(D))
        self.register_buffer("white", t.zeros(D * (D + 1) // 2, dtype=t.float16))
        self.register_buffer("synapses", t.zeros(N, WIDTH, dtype=t.uint16))
        self.register_buffer("evidence", t.zeros(2, N, WIDTH, dtype=t.float16))
        self.register_buffer("global_evidence", t.zeros(2, V, dtype=t.float16))
        self.register_buffer("seen", t.zeros(2, dtype=t.long))
        self.register_buffer("readout", t.zeros(INTENTS, N + D, dtype=t.float16))

    def matrix(self):
        i, j = t.tril_indices(D, D)
        m = t.zeros(D, D)
        m[i, j] = m[j, i] = self.white.float()
        return m

    def transform(self, x):
        return unit((x.float() - self.mean) @ self.matrix())

    def observe(self, x):
        if not int(self.seen[0]):
            self.mean.copy_(x.mean(0))
            z = x - self.mean
            e, u = t.linalg.eigh(z.T @ z / len(x))
            m = (u * (e.clamp(min=0.00001) + 0.00003) ** (-0.25)) @ u.T
            self.white.copy_(m[t.tril_indices(D, D).unbind()])
        self.book.observe(self.transform(x))
        self.seen[0] += len(x)

    def code(self, x):
        z = self.transform(x)
        return unit(t.cat([z, self.book.project(z, 24)], 1))

    def route(self, x):
        a, b = self.book.scores(self.transform(x)).topk(4, 1)
        return (a * 24).softmax(1), b

    @t.no_grad()
    def write(self, d):
        # Gradient statistics of next-token CE at frozen logits. Approximate
        # the negative phase with the unrenormalized top 16 probabilities.
        alpha, ix = self.route(d["x"])
        p = (d["base"] - d["logz"][:, None]).exp()
        gold = d["y"]
        top = d["top"].long()
        summary = self.global_evidence.float()
        summary[0].index_add_(0, gold, t.ones(len(gold)))
        summary[1].index_add_(0, top.flatten(), p.flatten())
        self.global_evidence.copy_(summary)
        # Sparse nonzero update, reduce over duplicates before taking top-k.
        old = self.synapses.long() + t.arange(N)[:, None] * V
        pos = ix * V + gold[:, None]
        neg = ix[:, :, None] * V + top[:, None, :]
        vals = (alpha[:, :, None] * p[:, None, :]).flatten()
        ids = t.cat([old.flatten(), pos.flatten(), neg.flatten()])
        unique, inv = ids.unique(return_inverse=True)
        a, b, c = inv.split((old.numel(), pos.numel(), neg.numel()))
        w = t.zeros(2, len(unique))
        w.index_add_(1, a, self.evidence.float().flatten(1))
        w[0].index_add_(0, b, alpha.flatten())
        w[1].index_add_(0, c, vals)
        # Keep the strongest synapses per cell, never persist the examples.
        bounds = t.searchsorted(unique, t.arange(N + 1) * V).tolist()
        for i, (left, right) in enumerate(zip(bounds, bounds[1:])):
            n = min(WIDTH, right - left)
            keep = w[:, left:right].sum(0).topk(n).indices + left
            self.synapses[i].zero_()
            self.evidence[:, i].zero_()
            self.synapses[i, :n] = (unique[keep] % V).to(t.uint16)
            self.evidence[:, i, :n] = w[:, keep]
        self.seen[1] += len(gold)

    def components(self, d, permuted=False):
        alpha, ix = self.route(d["x"])
        if permuted:
            ix = (ix + 127) % N
        top = d["top"].long()
        loc = self.synapses.long()[ix]
        hit = top[:, None, :, None] == loc[:, :, None, :]
        evidence = self.evidence.float()
        local = t.stack([(hit * w[ix][:, :, None, :]).sum(-1) for w in evidence])
        a, b = local.unbind()
        g, h = self.global_evidence.float()[:, top]
        global_delta = ((g + 2) / (h + 2)).log().clamp(-3, 3)
        return alpha, a, b, global_delta

    def change(self, d, permuted=False):
        alpha, a, b, g = self.components(d, permuted)
        local = ((a + 0.25) / (b + 0.25)).log()
        return 0.5 * g + 0.8 * (alpha[:, :, None] * local).sum(1)
