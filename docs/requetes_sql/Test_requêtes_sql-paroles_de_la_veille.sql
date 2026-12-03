SELECT season, round, speaker, to_agent, substr(text, 1, 100) AS texte
FROM v_utterances
WHERE run_id = (SELECT run_id FROM runs ORDER BY started_at DESC LIMIT 1)
ORDER BY sim_time LIMIT 30;