"""robots.txt szabályok értelmezése (RFC 9309). Hálózatot nem használ.

A beépített urllib.robotparser nem kezeli a '*' és '$' mintákat az útvonalban,
ezért tiltott címet is engedélyezettnek mutathatna.
"""
import re
from urllib.parse import urlsplit


def _szabalyok(szoveg):
    csoportok, agensek, szabaly_volt = {}, [], False
    for sor in szoveg.lstrip("﻿").splitlines():
        kulcs, kettospont, ertek = sor.split("#", 1)[0].partition(":")
        kulcs, ertek = kulcs.strip().lower(), ertek.strip()
        if not kettospont:
            continue
        if kulcs == "user-agent":
            if szabaly_volt:
                agensek, szabaly_volt = [], False
            agensek.append(ertek.lower())
            csoportok.setdefault(ertek.lower(), [])
        elif kulcs in ("allow", "disallow"):
            szabaly_volt = True
            if ertek:
                for a in agensek:
                    csoportok[a].append((kulcs == "allow", ertek))
    return csoportok


def _illik(minta, cel):
    vege = minta.endswith("$")
    reszek = [re.escape(r) for r in re.sub(r"\*+", "*", minta.removesuffix("$")).split("*")]
    return re.match(".*".join(reszek) + ("$" if vege else ""), cel) is not None


def engedi(szoveg, url, agens):
    r = urlsplit(url)
    cel = (r.path or "/") + (f"?{r.query}" if r.query else "")
    csoportok = _szabalyok(szoveg)
    szabalyok = csoportok.get(agens, csoportok.get("*", []))
    talalat = [(len(minta), enged) for enged, minta in szabalyok if _illik(minta, cel)]
    return max(talalat)[1] if talalat else True  # leghosszabb minta; döntetlennél allow
