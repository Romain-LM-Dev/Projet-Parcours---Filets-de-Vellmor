Select events.run_id, count(event_id) as nombre_event,max(events.sim_time)-min(events.sim_time) as temps_run, n_fishers, end_reason, seasons_completed from events
join runs on events.run_id=runs.run_id
group by events.run_id
ORDER BY started_at DESC;


