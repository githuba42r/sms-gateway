"""Phone number normalisation and masking."""
from __future__ import annotations

import phonenumbers


def normalise_number(raw: str, region: str) -> str:
    """Return the E.164 form of ``raw`` (national format resolved against ``region``)."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("empty number")
    try:
        num = phonenumbers.parse(raw.strip(), region)
    except phonenumbers.NumberParseException as e:
        raise ValueError("invalid number") from e
    if not phonenumbers.is_valid_number(num):
        raise ValueError("invalid number")
    return phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.E164)


def mask_number(e164: str) -> str:
    """Keep the leading '+' and the last 3 digits only: '+61412345678' -> '+*********678'."""
    digits = e164.lstrip("+")
    return ("+" if e164.startswith("+") else "") + "*" * max(len(digits) - 3, 0) + digits[-3:]
