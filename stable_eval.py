"""Fresh class readouts on withheld categories and an external dataset."""

import hashlib
import json
import subprocess
from common import t, init, work, load
from experiment import views, write
from features import unit
from prefixes import stream_order
from dictionary import pool
from contrast import pair, bank_support, banking, compute, focus
from transfer import labeled, words
from stable import Stable, coordinates, logits


def domains():
    f = work / "domains.json"
    if not f.exists():
        subprocess.run(
            [
                "curl",
                "-fsSL",
                "--retry",
                "3",
                "https://raw.githubusercontent.com/clinc/oos-eval/828f8093932c8fe6ca7936c3d2e52903b1c523de/data/domains.json",
                "-o",
                str(f),
            ],
            check=True,
        )
    if (
        hashlib.sha256(f.read_bytes()).hexdigest()
        != "b947b579d3b8e74b06f93b01083d8efaff2888b43a3e362533bd88a6e1211b3a"
    ):
        raise ValueError("Domain digest mismatch")
    return json.loads(f.read_text())


def banks():
    supp = bank_support()
    test = banking("test")
    labels = sorted(set(k for _, k in supp))
    assert len(labels) == 77
    ids = t.tensor([[i for i, (_, a) in enumerate(supp) if a == k] for k in labels])
    ref = {
        tuple(words(s))
        for s, _ in banking("train")
        + json.loads((work / "clinc.json").read_text())["train"]
    }
    ok = t.tensor([tuple(words(s)) not in ref for s, _ in test])
    y = t.tensor([labels.index(k) for _, k in test])
    a, b = pair("bank")
    return labels, (a[ids], b[ids]), (a[len(supp) :], b[len(supp) :]), ok, y


def label_views(labels):
    f = work / "names.pt"
    if not f.exists():
        tok, lm = load()
        seq = [k.replace("_", " ") for k in labels]
        t.save(
            (labels, compute(tok, lm, seq), compute(tok, lm, [focus(s) for s in seq])),
            f,
        )
    keys, raw, short = t.load(f, weights_only=True)
    assert keys == labels
    return pool(raw.float())[:, None], pool(short.float())[:, None]


def score(m, control, support, query, names, ok, y, dataset, fold):
    a, b = query
    rows = []
    for shots in [0, 1, 5]:
        r, f = names if not shots else [v[:, :shots] for v in support]
        for method in (
            "whitened",
            "moving",
            "raw",
            "support",
            "noise",
            "shuffled",
            "portable",
            "ungated",
            "full",
        ):
            if method in ("whitened", "moving"):
                func = m.transform if method == "whitened" else m.code
                h = unit(func(r.flatten(0, 1)).view(len(r), r.size(1), -1).mean(1))
                pred = func(a) @ h.half().float().T
            else:
                h = (
                    control.make_rows(r, f, "portable")
                    if method == "shuffled"
                    else m.make_rows(r, f, method)
                )
                pred = logits(a if method == "raw" else coordinates(a, b), h)
            good = (pred.argmax(1) == y)[ok]
            rows.append(
                dict(
                    dataset=dataset,
                    fold=fold,
                    shots=shots,
                    method=method,
                    total=len(good),
                    correct=int(good.sum()),
                    accuracy=round(good.float().mean().item(), 6),
                )
            )
    return rows


def main():
    init()
    labels, ix, _, ok, y = labeled()
    s = tuple(v[ix] for v in pair("val"))
    q = pair("test")
    tags, bs, bq, bok, by = banks()
    n = label_views(labels + tags)
    names = tuple(v[:150] for v in n)
    bnames = tuple(v[150:] for v in n)
    data = json.loads((work / "clinc.json").read_text())
    ids = t.tensor([labels.index(k) for _, k in data["train"]])
    x = pool(views("train"))
    group = domains()
    held = set(group["banking"] + group["credit_cards"])
    rows = []
    for fold in range(5):
        select = (
            ids % 3 != fold
            if fold < 3
            else t.tensor([fold == 3 or labels[k] not in held for k in ids])
        )
        stream = x[select][stream_order(int(select.sum()))]
        m = Stable()
        control = Stable()
        for i, block in enumerate(stream.split(1000)):
            m.observe(block)
            control.observe(block, shuffled=True)
            if fold == 3 and i == 0:
                rows += score(m, control, s, q, names, ok, y, "early", fold)
        if fold < 3:
            rows += score(
                m, control, s, q, names, ok & (y % 3 == fold), y, "withheld", fold
            )
        if fold == 3:
            rows += score(m, control, s, q, names, ok, y, "late", fold)
        if fold == 4:
            assert len(stream) == 12000
            rows += score(m, control, bs, bq, bnames, bok, by, "bank77", fold)
            held_mask = t.tensor([labels[k] in held for k in y])
            rows += score(
                m, control, s, q, names, ok & held_mask, y, "two_domains", fold
            )
        print(fold, len(rows), flush=True)
    write("stable_transfer.csv", rows)
    summary = []
    for dataset in ["early", "late", "withheld", "two_domains", "bank77"]:
        for shots in [0, 1, 5]:
            row = dict(dataset=dataset, shots=shots)
            for key in dict.fromkeys(r["method"] for r in rows):
                sub = [
                    r
                    for r in rows
                    if r["dataset"] == dataset
                    and r["shots"] == shots
                    and r["method"] == key
                ]
                count = sum(r["total"] for r in sub)
                row["total"] = count
                row[key] = round(100 * sum(r["correct"] for r in sub) / count, 2)
            summary.append(row)
    write("stable_summary.csv", summary)


if __name__ == "__main__":
    main()
