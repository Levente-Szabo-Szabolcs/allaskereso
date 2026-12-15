"""Szűrés a tárolt hirdetések között, és keresőlinkek külső portálokhoz.

A külső linkeket a felhasználó nyitja meg a böngészőjében; a program ezeket az
oldalakat nem kéri le.
"""
import re
import unicodedata
from typing import NamedTuple
from urllib.parse import quote, urlencode

KATEGORIAK = (
    ("Logisztika", "logisztika, raktár, fuvar, szállítmány, supply chain"),
    ("Koordinátor", "koordinátor, coordinator"),
    ("Adminisztrátor", "adminisztrátor, ügyintéző, administrator"),
    ("Elemző", "elemző, analyst"),
    ("IT-belépő", "service desk, helpdesk, it support, trainee, junior"),
)


class Terulet(NamedTuple):
    nev: str
    telepulesek: tuple      # szűréshez
    kozpont: str            # LinkedIn, Indeed
    profession: int         # megyekód


TERULETEK = {
    "vas": Terulet("Vas", ("szombathely", "koszeg", "sarvar", "kormend", "celldomolk", "szentgotthard",
                           "vasvar", "lukacshaza", "repcelak", "csepreg", "buk", "vas megye"), "Szombathely", 41),
    "gyms": Terulet("Győr-Moson-Sopron", ("gyor", "sopron", "mosonmagyarovar", "csorna", "kapuvar",
                                          "fertod", "gyor moson sopron"), "Győr", 31),
    "zala": Terulet("Zala", ("zalaegerszeg", "nagykanizsa", "keszthely", "lenti", "zalaszentgrot",
                             "heviz", "letenye", "zala megye"), "Zalaegerszeg", 43),
    "tav": Terulet("Távmunka", ("tavmunka", "home office", "remote", "otthoni"), "", 0),
}


def norm(szoveg):
    """Kisbetűs, ékezet nélküli szavak: a sitemapból olvasott címek is így kereshetők."""
    szoveg = unicodedata.normalize("NFD", (szoveg or "").casefold())
    szoveg = "".join(c for c in szoveg if not unicodedata.combining(c))
    return " ".join(re.findall(r"\w+", szoveg))


def kifejezesek(szoveg):
    return [k.strip() for k in (szoveg or "").split(",") if norm(k)]


def _helyszin(cim, hely, telepulesek):
    """True/False, vagy None, ha a helyszín nem ismert."""
    szoveg = f" {cim} {hely} "
    # A cím ragozott alakot is tartalmazhat (pl. Győrben), ezért szó elejére illesztünk
    if any(f" {t}" in szoveg for t in telepulesek):
        return True
    return False if hely else None


def keres(con, q="", nem="", terulet="", forras="", csak_uj=False, ismeretlen=True):
    """Szűrt hirdetések, legújabb elöl. Azonos cím és cég több forrásból egy sor."""
    kell, tilos = [norm(k) for k in kifejezesek(q)], [norm(k) for k in kifejezesek(nem)]
    t = TERULETEK.get(terulet)
    sorok, latott = [], {}
    for j in con.execute("SELECT j.*, s.nev AS forras FROM jobs j JOIN sources s ON s.id = j.source_id "
                         "ORDER BY COALESCE(j.kozzetetel_datuma, j.elso_lattuk) DESC, j.id"):
        cim, hely = norm(j["cim"]), norm(j["helyszin"])
        szoveg = f"{cim} {norm(j['ceg'])}"
        if (kell and not any(k in szoveg for k in kell)) or any(k in szoveg for k in tilos):
            continue
        if (forras and j["forras"] != forras) or (csak_uj and j["statusz"] != "új"):
            continue
        hely_ok = _helyszin(cim, hely, t.telepulesek) if t else True
        if hely_ok is False or (hely_ok is None and not ismeretlen):
            continue
        sor = dict(j, hely_ismeretlen=hely_ok is None, tovabbi=[])
        kulcs = (cim, norm(j["ceg"]), hely)
        if j["ceg"] and kulcs in latott:
            latott[kulcs]["tovabbi"].append((j["forras"], j["link"]))
            continue
        latott[kulcs] = sor
        sorok.append(sor)
    return sorok


def _profession(k, t, tav):
    a = ["0"] * 41
    a[0], a[3] = "1", quote(k, safe="") or "0"
    a[2] = str(t.profession) if t else "0"
    a[36] = "6" if tav else "0"
    a[40] = "8"  # elmúlt hét
    return "https://www.profession.hu/allasok/" + ",".join(a)


def _linkedin(k, t, tav):
    p = {"keywords": k, "location": t.kozpont if t and not tav else "Hungary", "f_TPR": "r604800"}
    p.update({"f_WT": "2"} if tav else {"distance": "25"} if t else {})
    return "https://www.linkedin.com/jobs/search/?" + urlencode(p)


def _indeed(k, t, tav):
    p = {"q": k, "l": "Távmunka" if tav else t.kozpont if t else "", "fromage": "7"}
    if t and not tav:
        p["radius"] = "50"
    return "https://hu.indeed.com/jobs?" + urlencode(p)


def _logijobs(k, t, tav):
    return "https://logijobs.hu/logisztikai-allasok/?" + urlencode(
        {"search_keywords": k, "search_location": t.kozpont if t else ""})


PORTALOK = (("Profession.hu", _profession), ("LinkedIn", _linkedin), ("Indeed", _indeed),
            ("logijobs.hu", _logijobs))
EGYEB = (("No Fluff Jobs", "https://nofluffjobs.com/hu/"), ("WHC Heads", "https://whc.hu/en/heads/jobs"))

# Cégek saját karrieroldala (a felhasználó által ellenőrzött címek, 2026-12-15)
CEGEK = (
    ("Schaeffler", "Schaeffler",
     (("saját karrieroldal (minden ország)",
       "https://jobs.schaeffler.com/?locale=en_US&currentPage=1&pageSize=30"),)),
    ("TDK (Szombathely)", "TDK Hungary",
     (("saját karrieroldal", "https://karrier.tdkszombathely.hu/search/?createNewAlert=false&q="
       "&optionsFacetsDD_customfield2=&optionsFacetsDD_customfield4="),
      ("Profession.hu céglap", "https://www.profession.hu/cegek/tdk-hungary-components-kft"))),
    ("SCHOTT (Lukácsháza)", "SCHOTT",
     ()),  # a saját portál 2026-12-15-én nem volt elérhető; később pótolandó
)


def ceg_linkek():
    """[(cég, [(felirat, url)])]; a LinkedIn-keresés cégnévre szól."""
    return [(nev, [*linkek, ("LinkedIn", "https://www.linkedin.com/jobs/search/?" + urlencode(
        {"keywords": kulcs, "location": "Szombathely", "distance": "25"}))]) for nev, kulcs, linkek in CEGEK]


def portal_linkek(q="", terulet=""):
    """[(portál, [(kifejezés, url)])], kifejezésenként egy kereséssel."""
    t = TERULETEK.get(terulet)
    szavak = kifejezesek(q)[:6] or [""]
    return [(nev, [(k or "minden állás", f(k, t, terulet == "tav")) for k in szavak])
            for nev, f in PORTALOK]
