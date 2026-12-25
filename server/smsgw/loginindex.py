"""Server-wide sign-in lookup index of phone numbers (phone sign-in, spec D5): ``sims.login_bidx`` and ``accounts.mobile_bidx``.

The value indexed is always the E.164 form (``phone.normalise_number`` against ``DEFAULT_REGION``). A SIM number that does not
parse simply gets no index (it cannot identify its account). ``backfill_sims`` fills the index for SIM rows written before
migration 0016; it is idempotent and runs from the migration (when the master key is available) and at every start."""
from __future__ import annotations

import logging
from typing import Optional

from sqlalchemy import select, update

from .crypto.envelope import EnvelopeCrypto
from .phone import normalise_number

log = logging.getLogger(__name__)


def e164_or_none(raw: Optional[str], region: str) -> Optional[str]:
    if not raw:
        return None
    try:
        return normalise_number(raw, region)
    except ValueError:
        return None


def sim_login_bidx(crypto: EnvelopeCrypto, number: Optional[str], region: str) -> Optional[str]:
    e164 = e164_or_none(number, region)
    return crypto.login_bidx(e164) if e164 else None


def backfill_sims(conn, crypto: EnvelopeCrypto, region: str) -> int:
    """Writes ``login_bidx`` for every SIM row that has a number but no index yet. Returns the number of rows indexed."""
    from sqlalchemy import column, table
    sims = table("sims", column("id"), column("device_id"), column("number_enc"), column("login_bidx"))
    rows = conn.execute(select(sims.c.id, sims.c.device_id, sims.c.number_enc)
                        .where(sims.c.number_enc.is_not(None), sims.c.login_bidx.is_(None))).all()
    n = 0
    for sid, device_id, enc in rows:
        try:
            num = crypto.decrypt(enc, device_id.encode()).decode()
        except Exception:  # noqa: BLE001  (a row under another master key: left alone)
            continue
        bidx = sim_login_bidx(crypto, num, region)
        if bidx:
            conn.execute(update(sims).where(sims.c.id == sid).values(login_bidx=bidx))
            n += 1
    if n:
        log.info("loginindex: indexed %d SIM numbers", n)
    return n
