"""Tesztek mentett, kitalált mintafájlokkal. Hálózati kapcsolat tiltva."""
import http.client
import io
import os
import socket
import sqlite3
import tempfile
import threading
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import requests

from allasfigyelo import (config, db, demo, engedelyezes, feed, felulet, futtatas, halozat,
                          kereses, nyilvantartas,
                          osszevetes, robots, takaritas)
from allasfigyelo.futtatas import Valasz

MINTA = Path(__file__).with_name("fixtures")
MOST = datetime(2026, 12, 13, 8, 5, tzinfo=timezone.utc)
KET_NAP = timedelta(hours=48)
KIS, P1, P2 = "https://kis.example/feed", "https://portal1.example/rss", "https://portal2.example/rss"
TITKOS = ("Minta Személy", "123 4567", "minta.szemely", "utm_source")


def _halozat_tiltva(*a, **k):
    raise AssertionError("élő hálózati kérés a tesztben")


class Alap(unittest.TestCase):
    def setUp(self):
        for cel in ("connect", "connect_ex"):
            p = mock.patch.object(socket.socket, cel, _halozat_tiltva)
            p.start()
            self.addCleanup(p.stop)
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.ut = Path(d.name) / "data" / "t.db"
        db.init(self.ut)
        self.con = db.kapcsolat(self.ut)
        self.addCleanup(self.con.close)
        self.lista = MINTA / "engedely_jo.yaml"
        self.valaszok, self.kert, self.naplo = {}, [], []

    def leker(self, url):
        self.kert.append(url)
        kod, fajl = self.valaszok[url]
        return Valasz(kod, (MINTA / fajl).read_bytes() if fajl else b"")

    def forras(self, nev, url, nagy=0, lefedettseg="nem mért"):
        with self.con:
            return self.con.execute(
                "INSERT INTO sources (nev, url, nagy_portal, feed_lefedettseg, "
                "feltetelek_ellenorizve, robots_eredmeny, statusz) "
                "VALUES (?, ?, ?, ?, ?, 'engedi', 'engedélyezett')",
                (nev, url, nagy, lefedettseg, date.today().isoformat())).lastrowid

    def kor(self, most=MOST, lista=None):
        return futtatas.kor(self.con, lista or self.lista, self.leker, most, self.naplo.append)

    def job(self, link):
        return self.con.execute("SELECT * FROM jobs WHERE link = ?", (link,)).fetchone()

    def allapot(self, link):
        return osszevetes.hirdetes_allapot(self.con, self.job(link)["id"])

    def harom_forras(self, lefedettseg="teljes"):
        self.forras("kis.example", KIS)
        self.forras("portal1.example", P1, 1, lefedettseg)
        self.forras("portal2.example", P2, 1, lefedettseg)
        self.valaszok = {KIS: (200, "kis.xml"), P1: (200, "portal1.xml"), P2: (200, "portal2.xml")}


class Engedelyezolista(Alap):
    def test_jo(self):
        self.assertEqual(engedelyezes.betolt(self.lista),
                         {KIS: "kis.example", P1: "portal1.example", P2: "portal2.example"})

    def test_hibasak(self):
        for fajl in ("engedely_hibas.yaml", "engedely_ures.yaml", "engedely_http.yaml", "nincs.yaml"):
            with self.subTest(fajl), self.assertRaises(engedelyezes.EngedelyezesiHiba):
                engedelyezes.betolt(MINTA / fajl)

    def test_hibas_lista_eseten_nincs_lekeres(self):
        self.forras("kis.example", KIS)
        self.valaszok = {KIS: (200, "kis.xml")}
        for fajl in ("engedely_hibas.yaml", "engedely_ures.yaml", "nincs.yaml"):
            with self.subTest(fajl):
                self.assertEqual(self.kor(lista=MINTA / fajl), "FAIL")
        self.assertEqual(self.kert, [])
        self.assertEqual(self.con.execute("SELECT count(*) FROM runs").fetchone()[0], 0)

    def test_listan_nem_szereplo_forras(self):
        self.forras("kis.example", KIS)
        self.forras("idegen", "https://idegen.example/rss")
        self.valaszok = {KIS: (200, "kis.xml")}
        self.assertEqual(self.kor(), "FAIL")
        self.assertEqual(self.kert, [])
        self.assertIn("nincs az engedélyezőlistán: idegen", "\n".join(self.naplo))

    def test_alapertelmezett_lekero_nem_megy_halozatra(self):
        self.forras("kis.example", KIS)
        self.assertEqual(futtatas.kor(self.con, self.lista, most=MOST, kiir=self.naplo.append), "FAIL")
        self.assertIn("hálózati lekérés kikapcsolva", "\n".join(self.naplo))


