BEGIN;

DELETE FROM outreach_events
WHERE payload IS NULL OR TRIM(payload) = '';

UPDATE outreach_events
SET payload = TRIM(payload)
WHERE payload IS NOT NULL AND payload <> TRIM(payload);

DELETE FROM outreach_events
WHERE id IN (
    SELECT duplicate.id
    FROM outreach_events AS duplicate
    JOIN (
        SELECT
            lead_id,
            event_type,
            COALESCE(channel, '') AS channel_key,
            payload,
            MIN(id) AS keep_id,
            COUNT(*) AS total_rows
        FROM outreach_events
        WHERE payload IS NOT NULL AND TRIM(payload) <> ''
        GROUP BY lead_id, event_type, COALESCE(channel, ''), payload
        HAVING COUNT(*) > 1
    ) AS grouped
      ON grouped.lead_id = duplicate.lead_id
     AND grouped.event_type = duplicate.event_type
     AND grouped.channel_key = COALESCE(duplicate.channel, '')
     AND grouped.payload = duplicate.payload
    WHERE duplicate.id <> grouped.keep_id
);

DROP INDEX IF EXISTS ux_outreach_events_lead_channel_payload;

CREATE UNIQUE INDEX IF NOT EXISTS ux_outreach_events_lead_event_channel_payload
    ON outreach_events (lead_id, event_type, IFNULL(channel, ''), payload);

COMMIT;
