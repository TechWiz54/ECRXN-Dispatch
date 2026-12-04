-- 038_webhook_notifier.sql
-- A plain "Webhook" notifier next to Make: POSTs the alert as JSON (your own keys and values) to any URL, with an
-- optional secret sent as "Authorization: Bearer <secret>". On the system, on trigger groups and on triggers.
-- 1) the system's settings (keys and values kept as JSON: [{"key": ..., "value": ...}, ...])
-- 2) the trigger / group notifier tables and the "in the system's alert" table listed their channels in a CHECK;
--    they're rebuilt without it (the code checks the channel), so new channels don't need a rebuild again.
PRAGMA foreign_keys = OFF;
PRAGMA legacy_alter_table = ON;

BEGIN;

CREATE TABLE IF NOT EXISTS radio_system_webhook_settings
(
    webhook_setting_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    radio_system_id      INTEGER NOT NULL UNIQUE
        REFERENCES radio_systems (radio_system_id) ON DELETE CASCADE,
    webhook_enabled      INTEGER NOT NULL DEFAULT 0 CHECK (webhook_enabled IN (0, 1)),
    webhook_url          TEXT    DEFAULT NULL,
    webhook_secret       TEXT    DEFAULT NULL,
    webhook_attach_audio INTEGER NOT NULL DEFAULT 0 CHECK (webhook_attach_audio IN (0, 1)),
    webhook_fields       TEXT    NOT NULL DEFAULT '[]'
);

INSERT INTO radio_system_webhook_settings (radio_system_id, webhook_fields)
SELECT radio_system_id,
       '[{"key":"departments","value":"{trigger_list}"},{"key":"time","value":"{timestamp_readable}"},' ||
       '{"key":"timestamp","value":"{timestamp}"},{"key":"audio_url","value":"{audio_url}"},' ||
       '{"key":"transcript","value":"{transcript}"},{"key":"address","value":"{address}"},' ||
       '{"key":"incident","value":"{incident_type}"},{"key":"talkgroup","value":"{talkgroup_name}"},' ||
       '{"key":"system","value":"{system_name}"}]'
FROM radio_systems
WHERE radio_system_id NOT IN (SELECT radio_system_id FROM radio_system_webhook_settings);

-- trigger notifiers
CREATE TABLE alert_trigger_notifiers_new
(
    alert_trigger_id INTEGER NOT NULL
        REFERENCES alert_triggers (alert_trigger_id) ON DELETE CASCADE,
    channel          TEXT    NOT NULL,
    enabled          INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
    config           TEXT    NOT NULL DEFAULT '{}',
    PRIMARY KEY (alert_trigger_id, channel)
);
INSERT INTO alert_trigger_notifiers_new SELECT alert_trigger_id, channel, enabled, config FROM alert_trigger_notifiers;
DROP TABLE alert_trigger_notifiers;
ALTER TABLE alert_trigger_notifiers_new RENAME TO alert_trigger_notifiers;

-- group notifiers
CREATE TABLE alert_trigger_group_notifiers_new
(
    alert_trigger_group_id INTEGER NOT NULL
        REFERENCES alert_trigger_groups (alert_trigger_group_id) ON DELETE CASCADE,
    channel                TEXT    NOT NULL,
    enabled                INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
    config                 TEXT    NOT NULL DEFAULT '{}',
    PRIMARY KEY (alert_trigger_group_id, channel)
);
INSERT INTO alert_trigger_group_notifiers_new SELECT alert_trigger_group_id, channel, enabled, config FROM alert_trigger_group_notifiers;
DROP TABLE alert_trigger_group_notifiers;
ALTER TABLE alert_trigger_group_notifiers_new RENAME TO alert_trigger_group_notifiers;

-- "in the system's alert" per channel
CREATE TABLE alert_trigger_system_channels_new
(
    alert_trigger_id INTEGER NOT NULL
        REFERENCES alert_triggers (alert_trigger_id) ON DELETE CASCADE,
    channel          TEXT    NOT NULL,
    include          INTEGER NOT NULL DEFAULT 1 CHECK (include IN (0, 1)),
    PRIMARY KEY (alert_trigger_id, channel)
);
INSERT INTO alert_trigger_system_channels_new SELECT alert_trigger_id, channel, include FROM alert_trigger_system_channels;
DROP TABLE alert_trigger_system_channels;
ALTER TABLE alert_trigger_system_channels_new RENAME TO alert_trigger_system_channels;

COMMIT;

PRAGMA legacy_alter_table = OFF;
PRAGMA foreign_keys = ON;