class Feed(unittest.TestCase):
    def test_mezok_es_szemelyes_adat(self):
        f = feed.feldolgoz((MINTA / "kis.xml").read_bytes())
        self.assertEqual(f.elemszam, 4)
        self.assertEqual(f.hirdetesek[0], feed.Hirdetes(
            "Raktáros", "Minta Kft.", "Budapest", "2026-12-09 10:00:00", "https://kis.example/allas/1"))
        self.assertIsNone(f.legregebbi)  # nem időrendi
        self.assertFalse(any(t in repr(f) for t in TITKOS))

    def test_idorendi_ablak(self):
        f = feed.feldolgoz((MINTA / "portal1.xml").read_bytes())
        self.assertEqual((f.legregebbi, f.legujabb), ("2026-12-05 06:00:00", "2026-12-13 07:00:00"))

    def test_datum_nelkul(self):
        f = feed.feldolgoz((MINTA / "datum_nelkul.xml").read_bytes())
        self.assertEqual((f.hirdetesek[0].kozzetetel, f.legregebbi), (None, None))

    def test_hibas_feedek(self):
        for fajl in ("csonka.xml", "doctype.xml", "html.xml"):
            with self.subTest(fajl), self.assertRaises(feed.FeedHiba):
                feed.feldolgoz((MINTA / fajl).read_bytes())


