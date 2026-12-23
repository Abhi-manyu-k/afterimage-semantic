"""One causal next-token path for ordinary, familiar and exceptional prefixes."""

import hashlib

from torch import nn

from .cell import Concepts, K, fit, representation, words
from common import t
from .replay import cues
from .reserve import B, R, Reserve, addresses, keys, normalize
from .topic import Topics

MAX = 400
BITS = 1 << 20


def signature(seq):
    return list(
        hashlib.sha256(t.tensor(seq, dtype=t.int32).numpy().tobytes()).digest()[:16]
    )


def docs_from(d):
    return [
        row[: int((labels >= 0).sum()) + 3].tolist()
        for row, labels in zip(d["ids"], d["y"])
    ]


def unique(d):
    seen = set()
    unique = t.zeros_like(d["y"], dtype=t.bool)
    compatible = unique.clone()
    first = {}
    for i, seq in enumerate(docs_from(d)):
        for j in range(len(seq) - 3):
            prefix = tuple(seq[: j + 3])
            label = seq[j + 3]
            unique[i, j] = prefix not in seen
            seen.add(prefix)
            compatible[i, j] = first.setdefault(prefix, label) == label
    return unique, compatible


def filterread(bits, a):
    i = a % BITS
    return ((bits[i // 8].int() >> (i % 8)) & 1).all(-1)


def join(a, b):
    return {k: t.cat([v, b[k]]) for k, v in a.items()}


def cut(d, start, end):
    return {k: v[start:end] for k, v in d.items()}


class Learner(nn.Module):
    def __init__(self):
        super().__init__()
        self.register_buffer("filter", t.zeros(BITS // 8, dtype=t.uint8))
        self.register_buffer("seeds", t.zeros(MAX, 34, dtype=t.uint16))
        self.register_buffer("checks", t.zeros(MAX, 16, dtype=t.uint8))
        self.local = Concepts()
        self.topic = Topics(32, 64)
        self.bank = Reserve()

    def size(self):
        return sum(x.numel() * x.element_size() for x in self.state_dict().values())

    def install(self, d):
        docs = docs_from(d)
        spec = cues(docs)
        if len(spec) > MAX or max(len(p) for p, n in spec) > 32:
            raise BufferError("Replay cue budget exceeded")
        for i, (p, n) in enumerate(spec):
            self.checks[i] = t.tensor(signature(docs[i]))
            self.seeds[i, : len(p) + 2] = t.tensor([n, len(p)] + p)
        addr = addresses(d["ids"][:, :-1])[d["y"] >= 0] % BITS
        buf = t.zeros(BITS, dtype=t.uint8)
        buf[addr.flatten()] = 1
        self.filter.copy_((buf.view(-1, 8).int() * (2 ** t.arange(8))).sum(1))

    def spec(self):
        return [(r[2 : r[1] + 2], r[0]) for r in self.seeds.tolist() if r[0]]

    def prior(self, d, amount=1.0, shuffle=False):
        gain, val = self.topic.edits(d, shuffle)
        return (
            d["scores"] + amount * gain * ((val - 0.28) / 0.32).clamp(0, 1)[:, :, None]
        )

    @t.no_grad()
    def guesses(self, d, w, prior):
        c = d["top"][:, :, :K].long()
        x = representation(d["low"], d["mid"], d["h"]).flatten(0, 1)
        options = words(w)
        scores = t.cat(
            [
                self.local(a, options[b], logits)
                for a, b, logits in zip(
                    x.split(512),
                    c.flatten(0, 1).split(512),
                    prior[:, :, :K].flatten(0, 1).split(512),
                )
            ]
        ).reshape(c.shape)
        margin, idx = scores.topk(2, -1)
        pick = c.gather(2, idx[:, :, :1]).squeeze(2)
        return pick, margin[:, :, 0] - margin[:, :, 1]

    def consolidate(self, d, w, steps=1300, mode="trained"):
        self.install(d)
        mask, keep = unique(d)
        self.topic.learn(d)
        prior = self.prior(d)
        if mode == "random_features":
            self.local.gate.requires_grad_(False)
        if mode == "no_topics":
            self.topic.lift.zero_()
            prior = d["scores"]
        fit(self.local, dict(d, scores=prior), words(w), mask, steps)
        pred, margin = self.guesses(d, w, prior)
        # Represent the rare ambiguous numeric decisions by protected writes too.
        uncertain = (margin < 0.08) | (
            (d["scores"][:, :, K - 1] - d["scores"][:, :, K]) < 0.0005
        )
        miss = mask & ((pred != d["y"]) | uncertain)
        adr = addresses(d["ids"][:, :-1])
        first = d["top"][:, :, 0]
        themed = d["top"].gather(2, prior.argmax(2, keepdim=True)).squeeze(2)
        stats = dict(
            events=int((d["y"] >= 0).sum()),
            unique=int(mask.sum()),
            compatible=int(keep.sum()),
            base_errors=int((mask & (first != d["y"])).sum()),
            topic_errors=int((mask & (themed != d["y"])).sum()),
            sparse_errors=int((mask & (pred != d["y"])).sum()),
            corrections=int(miss.sum()),
            bytes=self.size(),
        )
        if int(miss.sum()) <= B * 128:
            try:
                self.bank.write(
                    keys(d["low"])[miss], adr[miss], d["y"][miss], normalize(w[:, :R])
                )
            except BufferError:
                return stats
            stats["peak"] = int(self.bank.used.max())
        return stats

    @t.no_grad()
    def read(self, d, w):
        prior = self.prior(d)
        adr = addresses(d["ids"][:, :-1])
        seen = filterread(self.filter, adr)
        fast, _ = self.guesses(d, w, prior)
        general = (
            d["top"].gather(2, self.prior(d, 0.4).argmax(2, keepdim=True)).squeeze(2)
        )
        result = t.where(seen, fast, general)
        if seen.any():
            exact = self.bank.read(keys(d["low"])[seen], adr[seen], normalize(w[:, :R]))
            result[seen] = t.where(exact >= 0, exact, result[seen])
        return result
