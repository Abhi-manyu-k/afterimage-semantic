"""Add 2 to 77 custom intents from a JSON mapping of names to examples."""

import argparse
import json
from pathlib import Path
from common import init, t, root, load
from live import adapters
from contrast import compute, focus
from dictionary import pool
from stable import Stable
from memory import size
from safetensors.torch import save_file


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("examples", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--weights", type=Path, default=root / "weights/stable.safetensors"
    )
    parser.add_argument(
        "--method", choices=["full", "portable", "support"], default="portable"
    )
    parser.add_argument("--margin", type=float, default=0.1)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output file")
    init()
    m, old, guard = adapters(args.weights)
    if not isinstance(m, Stable) or old or guard or m.occupied[150:].any():
        parser.error("Start from the 150-class stable adapter")
    data = json.loads(args.examples.read_text())
    if (
        not isinstance(data, dict)
        or not 2 <= len(data) <= 77
        or set(m.labels()) & set(data)
    ):
        parser.error("Use 2 to 77 new intent names")
    if (
        not all(isinstance(v, list) and 1 <= len(v) <= 20 for v in data.values())
        or len(set(map(len, data.values()))) != 1
    ):
        parser.error("Supply the same number of examples per intent, from 1 to 20")
    items = [s for seq in data.values() for s in seq]
    if not all(isinstance(s, str) and s.strip() for s in items):
        parser.error("Use nonempty text requests")
    m.name_slots(150, list(data))
    tok, lm = load()
    if max(map(len, tok(items, add_special_tokens=False).input_ids)) > 98:
        parser.error("Examples must fit in 98 tokens")
    a, b = [
        pool(compute(tok, lm, seq).float()).reshape(len(data), -1, 576)
        for seq in (items, [focus(s) for s in items])
    ]
    m.add_cohort(a, b, method=args.method, margin=args.margin)
    if not t.isfinite(m.shift).all():
        parser.error("Nonfinite score shift")
    save_file(m.state_dict(), str(args.output))
    print(int(m.occupied.sum()), "intents in", size(m), "tensor bytes")


if __name__ == "__main__":
    main()
