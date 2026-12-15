"""Keresőfelület a böngészőben. Csak ezen a gépen érhető el, és csak olvas."""
import errno
import sqlite3
import sys
from datetime import datetime, timezone
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from . import kereses
from .futtatas import BUDAPEST

STILUS = """
:root{color-scheme:light dark;--hatter:#f5f6f4;--lap:#fff;--szoveg:#1c2420;--halk:#5d6963;--vonal:#d9dedb;--szin:#0b6b4f;--jel:#e2f1eb}
@media(prefers-color-scheme:dark){:root{--hatter:#141917;--lap:#1d2421;--szoveg:#e6ebe8;--halk:#9ba8a1;--vonal:#343e39;--szin:#6fcfae;--jel:#1f3a31}}
*{box-sizing:border-box}body{margin:0;background:var(--hatter);color:var(--szoveg);font:16px/1.5 system-ui,sans-serif}
main{max-width:1100px;margin:auto;padding:24px 16px 48px}h1{font-size:1.5rem;margin:0}h2{font-size:1.1rem;margin:0 0 8px}
a{color:var(--szin)}.halk{color:var(--halk);font-size:.875rem}header{margin-bottom:16px}
form{background:var(--lap);border:1px solid var(--vonal);border-radius:8px;padding:16px;display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(210px,1fr))}
label{display:block;font-size:.875rem;font-weight:600}input[type=search],select{width:100%;margin-top:4px;padding:8px;font:inherit;color:inherit;background:var(--hatter);border:1px solid var(--vonal);border-radius:6px}
.pipa{font-weight:400;display:flex;gap:8px;align-items:center}.sor{grid-column:1/-1;display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center}
button{font:inherit;font-weight:600;padding:8px 20px;border:0;border-radius:6px;background:var(--szin);color:var(--lap);cursor:pointer}
:focus-visible{outline:2px solid var(--szin);outline-offset:2px}.gyors a{padding:2px 10px;border:1px solid var(--vonal);border-radius:6px;text-decoration:none}.gyors a[aria-current]{background:var(--jel);border-color:var(--szin)}
.ket{display:grid;grid-template-columns:minmax(0,1fr) 290px;gap:24px;margin-top:24px}@media(max-width:800px){.ket{grid-template-columns:minmax(0,1fr)}}
ul{list-style:none;margin:0;padding:0}.allas{padding:12px 0;border-top:1px solid var(--vonal);overflow-wrap:anywhere}.allas>a{font-weight:600}
.uj{background:var(--jel);color:var(--szin);font-size:.75rem;font-weight:700;padding:1px 6px;border-radius:4px;margin-left:8px}
aside section{margin-bottom:24px}aside h3{font-size:.95rem;margin:12px 0 2px}aside li{font-size:.925rem;overflow-wrap:anywhere}.demo{background:var(--jel);padding:8px 12px;border-radius:6px;margin-bottom:16px}
"""


def _ido(szoveg, ora=False):
    dt = datetime.fromisoformat(szoveg).replace(tzinfo=timezone.utc).astimezone(BUDAPEST)
    return dt.strftime("%Y.%m.%d. %H:%M" if ora else "%Y.%m.%d.")


def _link(url, szoveg):
    if urlsplit(url).scheme not in ("http", "https"):
        return escape(szoveg)
    return f'<a href="{escape(url)}" target="_blank" rel="noopener noreferrer">{escape(szoveg)}</a>'


def _valasztek(nev, cimke, elemek, aktualis):
    opciok = "".join(f'<option value="{escape(k)}"{" selected" if k == aktualis else ""}>{escape(v)}</option>'
                     for k, v in elemek)
    return f'<label>{cimke}<select name="{nev}">{opciok}</select></label>'


def _allas(j):
    datum = (f"közzétéve: {_ido(j['kozzetetel_datuma'])}" if j["kozzetetel_datuma"]
             else f"először láttuk: {_ido(j['elso_lattuk'])}")
    hely = j["helyszin"] or "helyszín nincs megadva"
    uj = '<span class="uj">ÚJ</span>' if j["statusz"] == "új" else ""
    tovabbi = "".join(f" · itt is: {_link(u, n)}" for n, u in j["tovabbi"])
    return (f'<li class="allas">{_link(j["link"], j["cim"])}{uj}<div>{escape(j["ceg"] or "cég nincs megadva")}'
            f' · {escape(hely)}</div><div class="halk">{escape(j["forras"])} · {datum}{tovabbi}</div></li>')


