"""Használat: python -m allasfigyelo <parancs>"""
import argparse
import sys
from datetime import date

from . import config, db, engedelyezes, felulet, futtatas, halozat, nyilvantartas, osszevetes, takaritas

STATUSZOK = ("ellenőrzendő", "engedélyezett", "felfüggesztett", "letiltott")
ROBOTS = ("engedi", "tiltja", "nincs robots.txt", "nem ellenőrizhető")
LEFEDETTSEG = ("nem mért", "részhalmaz", "teljes")


def _parancsok():
    p = argparse.ArgumentParser(prog="allasfigyelo")
    al = p.add_subparsers(dest="parancs", required=True)
    al.add_parser("init", help="adatbázis létrehozása")
    al.add_parser("futtat", help="egy kör az engedélyezett forrásokkal")
    al.add_parser("takarit", help="régi sorok törlése")
    al.add_parser("lista", help="tárolt hirdetések")
    x = al.add_parser("felulet", help="keresőfelület a böngészőben, csak ezen a gépen")
    x.add_argument("--port", type=int, default=8765)
    x.add_argument("--demo", action="store_true", help="kitalált adatokkal")
    f = al.add_parser("forras", help="források kezelése").add_subparsers(dest="muvelet", required=True)
    f.add_parser("lista")
    x = f.add_parser("hozzaad", help="csak engedélyezőlistán szereplő URL")
    x.add_argument("nev")
    x.add_argument("url")
    x.add_argument("--nagy-portal", action="store_true")
    for nev, sugo in (("import", "engedélyezett sorok felvétele a nyilvántartásból"),
                      ("yaml", "engedélyezőlista-szöveg kiírása a nyilvántartásból")):
        f.add_parser(nev, help=sugo).add_argument("csv", nargs="?", default=None)
    x = f.add_parser("feltetelek", help="a feltételek ellenőrzésének dátuma")
    x.add_argument("nev")
    x.add_argument("datum", nargs="?", type=date.fromisoformat, default=date.today())
    for nev, valasztek in (("robots", ROBOTS), ("statusz", STATUSZOK),
                           ("lefedettseg", LEFEDETTSEG)):
        x = f.add_parser(nev)
        x.add_argument("nev")
        x.add_argument("ertek", choices=valasztek)
    return p


OSZLOP = {"robots": "robots_eredmeny", "statusz": "statusz",
          "lefedettseg": "feed_lefedettseg", "feltetelek": "feltetelek_ellenorizve"}


def _kihagyottak(kihagyott):
    for nev, ok in kihagyott:
        print(f"  kihagyva: {nev} ({ok})", file=sys.stderr)


def _nyilvantartas(a):
    try:
        return nyilvantartas.beolvas(a.csv)
    except nyilvantartas.NyilvantartasHiba as e:
        sys.exit(f"Forrásnyilvántartás: {e}")


def _yaml(a):
    szoveg, kihagyott = nyilvantartas.yaml(_nyilvantartas(a))
    print(szoveg, end="")
    print(f"{szoveg.count('- name:')} forrás. Ez csak kiírás: a fájlba neked kell bemásolnod, "
          "és a régi tartalmát ez felváltja.", file=sys.stderr)
    _kihagyottak(kihagyott)


def _forras(con, a):
    if a.muvelet == "import":
        sorok = _nyilvantartas(a)
        try:
            lista = engedelyezes.betolt()
        except engedelyezes.EngedelyezesiHiba as e:
            sys.exit(f"Engedélyezőlista: {e}")
        felvett, kihagyott = nyilvantartas.importal(con, sorok, lista)
        print(f"Felvéve {len(felvett)} forrás 'ellenőrzendő' státusszal: {', '.join(felvett) or '-'}")
        _kihagyottak(kihagyott)
        return
    if a.muvelet == "lista":
        for s in con.execute("SELECT * FROM sources ORDER BY id"):
            print(f"{s['nev']}{' (nagy portál)' if s['nagy_portal'] else ''}\n  {s['url']}\n"
                  f"  státusz: {s['statusz']} | robots.txt: {s['robots_eredmeny']}"
                  f" | feltételek: {s['feltetelek_ellenorizve'] or 'még nem'}"
                  f" | feed: {s['feed_lefedettseg']}")
        return
    if a.muvelet == "hozzaad":
        try:
            lista = engedelyezes.betolt()
        except engedelyezes.EngedelyezesiHiba as e:
            sys.exit(f"Engedélyezőlista: {e}")
        if a.url not in lista:
            sys.exit("Ez az URL nincs az engedélyezőlistán.")
        with con:
            con.execute("INSERT INTO sources (nev, url, nagy_portal) VALUES (?, ?, ?)",
                        (a.nev, a.url, int(a.nagy_portal)))
        print(f"{a.nev}: felvéve, státusz: ellenőrzendő")
        return
    s = con.execute("SELECT * FROM sources WHERE nev = ?", (a.nev,)).fetchone()
    if not s:
        sys.exit(f"Nincs ilyen forrás: {a.nev}")
    ertek = a.datum.isoformat() if a.muvelet == "feltetelek" else a.ertek
    if a.muvelet == "feltetelek" and a.datum > date.today():
        sys.exit("A dátum nem lehet a jövőben.")
    try:
        with con:
            con.execute(f"UPDATE sources SET {OSZLOP[a.muvelet]} = ? WHERE id = ?", (ertek, s["id"]))
    except db.sqlite3.IntegrityError as e:
        sys.exit(f"Elutasítva: {e}")
    print(f"{s['nev']}: {OSZLOP[a.muvelet]} = {ertek}")


def main():
    a = _parancsok().parse_args()
    if a.parancs == "forras" and a.muvelet == "yaml":  # adatbázis nélkül is működik
        _yaml(a)
        return
    if a.parancs == "felulet" and a.demo:
        from . import demo
        demo.indit(a.port)
        return
    if a.parancs == "init":
        print("Adatbázis létrehozva." if db.init() else "Az adatbázis már létezik, nem változott.")
        return
    if not db.ALAP_UT.exists():
        sys.exit("Nincs adatbázis, előbb: python -m allasfigyelo init")
    if a.parancs == "felulet":
        felulet.indit(db.ALAP_UT, a.port)
        return
    con = db.kapcsolat()
    if a.parancs == "futtat":
        try:
            leker = halozat.Lekero(config.kapcsolat())
        except config.ConfigHiba as e:
            sys.exit(f"FAIL | beállítás: {e}; nem történt lekérés")
        sys.exit(1 if futtatas.kor(con, leker=leker) == "FAIL" else 0)
    elif a.parancs == "takarit":
        j, k = takaritas.takarit(con)
        print(f"Törölve: {j} hirdetés, {k} kör a futásnaplóból")
    elif a.parancs == "lista":
        for j in con.execute("SELECT j.*, s.nev FROM jobs j JOIN sources s ON s.id = j.source_id "
                             "ORDER BY j.elso_lattuk DESC, j.id").fetchall():
            allapot, hianyzo = osszevetes.hirdetes_allapot(con, j["id"])
            if hianyzo and allapot != "nem ellenőrizhető":
                allapot += f" (nem sikerült: {', '.join(hianyzo)})"
            print(f"{j['kozzetetel_datuma'] or '?'} | {j['cim']} | {j['ceg'] or '?'}"
                  f" | {j['helyszin'] or '?'} | {j['nev']} | {j['statusz']} | {allapot}"
                  f"\n  {j['link']}")
    else:
        _forras(con, a)


if __name__ == "__main__":
    main()
