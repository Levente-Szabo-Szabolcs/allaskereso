"""Összevetés nagy portálokkal, csak az adatbázis alapján."""
import re
import unicodedata

VAN, NINCS, NEM_TUDNI = "megtaláltuk máshol", "nem találtuk máshol", "nem ellenőrizhető"

# A checks_nem_talaltuk_* trigger feltétele; a trigger a végső őr, ez csak előre jelzi.
NEM_TALALT_FELTETEL = """
SELECT EXISTS (
  SELECT 1 FROM runs r JOIN sources s ON s.id = r.source_id JOIN jobs j ON j.id = :job
  WHERE r.id = :run AND r.eredmeny = 'sikeres'
    AND s.feed_lefedettseg = 'teljes'
    AND r.legregebbi IS NOT NULL
    AND COALESCE(j.kozzetetel_datuma, j.elso_lattuk) > r.legregebbi
    AND unixepoch(r.idopont) - max(unixepoch(j.elso_lattuk),
                                   COALESCE(unixepoch(j.kozzetetel_datuma), 0)) >= 172800)
"""


def _norm(szoveg):
    szoveg = unicodedata.normalize("NFC", szoveg or "").casefold()
    return " ".join(re.findall(r"\w+", szoveg))


def _ceg(szoveg):
    return re.sub(r" (kft|zrt|nyrt|bt|rt)$", "", _norm(szoveg))


def egyezik(a, b):
    """VAN, NINCS, vagy NEM_TUDNI, ha azonos cím mellett hiányzik a cég."""
    if _norm(a["cim"]) != _norm(b["cim"]):
        return NINCS
    h1, h2 = _norm(a["helyszin"]), _norm(b["helyszin"])
    if h1 and h2 and h1 not in h2 and h2 not in h1:
        return NINCS
    c1, c2 = _ceg(a["ceg"]), _ceg(b["ceg"])
    if not c1 or not c2:
        return NEM_TUDNI
    return VAN if c1 == c2 else NINCS


def _allapot(con, job, jeloltek, run_id, sikeres):
    if not sikeres:
        return NEM_TUDNI
    talalatok = [egyezik(job, m) for m in jeloltek.get(_norm(job["cim"]), [])]
    if VAN in talalatok:
        return VAN
    if NEM_TUDNI in talalatok:
        return NEM_TUDNI
    if con.execute(NEM_TALALT_FELTETEL, {"job": job["id"], "run": run_id}).fetchone()[0]:
        return NINCS
    return NEM_TUDNI


def osszevet(con, futasok):
    """futasok: {source_id: run_id} a mostani körből. Csak a nagy portálok számítanak."""
    with con:
        for sid, run_id in futasok.items():
            if not con.execute("SELECT nagy_portal FROM sources WHERE id = ?", (sid,)).fetchone()[0]:
                continue
            sikeres = con.execute("SELECT eredmeny FROM runs WHERE id = ?",
                                  (run_id,)).fetchone()[0] == "sikeres"
            jeloltek = {}
            for m in con.execute("SELECT * FROM jobs WHERE source_id = ?", (sid,)):
                jeloltek.setdefault(_norm(m["cim"]), []).append(m)
            for j in con.execute("SELECT * FROM jobs WHERE source_id <> ?", (sid,)).fetchall():
                con.execute(
                    "INSERT INTO checks (job_id, ellenorzott_source_id, run_id, allapot) "
                    "VALUES (?, ?, ?, ?) ON CONFLICT (job_id, ellenorzott_source_id) DO UPDATE "
                    "SET run_id = excluded.run_id, allapot = excluded.allapot "
                    "WHERE checks.allapot <> 'megtaláltuk máshol'",
                    (j["id"], sid, run_id, _allapot(con, j, jeloltek, run_id, sikeres)))


def hirdetes_allapot(con, job_id):
    """(összesített állapot, [nem ellenőrizhető portálok nevei])."""
    allapot = con.execute("SELECT allapot FROM hirdetes_allapot WHERE job_id = ?",
                          (job_id,)).fetchone()[0]
    hianyzo = [r[0] for r in con.execute(
        "SELECT portal_nev FROM portal_allapot WHERE job_id = ? AND allapot = ? "
        "ORDER BY portal_nev", (job_id, NEM_TUDNI))]
    return allapot, hianyzo
