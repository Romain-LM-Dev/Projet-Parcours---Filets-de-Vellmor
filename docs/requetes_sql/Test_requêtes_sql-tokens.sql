SELECT run_id, tier, model, COUNT(*) AS appels,
       SUM(prompt_tokens + completion_tokens) AS tokens, ROUND(AVG(latency_s), 2) AS latence_moy_s
FROM v_llm_calls GROUP BY run_id, tier, model ORDER BY run_id, tier, model;