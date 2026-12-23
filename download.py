"""Populate the local weights directory and, optionally, the WikiText files."""

import argparse
import hashlib
import json
import subprocess

from common import base, root, work


def fetch(url, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    expected = hashes[path.name]
    dst = path if path.exists() else path.with_suffix(path.suffix + ".part")
    if dst != path:
        subprocess.run(["curl", "-fL", "--retry", "3", "-o", str(dst), url], check=True)
    with open(dst, "rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    if digest != expected:
        raise ValueError(
            f"Checksum mismatch for {dst}. Inspect this file before using it."
        )
    if dst != path:
        dst.replace(path)
    print("Verified", path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", action="store_true")
    args = parser.parse_args()
    hashes = json.loads((root / "sources.json").read_text())
    model = "https://huggingface.co/HuggingFaceTB/SmolLM2-135M-Instruct/resolve/12fd25f77366fa6b3b4b768ec3050bf629380bac/"
    data = "https://huggingface.co/datasets/Salesforce/wikitext/resolve/main/wikitext-2-raw-v1/"
    for name in hashes:
        if name.endswith(".parquet"):
            if args.data and name == "train.parquet":
                split = "test" if name == "wiki.parquet" else name.split(".")[0]
                fetch(data + split + "-00000-of-00001.parquet", work / name)
        else:
            fetch(model + name, base / name)
    hashes["clinc.json"] = (
        "36923c3705a59e08fe9c3883d8bc2dd966ef93e22cb78ac41171782a698d56e0"
    )
    fetch(
        "https://raw.githubusercontent.com/clinc/oos-eval/828f8093932c8fe6ca7936c3d2e52903b1c523de/data/data_full.json",
        work / "clinc.json",
    )
