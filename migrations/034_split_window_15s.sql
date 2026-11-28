-- 034_split_window_15s.sql
-- Split Dispatch now measures the merge window from the end of the held tones to the start of the voice
-- (the recorder's timestamps), not between upload arrivals. 15 s covers a dispatcher pausing after the tones
-- without joining later, unrelated traffic. Only systems still on the old 30 s default change.
BEGIN;

UPDATE radio_system_upload_settings SET max_split_interval = 15 WHERE max_split_interval = 30;

COMMIT;
