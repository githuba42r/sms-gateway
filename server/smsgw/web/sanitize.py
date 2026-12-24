"""Display-spoofing guard: make invisible/format characters visible.

Mirrored by static/sanitize.js; both use the SAME pinned code point ranges (no dependence on the
Unicode tables of the Python/JS runtime) and both are tested against docs/test-vectors-sanitize.json.
Every pinned Cf (format) code point and every Cc control except newline, carriage return and tab is
replaced by a visible marker U+27E6 "U+XXXX" U+27E7.
"""

# Unicode Cf (format) ranges, pinned. Equals the Cf set of Unicode 16.0 and 17.0 (system Python, node 20); the venv's Python (Unicode 15.1) is a subset.
CF_RANGES = (
    (0x00AD, 0x00AD),
    (0x0600, 0x0605),
    (0x061C, 0x061C),
    (0x06DD, 0x06DD),
    (0x070F, 0x070F),
    (0x0890, 0x0891),
    (0x08E2, 0x08E2),
    (0x180E, 0x180E),
    (0x200B, 0x200F),
    (0x202A, 0x202E),
    (0x2060, 0x2064),
    (0x2066, 0x206F),
    (0xFEFF, 0xFEFF),
    (0xFFF9, 0xFFFB),
    (0x110BD, 0x110BD),
    (0x110CD, 0x110CD),
    (0x13430, 0x1343F),
    (0x1BCA0, 0x1BCA3),
    (0x1D173, 0x1D17A),
    (0xE0001, 0xE0001),
    (0xE0020, 0xE007F),
)
# Cc controls: C0 and C1 blocks, minus the whitespace we keep.
CC_RANGES = ((0x0000, 0x001F), (0x007F, 0x009F))
KEEP = "\n\r\t"


def _in(cp: int, ranges) -> bool:
    return any(lo <= cp <= hi for lo, hi in ranges)


def sanitize_display(text: str) -> str:
    out = []
    for ch in text:
        cp = ord(ch)
        if ch not in KEEP and (_in(cp, CF_RANGES) or _in(cp, CC_RANGES)):
            out.append("\u27e6U+%04X\u27e7" % cp)
        else:
            out.append(ch)
    return "".join(out)
