# Álláskereső (allasfigyelo)

Helyben futó Python-alkalmazás, amely engedélyezett forrásokból álláshirdetéseket gyűjt SQLite-adatbázisba, és böngészős felületen teszi kereshetővé őket. Saját, nem kereskedelmi használatra készült.

## Mit tud?

- RSS-ből és sitemapból gyűjt, és jelöli az új hirdetéseket.
- Szűr pozícióra, cégre, területre, forrásra és kizárt szavakra, ékezet nélkül is.
- Keresőlinkeket ad a nagy portálokhoz. Ezeket az oldalakat a program nem kéri le.
- Naplózza a futásokat, és egysoros összegzést ad: `OK`, `WARN` vagy `FAIL`.

## Kipróbálás kitalált adatokkal

Linux és Python 3 kell hozzá (Python 3.14-gyel próbáltuk). A demó nem kér le semmit a hálózatról, és nem nyúl a valódi adatbázishoz.

```bash
python3 -m venv venv
venv/bin/pip install -r requirements.txt
venv/bin/python -m allasfigyelo felulet --demo
```

Ezután nyisd meg: http://localhost:8765. Leállítás: Ctrl+C.

## Éles használat

1. Másold le a `config.example.toml` fájlt `config.toml` néven, és írd be a kapcsolati e-mail-címedet. Ez bekerül a kérések User-Agent fejlécébe. A `config.toml` nem kerül a gitbe.
2. Nézd át a forrás felhasználási feltételeit és robots.txt fájlját, majd rögzítsd a döntést a `forrasnyilvantartas.csv` fájlban.
3. Vedd fel a forrást az `/etc/allasfigyelo/approved_sources.yaml` engedélyezőlistára. A program ezt a fájlt csak olvassa:

   ```yaml
   sources:
     - name: pelda
       url: https://pelda.example/feed
   ```

   A `forras yaml` parancs kiírja a lista szövegét a nyilvántartásból.
4. Hozd létre az adatbázist, engedélyezd a forrást, és indíts egy kört:

   ```bash
   venv/bin/python -m allasfigyelo init
   venv/bin/python -m allasfigyelo forras import
   venv/bin/python -m allasfigyelo forras robots pelda engedi
   venv/bin/python -m allasfigyelo forras statusz pelda engedélyezett
   venv/bin/python -m allasfigyelo futtat
   venv/bin/python -m allasfigyelo felulet
   ```

## Parancsok

| Parancs | Feladat |
|---|---|
| `init` | adatbázis létrehozása |
| `futtat` | egy lekérési kör az engedélyezett forrásokkal |
| `felulet [--port N] [--demo]` | keresőfelület, csak a saját gépről érhető el |
| `lista` | tárolt hirdetések a terminálban |
| `takarit` | a 60 napja nem látott hirdetések és a 365 napnál régebbi futásnapló törlése |
| `forras …` | források kezelése (`lista`, `hozzaad`, `import`, `yaml`, `feltetelek`, `robots`, `statusz`, `lefedettseg`) |

## Időzítés

A `systemd/` mappa felhasználói egységei naponta kétszer (08:00 és 18:30, Europe/Budapest, legfeljebb 15 perc késleltetéssel) futtatják a lekérést, vasárnap pedig a takarítást. Az egységek a `~/allasfigyelo` mappát feltételezik.

```bash
mkdir -p ~/.config/systemd/user
cp systemd/allasfigyelo* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now allasfigyelo.timer allasfigyelo-takaritas.timer
loginctl enable-linger   # bejelentkezés nélkül is fusson
```

## Adatkezelés és lekérési szabályok

- Tárolt hirdetésmezők: cím, cég, helyszín, közzététel dátuma, link és forrás. Emellett csak technikai mezők vannak. A hirdetés szövegét a program nem menti.
- Engedélyezőlistán nem szereplő forrásnál a futás hibával leáll.
- A robots.txt ellenőrzése a letöltés része, átirányításnál is.
- Nincs bejelentkezés, süti, proxy vagy hamis User-Agent.
- 403-as vagy 429-es válasz után a forrás felfüggesztett állapotba kerül, újrapróbálkozás nincs.
- A feltételek átnézése 90 nap után lejár, utána a forrásból nincs lekérés.

## Felépítés

| Fájl | Szerep |
|---|---|
| `schema.sql`, `db.py` | táblák, triggerek, nézetek és kapcsolat |
| `engedelyezes.py`, `nyilvantartas.py` | engedélyezőlista és forrásnyilvántartás |
| `halozat.py`, `robots.py` | letöltés és robots.txt |
| `feed.py` | RSS és sitemap feldolgozása |
| `futtatas.py`, `osszevetes.py` | lekérési kör, futásnapló, összevetés a nagy portálokkal |
| `kereses.py`, `felulet.py`, `demo.py` | szűrés, webes felület, bemutató mód |
| `config.py`, `takaritas.py` | beállítások és takarítás |

## Tesztek

```bash
venv/bin/python -m unittest
```

49 teszt, mentett mintafájlokkal, élő lekérés nélkül.

## Ismert korlátok

- A sitemap csak a pozíciót és a linket adja meg. Az ilyen hirdetéseknél hiányzik a cég, és többnyire a helyszín is.
- Nagy portál még nincs engedélyezve, ezért a „nem találtuk máshol” összevetés éles adaton nem futott. Addig minden hirdetés „nem ellenőrizhető”.
- A sitemap-feldolgozó egy közvetítő címszerkezetéhez készült (`/heads/jobs/…`, `/work/jobs/…`).

## Hogyan készült?

A feladatot, a követelményeket, a lekérési szabályokat és a források engedélyezését a projekt gazdája határozta meg. A kód, a tesztek és a dokumentáció Claude Code segítségével készült.
