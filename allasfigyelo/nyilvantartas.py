"""A forrásnyilvántartás (CSV) feldolgozása.

Az engedélyezőlistát ez a modul nem írja: a `yaml` csak kiírja a beillesztendő
sorokat, a fájlba a felhasználó másolja be őket.
"""
import csv
import sqlite3
from datetime import date
from pathlib import Path

ALAP_UT = Path(__file__).resolve().parent.parent / "forrasnyilvantartas.csv"
OSZLOPOK = ("nev", "kategoria", "url_megadott", "url_ellenorizve", "feed_url", "modszer",
            "nagy_portal", "robots_txt", "feltetelek_url", "feltetelek_olvasva", "dontes",
            "lejarat", "megjegyzes")
MODSZEREK = ("rss", "atom", "json", "sitemap", "html", "kézi")
_TILTOTT = set("\"'#[]{}")   # ezeket az engedélyezőlista-beolvasó nem fogadja el


class NyilvantartasHiba(Exception):
    pass


def beolvas(ut=None):
    ut = Path(ut or ALAP_UT)
    try:
        with ut.open(encoding="utf-8", newline="") as f:
            olvaso = csv.DictReader(f)
            hianyzo = [o for o in OSZLOPOK if o not in (olvaso.fieldnames or [])]
            if hianyzo:
                raise NyilvantartasHiba(f"hiányzó oszlop: {', '.join(hianyzo)}")
            return [{k: (v or "").strip() for k, v in s.items()} for s in olvaso]
    except FileNotFoundError:
        raise NyilvantartasHiba(f"nem található: {ut}") from None
    except (OSError, UnicodeDecodeError, csv.Error) as e:
        raise NyilvantartasHiba(f"nem olvasható: {ut} ({type(e).__name__})") from None


def ellenoriz(sor):
    """(forrásadatok, None), vagy (None, a kihagyás oka). Csak engedélyezett döntésű sor jó."""
    if sor["dontes"] != "engedélyezett":
        return None, f"döntés: {sor['dontes'] or 'üres'}"
    if not sor["nev"]:
        return None, "nincs név"
    if not sor["feed_url"].startswith("https://"):
        return None, "nincs https:// feed_url"
    if any(c in _TILTOTT for c in sor["nev"] + sor["feed_url"]) or " " in sor["feed_url"]:
        return None, "nem megengedett karakter a névben vagy a címben"
    modszer = sor["modszer"] or "rss"
    if modszer not in MODSZEREK:
        return None, f"ismeretlen módszer: {modszer}"
    if sor["nagy_portal"] not in ("0", "1", ""):
        return None, "a nagy_portal 0 vagy 1 lehet"
    datum = None
    if sor["feltetelek_olvasva"]:
        try:
            datum = date.fromisoformat(sor["feltetelek_olvasva"])
        except ValueError:
            return None, "hibás feltetelek_olvasva dátum (ÉÉÉÉ-HH-NN kell)"
        if datum > date.today():
            return None, "a feltetelek_olvasva dátum a jövőben van"
    return {"nev": sor["nev"], "url": sor["feed_url"], "modszer": modszer,
            "nagy_portal": int(sor["nagy_portal"] == "1"),
            "feltetelek": datum.isoformat() if datum else None}, None


def importal(con, sorok, lista):
    """Engedélyezett döntésű, engedélyezőlistán szereplő sorok felvétele 'ellenőrzendő' státusszal.

    Visszaad: (felvett nevek, [(név, ok)] kihagyottak).
    """
    felvett, kihagyott = [], []
    for sor in sorok:
        adat, ok = ellenoriz(sor)
        if ok:
            kihagyott.append((sor["nev"] or "?", ok))
            continue
        if adat["url"] not in lista:
            kihagyott.append((adat["nev"], "nincs az engedélyezőlistán"))
            continue
        meglevo = con.execute("SELECT nev, url FROM sources WHERE nev = ? OR url = ?",
                              (adat["nev"], adat["url"])).fetchone()
        if meglevo:
            ok = ("már felvéve" if tuple(meglevo) == (adat["nev"], adat["url"])
                  else "a név vagy a cím már másik forrásnál szerepel")
            kihagyott.append((adat["nev"], ok))
            continue
        try:
            with con:
                con.execute("INSERT INTO sources (nev, url, modszer, nagy_portal, "
                            "feltetelek_ellenorizve) VALUES (?, ?, ?, ?, ?)",
                            (adat["nev"], adat["url"], adat["modszer"], adat["nagy_portal"],
                             adat["feltetelek"]))
        except sqlite3.IntegrityError as e:
            kihagyott.append((adat["nev"], f"elutasítva: {e}"))
            continue
        felvett.append(adat["nev"])
    return felvett, kihagyott


def yaml(sorok):
    """(az engedélyezőlista teljes szövege, [(név, ok)] kihagyottak)."""
    reszek, kihagyott = [f"# forrasnyilvantartas.csv alapján, {date.today().isoformat()}",
                         "sources:"], []
    for sor in sorok:
        adat, ok = ellenoriz(sor)
        if ok:
            kihagyott.append((sor["nev"] or "?", ok))
            continue
        reszek += [f"  - name: {adat['nev']}", f"    url: {adat['url']}"]
    return "\n".join(reszek) + "\n", kihagyott
