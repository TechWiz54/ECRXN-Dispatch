-- 037_system_talkgroups.sql
-- A system can list the talkgroups it takes. Systems sharing a System ID and API key (one RDIO downstream for
-- several counties) then split the calls by talkgroup; a system with no list takes the talkgroups nobody listed.
-- The System ID + API key pair no longer has to be unique, so its index goes; saving a system now checks that
-- systems sharing the pair don't claim the same talkgroup (lib/system_talkgroups.py).
BEGIN;

ALTER TABLE radio_systems ADD COLUMN system_talkgroups TEXT;

DROP INDEX IF EXISTS ux_radio_systems_decimal_key;
CREATE INDEX IF NOT EXISTS ix_radio_systems_decimal ON radio_systems (system_decimal);

COMMIT;
