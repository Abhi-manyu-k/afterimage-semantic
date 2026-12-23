"""Soft competitive topic units. No headings, article IDs, or annotated topics."""

import torch as t
import torch.nn.functional as F
from torch import nn


def unit(x):
    return F.normalize(x.float(), dim=-1)


def contexts(d):
    return unit(d["mid"])


class Topics(nn.Module):
    def __init__(self, n=32, r=256):
        super().__init__()
        self.register_buffer("mean", t.zeros(576, dtype=t.float16))
        self.register_buffer("proto", t.zeros(n, 576, dtype=t.float16))
        self.register_buffer("tokens", t.zeros(n, r, dtype=t.uint16))
        self.register_buffer("lift", t.zeros(n, r, dtype=t.float16))

    def size(self):
        return sum(x.numel() * x.element_size() for x in self.buffers())

    @t.no_grad()
    def learn(self, d):
        x = contexts(d)
        mask = d["y"] >= 0
        self.mean.copy_(x[mask].mean(0))
        whole = unit(((x - self.mean) * mask[:, :, None]).sum(1))
        n, r = self.tokens.shape
        best = -1e9
        rng = t.Generator().manual_seed(415)
        for rep in range(10):
            keys = whole[t.randperm(len(whole), generator=rng)[:n]]
            for _ in range(15):
                q = (whole @ keys.T).argmax(1)
                keys = unit(F.one_hot(q, n).float().T @ whole)
            score = (whole @ keys.T).amax(1).mean().item()
            if score > best:
                best = score
                self.proto.copy_(keys)
        groups = (whole @ self.proto.float().T).argmax(1)
        ix = groups[:, None].expand_as(mask)[mask] * 49152 + d["y"][mask]
        counts = t.bincount(ix, minlength=n * 49152).view(n, -1).float()
        mass = counts.sum(1, keepdim=True)
        expected = (counts.sum(0) + 0.5) * mass / counts.sum()
        gains = ((counts + 0.18) / (expected + 0.18)).log()
        gains = gains * (counts / (counts + 1))
        values, ids = gains.topk(r, dim=1)
        self.tokens.copy_(ids)
        self.lift.copy_(values)
        return groups

    def sim(self, d):
        x = contexts(d)
        return unit((x - self.mean).cumsum(1)) @ self.proto.float().T

    def edits(self, d, shuffle=False):
        cos = self.sim(d)
        val, idx = cos.max(-1)
        if shuffle:
            idx = (idx + 11) % len(self.proto)
        dense = t.zeros(len(self.proto), 49152)
        dense.scatter_(1, self.tokens.long(), self.lift.float())
        return dense[idx[:, :, None], d["top"].long()], val
