"""Generate replay-free stream features and full-vocabulary reference statistics."""

from common import load, work, init, t
from features import texts, unit

K = 16


def semantic(a, b, c):
    return unit(0.35 * unit(a) + 0.4 * unit(b) + unit(c))


def states(out, mask):
    return semantic(
        *[
            (unit(out.hidden_states[layer]) * mask[:, :, None]).cumsum(1)
            for layer in [0, 8, 16]
        ]
    )


@t.no_grad()
def extract(tok, lm, seq):
    z = tok(seq, padding=True, return_tensors="pt", add_special_tokens=False)
    out = lm.model(**z, use_cache=False, output_hidden_states=True)
    mask = z.attention_mask.bool()
    take = mask[:, 1:]
    x = states(out, mask)[:, :-1][take]
    h = out.last_hidden_state[:, :-1][take]
    y = z.input_ids[:, 1:][take]
    vals = []
    tops = []
    logz = []
    gold = []
    for a, b in zip(h.split(256), y.split(256)):
        logits = a @ lm.lm_head.weight.T
        s, j = logits.topk(K, dim=1)
        vals.append(s)
        tops.append(j.int())
        logz.append(logits.logsumexp(1))
        gold.append(logits.gather(1, b[:, None])[:, 0])
    return dict(
        x=x.half(),
        y=y,
        top=t.cat(tops),
        base=t.cat(vals),
        logz=t.cat(logz),
        gold=t.cat(gold),
        row=t.arange(len(seq))[:, None].expand_as(take)[take],
    )


def stream_order(n):
    return t.randperm(n, generator=t.Generator().manual_seed(307)).tolist()


def main():
    init()
    tok, lm = load()
    for part in ["train", "val", "test"]:
        samples = texts(part)
        order = stream_order(len(samples))
        for i in range(0, len(samples), 500):
            path = work / f"prefix-{part}-{i:05d}.pt"
            if path.exists():
                continue
            chunk = order[i : i + 500]
            # Do not group training examples by category or by length.
            pieces = []
            for j in range(0, len(chunk), 48):
                d = extract(tok, lm, [samples[q] for q in chunk[j : j + 48]])
                d["row"] += j
                pieces.append(d)
            t.save({k: t.cat([p[k] for p in pieces]) for k in pieces[0]}, path)
            print(part, i + len(chunk), flush=True)


if __name__ == "__main__":
    main()
