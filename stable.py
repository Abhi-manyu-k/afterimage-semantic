"""Compile a moving dictionary into permanent linear decisions in frozen coordinates."""

import torch as t
from memory import Memory
from dictionary import D
from features import unit

CAP = 227
RANK = 72


def covariance(x):
    gram = x.T @ x
    return gram / gram.diag().mean().clamp(min=1e-8)


def coordinates(raw, focus):
    return unit(raw + 0.5 * focus)


class Stable(Memory):
    def __init__(self):
        super().__init__()
        # Replace the original dense 150-by-1216 readout allocation.
        self.readout = t.zeros(CAP, D + 1, dtype=t.float16)
        self.register_buffer("noise", t.zeros(RANK, D, dtype=t.float16))
        self.register_buffer("floor", t.zeros(()))
        self.register_buffer("names", t.zeros(CAP, 64, dtype=t.uint8))
        self.register_buffer("origin", t.zeros(D, dtype=t.float16))
        self.register_buffer("shift", t.zeros(D + 1))
        self.register_buffer("occupied", t.zeros(CAP, dtype=t.bool))

    def name_slots(self, start, names):
        encoded = [list(s.encode("utf-8")) for s in names]
        if (
            len(set(names)) != len(names)
            or set(self.labels()).intersection(names)
            or start < 0
            or start + len(names) > CAP
            or any(not row or len(row) > 64 or 0 in row for row in encoded)
        ):
            raise ValueError("Use unique, nonempty names of at most 64 bytes")
        if self.names[start : start + len(names)].any():
            raise ValueError("Slot already named")
        for i, row in enumerate(encoded, start):
            self.names[i, : len(row)] = t.tensor(row, dtype=t.uint8)

    def labels(self):
        return [
            bytes(row).rstrip(b"\x00").decode("utf-8") for row in self.names.tolist()
        ]

    def prior(self):
        v = self.noise.float()
        return v.T @ v + self.floor * t.eye(D)

    @t.no_grad()
    def observe(self, x, shuffled=False):
        previous = int(self.seen[0])
        super().observe(x)
        # Within-cluster variation estimates which directions change across
        # related utterances. No class names or intent labels enter this step.
        idx = self.book.scores(self.transform(x)).argmax(1)
        if shuffled:
            perm = t.randperm(
                len(idx), generator=t.Generator().manual_seed(previous + 99)
            )
            idx = idx[perm]
        sums = t.zeros_like(self.book.proto, dtype=t.float32).index_add_(
            0, idx, x.float()
        )
        means = sums / idx.bincount(minlength=len(sums)).clamp(min=1)[:, None]
        delta = x - means[idx]
        if float(delta.square().sum()) < 1e-6:
            return
        cov = (self.prior() * previous + covariance(delta) * len(x)) / (
            previous + len(x)
        )
        e, u = t.linalg.eigh(cov)
        self.floor.copy_(e[:-RANK].mean().clamp(min=0))
        self.noise.copy_(
            (e[-RANK:] - self.floor).clamp(min=0).sqrt()[:, None] * u[:, -RANK:].T
        )

    @t.no_grad()
    def make_rows(self, raw, focus, method="full"):
        """Inputs are [classes, shots, D]. Return one affine row per class."""
        c, k, d = raw.shape
        if d != D or raw.shape != focus.shape or c < 2 or k < 1:
            raise ValueError("Invalid support block")
        s = coordinates(raw, focus)
        if method == "raw":
            s = raw
        mu = s.mean((0, 1))
        within = s - (s.mean(1, keepdim=True) if k > 1 else mu)
        cov = covariance(within.flatten(0, 1))
        if k == 1 and method not in ("support", "raw"):
            cov = 0.6 * self.prior() + 0.4 * cov
        if k > 1 and method == "portable":
            cov = 0.7 * cov + 0.3 * self.prior()
        reg = 1.5 if k == 1 else 0.5
        e, u = t.linalg.eigh(cov)
        op = (u * (e.clamp(min=0) + reg) ** (-0.5)) @ u.T
        centered = (s - mu) @ op
        head = unit(unit(centered).mean(1))
        if method in ("full", "ungated"):
            # Decode dictionary directions into the original embedding basis.
            directions = unit(
                t.linalg.solve(
                    self.matrix(), (self.book.proto.float() + self.book.center).T
                ).T
            )
            match = self.book.scores(self.transform(raw.flatten(0, 1)))
            weights = (24 * match).softmax(1).reshape(c, k, -1).mean(1)
            proposal = unit(weights @ unit(directions @ op))
            confidence = match.max(1).values.view(c, k).mean(1, keepdim=True)
            gate = ((confidence - 0.27) / 0.26).clamp(0, 1) if method == "full" else 1.0
            head = unit(head + 0.6 * gate * proposal)
        # The omitted query norm is common within a cohort. Calibrate independently
        # enrolled cohorts using their typical support norm.
        w = (head @ op.T) / centered.norm(dim=-1).mean().clamp(min=1e-6)
        return t.cat([w, -(w @ mu)[:, None]], 1).half()

    def enroll(self, ids, rows):
        ids = t.as_tensor(ids, dtype=t.long)
        if (
            ids.ndim != 1
            or len(ids) != len(rows)
            or ids.unique().numel() != len(ids)
            or (ids < 0).any()
            or (ids >= CAP).any()
        ):
            raise ValueError("Invalid slots")
        if self.occupied[ids].any():
            raise ValueError("Cannot overwrite enrolled classes")
        if not t.isfinite(rows).all():
            raise ValueError("Nonfinite weights")
        self.readout[ids] = rows
        self.occupied[ids] = True

    def add_cohort(self, raw, focus, margin=0.1, method="full"):
        # The second set of classes competes directly with the first 150.
        if (
            not self.occupied[:150].all()
            or self.occupied[150:].any()
            or self.origin.norm() == 0
        ):
            raise ValueError("Expected the original cohort only")
        old = self.origin.float()
        new = coordinates(raw, focus).mean((0, 1)).half().float()
        diff = new - old
        axis = t.linalg.solve(self.prior() + 0.5 * t.eye(D), diff)
        offset = 0.25 * axis / (axis @ diff).clamp(min=1e-6)
        bias = -0.5 * ((new + old) @ offset) - margin
        self.enroll(t.arange(150, 150 + len(raw)), self.make_rows(raw, focus, method))
        self.shift[:D] = offset
        self.shift[D] = bias

    def scores(self, raw, focus):
        if not self.occupied.any():
            raise ValueError("No enrolled classes")
        q = coordinates(raw, focus)
        scores = logits(q, self.readout)
        scores[:, 150:] += logits(q, self.shift[None, :])
        return scores.masked_fill(~self.occupied, -t.inf)


def logits(q, rows):
    w = rows.float()
    return q @ w[:, :D].T + w[:, D]
