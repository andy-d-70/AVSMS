"""The launcher's icon as a Windows resource object (.syso) that Go links into AVSwitch.exe: the four stripes of the
logo. Written by hand (COFF with one .rsrc section), so that no resource compiler is needed."""
import struct

COLOURS = [(124, 92, 230), (42, 172, 150), (232, 192, 64), (232, 122, 70)]      # red, green, blue
SIZES = [16, 32, 48]
RT_ICON, RT_GROUP_ICON, LANG = 3, 14, 0x409


def image(n: int) -> bytes:
    """One icon picture: a 32 bit bitmap, bottom row first, followed by the (empty) mask."""
    margin = n // 8
    rows = []
    for y in range(n):
        for x in range(n):
            inside = margin <= y < n - margin and margin // 2 <= x < n - margin // 2
            r, g, b = COLOURS[min(3, (x - margin // 2) * 4 // (n - 2 * (margin // 2)))] if inside else (0, 0, 0)
            rows.append(bytes((b, g, r, 255 if inside else 0)))
    mask = bytes((n + 31) // 32 * 4 * n)
    return struct.pack("<IiiHHIIiiII", 40, n, 2 * n, 1, 32, 0, 0, 0, 0, 0, 0) + b"".join(rows) + mask


def syso() -> bytes:
    pictures = [image(n) for n in SIZES]
    group = struct.pack("<HHH", 0, 1, len(SIZES)) + b"".join(
        struct.pack("<BBBBHHIH", n, n, 0, 0, 1, 32, len(p), i + 1) for i, (n, p) in enumerate(zip(SIZES, pictures)))
    tree = {RT_ICON: {i + 1: p for i, p in enumerate(pictures)}, RT_GROUP_ICON: {1: group}}

    # three levels of directories (type, id, language), then the data entries, then the data
    def directory(entries: list[tuple[int, int, bool]]) -> bytes:
        return struct.pack("<IIHHHH", 0, 0, 0, 0, 0, len(entries)) + b"".join(
            struct.pack("<II", key, where | (0x80000000 if sub else 0)) for key, where, sub in entries)

    size = lambda n: 16 + 8 * n
    leaves = [(kind, ident, data) for kind, ids in tree.items() for ident, data in ids.items()]
    at_type = size(len(tree))
    at_id = {}
    for kind, ids in tree.items():
        at_id[kind] = at_type
        at_type += size(len(ids))
    at_lang = [at_type + i * size(1) for i in range(len(leaves))]
    at_entry = [at_type + len(leaves) * size(1) + i * 16 for i in range(len(leaves))]
    at_data, offset = [], at_type + len(leaves) * (size(1) + 16)
    for _k, _i, data in leaves:
        offset = (offset + 7) & ~7
        at_data.append(offset)
        offset += len(data)
    out = bytearray(directory([(kind, at_id[kind], True) for kind in tree]))
    index = 0
    for kind, ids in tree.items():
        out += directory([(ident, at_lang[index + n], True) for n, ident in enumerate(ids)])
        index += len(ids)
    for i in range(len(leaves)):
        out += directory([(LANG, at_entry[i], False)])
    for (_k, _i, data), where in zip(leaves, at_data):
        out += struct.pack("<IIII", where, len(data), 0, 0)
    for (_k, _i, data), where in zip(leaves, at_data):
        out += bytes(where - len(out)) + data
    out += bytes(-len(out) % 8)

    raw_at = 20 + 40
    reloc_at = raw_at + len(out)
    relocations = b"".join(struct.pack("<IIH", e, 0, 3) for e in at_entry)          # address relative to the image
    symbols_at = reloc_at + len(relocations)
    header = struct.pack("<HHIIIHH", 0x8664, 1, 0, symbols_at, 1, 0, 0)
    section = struct.pack("<8sIIIIIIHHI", b".rsrc", 0, 0, len(out), raw_at, reloc_at, 0, len(leaves), 0, 0x40000040)
    symbol = struct.pack("<8sIhHBB", b".rsrc", 0, 1, 0, 3, 0)
    return header + section + bytes(out) + relocations + symbol + struct.pack("<I", 4)
