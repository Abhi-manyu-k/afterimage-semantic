"""Local paths and frozen language model."""

import os
from pathlib import Path

os.environ["TOKENIZERS_PARALLELISM"] = "false"
import torch as t

root = Path(__file__).resolve().parent
work = Path(os.environ.get("AFTERIMAGE_WORK", root / "local"))
base = Path(os.environ.get("AFTERIMAGE_BASE", work / "base"))
results = Path(os.environ.get("AFTERIMAGE_RESULTS", root / "results"))
results.mkdir(parents=True, exist_ok=True)


def init():
    t.manual_seed(3021)
    t.set_num_threads(3)


def load():
    from transformers import AutoModelForCausalLM, AutoTokenizer

    tok = AutoTokenizer.from_pretrained(base, local_files_only=True)
    m = AutoModelForCausalLM.from_pretrained(
        base, local_files_only=True, dtype=t.float32
    ).eval()
    m.requires_grad_(False)
    return tok, m
