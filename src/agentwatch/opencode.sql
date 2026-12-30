-- Read only the latest message and its last visible text part for each recent session.
SELECT s.id, s.directory, s.title, s.time_updated, s.parent_id,
       CASE WHEN json_valid(m.data) THEN
         CASE WHEN json_extract(m.data, '$.error') IS NOT NULL THEN 'Stopped'
              WHEN json_extract(m.data, '$.role') = 'assistant'
                   AND json_extract(m.data, '$.time.completed') IS NOT NULL
                   AND json_extract(m.data, '$.finish') = 'stop' THEN 'Review'
              ELSE 'Quiet' END
         ELSE 'Idle' END,
       CASE WHEN json_valid(m.data) AND json_extract(m.data, '$.role') = 'assistant'
            THEN (SELECT substr(json_extract(p.data, '$.text'), 1, 4096)
                  FROM part p WHERE p.message_id = m.id AND p.session_id = s.id
                    AND json_valid(p.data) AND json_extract(p.data, '$.type') = 'text'
                    AND NOT coalesce(json_extract(p.data, '$.synthetic'), 0)
                    AND NOT coalesce(json_extract(p.data, '$.ignored'), 0)
                  ORDER BY p.id DESC LIMIT 1) END,
       /*tokens*/ NULL
FROM session s
LEFT JOIN message m ON m.id = (
    SELECT id FROM message WHERE session_id = s.id ORDER BY time_created DESC, id DESC LIMIT 1
)
WHERE s.time_archived IS NULL AND s.time_updated >= ? AND s.directory <> ''
  AND s.id GLOB 'ses_?*' AND s.id NOT GLOB '*[^A-Za-z0-9_-]*' AND length(s.id) <= 132
