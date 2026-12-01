-- 036_system_id_not_unique.sql
-- Several systems may share a System ID (e.g. two systems fed by separate downstreams of one RDIO system, each
-- with its own talkgroups). An upload's System ID + API key together pick the system, so only that pair must be
-- unique. SQLite can't drop a column's UNIQUE, so the table is rebuilt (the standard 12-step way): links from
-- other tables are switched off while the old table is swapped for the new one, so no settings are lost.
PRAGMA foreign_keys = OFF;
PRAGMA legacy_alter_table = ON;

BEGIN;

-- keep the id counter, so a deleted system's number (and its leftover files) is never handed out again
CREATE TEMP TABLE _radio_systems_seq AS SELECT seq FROM sqlite_sequence WHERE name = 'radio_systems';

CREATE TABLE radio_systems_new
(
    radio_system_id INTEGER PRIMARY KEY AUTOINCREMENT,
    system_decimal  INTEGER NOT NULL,
    system_name     TEXT,
    stream_url      TEXT,
    api_key         TEXT
);

INSERT INTO radio_systems_new (radio_system_id, system_decimal, system_name, stream_url, api_key)
SELECT radio_system_id, system_decimal, system_name, stream_url, api_key FROM radio_systems;

DROP TABLE radio_systems;
ALTER TABLE radio_systems_new RENAME TO radio_systems;

UPDATE sqlite_sequence SET seq = (SELECT seq FROM _radio_systems_seq)
WHERE name = 'radio_systems' AND (SELECT seq FROM _radio_systems_seq) > seq;
DROP TABLE _radio_systems_seq;

CREATE UNIQUE INDEX IF NOT EXISTS ux_radio_systems_decimal_key ON radio_systems (system_decimal, api_key);

COMMIT;

PRAGMA legacy_alter_table = OFF;
PRAGMA foreign_keys = ON;
