SELECT discard_reason, COUNT(*) AS count
FROM leads
WHERE contact_stage = 'discarded'
GROUP BY discard_reason
ORDER BY count DESC;

SELECT
    source,
    COUNT(*) AS total,
    SUM(CASE WHEN contact_stage = 'discarded' THEN 1 ELSE 0 END) AS discarded
FROM leads
GROUP BY source
ORDER BY discarded DESC;

SELECT lead_enrichment.contactability_status, COUNT(*) AS count
FROM leads
LEFT JOIN lead_enrichment ON lead_enrichment.lead_id = leads.id
WHERE leads.contact_stage = 'contacted'
GROUP BY lead_enrichment.contactability_status
ORDER BY count DESC;
