"""Single HTTP byte ranges for authenticated chat clips, including Safari probes."""
import re


def stream_range(source, write, start, end):
    """Copy exactly a selected inclusive range with at most 64 KB resident per read."""
    source.seek(start)
    remaining = end - start + 1
    while remaining > 0:
        chunk = source.read(min(64 * 1024, remaining))
        if not chunk:
            raise OSError("Media ended before the requested range")
        write(chunk)
        remaining -= len(chunk)


def byte_range(value: str, size: int) -> tuple[int, int] | None:
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", value.strip())
    if not match or size <= 0 or not any(match.groups()):
        return None
    left, right = match.groups()
    if not left:
        count = int(right)
        return (max(0, size - count), size - 1) if count > 0 else None
    start, end = int(left), min(int(right), size - 1) if right else size - 1
    return (start, end) if 0 <= start <= end < size else None
