"""Bemutató kitalált adatokkal, ideiglenes adatbázisban, hálózat nélkül."""
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import db, felulet, futtatas

MINTA = Path(__file__).resolve().parent.parent / "tests" / "fixtures"
FORRASOK = (("kis.example", "https://kis.example/feed", "rss", "kis.xml"),
            ("portal1.example", "https://portal1.example/rss", "rss", "portal1.xml"),
            ("kozvetito.example", "https://kozvetito.example/sitemap_jobs.xml", "sitemap", "sitemap.xml"))


def feltolt(mappa):
    """Kitalált adatbázis a mintafájlokból; visszaadja az útvonalát."""
    ut, lista = Path(mappa) / "demo.db", Path(mappa) / "lista.yaml"
    lista.write_text("sources:\n" + "".join(f"  - name: {n}\n    url: {u}\n" for n, u, _, _ in FORRASOK))
    db.init(ut)
    con = db.kapcsolat(ut)
    with con:
        con.executemany("INSERT INTO sources (nev, url, modszer, feltetelek_ellenorizve, robots_eredmeny, "
                        "statusz) VALUES (?, ?, ?, ?, 'engedi', 'engedélyezett')",
                        [(n, u, m, date.today().isoformat()) for n, u, m, _ in FORRASOK])
    fajlok = {u: f for _, u, _, f in FORRASOK}

    def leker(url):
        return futtatas.Valasz(200, (MINTA / fajlok[url]).read_bytes())

    most = datetime.now(timezone.utc)
    futtatas.kor(con, lista, leker, most - timedelta(hours=1), lambda s: None)
    fajlok[FORRASOK[0][1]] = "kis_bovult.xml"
    futtatas.kor(con, lista, leker, most, lambda s: None)
    con.close()
    return ut


def indit(port):
    with tempfile.TemporaryDirectory() as d:
        felulet.indit(feltolt(d), port, demo=True)
