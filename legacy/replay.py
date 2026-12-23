def cues(docs):
    seen = {}
    out = []
    for seq in docs:
        n = 3
        for j in range(3, len(seq)):
            key = tuple(seq[:j])
            if seen.setdefault(key, seq[j]) != seq[j]:
                n = j + 1
        out.append((seq[:n], len(seq)))
    return out
