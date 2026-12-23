"""Neural correction maps, trained only on errors and borderline predictions."""

import torch as t
from torch import nn
from torch.nn.functional import normalize as unit

D = 144
R = 96
B = 100
CAP = 128


def normalize(x):
    return unit(x.float(), dim=-1)


def keys(low):
    u = (normalize(low) * 24).tanh()
    x = u[:, 2:] * u[:, 1:-1].roll(119, -1) + u[:, 2:].roll(61, -1) * u[:, :-2].roll(
        337, -1
    )
    return normalize(x.reshape(*x.shape[:2], 4, D).sum(-2))


def addresses(ids):
    # Two stable routes and a small membership filter. Only prefix tokens enter.
    pos = t.arange(1, ids.shape[1] + 1)
    a = ((ids + 1) * ((pos**3 + 12357) * 7919 % 1000003)).cumsum(1)[:, 2:]
    b = ((ids + 71) ** 2 * ((pos**2 + 1433) * 3127 % 200003)).cumsum(1)[:, 2:]
    return t.stack(
        [
            (a * 31 + b * 71) % 2147483647,
            (b * 61 + a * 91) % 2147483587,
            (a * 41 + b * 7) % 2147483629,
        ],
        -1,
    )


class Reserve(nn.Module):
    def __init__(self, n=B):
        super().__init__()
        self.register_buffer("free", t.eye(D, dtype=t.float16).repeat(n, 1, 1))
        self.register_buffer("maps", t.zeros(n, D, R, dtype=t.float16))
        self.register_buffer("used", t.zeros(n, dtype=t.int16))

    @t.no_grad()
    def write(self, k, addr, y, v):
        # Greedily balance the two routing choices. Reject if a full rebuild won't fit.
        n = len(self.used)
        groups = [[] for _ in range(n)]
        load = self.used.tolist()
        for row, (a, b, _) in enumerate(addr.tolist()):
            a, b = a % n, b % n
            g = a if load[a] <= load[b] else b
            load[g] += 1
            if load[g] > CAP:
                raise BufferError("No free direction in either candidate bank")
            groups[g].append(row)
        counts = [len(g) for g in groups]
        maxn = max(counts)
        if maxn == 0:
            return
        idx = t.tensor([g + [0] * (maxn - len(g)) for g in groups])
        valid = t.arange(maxn)[None, :] < t.tensor(counts)[:, None]
        x = k[idx].double() * valid[:, :, None]
        want = v[y[idx]].double() * valid[:, :, None]
        p = self.free.double()
        w = self.maps.double()
        # Minimum norm interpolant constrained to previously free directions.
        a = p @ x.transpose(1, 2)
        gram = (
            a.transpose(1, 2) @ a
            + t.diag_embed((~valid).double())
            + t.eye(maxn) * 1e-10
        )
        solutions = t.linalg.solve(gram, t.cat([want - x @ w, a.transpose(1, 2)], 2))
        new = a @ solutions
        if not t.isfinite(new).all():
            raise BufferError("Ill-conditioned write")
        self.maps.copy_(w + new[:, :, :R])
        self.free.copy_(p - new[:, :, R:])
        self.used.copy_(t.tensor(load))

    @t.no_grad()
    def read(self, k, addr, v):
        # Aggregate same-route queries in one dense call. At generation time
        # only a small number of routes fire.
        n = len(self.used)
        free = self.free
        if free.ndim == 2:
            i, j = t.tril_indices(D, D)
            free = t.empty((n, D, D), dtype=self.free.dtype)
            free[:, i, j] = free[:, j, i] = self.free
        routes = (addr[:, :2] % n).flatten()
        q = k.repeat_interleave(2, dim=0)
        if len(k) < 300:
            remain = (q[:, None] @ free[routes].float()).squeeze(1).norm(dim=1)
            code = (q[:, None] @ self.maps[routes].float()).squeeze(1)
        else:
            idx = routes.argsort()
            counts = routes.bincount(minlength=n)
            width = int(counts.max())
            dest = (
                t.arange(len(routes))
                - t.repeat_interleave(counts.cumsum(0) - counts, counts)
                + routes[idx] * width
            )
            x = t.zeros(n * width, D)
            x[dest] = q[idx]
            rev = t.empty_like(idx)
            rev[idx] = dest
            x = x.view(n, width, D)
            remain = (x @ free.float()).flatten(0, 1)[rev].norm(dim=1)
            code = (x @ self.maps.float()).flatten(0, 1)[rev]
        res, which = remain.view(-1, 2).min(1)
        hit = res < 0.015
        out = t.full((len(k),), -1, dtype=t.long)
        if hit.any():
            c = normalize(code.view(-1, 2, R)[hit, which[hit]])
            scores, ids = zip(*[(z @ v.T).max(1) for z in c.split(256)])
            conf = t.cat(scores)
            out[hit] = t.where(conf > 0.994, t.cat(ids), -1)
        return out
