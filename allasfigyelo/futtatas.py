"""Egy ütemezett kör: engedélyezőlista, lekérés, mentés, összevetés, napló."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import engedelyezes, feed, osszevetes
from .db import ido
from .halozat import LekeresHiba, RobotsTiltja, Valasz  # noqa: F401

BUDAPEST = ZoneInfo("Europe/Budapest")
UTEMEZES = ((8, 0), (18, 30))
FELTETEL_NAP = 90


def tiltott_leker(url):
    """Alapértelmezés: hálózatra csak a kifejezetten átadott lekérő mehet."""
    raise LekeresHiba("hálózati lekérés kikapcsolva")


def kimaradt(elozo, most):
    """Igaz, ha az előző kör óta egynél több ütemezett időpont telt el."""
    if most - elozo > timedelta(days=7):
        return True
    db, nap = 0, elozo.astimezone(BUDAPEST).date()
    while nap <= most.astimezone(BUDAPEST).date():
        for ora, perc in UTEMEZES:
            t = datetime(nap.year, nap.month, nap.day, ora, perc, tzinfo=BUDAPEST)
            db += elozo < t <= most
        nap += timedelta(days=1)
    return db > 1


def _naplo(con, kor_id, f, t, eredmeny, kod=None, adat=None, hiba=None):
    return con.execute(
        "INSERT INTO runs (kor_id, source_id, idopont, eredmeny, http_kod, elemszam, "
        "legregebbi, legujabb, hiba) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (kor_id, f["id"], t, eredmeny, kod,
         adat.elemszam if adat else None, adat.legregebbi if adat else None,
         adat.legujabb if adat else None, hiba)).lastrowid


def _ment(con, f, run_id, t, hirdetesek):
    elso = not con.execute("SELECT 1 FROM runs WHERE source_id = ? AND eredmeny = 'sikeres' "
                           "AND id <> ?", (f["id"], run_id)).fetchone()
    uj = 0
    for h in hirdetesek:
        cur = con.execute(
            "UPDATE jobs SET cim = ?, ceg = ?, helyszin = ?, "
            "kozzetetel_datuma = COALESCE(?, kozzetetel_datuma), utolso_lattuk = ? "
            "WHERE source_id = ? AND link = ?",
            (h.cim, h.ceg, h.helyszin, h.kozzetetel, t, f["id"], h.link))
        if cur.rowcount == 0:
            con.execute(
                "INSERT INTO jobs (source_id, cim, ceg, helyszin, kozzetetel_datuma, link, "
                "elso_lattuk, utolso_lattuk, elso_futas_id, statusz) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (f["id"], h.cim, h.ceg, h.helyszin, h.kozzetetel, h.link, t, t, run_id,
                 "alapállapot" if elso else "új"))
            uj += 0 if elso else 1
    return uj, elso


def _forras(con, kor_id, f, leker, most):
    """(run_id, sikeres-e, részletsor)."""
    t = ido(most)
    hatar = (most.astimezone(BUDAPEST).date() - timedelta(days=FELTETEL_NAP)).isoformat()
    kod = adat = None
    try:
        if (f["feltetelek_ellenorizve"] or "") < hatar:
            raise LekeresHiba("lejárt feltétel-ellenőrzés, nincs lekérés")
        if f["modszer"] not in feed.FELDOLGOZOK:
            raise LekeresHiba(f"nem támogatott módszer: {f['modszer']}")
        v = leker(f["url"])
        kod = v.kod
        if kod in (403, 429):
            with con:
                con.execute("UPDATE sources SET statusz = 'felfüggesztett' WHERE id = ?", (f["id"],))
            raise LekeresHiba(f"HTTP {kod}, forrás felfüggesztve")
        if kod != 200:
            raise LekeresHiba(f"HTTP {kod}")
        adat = feed.FELDOLGOZOK[f["modszer"]](v.tartalom)
        if adat.elemszam == 0:
            raise LekeresHiba("HTTP 200, 0 hirdetés")
    except RobotsTiltja as e:  # a tiltás visszavonja az engedélyt, a felhasználó dönt újra
        with con:
            con.execute("UPDATE sources SET statusz = 'ellenőrzendő', robots_eredmeny = 'tiltja' "
                        "WHERE id = ?", (f["id"],))
        hiba = str(e)
    except (LekeresHiba, feed.FeedHiba) as e:
        hiba = str(e)
    except Exception as e:  # az üzenet tartalmat idézhet, ezért csak a típusa
        hiba = f"váratlan hiba ({type(e).__name__})"
    else:
        with con:
            run_id = _naplo(con, kor_id, f, t, "sikeres", kod, adat)
            uj, elso = _ment(con, f, run_id, t, adat.hirdetesek)
        megj = "alapállapot" if elso else f"{uj} új"
        return run_id, True, f"{f['nev']}: sikeres, {adat.elemszam} elem, {megj}"
    with con:
        run_id = _naplo(con, kor_id, f, t, "nem ellenőrizhető", kod, adat, hiba)
    return run_id, False, f"{f['nev']}: nem ellenőrizhető ({hiba})"


def kor(con, engedelyezo_ut=None, leker=tiltott_leker, most=None, kiir=print):
    """Egy kör lefuttatása. Visszaadja az összegzést: OK, WARN vagy FAIL."""
    most = most or datetime.now(timezone.utc)
    elozo = con.execute("SELECT MAX(kezdes) FROM korok").fetchone()[0]
    with con:
        kor_id = con.execute("INSERT INTO korok (kezdes) VALUES (?)", (ido(most),)).lastrowid
    reszletek, warn, fail = [], False, False
    if elozo and kimaradt(datetime.fromisoformat(elozo).replace(tzinfo=timezone.utc), most):
        warn = True
        reszletek.append(f"kimaradt ütemezett futás (előző kör: {elozo} UTC)")

    forrasok = con.execute(
        "SELECT * FROM sources WHERE statusz = 'engedélyezett' ORDER BY id").fetchall()
    try:
        lista = engedelyezes.betolt(engedelyezo_ut or engedelyezes.ALAP_UT)
        hianyzik = [f["nev"] for f in forrasok if f["url"] not in lista]
        if hianyzik:
            raise engedelyezes.EngedelyezesiHiba(
                "nincs az engedélyezőlistán: " + ", ".join(hianyzik))
    except engedelyezes.EngedelyezesiHiba as e:
        fail, forrasok = True, []
        reszletek.append(f"engedélyezőlista: {e}; nem történt lekérés")

    futasok, sikeres = {}, 0
    if not fail and not forrasok:
        warn = True
        reszletek.append("nincs engedélyezett forrás")
    for f in forrasok:
        run_id, ok, sor = _forras(con, kor_id, f, leker, most)
        futasok[f["id"]] = run_id
        sikeres += ok
        warn |= not ok
        reszletek.append(sor)
    if forrasok and not sikeres:
        fail = True
    if futasok:
        osszevetes.osszevet(con, futasok)

    osszegzes = "FAIL" if fail else "WARN" if warn else "OK"
    with con:
        con.execute("UPDATE korok SET vege = ?, osszegzes = ? WHERE id = ?",
                    (ido(datetime.now(timezone.utc)), osszegzes, kor_id))
    helyi = most.astimezone(BUDAPEST).strftime("%Y-%m-%d %H:%M")
    kiir(f"{helyi} {osszegzes} | {len(forrasok)} forrás, {sikeres} sikeres")
    for r in reszletek:
        kiir(f"  {r}")
    return osszegzes
