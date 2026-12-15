-- Időpontok mindenhol UTC-ben: 'ÉÉÉÉ-HH-NN ÓÓ:PP:MM'. A dátumok helyi napok.

CREATE TABLE sources (
  id                     INTEGER PRIMARY KEY,
  nev                    TEXT NOT NULL UNIQUE,
  url                    TEXT NOT NULL UNIQUE,
  modszer                TEXT NOT NULL DEFAULT 'rss' CHECK (modszer IN
                           ('rss', 'atom', 'json', 'sitemap', 'html', 'kézi')),
  nagy_portal            INTEGER NOT NULL DEFAULT 0 CHECK (nagy_portal IN (0, 1)),
  feed_lefedettseg       TEXT NOT NULL DEFAULT 'nem mért'
    CHECK (feed_lefedettseg IN ('nem mért', 'részhalmaz', 'teljes')),
  feltetelek_ellenorizve TEXT,           -- dátum; 90 napig érvényes
  robots_eredmeny        TEXT NOT NULL DEFAULT 'nincs ellenőrizve'
    CHECK (robots_eredmeny IN ('nincs ellenőrizve', 'engedi', 'tiltja',
                               'nincs robots.txt', 'nem ellenőrizhető')),
  statusz                TEXT NOT NULL DEFAULT 'ellenőrzendő'
    CHECK (statusz IN ('ellenőrzendő', 'engedélyezett', 'felfüggesztett', 'letiltott'))
) STRICT;

-- Engedélyezés csak 90 napon belüli feltétel-ellenőrzéssel és megfelelő robots.txt-vel
CREATE TRIGGER sources_engedely_uj BEFORE INSERT ON sources
WHEN NEW.statusz = 'engedélyezett' AND NOT (
  COALESCE(NEW.feltetelek_ellenorizve >= date('now', '-90 days'), 0)
  AND NEW.robots_eredmeny IN ('engedi', 'nincs robots.txt'))
BEGIN SELECT RAISE(ABORT, 'nem engedélyezhető: feltétel-ellenőrzés (90 nap) vagy robots.txt hiányzik'); END;

CREATE TRIGGER sources_engedely_mod
BEFORE UPDATE OF statusz, feltetelek_ellenorizve, robots_eredmeny ON sources
WHEN NEW.statusz = 'engedélyezett' AND NOT (
  COALESCE(NEW.feltetelek_ellenorizve >= date('now', '-90 days'), 0)
  AND NEW.robots_eredmeny IN ('engedi', 'nincs robots.txt'))
BEGIN SELECT RAISE(ABORT, 'nem engedélyezhető: feltétel-ellenőrzés (90 nap) vagy robots.txt hiányzik'); END;

-- Futásnapló: egy ütemezett kör, és benne forrásonként egy lekérés
CREATE TABLE korok (
  id        INTEGER PRIMARY KEY,
  kezdes    TEXT NOT NULL,
  vege      TEXT,
  osszegzes TEXT CHECK (osszegzes IN ('OK', 'WARN', 'FAIL'))
) STRICT;

CREATE TABLE runs (
  id         INTEGER PRIMARY KEY,
  kor_id     INTEGER NOT NULL REFERENCES korok(id) ON DELETE CASCADE,
  source_id  INTEGER NOT NULL REFERENCES sources(id),
  idopont    TEXT NOT NULL,
  eredmeny   TEXT NOT NULL CHECK (eredmeny IN ('sikeres', 'nem ellenőrizhető')),
  http_kod   INTEGER,
  elemszam   INTEGER,               -- a feed elemeinek száma
  legregebbi TEXT,                  -- a feedablak eleje; NULL = ismeretlen
  legujabb   TEXT,
  hiba       TEXT,                  -- csak kód vagy rövid ok, hirdetésszöveg soha
  UNIQUE (id, source_id),
  CHECK (eredmeny <> 'sikeres' OR (http_kod = 200 AND elemszam > 0))
) STRICT;

CREATE TABLE jobs (
  id                INTEGER PRIMARY KEY,
  source_id         INTEGER NOT NULL REFERENCES sources(id),
  cim               TEXT NOT NULL,
  ceg               TEXT,
  helyszin          TEXT,
  kozzetetel_datuma TEXT,           -- a forrásból átvéve; NULL, ha nincs
  link              TEXT NOT NULL,
  elso_lattuk       TEXT NOT NULL,
  utolso_lattuk     TEXT NOT NULL,
  elso_futas_id     INTEGER REFERENCES runs(id) ON DELETE SET NULL,
  statusz           TEXT NOT NULL CHECK (statusz IN ('alapállapot', 'új')),
  UNIQUE (source_id, link)
) STRICT;

CREATE TABLE checks (               -- hirdetésenként és nagy portálonként egy sor
  job_id                INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  ellenorzott_source_id INTEGER NOT NULL,
  run_id                INTEGER NOT NULL,
  allapot               TEXT NOT NULL CHECK (allapot IN
    ('megtaláltuk máshol', 'nem találtuk máshol', 'nem ellenőrizhető')),
  PRIMARY KEY (job_id, ellenorzott_source_id),
  FOREIGN KEY (run_id, ellenorzott_source_id)
    REFERENCES runs(id, source_id) ON DELETE CASCADE
) STRICT;

