def merge(intervals):
    pairs = sorted(tuple(p) for p in intervals)
    merged = []
    for start, end in pairs:
        if start > end:
            raise ValueError(f"start > end in {(start, end)}")
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged
