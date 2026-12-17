import re

PATTERN = re.compile(r"^(?P<base>.+)\.(?P<num>\d{3})$")


class VolumeError(Exception):
    pass


def order_parts(names):
    parsed = []
    for name in names:
        match = PATTERN.match(name or "")
        if not match:
            raise VolumeError(f"{name} is not a numbered volume")
        parsed.append((int(match["num"]), match["base"], name))
    bases = {base.lower() for _, base, _ in parsed}
    if len(bases) != 1:
        raise VolumeError("Volumes belong to different archives")
    numbers = sorted(num for num, _, _ in parsed)
    if len(set(numbers)) != len(numbers):
        raise VolumeError("Duplicate volume numbers")
    for expected, num in enumerate(numbers, 1):
        if num != expected:
            raise VolumeError(f"Volume {expected:03d} is missing")
    parsed.sort()
    return parsed[0][1], [name for _, _, name in parsed]


def sevenzip_shortfall(path, actual):
    try:
        with open(path, "rb") as f:
            head = f.read(32)
    except OSError:
        return 0
    if len(head) < 32 or not head.startswith(b"7z\xbc\xaf\x27\x1c"):
        return 0
    offset = int.from_bytes(head[12:20], "little")
    size = int.from_bytes(head[20:28], "little")
    return max(0, 32 + offset + size - actual)