-- A három szabály az INSERT és az UPDATE műveletre is érvényes
CREATE TRIGGER checks_portal_uj BEFORE INSERT ON checks
WHEN NOT EXISTS (SELECT 1 FROM sources s JOIN jobs j ON j.id = NEW.job_id
                 WHERE s.id = NEW.ellenorzott_source_id AND s.nagy_portal = 1
                   AND s.id <> j.source_id)
BEGIN SELECT RAISE(ABORT, 'csak más forrású nagy portállal vethető össze'); END;

CREATE TRIGGER checks_portal_mod BEFORE UPDATE ON checks
WHEN NOT EXISTS (SELECT 1 FROM sources s JOIN jobs j ON j.id = NEW.job_id
                 WHERE s.id = NEW.ellenorzott_source_id AND s.nagy_portal = 1
                   AND s.id <> j.source_id)
BEGIN SELECT RAISE(ABORT, 'csak más forrású nagy portállal vethető össze'); END;

CREATE TRIGGER checks_sikeres_uj BEFORE INSERT ON checks
WHEN NEW.allapot <> 'nem ellenőrizhető'
 AND NOT EXISTS (SELECT 1 FROM runs WHERE id = NEW.run_id AND eredmeny = 'sikeres')
BEGIN SELECT RAISE(ABORT, 'sikertelen futás: csak nem ellenőrizhető lehet'); END;

CREATE TRIGGER checks_sikeres_mod BEFORE UPDATE ON checks
WHEN NEW.allapot <> 'nem ellenőrizhető'
 AND NOT EXISTS (SELECT 1 FROM runs WHERE id = NEW.run_id AND eredmeny = 'sikeres')
BEGIN SELECT RAISE(ABORT, 'sikertelen futás: csak nem ellenőrizhető lehet'); END;

-- "nem találtuk máshol": teljes feed, lefedett ablak, most - max(közzététel, először_láttuk) >= 48 óra
CREATE TRIGGER checks_nem_talaltuk_uj BEFORE INSERT ON checks
WHEN NEW.allapot = 'nem találtuk máshol' AND NOT EXISTS (
  SELECT 1 FROM runs r JOIN sources s ON s.id = r.source_id JOIN jobs j ON j.id = NEW.job_id
  WHERE r.id = NEW.run_id AND r.eredmeny = 'sikeres'
    AND s.feed_lefedettseg = 'teljes'
    AND r.legregebbi IS NOT NULL
    AND COALESCE(j.kozzetetel_datuma, j.elso_lattuk) > r.legregebbi
    AND unixepoch(r.idopont) - max(unixepoch(j.elso_lattuk),
                                   COALESCE(unixepoch(j.kozzetetel_datuma), 0)) >= 172800)
BEGIN SELECT RAISE(ABORT, 'a "nem találtuk máshol" feltételei nem teljesülnek'); END;

CREATE TRIGGER checks_nem_talaltuk_mod BEFORE UPDATE ON checks
WHEN NEW.allapot = 'nem találtuk máshol' AND NOT EXISTS (
  SELECT 1 FROM runs r JOIN sources s ON s.id = r.source_id JOIN jobs j ON j.id = NEW.job_id
  WHERE r.id = NEW.run_id AND r.eredmeny = 'sikeres'
    AND s.feed_lefedettseg = 'teljes'
    AND r.legregebbi IS NOT NULL
    AND COALESCE(j.kozzetetel_datuma, j.elso_lattuk) > r.legregebbi
    AND unixepoch(r.idopont) - max(unixepoch(j.elso_lattuk),
                                   COALESCE(unixepoch(j.kozzetetel_datuma), 0)) >= 172800)
BEGIN SELECT RAISE(ABORT, 'a "nem találtuk máshol" feltételei nem teljesülnek'); END;

-- Portálonkénti állapot. Csak a portál legutóbbi futásából származó sor érvényes,
-- kivéve a megtalált hirdetést. A felfüggesztett portál is beszámít: tőle nincs válasz.
CREATE VIEW portal_allapot AS
SELECT j.id AS job_id, s.id AS portal_id, s.nev AS portal_nev,
  CASE
    WHEN c.allapot = 'megtaláltuk máshol' THEN c.allapot
    WHEN c.run_id = (SELECT MAX(r.id) FROM runs r WHERE r.source_id = s.id) THEN c.allapot
    ELSE 'nem ellenőrizhető'
  END AS allapot
FROM jobs j
JOIN sources s ON s.nagy_portal = 1 AND s.id <> j.source_id
              AND s.statusz IN ('engedélyezett', 'felfüggesztett')
LEFT JOIN checks c ON c.job_id = j.id AND c.ellenorzott_source_id = s.id;

CREATE VIEW hirdetes_allapot AS
SELECT j.id AS job_id,
  CASE
    WHEN SUM(p.allapot = 'megtaláltuk máshol') > 0 THEN 'megtaláltuk máshol'
    WHEN COUNT(p.job_id) = 0 THEN 'nem ellenőrizhető'
    WHEN SUM(p.allapot = 'nem találtuk máshol') = COUNT(p.job_id) THEN 'nem találtuk máshol'
    WHEN SUM(p.allapot = 'nem találtuk máshol') > 0 THEN 'részben ellenőrizhető'
    ELSE 'nem ellenőrizhető'
  END AS allapot
FROM jobs j LEFT JOIN portal_allapot p ON p.job_id = j.id
GROUP BY j.id;
