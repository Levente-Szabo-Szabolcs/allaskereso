"""SQLite-kapcsolat és közös időformátum."""
import os
import sqlite3
from datetime import timezone
from pathlib import Path

ALAP_UT = Path(__file__).resolve().parent.parent / "data" / "allasfigyelo.db"
SEMA = Path(__file__).with_name("schema.sql")


def ido(dt):
    """UTC időpont az adatbázis formátumában."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def kapcsolat(ut=None):
    con = sqlite3.connect(ut or ALAP_UT)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def init(ut=None):
    """Létrehozza az adatbázist. Meglévő adatbázishoz nem nyúl."""
    ut = Path(ut or ALAP_UT)
    ut.parent.mkdir(mode=0o700, exist_ok=True)
    try:
        os.close(os.open(ut, os.O_CREAT | os.O_EXCL, 0o600))
    except FileExistsError:
        return False
    con = kapcsolat(ut)
    try:
        con.executescript("BEGIN;" + SEMA.read_text(encoding="utf-8") + "COMMIT;")
    except BaseException:
        con.close()
        ut.unlink()
        raise
    con.close()
    return True