class Futas(Alap):
    def test_alapallapot_uj_es_idempotencia(self):
        self.forras("kis.example", KIS)
        self.valaszok = {KIS: (200, "kis.xml")}
        self.kor()
        self.assertEqual({j["statusz"] for j in self.con.execute("SELECT * FROM jobs")}, {"alapállapot"})
        self.valaszok[KIS] = (200, "kis_bovult.xml")
        self.kor(MOST + timedelta(minutes=1))
        self.kor(MOST + timedelta(minutes=2))
        self.assertEqual(self.con.execute("SELECT count(*) FROM jobs").fetchone()[0], 5)
        self.assertEqual(self.job("https://kis.example/allas/5")["statusz"], "új")
        self.assertEqual(self.job("https://kis.example/allas/1")["statusz"], "alapállapot")

    def test_dump_es_naplo_tiszta(self):
        self.harom_forras()
        self.kor()
        dump = "\n".join(self.con.iterdump())
        self.assertFalse([t for t in TITKOS if t in dump])
        naplo = "\n".join(self.naplo)
        self.assertFalse([t for t in ("Raktáros", "Minta", "Budapest", "allas/") if t in naplo])
        self.assertRegex(self.naplo[0], r"^2026-12-13 09:05 OK \| 3 forrás, 3 sikeres$")

    def test_ures_feed_warn(self):
        self.forras("kis.example", KIS)
        self.forras("portal1.example", P1, 1)
        self.valaszok = {KIS: (200, "ures.xml"), P1: (200, "portal1.xml")}
        self.assertEqual(self.kor(), "WARN")
        r = self.con.execute("SELECT * FROM runs WHERE source_id = 1").fetchone()
        self.assertEqual((r["eredmeny"], r["http_kod"], r["elemszam"], r["hiba"]),
                         ("nem ellenőrizhető", 200, 0, "HTTP 200, 0 hirdetés"))

    def test_403_429_felfuggeszt(self):
        for i, (kod, url) in enumerate(((403, KIS), (429, P1))):
            with self.subTest(kod):
                sid = self.forras(url, url)
                self.valaszok = {url: (kod, None)}
                self.kert.clear()
                self.assertEqual(self.kor(MOST + timedelta(hours=2 * i)), "FAIL")
                self.assertEqual(self.con.execute("SELECT statusz FROM sources WHERE id = ?",
                                                  (sid,)).fetchone()[0], "felfüggesztett")
                self.kor(MOST + timedelta(hours=2 * i + 1))
                self.assertEqual(self.kert, [url])  # nincs újrapróbálkozás

    def test_lejart_feltetel_nincs_lekeres(self):
        self.forras("kis.example", KIS)
        self.valaszok = {KIS: (200, "kis.xml")}
        self.kor(datetime.now(timezone.utc) + timedelta(days=91))
        self.assertEqual(self.kert, [])
        self.assertIn("lejárt feltétel-ellenőrzés", "\n".join(self.naplo))

    def test_kimaradt_futas(self):
        b = futtatas.BUDAPEST
        este = datetime(2026, 12, 12, 18, 40, tzinfo=b)
        self.assertFalse(futtatas.kimaradt(este, datetime(2026, 12, 13, 8, 10, tzinfo=b)))
        self.assertTrue(futtatas.kimaradt(datetime(2026, 12, 12, 7, 0, tzinfo=b),
                                          datetime(2026, 12, 13, 8, 10, tzinfo=b)))
        self.forras("kis.example", KIS)
        self.valaszok = {KIS: (200, "kis.xml")}
        self.kor()
        self.assertEqual(self.kor(MOST + timedelta(days=2)), "WARN")
        self.assertIn("kimaradt ütemezett futás", "\n".join(self.naplo))

    def test_takaritas(self):
        self.forras("kis.example", KIS)
        self.valaszok = {KIS: (200, "datum_nelkul.xml")}
        self.kor(MOST - timedelta(days=400))
        self.valaszok = {KIS: (200, "kis.xml")}
        self.kor()
        self.assertEqual(takaritas.takarit(self.con, MOST), (1, 1))
        self.assertIsNone(self.job("https://kis.example/allas/9"))
        self.assertEqual(self.con.execute("SELECT count(*) FROM jobs").fetchone()[0], 4)


