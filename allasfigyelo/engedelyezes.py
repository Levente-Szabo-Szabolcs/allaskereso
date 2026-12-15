"""Az engedélyezőlista beolvasása.

A fájlt a felhasználó kezeli; ez a modul csak olvassa. Új függőség nélkül,
szándékosan csak egy szűk YAML-formát fogad el, minden más hiba:

    sources:
      - name: forrás neve
        url: https://...
"""
import re
from pathlib import Path

ALAP_UT = Path("/etc/allasfigyelo/approved_sources.yaml")

_NEV = re.compile(r"  - name: (.+)")
_URL = re.compile(r"    url: (\S+)")


class EngedelyezesiHiba(Exception):
    pass


def _ertek(nyers):
    nyers = nyers.strip()
    if len(nyers) >= 2 and nyers[0] == nyers[-1] and nyers[0] in "'\"":
        nyers = nyers[1:-1]
    if not nyers or any(c in nyers for c in "\"'#[]{}"):
        raise EngedelyezesiHiba("hibás érték")
    return nyers


def betolt(ut=None):
    """{url: név}. Hibás, hiányzó vagy üres lista esetén EngedelyezesiHiba."""
    ut = ut or ALAP_UT
    try:
        szoveg = Path(ut).read_text(encoding="utf-8")
    except FileNotFoundError:
        raise EngedelyezesiHiba(f"nem található: {ut}") from None
    except (OSError, UnicodeDecodeError) as e:
        raise EngedelyezesiHiba(f"nem olvasható: {ut} ({type(e).__name__})") from None
    sorok = [s.rstrip() for s in szoveg.splitlines()
             if s.strip() and not s.lstrip().startswith("#")]
    if not sorok or sorok[0] != "sources:":
        raise EngedelyezesiHiba(f"hibás formátum: {ut} (az első sor 'sources:' kell legyen)")
    if (len(sorok) - 1) % 2:
        raise EngedelyezesiHiba(f"hibás formátum: {ut}")
    lista = {}
    for i in range(1, len(sorok), 2):
        n, u = _NEV.fullmatch(sorok[i]), _URL.fullmatch(sorok[i + 1])
        if not n or not u:
            raise EngedelyezesiHiba(f"hibás formátum: {ut}, {i + 1}. bejegyzéssor")
        nev, url = _ertek(n[1]), _ertek(u[1])
        if not url.startswith("https://"):
            raise EngedelyezesiHiba(f"csak https:// cím engedélyezett: {nev}")
        if url in lista:
            raise EngedelyezesiHiba(f"ismétlődő cím: {nev}")
        lista[url] = nev
    if not lista:
        raise EngedelyezesiHiba(f"üres engedélyezőlista: {ut}")
    return lista
