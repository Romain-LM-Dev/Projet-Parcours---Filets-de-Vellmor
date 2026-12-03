SELECT json_extract(a.value, '$.archetype') AS archetype, COUNT(*) AS promesses,
       ROUND(AVG(p.kept), 2) AS taux_tenues, ROUND(AVG(p.landed - p.promised), 2) AS ecart_moyen_t
FROM v_promises p
JOIN events s ON s.run_id = p.run_id AND s.type = 'run_start',
     json_each(json_extract(s.payload, '$.agents')) a
WHERE json_extract(a.value, '$.id') = p.agent
GROUP BY archetype;