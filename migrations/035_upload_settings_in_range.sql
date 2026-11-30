-- 035_upload_settings_in_range.sql
-- Upload / Split Dispatch values outside what the Upload tab now accepts go back to the recommended ones
-- (lib/system_module.py UPLOAD_SETTING_RANGES). E.g. "Voice for a complete call" set to 35 s held every page
-- an extra 12 s, because hardly any dispatch has 35 s of talking.
BEGIN;

UPDATE radio_system_upload_settings SET audio_min_length = 2
WHERE audio_min_length IS NULL OR audio_min_length < 0 OR audio_min_length > 10;

UPDATE radio_system_upload_settings SET tail_min_voice_sec = 3
WHERE tail_min_voice_sec IS NULL OR tail_min_voice_sec < 0.5 OR tail_min_voice_sec > 10;

UPDATE radio_system_upload_settings SET max_split_interval = 15
WHERE max_split_interval IS NULL OR max_split_interval < 3 OR max_split_interval > 60;

COMMIT;
