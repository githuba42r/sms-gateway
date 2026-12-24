"""Display-spoofing guard: make invisible/format characters visible.

Mirrored line-for-line by static/sanitize.js; both are tested against docs/test-vectors-sanitize.json.
Unicode category Cf (bidi overrides, zero-width, BOM, tags...) and Cc controls other than
newline, carriage return and tab are replaced by a visible marker U+27E6 "U+XXXX" U+27E7.
"""
import unicodedata

_KEEP = "\n\r\t"


def sanitize_display(text: str) -> str:
    out = []
    for ch in text:
        cat = unicodedata.category(ch)
        if cat == "Cf" or (cat == "Cc" and ch not in _KEEP):
            out.append("⟦U+%04X⟧" % ord(ch))
        else:
            out.append(ch)
    return "".join(out)
