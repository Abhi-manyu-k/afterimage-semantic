"""Interactive next-token and intent inference, with optional packed legacy routing."""

import argparse
import json
from pathlib import Path
from common import load, init, t, root
from features import embed
from stable import Stable
from contrast import focus
from dictionary import pool
from legacy_audit import hits
from legacy.learner import Learner
from memory import Memory, size
from protect import Guard, predict
from prefixes import states
from corpus import features
from safetensors.torch import load_file


def adapters(path):
    w = load_file(str(path))
    old = guard = None
    if "legacy.filter" in w:
        old = Learner()
        old.bank.free = t.empty_like(w["legacy.bank.free"])
        old.load_state_dict({k[7:]: v for k, v in w.items() if k.startswith("legacy.")})
    if "decisions" in w:
        guard = Guard(w["decisions"])
    m = Stable() if "occupied" in w else Memory()
    m.load_state_dict({k: w[k] for k in m.state_dict()})
    return m, old, guard


@t.no_grad()
def query(text, tok, lm, m, old, guard):
    ids = tok.encode(text, add_special_tokens=False, return_tensors="pt")
    n = ids.size(1)
    if not 1 <= n <= 98:
        raise ValueError("Enter between 1 and 98 tokens.")
    out = lm.model(ids, use_cache=False, output_hidden_states=True)
    s, j = (out.last_hidden_state[:, -1] @ lm.lm_head.weight.T).topk(16, 1)
    x = states(out, t.ones_like(ids))[:, -1].half()
    path = "semantic"
    if old is not None and n >= 3 and bool(hits(old, ids)[0, -1]):
        p = int(old.read(features(lm, ids.tolist()), lm.lm_head.weight)[0, n - 3])
        path = "legacy"
    else:
        p = int(predict(m, dict(top=j, base=s, x=x))[0])
        if guard is not None:
            p, locked = guard.choose(j[0].tolist(), p)
            if locked:
                path = "guard"
    if isinstance(m, Stable):
        labels = m.labels()
        raw, short = pool(embed(tok, lm, [text, focus(text)]).half()).split(1)
        scores = m.scores(raw, short)
    else:
        labels = json.loads((root / "weights/intents.json").read_text())
        z = m.code(pool(embed(tok, lm, [text]).half()))
        scores = z @ m.readout.float().T
    top = scores.topk(3).indices[0].tolist()
    return dict(
        intents=[labels[i] for i in top],
        frozen=tok.decode([int(j[0, 0])]),
        adapted=tok.decode([p]),
        route=path,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("text", nargs="+")
    parser.add_argument(
        "--weights", type=Path, default=root / "weights/online.safetensors"
    )
    args = parser.parse_args()
    init()
    tok, lm = load()
    m, old, guard = adapters(args.weights)
    print(
        "Adapter tensor bytes",
        size(m) + (old.size() if old else 0) + (guard.table.nbytes if guard else 0),
    )
    for text in args.text:
        print(text, query(text, tok, lm, m, old, guard))