def oldal(con, p, demo=False):
    """A teljes HTML-oldal; p: {q, nem, terulet, forras, uj, szur, pontos}."""
    q, nem, ter, forras = (p.get(k, "")[:200] for k in ("q", "nem", "terulet", "forras"))
    csak_uj, pontos = p.get("uj") == "1", p.get("pontos") == "1"
    talalat = kereses.keres(con, q, nem, ter, forras, csak_uj, not pontos)
    forrasok = con.execute("""
        SELECT s.nev, s.statusz, r.idopont, r.eredmeny, r.hiba FROM sources s LEFT JOIN runs r
        ON r.id = (SELECT MAX(id) FROM runs WHERE source_id = s.id) ORDER BY s.nev""").fetchall()
    osszes = con.execute("SELECT count(*) FROM jobs").fetchone()[0]

    alap = {k: v for k, v in p.items() if k in ("nem", "terulet", "forras", "uj", "pontos") and v}
    gyors = "".join(f'<a href="/?{escape(urlencode({**alap, "q": k}))}"{" aria-current=true" if k == q else ""}>'
                    f"{escape(n)}</a>" for n, k in kereses.KATEGORIAK)
    if talalat:
        lista = f"<ul>{''.join(map(_allas, talalat))}</ul>"
    elif osszes:
        lista = "<p>Erre a szűrésre nincs találat. Próbálj kevesebb feltételt, vagy nézd meg a portálok keresőit.</p>"
    else:
        lista = ("<p>Még nincs összegyűjtött állás. Ehhez engedélyezett forrás és egy lefutott kör kell. "
                 "A portálok keresőlinkjei addig is használhatók.</p>")
    linkek = "".join(f"<h3>{escape(n)}</h3><ul>" + "".join(f"<li>{_link(u, k)}</li>" for k, u in l) + "</ul>"
                     for n, l in kereses.portal_linkek(q, ter))
    cegek = "".join(f"<h3>{escape(n)}</h3><ul>" + "".join(f"<li>{_link(u, k)}</li>" for k, u in l) + "</ul>"
                    for n, l in kereses.ceg_linkek())
    egyeb = "".join(f"<li>{_link(u, n)}</li>" for n, u in kereses.EGYEB)
    allapot = "".join(
        f"<li>{escape(f['nev'])}: " + (f"{escape(f['eredmeny'])}, {_ido(f['idopont'], True)}" if f["idopont"]
                                       else f"{escape(f['statusz'])}, még nem futott")
        + (f" ({escape(f['hiba'])})" if f["hiba"] else "") + "</li>" for f in forrasok)
    return f"""<!doctype html><html lang="hu"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Álláskereső</title><style>{STILUS}</style></head>
<body><main><header><h1>Álláskereső</h1></header>
{'<p class="demo">Bemutató mód: az összegyűjtött állások kitaláltak.</p>' if demo else ''}
<form method="get" action="/">
<label>Pozíció vagy cég<input type="search" name="q" value="{escape(q)}" placeholder="raktár, logisztika"></label>
<label>Ne szerepeljen benne<input type="search" name="nem" value="{escape(nem)}" placeholder="diákmunka"></label>
{_valasztek("terulet", "Terület", [("", "Mindegy"), *((k, t.nev) for k, t in kereses.TERULETEK.items())], ter)}
{_valasztek("forras", "Összegyűjtött forrás", [("", "Mind"), *((f["nev"], f["nev"]) for f in forrasok)], forras)}
<div class="sor"><button>Keresés</button>
<label class="pipa"><input type="checkbox" name="uj" value="1"{" checked" if csak_uj else ""}>Csak az újak</label>
<label class="pipa"><input type="checkbox" name="pontos" value="1"{" checked" if pontos else ""}>Ismeretlen helyszín nélkül</label>
<a href="/">Szűrők törlése</a></div>
<div class="sor gyors"><span class="halk">Gyors keresés:</span>{gyors}</div></form>
<div class="ket"><section><h2>{len(talalat)} összegyűjtött állás</h2>{lista}</section>
<aside><section><h2>Ugyanez a portálokon</h2><p class="halk">Új lapon nyílik meg, az elmúlt hét hirdetéseivel, ahol ez állítható.</p>{linkek}
<h3>Szűrő nélkül</h3><ul>{egyeb}</ul></section>
<section><h2>Cégek</h2><p class="halk">A cég összes állása, a fenti szűrőktől függetlenül.</p>{cegek}</section>
<section><h2>Források állapota</h2><ul>{allapot or "<li>Még nincs felvett forrás.</li>"}</ul></section></aside></div>
</main></body></html>"""


def kiszolgalo(ut, port, demo=False):
    uri = Path(ut).resolve().as_uri() + "?mode=ro"

    class Kezelo(BaseHTTPRequestHandler):
        def do_GET(self):
            # Idegen oldal ne érhesse el a helyi kiszolgálót saját domainnéven át
            hoszt = (self.headers.get("Host") or "").rsplit(":", 1)[0]
            r = urlsplit(self.path)
            if hoszt not in ("127.0.0.1", "localhost") or r.path != "/":
                self.send_error(404)
                return
            con = sqlite3.connect(uri, uri=True)
            try:
                con.row_factory = sqlite3.Row
                adat = oldal(con, {k: v[0] for k, v in parse_qs(r.query).items()}, demo).encode()
            finally:
                con.close()
            self.send_response(200)
            for k, v in (("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(adat))),
                         ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer"),
                         ("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; "
                          "form-action 'self'; base-uri 'none'; frame-ancestors 'self'")):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(adat)

        def log_message(self, *a):
            pass  # a keresések nem kerülnek naplóba

    return ThreadingHTTPServer(("127.0.0.1", port), Kezelo)


def indit(ut, port, demo=False):
    try:
        k = kiszolgalo(ut, port, demo)
    except OSError as e:
        if e.errno != errno.EADDRINUSE:
            raise
        sys.exit(f"A {port}-s port foglalt: a felület valószínűleg már fut itt: http://localhost:{port}\n"
                 "Újraindításhoz előbb állítsd le Ctrl+C-vel abban a terminálban, ahol fut.")
    with k:
        print(f"Álláskereső: http://localhost:{k.server_address[1]}  (leállítás: Ctrl+C)", flush=True)
        try:
            k.serve_forever()
        except KeyboardInterrupt:
            print()
