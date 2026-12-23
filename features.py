"""Extract causal features from unlabelled text. Sorting reduces padding only."""

import json
from torch.nn.functional import normalize as norm
from common import init, t, work, load


def unit(x):
    return norm(x.float(), dim=-1)


def texts(split):
    data = json.loads((work / "clinc.json").read_text())
    return [s for s, _ in data[split]]


@t.no_grad()
def embed(tok, model, strings):
    batch = tok(strings, return_tensors="pt", padding=True, add_special_tokens=False)
    mask = batch.attention_mask.bool()
    out = model.model(**batch, use_cache=False, output_hidden_states=True)

    def mean(z):
        return unit((unit(z) * mask[:, :, None]).sum(1))

    return t.stack(
        [mean(out.hidden_states[layer]) for layer in [0, 8, 16, 24]]
        + [unit(out.hidden_states[16][t.arange(len(mask)), mask.sum(1) - 1])],
        1,
    )


def main():
    init()
    tok, model = load()
    for part in ["train", "val", "test"]:
        items = texts(part)
        order = sorted(range(len(items)), key=lambda i: len(items[i]))
        x = t.empty((len(items), 5, 576), dtype=t.float16)
        for i in range(0, len(order), 48):
            block = order[i : i + 48]
            x[block] = embed(tok, model, [items[j] for j in block]).half()
            if i % 2400 == 0:
                print(part, i, len(order), flush=True)
        t.save(x, work / (part + "-views.pt"))


if __name__ == "__main__":
    main()
