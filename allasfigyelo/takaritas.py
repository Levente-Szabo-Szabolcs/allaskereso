"""Régi sorok törlése."""
from datetime import datetime, timedelta, timezone

from .db import ido

HIRDETES_NAP = 60   # ennyi napja nem látott hirdetés törlődik
FUTAS_NAP = 365     # ennél régebbi futásnapló törlődik


def takarit(con, most=None):
    most = most or datetime.now(timezone.utc)
    with con:
        j = con.execute("DELETE FROM jobs WHERE utolso_lattuk < ?",
                        (ido(most - timedelta(days=HIRDETES_NAP)),)).rowcount
        k = con.execute("DELETE FROM korok WHERE kezdes < ?",
                        (ido(most - timedelta(days=FUTAS_NAP)),)).rowcount
    return j, k