class Osszevetes(Alap):
    def test_elso_kor_csak_talalat(self):
        self.harom_forras()
        self.kor()
        self.assertEqual(self.allapot("https://kis.example/allas/1")[0], "megtaláltuk máshol")
        self.assertEqual(self.allapot("https://kis.example/allas/3")[0], "nem ellenőrizhető")

    def test_negy_osszesitett_allapot(self):
        self.harom_forras()
        self.kor()
        self.kor(MOST + KET_NAP)
        self.assertEqual(self.allapot("https://kis.example/allas/1")[0], "megtaláltuk máshol")
        self.assertEqual(self.allapot("https://kis.example/allas/3")[0], "nem találtuk máshol")
        # portal2 nem válaszol
        self.valaszok[P2] = (503, None)
        self.kor(MOST + KET_NAP + timedelta(hours=1))
        self.assertEqual(self.allapot("https://kis.example/allas/3"),
                         ("részben ellenőrizhető", ["portal2.example"]))
        # egyik sem válaszol; a korábbi találat megmarad
        self.valaszok[P1] = (503, None)
        self.kor(MOST + KET_NAP + timedelta(hours=2))
        self.assertEqual(self.allapot("https://kis.example/allas/3")[0], "nem ellenőrizhető")
        self.assertEqual(self.allapot("https://kis.example/allas/1")[0], "megtaláltuk máshol")

    def test_nincs_nagy_portal(self):
        self.forras("kis.example", KIS)
        self.valaszok = {KIS: (200, "kis.xml")}
        self.kor()
        self.kor(MOST + KET_NAP)
        self.assertEqual(self.allapot("https://kis.example/allas/3"), ("nem ellenőrizhető", []))

    def test_felfuggesztett_portal_beszamit(self):
        self.harom_forras()
        self.kor()
        self.valaszok[P2] = (429, None)
        self.kor(MOST + KET_NAP)
        self.assertEqual(self.allapot("https://kis.example/allas/3")[0], "részben ellenőrizhető")
        self.kor(MOST + KET_NAP + timedelta(hours=1))
        self.assertEqual(self.allapot("https://kis.example/allas/3")[0], "részben ellenőrizhető")

    def test_reszhalmaz_feed(self):
        self.harom_forras("részhalmaz")
        self.kor()
        self.kor(MOST + KET_NAP)
        self.assertEqual(self.allapot("https://kis.example/allas/3")[0], "nem ellenőrizhető")

    def test_hianyzo_ceg(self):
        self.harom_forras()
        self.kor()
        self.kor(MOST + KET_NAP)
        self.assertEqual(self.allapot("https://kis.example/allas/4"),
                         ("részben ellenőrizhető", ["portal1.example"]))

    def test_lefedetlen_ablak(self):
        self.harom_forras()
        self.valaszok[P2] = (200, "portal1.xml")  # ablak: 12-05-től
        self.valaszok[KIS] = (200, "kis_regi_datum.xml")  # 12-01, az ablak előtt
        self.kor()
        self.kor(MOST + KET_NAP)
        self.assertEqual(self.allapot("https://kis.example/allas/3")[0], "nem ellenőrizhető")

    def test_48_ora_hatara(self):
        self.harom_forras()
        self.kor()
        self.kor(MOST + KET_NAP - timedelta(seconds=1))
        self.assertEqual(self.allapot("https://kis.example/allas/3")[0], "nem ellenőrizhető")
        self.kor(MOST + KET_NAP)
        self.assertEqual(self.allapot("https://kis.example/allas/3")[0], "nem találtuk máshol")

    def test_48_ora_kozzetetelbol(self):
        self.harom_forras()
        # a forrás szerint 10 órával később tették közzé, mint ahogy először láttuk
        self.valaszok[KIS] = (200, "kis_kesobbi_datum.xml")
        self.kor()
        self.kor(MOST + KET_NAP)
        self.assertEqual(self.allapot("https://kis.example/allas/3")[0], "nem ellenőrizhető")


