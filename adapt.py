"""Continue the public adapter on raw input, without feature caches or a history."""

import argparse
import sys
from itertools import islice
from pathlib import Path
from safetensors.torch import save_file
from common import load, init, t, root
from features import embed
from dictionary import pool
from prefixes import extract
from memory import size
from online import sequential
from live import adapters


def adapt(lines, tok, lm, m):
    # The dictionary is fixed within a block. Buffer at most 1,000 requests,
    # even on an unbounded input. Each request ends with a dictionary example.
    stream = (s.strip() for s in lines if s.strip())
    while block := list(islice(stream, 1000)):
        features = []
        correct = total = 0
        for start in range(0, len(block), 32):
            seq = block[start : start + 32]
            if any(
                not 2 <= len(ids) <= 98
                for ids in tok(seq, add_special_tokens=False).input_ids
            ):
                raise ValueError("Each request must have 2 to 98 tokens.")
            d = extract(tok, lm, seq)
            correct += sequential(m, d)
            total += len(d["y"])
            features.append(pool(embed(tok, lm, seq).half()))
        m.observe(t.cat(features))
        print(
            dict(
                requests=len(block),
                tokens=total,
                correct_before_write=correct,
                adapter_bytes=size(m),
            )
        )
        if not all(t.isfinite(x).all() for x in m.buffers() if x.is_floating_point()):
            raise ArithmeticError("Nonfinite statistics. Refusing to save.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--weights", type=Path, default=root / "weights/online.safetensors"
    )
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output file.")
    init()
    m, old, guard = adapters(args.weights)
    if old is not None or guard is not None:
        parser.error("Use the semantic-only weights.")
    tok, lm = load()
    adapt(sys.stdin, tok, lm, m)
    save_file(m.state_dict(), str(args.output))
