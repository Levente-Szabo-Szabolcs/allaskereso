"""HTTP-lekérés. A robots.txt ellenőrzése a letöltés része, nem kerülhető meg.

Nincs süti, proxy, bejelentkezés és újrapróbálkozás.
"""
from http.cookiejar import DefaultCookiePolicy
from typing import NamedTuple
from urllib.parse import urljoin, urlsplit

import requests

from . import robots

AGENT = "allasfigyelo"
MAX_MERET = 10 * 1024 * 1024
MAX_ATIRANYITAS = 5


class Valasz(NamedTuple):
    kod: int
    tartalom: bytes


class LekeresHiba(Exception):
    """Az üzenet a naplóba kerül: csak kód vagy rövid ok."""


class RobotsTiltja(LekeresHiba):
    pass


class _Elutasitva(Exception):
    """403/429: a hívó felfüggeszti a forrást."""

    def __init__(self, kod):
        self.kod = kod


def _get(url, user_agent):
    """Egyetlen kérés, átirányítás nélkül: (kód, fejlécek, tartalom)."""
    try:
        with requests.Session() as s:
            s.trust_env = False  # se környezeti proxy, se .netrc
            s.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))
            s.headers["User-Agent"] = user_agent
            with s.get(url, timeout=(10, 30), stream=True, allow_redirects=False) as v:
                adat = bytearray()
                for resz in v.iter_content(65536):
                    adat += resz
                    if len(adat) > MAX_MERET:
                        raise LekeresHiba("túl nagy válasz")
                return v.status_code, v.headers, bytes(adat)
    except requests.Timeout:
        raise LekeresHiba("időtúllépés") from None
    except requests.RequestException:
        raise LekeresHiba("hálózati hiba") from None


def _hoszt(url):
    return (urlsplit(url).hostname or "").removeprefix("www.")


class Lekero:
    """leker(url) -> Valasz. Minden cím előtt, átirányításnál is, robots.txt-t néz."""

    def __init__(self, kapcsolat):
        self.user_agent = f"{AGENT}/1.0 (+mailto:{kapcsolat})"

    def __call__(self, url):
        try:
            return self._kovet(url, robots_nez=True)
        except _Elutasitva as e:
            return Valasz(e.kod, b"")

    def _kovet(self, url, robots_nez):
        for _ in range(MAX_ATIRANYITAS + 1):
            if robots_nez:
                self._robots(url)
            kod, fejlec, tartalom = _get(url, self.user_agent)
            if kod in (403, 429):
                raise _Elutasitva(kod)
            if kod not in (301, 302, 303, 307, 308):
                if not robots_nez and "html" in fejlec.get("Content-Type", "").lower() and kod == 200:
                    raise LekeresHiba("robots.txt nem ellenőrizhető")
                return Valasz(kod, tartalom)
            uj = urljoin(url, fejlec.get("Location", ""))
            if urlsplit(uj).scheme != "https" or _hoszt(uj) != _hoszt(url):
                raise LekeresHiba("átirányítás más oldalra")
            url = uj
        raise LekeresHiba("túl sok átirányítás")

    def _robots(self, url):
        r = urlsplit(url)
        v = self._kovet(f"{r.scheme}://{r.netloc}/robots.txt", robots_nez=False)
        if v.kod in (404, 410):
            return
        if v.kod != 200:
            raise LekeresHiba(f"robots.txt nem ellenőrizhető (HTTP {v.kod})")
        if not robots.engedi(v.tartalom.decode("utf-8", "replace"), url, AGENT):
            raise RobotsTiltja("robots.txt tiltja")