class Triggerek(Alap):
    def setUp(self):
        super().setUp()
        self.harom_forras()
        self.kor()
        self.job_id = self.job("https://kis.example/allas/3")["id"]

    def beir(self, portal, run, allapot):
        self.con.execute("INSERT OR REPLACE INTO checks VALUES (?, ?, ?, ?)",
                         (self.job_id, portal, run, allapot))

    def run_id(self, sid):
        return self.con.execute("SELECT MAX(id) FROM runs WHERE source_id = ?", (sid,)).fetchone()[0]

    def test_nem_talaltuk_48_oran_belul(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.beir(2, self.run_id(2), "nem találtuk máshol")

    def test_nem_nagy_portal(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.beir(1, self.run_id(1), "nem ellenőrizhető")

    def test_sikertelen_futasbol_nincs_talalat(self):
        self.valaszok[P1] = (503, None)
        self.kor(MOST + KET_NAP)
        with self.assertRaises(sqlite3.IntegrityError):
            self.beir(2, self.run_id(2), "megtaláltuk máshol")
        with self.assertRaises(sqlite3.IntegrityError):
            self.beir(2, self.run_id(2), "nem találtuk máshol")

    def test_reszhalmaz_eseten_tilos(self):
        self.kor(MOST + KET_NAP)
        with self.con:
            self.con.execute("UPDATE sources SET feed_lefedettseg = 'részhalmaz' WHERE id = 3")
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("UPDATE checks SET allapot = 'nem találtuk máshol' "
                             "WHERE job_id = ? AND ellenorzott_source_id = 3", (self.job_id,))

    def test_engedelyezes(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("INSERT INTO sources (nev, url, statusz) VALUES ('x', 'https://x', 'engedélyezett')")
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("UPDATE sources SET feltetelek_ellenorizve = ? WHERE id = 1",
                             ((date.today() - timedelta(days=91)).isoformat(),))
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute("UPDATE sources SET robots_eredmeny = 'tiltja' WHERE id = 1")
        self.con.execute("UPDATE sources SET statusz = 'felfüggesztett' WHERE id = 1")


class Nyilvantartas(Alap):
    def setUp(self):
        super().setUp()
        self.sorok = nyilvantartas.beolvas(MINTA / "nyilvantartas.csv")

    def test_import(self):
        lista = engedelyezes.betolt(self.lista)
        felvett, kihagyott = nyilvantartas.importal(self.con, self.sorok, lista)
        self.assertEqual(felvett, ["kis.example", "portal1.example"])
        self.assertEqual(dict(kihagyott), {
            "idegen.example": "nincs az engedélyezőlistán",
            "var.example": "döntés: ellenőrzendő",
            "http.example": "nincs https:// feed_url",
            "datum.example": "hibás feltetelek_olvasva dátum (ÉÉÉÉ-HH-NN kell)",
            'Idéző "Kft"': "nem megengedett karakter a névben vagy a címben"})
        sorok = [tuple(r) for r in self.con.execute(
            "SELECT nev, url, modszer, nagy_portal, feltetelek_ellenorizve, statusz FROM sources")]
        self.assertEqual(sorok, [
            ("kis.example", KIS, "rss", 0, "2026-12-01", "ellenőrzendő"),
            ("portal1.example", P1, "rss", 1, "2026-12-02", "ellenőrzendő")])
        # ismételt import: nincs duplikáció
        felvett, kihagyott = nyilvantartas.importal(self.con, self.sorok, lista)
        self.assertEqual(felvett, [])
        self.assertEqual(dict(kihagyott)["kis.example"], "már felvéve")
        self.assertEqual(self.con.execute("SELECT count(*) FROM sources").fetchone()[0], 2)

    def test_yaml_kimenet_beolvashato(self):
        szoveg, kihagyott = nyilvantartas.yaml(self.sorok)
        ut = Path(self.ut).parent / "lista.yaml"
        ut.write_text(szoveg, encoding="utf-8")
        self.assertEqual(engedelyezes.betolt(ut), {
            KIS: "kis.example", P1: "portal1.example",
            "https://idegen.example/rss": "idegen.example"})
        self.assertEqual({n for n, _ in kihagyott}, {"var.example", "http.example", "datum.example",
                                                'Idéző "Kft"'})

    def test_hibas_csv(self):
        for fajl in ("nyilvantartas_hibas.csv", "nincs.csv"):
            with self.subTest(fajl), self.assertRaises(nyilvantartas.NyilvantartasHiba):
                nyilvantartas.beolvas(MINTA / fajl)


class Halozat(Alap):
    """A _get helyén előre megadott válaszok; a kérések sorrendje ellenőrizhető."""

    def setUp(self):
        super().setUp()
        self.oldal = {}
        self.eredeti_get = halozat._get
        p = mock.patch.object(halozat, "_get", self._get)
        p.start()
        self.addCleanup(p.stop)
        self.lek = halozat.Lekero("teszt@pelda.example")

    def _get(self, url, user_agent):
        self.kert.append(url)
        v = self.oldal[url]
        if isinstance(v, Exception):
            raise v
        return v + ({}, b"")[len(v) - 1:]

    def eles_kor(self, most=MOST):
        return futtatas.kor(self.con, self.lista, self.lek, most, self.naplo.append)

    def test_sikeres_kor(self):
        self.forras("kis.example", KIS)
        self.oldal = {"https://kis.example/robots.txt": (404,),
                      KIS: (200, {}, (MINTA / "kis.xml").read_bytes())}
        self.assertEqual(self.eles_kor(), "OK")
        self.assertEqual(self.kert, ["https://kis.example/robots.txt", KIS])

    def test_robots_tiltas(self):
        sid = self.forras("kis.example", KIS)
        self.oldal = {"https://kis.example/robots.txt": (200, {}, b"User-agent: *\nDisallow: /fe*d$")}
        self.assertEqual(self.eles_kor(), "FAIL")
        self.assertEqual(self.kert, ["https://kis.example/robots.txt"])
        self.assertEqual(tuple(self.con.execute(
            "SELECT statusz, robots_eredmeny FROM sources WHERE id = ?", (sid,)).fetchone()),
            ("ellenőrzendő", "tiltja"))

    def test_robots_hiba_eseten_nincs_letoltes(self):
        html = {"Content-Type": "text/html"}
        for v in ((503,), (200, html, b"<html>"), halozat.LekeresHiba("időtúllépés")):
            with self.subTest(v=v):
                self.kert.clear()
                self.oldal = {"https://kis.example/robots.txt": v}
                with self.assertRaises(halozat.LekeresHiba):
                    self.lek(KIS)
                self.assertEqual(self.kert, ["https://kis.example/robots.txt"])

    def test_403_a_robotsnal_is_felfuggeszt(self):
        sid = self.forras("kis.example", KIS)
        self.oldal = {"https://kis.example/robots.txt": (403,)}
        self.eles_kor()
        self.assertEqual(self.con.execute("SELECT statusz FROM sources WHERE id = ?",
                                          (sid,)).fetchone()[0], "felfüggesztett")

    def test_atiranyitas(self):
        rob = "https://kis.example/robots.txt"
        self.oldal = {rob: (200, {}, b"User-agent: *\nDisallow: /titkos"),
                      KIS: (302, {"Location": "/titkos"})}
        with self.assertRaises(halozat.RobotsTiltja):
            self.lek(KIS)
        for cel in ("https://mas.example/x", "http://kis.example/feed"):
            self.oldal[KIS] = (302, {"Location": cel})
            with self.subTest(cel), self.assertRaisesRegex(halozat.LekeresHiba, "más oldalra"):
                self.lek(KIS)

    def test_robots_szabalyok(self):
        u = "https://x.example/allasok?rss"
        for szoveg, vart in (("", True), ("User-agent: *\nDisallow:", True),
                             ("User-agent: a\nUser-agent: *\nDisallow: /", False),
                             ("User-agent: *\nDisallow: *?rss$\nAllow: /allasok?rss$", True),
                             ("User-agent: *\nDisallow: *?rss$", False),
                             ("User-agent: *\nAllow: /\nUser-agent: allasfigyelo\nDisallow: /", False)):
            with self.subTest(szoveg):
                self.assertEqual(robots.engedi(szoveg, u, halozat.AGENT), vart)

    def test_keres_fejlecei(self):
        latott = {}

        def send(session, keres, **kw):
            latott.update(fejlec=dict(keres.headers), proxy=dict(kw["proxies"]))
            v = requests.Response()
            v.status_code, v.raw, v.url = 200, io.BytesIO(b"ok"), keres.url
            return v

        with mock.patch.dict(os.environ, {"HTTPS_PROXY": "http://proxy.example:1"}), \
                mock.patch.object(requests.Session, "send", send):
            self.assertEqual(self.eredeti_get(KIS, self.lek.user_agent)[::2], (200, b"ok"))
        self.assertEqual(latott["fejlec"]["User-Agent"], "allasfigyelo/1.0 (+mailto:teszt@pelda.example)")
        self.assertFalse({"Cookie", "Authorization"} & set(latott["fejlec"]))
        self.assertEqual(latott["proxy"], {})


class Config(unittest.TestCase):
    def test_kapcsolat(self):
        with tempfile.TemporaryDirectory() as d:
            ut = Path(d) / "c.toml"
            with self.assertRaises(config.ConfigHiba):
                config.kapcsolat(ut)
            for rossz in ('', '[halozat]\nkapcsolat = ""', '[halozat]\nkapcsolat = "a@b.hu\\nX: 1"', '['):
                ut.write_text(rossz)
                with self.subTest(rossz), self.assertRaises(config.ConfigHiba):
                    config.kapcsolat(ut)
            ut.write_text('[halozat]\nkapcsolat = "teszt@pelda.example"')
            self.assertEqual(config.kapcsolat(ut), "teszt@pelda.example")


class Felulet(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.ut = demo.feltolt(d.name)
        self.con = db.kapcsolat(self.ut)
        self.addCleanup(self.con.close)

    def cimek(self, **k):
        return [j["cim"] for j in kereses.keres(self.con, **k)]

    def test_sitemap(self):
        f = feed.feldolgoz_sitemap((MINTA / "sitemap.xml").read_bytes())
        self.assertEqual([h.cim for h in f.hirdetesek], ["Keszaru raktaros szombathely",
                         "Logisztikai koordinator", "Service desk munkatars gyor"])
        self.assertEqual({h.kozzetetel for h in f.hirdetesek}, {None})

    def test_szures(self):
        self.assertIn("Logisztikai koordinator", self.cimek(q="koordinátor"))  # ékezettől függetlenül
        self.assertEqual(set(self.cimek(q="raktáros, sofőr")),
                         {"Raktáros", "RAKTÁROS", "Keszaru raktaros szombathely", "Sofőr"})
        self.assertNotIn("Keszaru raktaros szombathely", self.cimek(q="raktáros", nem="készáru"))
        self.assertEqual(self.cimek(csak_uj=True), ["Raktárvezető"])
        self.assertEqual(len(self.cimek(forras="kozvetito.example")), 3)

    def test_terulet(self):
        self.assertEqual(self.cimek(terulet="vas", ismeretlen=False), ["Keszaru raktaros szombathely"])
        vas = self.cimek(terulet="vas")
        self.assertIn("Logisztikai koordinator", vas)      # ismeretlen helyszín
        self.assertNotIn("Targoncavezető", vas)            # Győr
        self.assertIn("Targoncavezető", self.cimek(terulet="gyms"))

    def test_azonos_hirdetes_egy_sor(self):
        with self.con:
            self.con.execute("UPDATE jobs SET ceg = 'Minta Kft.', helyszin = 'Budapest' WHERE cim = 'RAKTÁROS'")
        t = [j for j in kereses.keres(self.con, q="raktáros") if kereses.norm(j["cim"]) == "raktaros"]
        self.assertEqual((len(t), len(t[0]["tovabbi"])), (1, 1))

    def test_portal_linkek(self):
        l = dict(kereses.portal_linkek("raktár, it support", "vas"))
        self.assertEqual([k for k, _ in l["LinkedIn"]], ["raktár", "it support"])
        mezok = l["Profession.hu"][0][1].rsplit("/", 1)[1].split(",")
        self.assertEqual((len(mezok), mezok[2], mezok[3], mezok[40]), (41, "41", "rakt%C3%A1r", "8"))
        self.assertIn("radius=50", l["Indeed"][0][1])
        self.assertIn("f_WT=2", dict(kereses.portal_linkek("x", "tav"))["LinkedIn"][0][1])

    def test_cegek(self):
        lap = felulet.oldal(self.con, {})
        for ceg in ("jobs.schaeffler.com/?locale=en_US&amp;currentPage=1", "karrier.tdkszombathely.hu", "keywords=SCHOTT"):
            self.assertIn(ceg, lap)

    def test_html_vedett(self):
        with self.con:
            self.con.execute("UPDATE jobs SET cim = '<script>x</script>', link = 'javascript:x' "
                             "WHERE cim = 'Sofőr'")
        lap = felulet.oldal(self.con, {"q": '"><script>y'})
        lap += felulet.oldal(self.con, {})
        self.assertNotIn("<script", lap)
        self.assertNotIn("javascript:", lap)

    def test_kiszolgalo(self):
        k = felulet.kiszolgalo(self.ut, 0)
        self.addCleanup(k.server_close)
        threading.Thread(target=k.serve_forever, daemon=True).start()
        self.addCleanup(k.shutdown)
        self.assertEqual(k.server_address[0], "127.0.0.1")
        for hoszt, ut, vart in (("localhost", "/?q=sof%C5%91r", 200), ("gonosz.example", "/", 404),
                                ("localhost", "/mas", 404)):
            c = http.client.HTTPConnection("127.0.0.1", k.server_address[1], timeout=5)
            c.request("GET", ut, headers={"Host": hoszt})
            v = c.getresponse()
            with self.subTest(hoszt=hoszt, ut=ut):
                self.assertEqual(v.status, vart)
            v.read()
            c.close()


if __name__ == "__main__":
    unittest.main()
