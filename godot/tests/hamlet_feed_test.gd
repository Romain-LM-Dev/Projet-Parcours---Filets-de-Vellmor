## Test hors fenêtre des veillées de village : des événements fabriqués nourrissent `main.gd` (fil, fiche du pêcheur, mode valley intact).
##   godot --headless --path godot -s res://tests/hamlet_feed_test.gd
extends SceneTree

var fails := 0


func check(cond: bool, what: String) -> void:
	if not cond:
		fails += 1
		print("FAIL ", what)


func plain(bbcode: String) -> String:
	var rx := RegEx.new()
	rx.compile("\\[[^\\]]*\\]")
	return rx.sub(bbcode, "", true)


func _start(m: Node, mode: String) -> void:
	var agents := []
	for i in 3:
		agents.append({"id": "F%d" % i, "name": "Pêcheur %d" % i, "hamlet": "Ostrel", "kind": "rule", "archetype_label": "Prudent", "experience": 5})
	m._on_event({"type": "run_start", "run_id": "t-" + mode, "season": 0, "sim_label": "S0", "payload": {
		"agents": agents, "hamlets": ["Ostrel"], "lake": {"capacity": 100}, "scenario": {"communication": mode}}})


func _text(m: Node, from: int) -> String:
	var out := PackedStringArray()
	for l in m.feed_lines.slice(from):
		out.append(plain(str(l["text"])))
	return "\n".join(out)


func _ev(t: String, p: Dictionary) -> Dictionary:
	return {"type": t, "season": 1, "sim_label": "S1 · J1", "payload": p}


func _initialize() -> void:
	var m = load("res://scripts/main.gd").new()
	root.add_child(m)
	await process_frame
	await process_frame
	m.set_process(false)

	_start(m, "hamlet")
	var n0: int = m.feed_lines.size()
	m._on_event(_ev("election", {"season": 1, "hamlet": "Ostrel", "representative": "F0", "incumbent": null, "votes": {"F0": 2}, "voters": 3}))
	m._on_event(_ev("delegate_relay", {"season": 1, "hamlet": "Ostrel", "delegate": "F0", "facts": [
		{"fact_id": "a1", "kind": "mensonge", "text": "F1 a menti"}, {"fact_id": "a2", "kind": "infraction", "text": "F2 a dépassé"}]}))
	m._on_event(_ev("delegate_report", {"season": 1, "hamlet": "Ostrel", "delegate": "F0", "reported": ["a1"], "received": ["a1", "a2"], "utterance_id": "u1"}))
	m._on_event(_ev("shore_ban", {"agent": "F1", "village": "Ostrel", "banned": true, "reputation": 0.3}))
	var t := _text(m, n0)
	check("élu du village" in t and "au conseil" not in t, "hamlet : l'élu est « élu du village » : " + t)
	check("L'ancien fait porter à" in t and "2 faits d'ordre public" in t and "F1 a menti" in t, "la ligne du relais")
	check("Ostrel" in t and "rapporte 1 fait" in t and "1 fait reçu non rapporté" in t, "la ligne du rapport et le fait tu")
	check("ne peut plus pêcher sur la rive d'Ostrel" in t, "la ligne de l'exclusion de rive")
	m._select("F0")
	m._render_inspector()
	check("élu du village" in m.inspector.get_parsed_text(), "la fiche dit « élu du village »")
	m._select("F1")
	m._render_inspector()
	check("exclu de la rive d'Ostrel" in m.inspector.get_parsed_text(), "la fiche montre l'exclusion de rive")
	m._on_event(_ev("shore_ban", {"agent": "F1", "village": "Ostrel", "banned": false, "reputation": 0.6}))
	m._render_inspector()
	check("exclu de la rive" not in m.inspector.get_parsed_text(), "la réautorisation retire la mention")
	m._on_event(_ev("encounter", {"season": 1, "place": "marché", "lake": "Orsane", "a": "F1", "b": "F2", "told_by_a": "F3", "told_by_b": null,
		"text_a": "F0 a tu un fait", "doubts": [{"agent": "F2", "fact_id": "F3", "delegate": "F0", "season": 1}]}))
	var te := _text(m, n0)
	check("RENCONTRE" in te and "au marché" in te and "F0 a tu un fait" in te and "ne dit rien" in te, "la ligne de rencontre : " + te)
	check("apprend que son élu" in te and "avait tu ce fait" in te, "la ligne du doute")
	check("pêche sur une rive qui lui est interdite" in m._breach_text(["rive"]), "libellé de breach « rive »")

	_start(m, "valley")                      # le mode valley ne change pas
	n0 = m.feed_lines.size()
	m._on_event(_ev("election", {"season": 1, "hamlet": "Ostrel", "representative": "F0", "incumbent": null, "votes": {"F0": 2}, "voters": 3}))
	check("représente Ostrel au conseil" in _text(m, n0), "valley : « représente … au conseil »")
	m._select("F0")
	m._render_inspector()
	check("élu au conseil" in m.inspector.get_parsed_text(), "valley : la fiche dit « élu au conseil »")

	print("HAMLETFEEDTEST fails=%d" % fails)
	quit(1 if fails else 0)
