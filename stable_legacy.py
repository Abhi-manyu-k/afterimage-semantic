"""Repack the local legacy stack with the 227-way readout and verify all prefixes."""

import argparse
from pathlib import Path
import corpus
from common import init, t, work
from legacy_audit import hits
from live import adapters
from experiment import write
from memory import size
from safetensors.torch import load_file, save_file


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache", type=Path, default=corpus.cache)
    corpus.cache = parser.parse_args().cache
    init()
    source = work / "protected.safetensors"
    original, old, guard = adapters(source)
    parts = load_file(str(source))
    updated = {
        k: v for k, v in parts.items() if k.startswith("legacy.") or k == "decisions"
    }
    updated.update(load_file(str(work / "expanded.safetensors")))
    before = size(original) + old.size() + guard.table.nbytes
    target = work / "stable-protected.safetensors"
    save_file(updated, str(target))
    m, packed, lock = adapters(target)
    after = size(m) + packed.size() + lock.table.nbytes
    assert after <= before and t.equal(lock.table, guard.table)
    for k, v in original.state_dict().items():
        if k != "readout":
            assert t.equal(v, m.state_dict()[k])
    d = corpus.saved("train", 0, 400)
    w = t.load(corpus.cache / "head.pt", weights_only=True)
    mask = d["y"] >= 0
    assert hits(packed, d["ids"][:, :-1])[mask].all()
    p = old.read(d, w)[mask]
    q = packed.read(d, w)[mask]
    assert t.equal(p, q)
    rows = [
        dict(
            old_stack=before,
            new_stack=after,
            semantic=size(m),
            old_positions=len(p),
            changed=int((p != q).sum()),
            correct=int((q == d["y"][mask]).sum()),
        )
    ]
    write("stable_legacy.csv", rows)
    print(rows)


if __name__ == "__main__":
    main()
