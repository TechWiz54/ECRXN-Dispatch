-- 039_webhook_starter_keys.sql
-- The webhook's starter keys are now just what the WordPress plugin shows: departments, time, timestamp, audio_url.
-- Systems still on the untouched 1.6.0 starter list get the shorter one; any list someone changed is kept.
BEGIN;

UPDATE radio_system_webhook_settings
SET webhook_fields = '[{"key": "departments", "value": "{trigger_list}"}, {"key": "time", "value": "{timestamp_readable}"}, ' ||
                     '{"key": "timestamp", "value": "{timestamp}"}, {"key": "audio_url", "value": "{audio_url}"}]'
WHERE REPLACE(webhook_fields, ' ', '') =
      '[{"key":"departments","value":"{trigger_list}"},{"key":"time","value":"{timestamp_readable}"},' ||
      '{"key":"timestamp","value":"{timestamp}"},{"key":"audio_url","value":"{audio_url}"},' ||
      '{"key":"transcript","value":"{transcript}"},{"key":"address","value":"{address}"},' ||
      '{"key":"incident","value":"{incident_type}"},{"key":"talkgroup","value":"{talkgroup_name}"},' ||
      '{"key":"system","value":"{system_name}"}]';

COMMIT;
