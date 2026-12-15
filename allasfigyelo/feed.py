"""RSS- és sitemap-feldolgozás a szabványos könyvtárral.

Csak cím, cég, helyszín, közzététel és link jut tovább. A leírás, a szerző és a
nyers feed sehová nem kerül.
"""
import html
import re
import xml.etree.ElementTree as ET
from datetime import timezone
from email.utils import parsedate_to_datetime
from typing import NamedTuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .db import ido

_EMAIL = re.compile(r"[\w.+-]+(?:@|%40|\s*[\[(](?:kukac|at)[\])]\s*)[\w-]+(?:\.[\w-]+)+", re.I)
_TELEFON = re.compile(
    r"\+\d[\d\s/().-]{6,}\d"                                    # nemzetközi
    r"|(?<!\d)(?:0036|06)[\s/().-]*(?:\d[\s/().-]*){7,8}\d"     # belföldi
    r"|(?<!\d)\(?(?:20|30|31|50|70)\)?[\s/-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}(?!\d)"  # mobil
)


class FeedHiba(Exception):
    """Az üzenet a naplóba kerül, ezért feedtartalmat nem tartalmazhat."""


class Hirdetes(NamedTuple):
    cim: str
    ceg: str | None
    helyszin: str | None
    kozzetetel: str | None   # UTC időpont, vagy None, ha a feed nem adja meg
    link: str


class Feed(NamedTuple):
    hirdetesek: list
    elemszam: int
    legregebbi: str | None   # None, ha nem minden elemnek van dátuma, vagy nem időrendi
    legujabb: str | None


def tisztit(szoveg):
    szoveg = html.unescape(re.sub(r"<[^>]*>", " ", szoveg or ""))
    szoveg = _TELEFON.sub(" ", _EMAIL.sub(" ", szoveg))
    return re.sub(r"\s+", " ", szoveg).strip(" ,;:|-–") or None


def _link(nyers):
    r = urlsplit((nyers or "").strip())
    if r.scheme not in ("http", "https") or not r.netloc or _EMAIL.search(nyers):
        return None
    query = urlencode([(k, v) for k, v in parse_qsl(r.query, keep_blank_values=True)
                       if not k.lower().startswith("utm_")])
    return urlunsplit((r.scheme, r.netloc, r.path, query, ""))


def _datum(nyers):
    try:
        dt = parsedate_to_datetime((nyers or "").strip())
    except (TypeError, ValueError, IndexError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _gyerek(item, nev):
    """Névtérbe tett mező (pl. job_listing:company) szövege."""
    for c in item:
        if c.tag.startswith("{") and c.tag.split("}", 1)[1] == nev:
            return c.text
    return None


def _gyoker(tartalom):
    if re.search(rb"<!(?:DOCTYPE|ENTITY)", tartalom, re.I):
        raise FeedHiba("hibás feed (DOCTYPE)")
    try:
        return ET.fromstring(tartalom)
    except ET.ParseError:
        raise FeedHiba("hibás feed (XML)") from None


# Csak ezek a csatornák kellenek; a diák- és nyugdíjasmunkát nem mentjük
SITEMAP_CSATORNAK = ("heads", "work")


def feldolgoz_sitemap(tartalom):
    """Állásoldalak címei: /<csatorna>/jobs/<pozíció>-<azonosító>.

    A pozíció a címből olvasható ki, ékezet nélkül. A lastmod módosítási dátum,
    nem közzététel, ezért nem vesszük át.
    """
    gyoker = _gyoker(tartalom)
    if gyoker.tag.rsplit("}", 1)[-1] != "urlset":
        raise FeedHiba("hibás sitemap (nem urlset)")
    hirdetesek = []
    for e in gyoker.findall("{*}url"):
        link = _link(e.findtext("{*}loc"))
        talalat = link and re.fullmatch(
            rf"/(?:{'|'.join(SITEMAP_CSATORNAK)})/jobs/([^/]+)-\d+", urlsplit(link).path)
        cim = tisztit(talalat[1].replace("-", " ")) if talalat else None
        if cim:
            hirdetesek.append(Hirdetes(cim[0].upper() + cim[1:], None, None, None, link))
    return Feed(hirdetesek, len(hirdetesek), None, None)


def feldolgoz(tartalom):
    gyoker = _gyoker(tartalom)
    if gyoker.tag != "rss" or gyoker.find("channel") is None:
        raise FeedHiba("hibás feed (nem RSS)")
    elemek = gyoker.findall("./channel/item")
    hirdetesek, datumok = [], []
    for e in elemek:
        dt = _datum(e.findtext("pubDate"))
        datumok.append(dt)
        cim, link = tisztit(e.findtext("title")), _link(e.findtext("link"))
        if cim and link:
            hirdetesek.append(Hirdetes(cim, tisztit(_gyerek(e, "company")),
                                       tisztit(_gyerek(e, "location")),
                                       ido(dt) if dt else None, link))
    if elemek and not hirdetesek:
        raise FeedHiba("hibás feed (nincs érvényes elem)")
    ismert = [d for d in datumok if d]
    idorendi = all(datumok) and datumok == sorted(datumok, reverse=True)
    return Feed(hirdetesek, len(elemek),
                ido(min(ismert)) if ismert and idorendi else None,
                ido(max(ismert)) if ismert else None)


FELDOLGOZOK = {"rss": feldolgoz, "sitemap": feldolgoz_sitemap}
