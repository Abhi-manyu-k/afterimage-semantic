"""Frozen-encoder controls, few-shot evaluation, and novel pairs of requests."""

import json
import re
import random
import copy
from common import load, work, init, t
from experiment import views, restore, write
from features import unit, embed
from prefixes import stream_order
from dictionary import pool, N
from safetensors.torch import save_file

STOP = set(
    "a an and are as at be by can could did do does for from get have how i in is it me my of on or please s t that the this to want what when where which who will with would you your".split()
)


def words(s):
    return re.findall("[a-z0-9]+", s.lower())


def content(s):
    return set(words(s)) - STOP


def labeled():
    data = json.loads((work / "clinc.json").read_text())
    labels = sorted(set(k for _, k in data["val"]))
    assert len(labels) == 150
    support = t.tensor(
        [[i for i, (_, a) in enumerate(data["val"]) if a == k][:5] for k in labels]
    )
    alltext = [s for s, _ in data["val"] + data["test"]]
    known = {tuple(words(s)) for s, _ in data["train"] + data["val"]}
    ok = t.tensor([tuple(words(s)) not in known for s, _ in data["test"]])
    gold = t.tensor([labels.index(a) for _, a in data["test"]])
    return labels, support, alltext, ok, gold


def paired(text, ok, y):
    rng = random.Random(741)
    candidates = ok.nonzero().flatten().tolist()
    rng.shuffle(candidates)
    ids = []
    for i in candidates[:512]:
        j = candidates.pop()
        while y[i] == y[j]:
            j = candidates.pop()
        ids.append([i, j])
    xy = t.tensor(ids)
    strings = [text[i] + " and also " + text[j] for i, j in ids]
    path = work / "pairs.pt"
    if not path.exists():
        tok, lm = load()
        z = t.cat(
            [embed(tok, lm, strings[i : i + 32]).half() for i in range(0, len(ids), 32)]
        )
        t.save(z, path)
    return strings, y[xy], pool(t.load(path, weights_only=True).float())


def lexical(text):
    vocab = sorted(set(w for s in text[:3000] for w in words(s)))
    ids = {w: j for j, w in enumerate(vocab)}
    x = t.zeros(len(text), len(vocab))
    for i, s in enumerate(text):
        for w in words(s):
            if w in ids:
                x[i, ids[w]] += 1
    return unit(x)


def variants(m, x, text):
    yield "lexical", lexical(text)
    yield "frozen", unit(x - m.mean)
    z = m.transform(x)
    yield "whitened", z
    start = copy.deepcopy(m)
    start.book.proto.copy_(
        unit(t.randn(N, 576, generator=t.Generator().manual_seed(415)))
    )
    yield "random", start.code(x)
    training = pool(views("train"))[stream_order(15000)[:N]]
    start.book.proto.copy_(unit(m.transform(training) - m.book.center))
    yield "initial_examples", start.code(x)
    yield "after_1000", restore(1000).code(x)
    yield "prototypes_only", m.book.project(z, 24)
    yield "semantic", m.code(x)


def main():
    init()
    m = restore()
    labels, support, text, ok, y = labeled()
    pairs, both, extra = paired(text[3000:], ok, y)
    x = t.cat([pool(views("val")), pool(views("test")), extra])
    rows = []
    for key, z in variants(m, x, text + pairs):
        for shots in [1, 5]:
            ix = support[:, :shots]
            head = unit(z[ix].mean(1)).half()
            if key == "semantic" and shots == 5:
                m.readout.copy_(head)
            scores = z[3000:] @ head.float().T
            correct = scores[: len(y)].argmax(1) == y
            hard = t.tensor(
                [
                    bool(content(s))
                    and not any(content(s) & content(text[j]) for j in indices)
                    for s, indices in zip(text[3000:], ix[y].tolist())
                ]
            )
            top = scores[len(y) :].topk(2, dim=1).indices
            pair_ok = (top.sort(1).values == both.sort(1).values).all(1)
            for subset, a in [
                ("clean", correct[ok]),
                ("no_overlap", correct[ok & hard]),
                ("both", pair_ok),
            ]:
                rows.append(
                    dict(
                        method=key,
                        shots=shots,
                        subset=subset,
                        count=len(a),
                        correct=int(a.sum()),
                        accuracy=round(a.float().mean().item(), 6),
                    )
                )
            print(key, shots, [row["accuracy"] for row in rows[-3:]], flush=True)
    write("transfer.csv", rows)
    save_file(m.state_dict(), str(work / "semantic.safetensors"))
    (work / "intents.json").write_text(json.dumps(labels, indent=2) + "\n")


if __name__ == "__main__":
    main()
