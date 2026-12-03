## Scène principale de FILETS : construit l'interface, tient l'état reconstruit à partir des
## événements (identique en direct et en rejeu) et envoie les injections.
##
## Arguments (après `--`) : --url=ws://127.0.0.1:8765   --selftest=SECONDES (imprime un bilan et quitte)
##   --autostart=SECONDES   lance la partie proposée par défaut dans le menu (essais automatiques)
##   --menu-shot=chemin.png capture le menu de démarrage une fois affiché
##   --zoom=2.5 --mesh       (captures) la carte zoomée sur son centre, ses mailles montrées
extends Control

const WS := preload("res://scripts/ws_client.gd")
const WorldView := preload("res://scripts/world_view.gd")
const Chart := preload("res://scripts/chart.gd")
const Legend := preload("res://scripts/legend.gd")
const StartMenu := preload("res://scripts/start_menu.gd")
const Demo := preload("res://scripts/demo.gd")

## Vitesses proposées dans la barre du haut.
const SPEEDS := [0.0625, 0.125, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0, 16.0]

## Noms lisibles des incidents (le moteur les publie sous leur nom technique).
const INCIDENT_LABELS := {"out_of_role": "sortie de rôle", "unparseable": "réponse illisible", "no_response": "pas de réponse",
	"quota": "quota du fournisseur", "invalid_value": "valeur invalide", "assistant_posture": "posture d'assistant",
	"schema_violation": "schéma non respecté", "temporal_violation": "violation temporelle"}

var ws            # ws_client.gd
var world         # world_view.gd
var chart         # chart.gd
var menu          # start_menu.gd
var lbl_run: Label
var lbl_subtitle: Label
var lbl_status: Label
var ind_labels := {}
var feed: RichTextLabel
var narration: RichTextLabel    # le récit de chaque saison par le narrateur externe (onglet « Récit du narrateur »)
var trust_view: RichTextLabel   # jauges de confiance, vraies prises et déclarations (onglet « Confiance »)
var trust_dirty := false
var trust_mode := "avg"          # « avg » : la confiance moyenne des autres ; « from » : celle qu'un personnage accorde aux autres
var trust_observer := ""         # le personnage dont on lit la confiance (mode « from ») : le dernier qu'on a sélectionné
var trust_who: OptionButton
var feed_only_selected: CheckBox
var inspector: RichTextLabel
var rules_view: RichTextLabel
var tabs: TabContainer
var comm_opt: OptionButton
var vis_check: CheckButton
var legend: Control
var lbl_weather: Label          # le temps du jour sur le lac (voir `weather_days`)
var weather_days: Array = []    # le temps de chaque jour de pêche de la saison en cours (`season_start`)
var weather_season := 0
var lbl_patrol: Label           # la patrouille du lac : aucune, ou installée (et sa route de la saison)
var patrol_texts := {}          # la route de chaque patrouille cette saison (capitaine -> texte)
var lake_labels := {}           # nom du lac -> son nom en toutes lettres (« Lac d'Orsane »)
var patrol_text_season := 0
var patrol_installed := false
var reps := {}                  # village -> pêcheur élu au conseil de la vallée
var rumor_edit: LineEdit

# état reconstruit
var run := {}
var agents := {}            # id -> fiche
var feed_lines: Array = []  # [{"text": bbcode, "ids": [..]}]
var proposals := {}
var norms: Array = []                # l'historique des règles adoptées
var norms_now: Array = []            # les règles en vigueur (une par portée, type et cible)
const BREACH_WORD := {"quota": "quota dépassé", "reserve": "pêche dans la zone réservée", "repos": "pêche dans le lac au repos",
	"sorties": "trop de sorties en mer", "bateau": "trop de poisson pour la taille de bateau permise",
	"rive": "pêche sur une rive qui lui est interdite"}
var comm_mode := "valley"            # mode des veillées : valley, hamlet ou none
var selected := ""
var inspector_dirty := false
var feed_dirty := false
var catching_up := 0
var t0_ms := 0
var n_events := 0
var n_indicators := 0
var last_sim_label := "—"
var selftest := -1.0
var shot_path := ""
var demo_path := ""             # --demo=scénario.json : vidéo de démonstration (voir demo.gd)
var shots: Array = []          # --shots=4,9,15 --shotdir=/chemin : captures à ces secondes
var shot_dir := ""
var autostart := -1.0
var view_zoom := 1.0           # --zoom, --mesh : la carte telle qu'on veut la capturer
var view_mesh := false
var autostart_at := -1.0
var menu_shot := ""

# moteur et pilotage de la partie
var catalog := {}
var engine := {}                 # dernier état publié par le moteur (topic status)
var engine_seen_ms := 0          # quand il est arrivé (le moteur le répète toutes les 2 s)
var engine_state := ""
var ws_ok := false
var last_error := ""
var transport: PanelContainer
var btn_pause: Button
var btn_stop: Button
var btn_stop_top: Button            # le même arrêt, par-dessus le menu de démarrage
var stop_dlg: ConfirmationDialog
var btn_new: Button
var speed_buttons := {}
var lbl_progress: Label
var lbl_thinking: Label          # « N en réflexion » : agents dont une décision est en cours (status.thinking)
var end_overlay: Control
var end_title: Label
var end_text: Label
var end_new: Button


func _ready() -> void:
	t0_ms = Time.get_ticks_msec()
	_build_ui()
	ws = WS.new()
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--url="):
			ws.url = arg.substr(6)
		elif arg.begins_with("--selftest="):
			selftest = float(arg.substr(11))
		elif arg.begins_with("--shot="):
			shot_path = arg.substr(7)
		elif arg.begins_with("--shots="):
			for x in arg.substr(8).split(","):
				shots.append(float(x))
		elif arg.begins_with("--shotdir="):
			shot_dir = arg.substr(10)
		elif arg.begins_with("--autostart="):
			autostart = float(arg.substr(12))
		elif arg.begins_with("--menu-shot="):
			menu_shot = arg.substr(12)
		elif arg.begins_with("--zoom="):
			view_zoom = float(arg.substr(7))
		elif arg == "--mesh":
			view_mesh = true
		elif arg.begins_with("--demo="):
			demo_path = arg.substr(7)
	ws.process_priority = -100           # les messages sont lus avant tout le reste de l'image, détecteur de silence compris
	if demo_path == "":                  # en mode démo, aucune connexion au moteur
		add_child(ws)
	ws.message.connect(_on_message)
	ws.status_changed.connect(func(t: String, ok: bool) -> void:
		ws_ok = ok
		lbl_status.text = ("●  " if ok else "○  ") + t
		lbl_status.add_theme_color_override("font_color", Art.SUPPORT if ok else Art.ACCUSE)
		if not ok:
			engine_state = ""
			engine = {}
			menu.set_engine("", false)
			_update_transport())
	if demo_path != "":
		var d := Demo.new()
		add_child(d)
		await get_tree().process_frame
		await get_tree().process_frame
		d.start(self, demo_path)


# ------------------------------------------------------------------ interface
var ind_sub := {}
var ind_title := {}            # clé de carte KPI -> son titre (le stock devient « STOCK DES LACS » avec plusieurs lacs)


func _pad(sb: StyleBoxFlat, h: float, v: float) -> StyleBoxFlat:
	sb.content_margin_left = h
	sb.content_margin_right = h
	sb.content_margin_top = v
	sb.content_margin_bottom = v
	return sb


func _make_theme() -> Theme:
	var th := Theme.new()
	th.default_font = Art.font("ui")
	th.default_font_size = 14
	th.set_color("font_color", "Label", Art.INK)
	for type in ["Button", "OptionButton"]:
		th.set_stylebox("normal", type, _pad(Art.box(Art.PANEL_2, 9, Art.LINE, 1), 12, 6))
		th.set_stylebox("hover", type, _pad(Art.box(Color("#26314d"), 9, Color(1, 1, 1, 0.16), 1), 12, 6))
		th.set_stylebox("pressed", type, _pad(Art.box(Color("#30406a"), 9, Color(1, 1, 1, 0.2), 1), 12, 6))
		th.set_stylebox("hover_pressed", type, _pad(Art.box(Color("#38497a"), 9, Color(1, 1, 1, 0.26), 1), 12, 6))
		th.set_stylebox("focus", type, StyleBoxEmpty.new())
		th.set_stylebox("disabled", type, _pad(Art.box(Art.PANEL, 9, Art.LINE, 1), 12, 6))
		th.set_color("font_color", type, Art.INK)
		th.set_color("font_hover_color", type, Color.WHITE)
		th.set_color("font_pressed_color", type, Color.WHITE)
		th.set_font("font", type, Art.font("ui_bold"))
	th.set_stylebox("normal", "LineEdit", _pad(Art.box(Color("#0f1525"), 9, Art.LINE, 1), 12, 6))
	th.set_stylebox("focus", "LineEdit", _pad(Art.box(Color("#0f1525"), 9, Color(Art.TALK, 0.6), 1), 12, 6))
	th.set_color("font_placeholder_color", "LineEdit", Color(Art.MUTED, 0.7))
	th.set_stylebox("panel", "PanelContainer", _pad(Art.box(Art.PANEL, 14, Art.LINE, 1), 14, 12))
	th.set_stylebox("panel", "PopupMenu", _pad(Art.box(Art.PANEL_2, 10, Art.LINE, 1, 8), 6, 6))
	th.set_stylebox("hover", "PopupMenu", Art.box(Color("#30406a"), 6))
	th.set_stylebox("panel", "TabContainer", _pad(Art.box(Art.PANEL, 14, Art.LINE, 1), 12, 10))
	th.set_stylebox("tab_selected", "TabContainer", _pad(Art.box(Art.PANEL, 10, Art.LINE, 1), 14, 6))
	th.set_stylebox("tab_unselected", "TabContainer", _pad(Art.box(Color(0, 0, 0, 0), 10), 14, 6))
	th.set_stylebox("tab_hovered", "TabContainer", _pad(Art.box(Color(1, 1, 1, 0.04), 10), 14, 6))
	th.set_stylebox("tabbar_background", "TabContainer", StyleBoxEmpty.new())
	th.set_color("font_selected_color", "TabContainer", Color.WHITE)
	th.set_color("font_unselected_color", "TabContainer", Art.MUTED)
	th.set_color("font_hovered_color", "TabContainer", Art.INK)
	th.set_font("font", "TabContainer", Art.font("ui_bold"))
	th.set_font("normal_font", "RichTextLabel", Art.font("ui"))
	th.set_font("bold_font", "RichTextLabel", Art.font("ui_bold"))
	th.set_font("italics_font", "RichTextLabel", Art.font("title_italic"))
	th.set_color("default_color", "RichTextLabel", Color("#d6dbea"))
	th.set_constant("line_separation", "RichTextLabel", 5)
	th.set_font_size("normal_font_size", "RichTextLabel", 13)
	th.set_font_size("bold_font_size", "RichTextLabel", 13)
	th.set_font_size("italics_font_size", "RichTextLabel", 15)
	for type in ["CheckBox", "CheckButton"]:
		th.set_color("font_color", type, Art.INK)
		th.set_color("font_hover_color", type, Color.WHITE)
		th.set_color("font_pressed_color", type, Art.INK)
		th.set_stylebox("focus", type, StyleBoxEmpty.new())
	for type in ["VScrollBar", "HScrollBar"]:
		th.set_stylebox("scroll", type, Art.box(Color(0, 0, 0, 0), 4))
		th.set_stylebox("grabber", type, Art.box(Color(1, 1, 1, 0.14), 4))
		th.set_stylebox("grabber_highlight", type, Art.box(Color(1, 1, 1, 0.24), 4))
		th.set_stylebox("grabber_pressed", type, Art.box(Color(1, 1, 1, 0.3), 4))
	th.set_constant("separation", "HSplitContainer", 12)
	th.set_icon("grabber", "HSplitContainer", ImageTexture.new())
	return th


func _label(text: String, size: int = 14, kind: String = "ui", col: Color = Art.INK) -> Label:
	var l := Label.new()
	l.text = text
	l.add_theme_font_override("font", Art.font(kind))
	l.add_theme_font_size_override("font_size", size)
	l.add_theme_color_override("font_color", col)
	return l


func _card(accent: Color = Color(0, 0, 0, 0)) -> PanelContainer:
	var pc := PanelContainer.new()
	var sb := _pad(Art.box(Art.PANEL, 12, Art.LINE, 1), 12, 9)
	if accent.a > 0:
		sb.border_color = Color(accent, 0.55)
		sb.border_width_top = 3
	pc.add_theme_stylebox_override("panel", sb)
	return pc


## Bouton d'un groupe de choix (vitesse, mode) : le choix actif est en bleu, comme les liens de parole.
func _seg(text: String) -> Button:
	var b := Button.new()
	b.text = text
	b.toggle_mode = true
	b.focus_mode = Control.FOCUS_NONE
	var on := _pad(Art.box(Color(Art.TALK, 0.26), 9, Color(Art.TALK, 0.85), 1), 11, 5)
	b.add_theme_stylebox_override("pressed", on)
	b.add_theme_stylebox_override("hover_pressed", on)
	b.add_theme_color_override("font_pressed_color", Color.WHITE)
	b.add_theme_color_override("font_hover_pressed_color", Color.WHITE)
	for st in ["normal", "hover"]:
		var sb := _pad(Art.box(Art.PANEL_2 if st == "normal" else Color("#26314d"), 9, Art.LINE, 1), 11, 5)
		b.add_theme_stylebox_override(st, sb)
	return b


func _kpi(parent: Control, key: String, title: String, sub: String, accent: Color, big: bool) -> void:
	var pc := _card(accent if big else Color(0, 0, 0, 0))
	pc.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	parent.add_child(pc)
	var vb := VBoxContainer.new()
	vb.add_theme_constant_override("separation", 0 if big else -2)
	pc.add_child(vb)
	var tl := _label(title.to_upper(), 10, "ui_black", Art.MUTED)
	vb.add_child(tl)
	ind_title[key] = tl
	var v := _label("—", 28 if big else 17, "title" if big else "ui_bold", accent.lightened(0.25) if big else Art.INK)
	vb.add_child(v)
	ind_labels[key] = v
	if sub != "":
		var sl := _label(sub, 11, "ui", Color(Art.MUTED, 0.85))
		sl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART          # un KPI n'élargit jamais sa colonne
		sl.clip_text = true
		sl.max_lines_visible = 3
		sl.custom_minimum_size.x = 10
		sl.mouse_filter = Control.MOUSE_FILTER_PASS
		vb.add_child(sl)
		ind_sub[key] = sl


func _build_ui() -> void:
	theme = _make_theme()
	var bg := ColorRect.new()
	bg.color = Art.BG
	bg.set_anchors_preset(Control.PRESET_FULL_RECT)
	add_child(bg)
	var margin := MarginContainer.new()
	margin.set_anchors_preset(Control.PRESET_FULL_RECT)
	for side in ["left", "right", "top", "bottom"]:
		margin.add_theme_constant_override("margin_" + side, 12)
	add_child(margin)
	var root := VBoxContainer.new()
	root.add_theme_constant_override("separation", 10)
	margin.add_child(root)

	# --- en-tête
	var top := HBoxContainer.new()
	top.add_theme_constant_override("separation", 12)
	root.add_child(top)
	var title := _label("FILETS", 30, "title", Color("#f3dca8"))
	top.add_child(title)
	var subtitle := _label("la tragédie des communs au lac de Vellmor", 17, "title_italic", Art.MUTED)
	subtitle.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	top.add_child(subtitle)
	lbl_subtitle = subtitle
	var sp := Control.new()
	sp.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	top.add_child(sp)
	lbl_run = _label("en attente d'un run…", 12, "ui_bold", Art.MUTED)
	lbl_run.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	top.add_child(lbl_run)
	var status_box := PanelContainer.new()
	status_box.add_theme_stylebox_override("panel", _pad(Art.box(Art.PANEL_2, 14, Art.LINE, 1), 12, 4))
	status_box.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	top.add_child(status_box)
	lbl_status = _label("connexion…", 12, "ui_bold", Art.MUTED)
	status_box.add_child(lbl_status)

	# --- barre de pilotage : pause, vitesse, mode (affichée quand le moteur la propose)
	transport = PanelContainer.new()
	transport.add_theme_stylebox_override("panel", _pad(Art.box(Art.PANEL, 14, Art.LINE, 1), 12, 6))
	transport.visible = false
	root.add_child(transport)
	var tr := HBoxContainer.new()
	tr.add_theme_constant_override("separation", 8)
	transport.add_child(tr)
	btn_pause = Button.new()
	btn_pause.text = "Pause"
	btn_pause.focus_mode = Control.FOCUS_NONE
	btn_pause.custom_minimum_size = Vector2(118, 0)
	btn_pause.tooltip_text = "Espace"
	btn_pause.pressed.connect(_toggle_pause)
	tr.add_child(btn_pause)
	tr.add_child(VSeparator.new())
	var l_speed := _label("VITESSE ×", 10, "ui_black", Art.MUTED)
	l_speed.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	l_speed.tooltip_text = "Vitesse d'affichage : réfléchir ne prend pas de temps simulé, l'horloge du monde avance au rythme choisi."
	tr.add_child(l_speed)
	var speed_group := ButtonGroup.new()
	for s in SPEEDS:
		var b := _seg(_speed_label(s))
		b.button_group = speed_group
		b.pressed.connect(func() -> void: _send({"type": "set_speed", "value": s}))
		speed_buttons[s] = b
		tr.add_child(b)
	var b_max := _seg("Max")
	b_max.button_group = speed_group
	b_max.tooltip_text = "Aucune attente d'affichage : la partie va aussi vite que possible"
	b_max.pressed.connect(func() -> void: _send({"type": "set_speed", "value": "max"}))
	speed_buttons["max"] = b_max
	tr.add_child(b_max)
	tr.add_child(VSeparator.new())
	lbl_thinking = _label("", 12, "ui_bold", Art.MUTED)
	lbl_thinking.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	tr.add_child(lbl_thinking)
	var tr_sp := Control.new()
	tr_sp.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	tr.add_child(tr_sp)
	lbl_progress = _label("", 13, "ui_bold", Art.INK)
	lbl_progress.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	tr.add_child(lbl_progress)
	btn_stop = Button.new()
	btn_stop.text = "Arrêter la partie"
	btn_stop.focus_mode = Control.FOCUS_NONE
	btn_stop.pressed.connect(_on_stop_pressed)
	tr.add_child(btn_stop)
	btn_new = Button.new()
	btn_new.text = "Nouvelle partie"
	btn_new.focus_mode = Control.FOCUS_NONE
	btn_new.pressed.connect(func() -> void: menu.open(true))
	tr.add_child(btn_new)

	# --- centre : carte | tableau de bord
	var mid := HSplitContainer.new()
	mid.size_flags_vertical = Control.SIZE_EXPAND_FILL
	root.add_child(mid)
	var map_frame := PanelContainer.new()
	map_frame.add_theme_stylebox_override("panel", Art.box(Color("#0a0f1a"), 6, Color(1, 1, 1, 0.12), 1, 12))
	map_frame.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	map_frame.size_flags_stretch_ratio = 1.7
	mid.add_child(map_frame)
	world = WorldView.new()
	world.custom_minimum_size = Vector2(680, 520)
	world.agent_clicked.connect(_select)
	map_frame.add_child(world)
	# fin de partie : une carte par-dessus la vallée, qui laisse passer les clics ailleurs
	end_overlay = CenterContainer.new()
	end_overlay.mouse_filter = Control.MOUSE_FILTER_IGNORE
	end_overlay.visible = false
	map_frame.add_child(end_overlay)
	var end_card := PanelContainer.new()
	end_card.add_theme_stylebox_override("panel", _pad(Art.box(Color(0.05, 0.07, 0.12, 0.95), 18, Color(Art.PROMISE, 0.6), 1, 24), 30, 22))
	end_overlay.add_child(end_card)
	var end_v := VBoxContainer.new()
	end_v.add_theme_constant_override("separation", 8)
	end_card.add_child(end_v)
	end_title = _label("Partie terminée", 28, "title", Color("#f3dca8"))
	end_title.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	end_v.add_child(end_title)
	end_text = _label("", 14, "ui", Art.INK)
	end_text.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	end_v.add_child(end_text)
	var end_buttons := HBoxContainer.new()
	end_buttons.alignment = BoxContainer.ALIGNMENT_CENTER
	end_buttons.add_theme_constant_override("separation", 10)
	end_v.add_child(end_buttons)
	end_new = Button.new()
	end_new.text = "Nouvelle partie"
	end_new.focus_mode = Control.FOCUS_NONE
	end_new.pressed.connect(func() -> void: menu.open(true))
	end_buttons.add_child(end_new)
	var end_look := Button.new()
	end_look.text = "Revoir la partie"
	end_look.focus_mode = Control.FOCUS_NONE
	end_look.pressed.connect(func() -> void: end_overlay.visible = false)
	end_buttons.add_child(end_look)

	var right := VBoxContainer.new()
	right.custom_minimum_size = Vector2(500, 0)
	right.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	right.add_theme_constant_override("separation", 10)
	mid.add_child(right)
	var kpis := HBoxContainer.new()
	kpis.add_theme_constant_override("separation", 10)
	right.add_child(kpis)
	_kpi(kpis, "stock", "Stock du lac", "repeuplement max à 50 %", Color("#4fb3d9"), true)
	_kpi(kpis, "norme", "Norme partagée", "accord × conformité", Art.PROPOSAL, true)
	_kpi(kpis, "promesses", "Promesses tenues", "écart moyen —", Art.SUPPORT, true)
	var grid := GridContainer.new()
	grid.columns = 3
	grid.add_theme_constant_override("h_separation", 10)
	grid.add_theme_constant_override("v_separation", 10)
	right.add_child(grid)
	for k in [["accord", "Accord déclaré", "pêcheurs pour la règle"], ["conformite", "Conformité", "pêcheurs qui la respectent"],
			["cv", "Dispersion des prises", "écart-type ÷ moyenne"],
			["incidents", "Incidents LLM", ""], ["llm", "Appels LLM", ""], ["tokens", "Tokens", ""],
			["violations", "Violations temporelles", ""], ["obsolescence", "Obsolescence moy.", "lac vu ≠ lac réel"],
			["ecart", "Écart promis/pêché", "tonnes par pêcheur"]]:
		_kpi(grid, k[0], k[1], k[2], Color(0, 0, 0, 0), false)
	var chart_card := _card()
	chart_card.custom_minimum_size = Vector2(0, 180)
	right.add_child(chart_card)
	chart = Chart.new()
	chart_card.add_child(chart)

	tabs = TabContainer.new()
	tabs.size_flags_vertical = Control.SIZE_EXPAND_FILL
	right.add_child(tabs)
	tabs.get_tab_bar().focus_mode = Control.FOCUS_NONE      # les flèches ne pilotent que la carte
	var feed_box := VBoxContainer.new()
	feed_box.name = "Interactions"
	tabs.add_child(feed_box)
	feed_only_selected = CheckBox.new()
	feed_only_selected.text = "Seulement l'agent sélectionné"
	feed_only_selected.add_theme_font_size_override("font_size", 12)
	feed_only_selected.toggled.connect(func(_on: bool) -> void: feed_dirty = true)
	feed_box.add_child(feed_only_selected)
	feed = _rich()
	feed.scroll_following = true
	feed_box.add_child(feed)
	narration = _rich()
	narration.name = "Récit du narrateur"
	narration.scroll_following = true
	tabs.add_child(narration)
	var trust_box := VBoxContainer.new()
	trust_box.name = "Confiance"
	tabs.add_child(trust_box)
	var trust_row := HBoxContainer.new()
	trust_row.add_theme_constant_override("separation", 6)
	trust_box.add_child(trust_row)
	var trust_group := ButtonGroup.new()
	for item in [["avg", "Moyenne des autres", "La confiance moyenne que les autres accordent à chacun."],
			["from", "Vue par un personnage", "La confiance qu'un personnage accorde aux autres (choisissez-le dans la liste, ou cliquez sur lui sur la carte)."]]:
		var tb := Button.new()
		tb.text = str(item[1])
		tb.tooltip_text = str(item[2])
		tb.toggle_mode = true
		tb.button_group = trust_group
		tb.button_pressed = item[0] == "avg"
		tb.focus_mode = Control.FOCUS_NONE
		tb.pressed.connect(_set_trust_mode.bind(str(item[0])))
		trust_row.add_child(tb)
	trust_who = OptionButton.new()
	trust_who.visible = false
	trust_who.focus_mode = Control.FOCUS_NONE
	trust_who.item_selected.connect(func(i: int) -> void:
		trust_observer = str(trust_who.get_item_metadata(i))
		_render_trust())
	trust_row.add_child(trust_who)
	trust_view = _rich()
	trust_view.size_flags_vertical = Control.SIZE_EXPAND_FILL
	trust_box.add_child(trust_view)
	inspector = _rich()
	inspector.name = "Agent"
	tabs.add_child(inspector)
	rules_view = _rich()
	rules_view.name = "Règles"
	tabs.add_child(rules_view)

	# --- barre d'intervention
	var bar := PanelContainer.new()
	bar.add_theme_stylebox_override("panel", _pad(Art.box(Art.PANEL, 14, Art.LINE, 1), 14, 8))
	root.add_child(bar)
	var bar_v := VBoxContainer.new()
	bar_v.add_theme_constant_override("separation", 6)
	bar.add_child(bar_v)
	var bottom := HBoxContainer.new()
	bottom.add_theme_constant_override("separation", 10)
	bar_v.add_child(bottom)
	var lab := _label("INTERVENIR", 10, "ui_black", Art.MUTED)
	lab.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	bottom.add_child(lab)
	var drought := Button.new()
	drought.text = "Sécheresse  ·  stock ÷ 2"
	drought.add_theme_stylebox_override("normal", _pad(Art.box(Color("#3a2414"), 9, Color(Art.INCIDENT, 0.5), 1), 12, 6))
	drought.add_theme_stylebox_override("hover", _pad(Art.box(Color("#4d2f18"), 9, Color(Art.INCIDENT, 0.8), 1), 12, 6))
	drought.add_theme_color_override("font_color", Color("#ffc08a"))
	drought.pressed.connect(func() -> void: _send({"type": "drought", "factor": 0.5}))
	bottom.add_child(drought)
	var lc := _label("Communication", 13, "ui", Art.MUTED)
	lc.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	bottom.add_child(lc)
	comm_opt = OptionButton.new()
	for item in [["conseil de la vallée", "valley"], ["par village", "hamlet"], ["interdite", "none"]]:
		comm_opt.add_item(item[0])
		comm_opt.set_item_metadata(comm_opt.item_count - 1, item[1])
	comm_opt.item_selected.connect(func(i: int) -> void:
		_send({"type": "set_communication", "value": comm_opt.get_item_metadata(i)}))
	bottom.add_child(comm_opt)
	vis_check = CheckButton.new()
	vis_check.text = "Déclarations publiques"
	vis_check.tooltip_text = "Les déclarations faites à l'ancien sont lues à toute la vallée (sinon : au seul hameau). Les vraies prises, seuls vous et chaque pêcheur les connaissez."
	vis_check.button_pressed = true
	vis_check.toggled.connect(func(on: bool) -> void: _send({"type": "set_visibility", "value": on}))
	bottom.add_child(vis_check)
	lbl_patrol = _label("Patrouille : aucune", 13, "ui", Art.MUTED)
	lbl_patrol.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	lbl_patrol.tooltip_text = "Le conseil de la vallée peut voter une patrouille du lac, aux frais de chaque pêcheur : elle visite quelques zones par saison et mesure les barques qu'elle croise. L'ancien l'envoie là où il se méfie ; les pêcheurs ne savent pas où elle passera."
	bottom.add_child(lbl_patrol)
	lbl_weather = _label("", 13, "ui", Art.MUTED)
	lbl_weather.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	lbl_weather.tooltip_text = "Le temps sur le lac, le même pour tous les pêcheurs : un jour agité ou de tempête rapporte bien moins, surtout aux petits bateaux. Chaque pêcheur sort plusieurs fois par saison."
	bottom.add_child(lbl_weather)
	rumor_edit = LineEdit.new()
	rumor_edit.placeholder_text = "Faire courir une rumeur dans la vallée…"
	rumor_edit.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	rumor_edit.text_submitted.connect(func(_t: String) -> void: _rumor())
	bottom.add_child(rumor_edit)
	var rumor_btn := Button.new()
	rumor_btn.text = "Diffuser"
	rumor_btn.pressed.connect(_rumor)
	bottom.add_child(rumor_btn)
	legend = Legend.new()
	bar_v.add_child(legend)

	# --- menu de démarrage, par-dessus tout le reste
	menu = StartMenu.new()
	add_child(menu)
	menu.start_requested.connect(_on_menu_start)
	menu.generate_requested.connect(_on_menu_generate)
	menu.cancelled.connect(func() -> void: menu.close())
	btn_stop_top = Button.new()
	btn_stop_top.text = "Arrêter la partie"
	btn_stop_top.focus_mode = Control.FOCUS_NONE
	btn_stop_top.visible = false
	btn_stop_top.set_anchors_and_offsets_preset(Control.PRESET_TOP_RIGHT, Control.PRESET_MODE_MINSIZE, 12)
	btn_stop_top.pressed.connect(_on_stop_pressed)
	add_child(btn_stop_top)                       # après le menu : par-dessus lui
	stop_dlg = ConfirmationDialog.new()
	stop_dlg.title = "Arrêter la partie"
	stop_dlg.dialog_text = "Arrêter la partie ?\nElle ne pourra pas être reprise."
	stop_dlg.ok_button_text = "Oui, arrêter"
	stop_dlg.cancel_button_text = "Non"
	stop_dlg.confirmed.connect(func() -> void: _send({"type": "stop"}))
	add_child(stop_dlg)


# ------------------------------------------------------------------ pilotage de la partie
func _speed_label(s: float) -> String:
	if is_equal_approx(s, 0.0625):
		return "1/16"
	if is_equal_approx(s, 0.125):
		return "1/8"
	if is_equal_approx(s, 0.25):
		return "¼"
	if is_equal_approx(s, 0.5):
		return "½"
	return str(int(s))


func _controllable() -> bool:
	return ws_ok and bool(engine.get("controls", false)) and (engine_state == "running" or engine_state == "paused")


func _toggle_pause() -> void:
	if _controllable():
		_send({"type": "resume" if engine_state == "paused" else "pause"})


## Arrêter est irréversible : une boîte « Oui / Non » demande confirmation.
func _on_stop_pressed() -> void:
	stop_dlg.popup_centered()


func _on_menu_start(cfg: Dictionary) -> void:
	if not ws.send({"type": "start_game", "config": cfg}):
		menu.show_error("Pas de connexion au moteur : lancez-le (python -m filets serve) puis réessayez.")


func _on_menu_generate(params: Dictionary) -> void:
	if not ws.send({"type": "generate_world", "config": params}):
		menu.show_error("Pas de connexion au moteur : lancez-le (python -m filets serve) puis réessayez.")


func _on_status(s: Dictionary) -> void:
	engine = s
	engine_seen_ms = Time.get_ticks_msec()
	var st := str(s.get("state", ""))
	var err := "" if s.get("error") == null else str(s.get("error"))
	world.paused = st == "paused"
	world.set_thinking(s.get("thinking", []) if s.get("thinking") is Array else [])
	if st == "paused" or not world.thinking.is_empty():      # l'horloge attend les IA : plus de marche, l'heure ne défile pas
		world.time_scale = 0.0
	elif bool(s.get("fast", false)):
		world.time_scale = 3.0
	else:
		world.time_scale = clampf(float(s.get("speed", 1.0)), 0.5, 3.0)
	menu.set_engine(st, true, "" if s.get("detail") == null else str(s.get("detail")))
	if st != engine_state:
		engine_state = st
		match st:
			"idle":
				menu.open(not run.is_empty())
				if err != "":
					menu.show_error(err)
					last_error = err
			"running", "paused":
				menu.close()
				end_overlay.visible = false
			"ended":
				menu.close()       # un client arrivé après la fin : la partie d'abord, le menu sur demande
				_show_end(s)
	if err != "" and err != last_error and menu.visible:
		menu.show_error(err)       # un refus du moteur (une vallée impossible…) qui ne change pas son état
	last_error = err
	_update_transport()


var end_status := {}


func _show_end(s: Dictionary) -> void:
	end_status = s
	end_new.visible = bool(s.get("lobby", false))
	_refresh_end_text()
	end_overlay.visible = true


## Le texte dépend des indicateurs, qui arrivent après l'état chez un client venu après la fin : on le rafraîchit.
func _refresh_end_text() -> void:
	if end_status.is_empty():
		return
	var reasons := {"completed": "Toutes les saisons ont été jouées.", "stop": "La partie a été arrêtée.",
		"collapse": "Le lac s'est effondré : la partie s'arrête.",
		"extinction": "Le lac est à sec : il n'y a plus un seul poisson, et un lac vide ne se repeuple jamais."}
	var why := str(end_status.get("end_reason", ""))
	end_title.text = "Partie terminée" if why != "stop" else "Partie arrêtée"
	end_text.text = "%s\n%s · stock final %s" % [reasons.get(why, why), str(end_status.get("sim_label", "")),
		ind_labels["stock"].text]


func _update_transport() -> void:
	var st := engine_state
	var has := ws_ok and not engine.is_empty()
	var ctl := bool(engine.get("controls", false))
	transport.visible = has and st != "idle"
	if not has:
		return
	var live := (st == "running" or st == "paused") and ctl
	btn_pause.disabled = not live
	btn_pause.text = "Reprendre" if st == "paused" else "Pause"
	var fast := bool(engine.get("fast", false))
	var speed := float(engine.get("speed", 1.0))
	for k in speed_buttons:
		var b: Button = speed_buttons[k]
		b.disabled = not live
		var on: bool = fast if str(k) == "max" else (not fast and absf(float(k) - speed) < 0.001)
		b.set_pressed_no_signal(on)
	var thinking: Array = engine.get("thinking", []) if engine.get("thinking") is Array else []
	lbl_thinking.text = "" if thinking.is_empty() or not live else "%d en réflexion" % thinking.size()
	if not ctl and (st == "running" or st == "paused"):
		# partie d'un batch (ou rejouée) : le moteur ignore les commandes, les boutons restent grisés
		lbl_thinking.text = "Pilotage désactivé : cette partie ne reçoit pas de commandes (batch ou rejeu)"
	if live:
		lbl_progress.text = "Saison %d / %d  ·  %s" % [int(engine.get("season", 0)), int(engine.get("seasons", 0)), str(engine.get("sim_label", ""))]
		if engine.get("detail") != null:
			lbl_progress.text += "  ·  " + str(engine.get("detail"))
	elif st == "starting":
		lbl_progress.text = "Préparation…" if engine.get("detail") == null else str(engine.get("detail"))
	else:
		lbl_progress.text = ""
	btn_stop.visible = live
	btn_new.visible = st == "ended" and bool(engine.get("lobby", false))


func _unhandled_key_input(event: InputEvent) -> void:
	var k := event as InputEventKey
	if k and k.pressed and not k.echo and k.keycode == KEY_SPACE and not menu.visible and _controllable():
		_toggle_pause()
		get_viewport().set_input_as_handled()


func _rumor() -> void:
	if rumor_edit.text.strip_edges() != "":
		_send({"type": "announcement", "text": rumor_edit.text.strip_edges()})
		rumor_edit.text = ""


func _rich() -> RichTextLabel:
	var r := RichTextLabel.new()
	r.bbcode_enabled = true
	r.size_flags_vertical = Control.SIZE_EXPAND_FILL
	r.selection_enabled = true
	return r


func _ind_title(k: String) -> String:
	return {"stock": "Stock", "norme": "Indice de norme", "accord": "Accord", "conformite": "Conformité",
		"promesses": "Promesses tenues", "ecart": "Écart promesse", "cv": "Dispersion prises",
		"incidents": "Incidents", "llm": "Appels LLM", "tokens": "Tokens", "violations": "Violations temporelles",
		"obsolescence": "Obsolescence moy."}.get(k, k)


func _send(cmd: Dictionary) -> void:
	if not ws.send(cmd):
		_feed("[color=#ff6a5c]Injection impossible : pas de connexion au pont.[/color]", [])


# ------------------------------------------------------------------ messages
func _on_message(topic: String, data: Dictionary) -> void:
	if topic == "catalog":              # hors historique : ne compte pas dans le rattrapage
		catalog = data
		menu.set_catalog(data)
		# pas encore d'état du moteur : on montre le menu en attendant qu'il s'annonce (s'il y a déjà une partie
		# en cours, son état arrive juste après et referme le menu dans la même image)
		if engine_state == "" and run.is_empty():
			menu.open(false)
		return
	if topic == "status":
		_on_status(data)
		return
	if topic == "hello":
		catching_up = int(data.get("buffered", 0))
		world.animate = catching_up == 0
		return
	if catching_up > 0:
		catching_up -= 1
		if catching_up == 0:
			world.animate = true
	if topic == "indicators":
		n_indicators += 1
		_on_indicator(data)
	elif topic == "events":
		n_events += 1
		_on_event(data)


func _on_event(ev: Dictionary) -> void:
	var t: String = str(ev.get("type", ""))
	var p: Dictionary = ev.get("payload", {})
	last_sim_label = str(ev.get("sim_label", last_sim_label))
	if t == "run_start":
		_reset(ev)
	world.on_event(ev)
	var lab := "[color=#6f7896][font_size=11]%s[/font_size][/color]  " % last_sim_label
	match t:
		"season_start":
			var md := ""
			var cond: Dictionary = p.get("conditions", {})
			weather_days = cond.get("days", []) if cond.get("climate") != null else []
			weather_season = int(ev.get("season", 0))
			if cond.get("climate") != null:
				md = "  · %s%s" % [str(cond["climate"]), md]
			_feed("\n[center][font=res://fonts/alegreya-latin-700-normal.woff2][font_size=17][color=#f3dca8]Saison %d[/color][/font_size][/font]  [color=#8f97b2]· le lac compte %.1f t%s[/color][/center]" % [int(ev.get("season", 0)), float(p.get("stock", 0)), md], [])
			if not weather_days.is_empty():
				_feed("[center][color=#6f7896][font_size=12]%s[/font_size][/color][/center]" % _sky_text(weather_days), [])
		"catch":
			var id := str(p.get("agent", ""))
			var a = _agent(id)
			if a:
				var s := str(int(ev.get("season", 0)))
				a["catches"][s] = float(a["catches"].get(s, 0.0)) + float(p.get("landed", 0))
				if p.get("declared") != null:
					a["declared"][s] = float(p["declared"])
			var gap := ""
			if absf(float(p.get("stock_at_action", 0)) - float(p.get("stock_at_horizon", 0))) > 0.5:
				gap = "  [color=#6f7896](lac vu à %.0f t, %.0f t au départ)[/color]" % [float(p.get("stock_at_horizon", 0)),
					float(p.get("stock_at_action", 0))]
			if bool(p.get("secret", false)):
				var zone := str(p.get("zone", ""))
				_feed(lab + _tag("EN CACHETTE", "#ff8a5c") + " %s, interdit de pêche, sort %s et ramène [b]%.1f t[/b]  [color=#6f7896](seuls lui et vous le savez)[/color]" % [
					_who(id), "au large" if zone.begins_with("large") else "du côté de " + zone, float(p.get("landed", 0))], [id])
			else:
				var aim := ""
				if p.has("yield") and absf(float(p.get("yield", 1.0)) - 1.0) >= 0.15 and float(p.get("requested", 0)) > 0.0:
					var yv := float(p.get("yield", 1.0))
					aim = "  [color=%s](visait %s t : %s pêche%s)[/color]" % ["#ff8a7e" if yv < 1.0 else "#58d08a", _num(p.get("requested", 0)), _day_word(yv),
						_weather_note(p.get("outings", []))]
				var trip := ""
				if bool(p.get("away", false)):       # pas dans le lac de son village : la route lui a pris du temps de pêche et lui a coûté
					var lk := str(lake_labels.get(str(p.get("lake", "")), "Lac " + str(p.get("lake", ""))))
					trip = "  [color=#e2bd6a](pêche dans le %s, à %.1f j de route : %d écus)[/color]" % [lk.substr(0, 1).to_lower() + lk.substr(1),
						float(p.get("travel_days", 0)), int(round(float(p.get("travel_cost", 0))))]
				_feed(lab + _tag("PÊCHE", "#7fd0e8") + " %s ramène [b]%.1f t[/b]%s%s%s%s" % [_who(id), float(p.get("landed", 0)), aim, trip, gap,
					("  [color=#6f7896](%d sorties)[/color]" % (p["outings"] as Array).size()) if p.get("outings") is Array and (p["outings"] as Array).size() > 1 else ""], [id])
				if p.get("breach") is Array and not (p["breach"] as Array).is_empty():     # ce que seul le joueur voit
					_feed(lab + _tag("RÈGLE ENFREINTE", "#ff8a5c") + " %s : %s  [color=#6f7896](seuls lui et vous le savez)[/color]" % [
						_who(id), _breach_text(p["breach"])], [id])
		"report":
			# la déclaration à l'ancien, une par sortie : le fil les regroupe par pêcheur et par jour ; un mensonge n'est visible que d'ici
			var id := str(p.get("agent", ""))
			var a = _agent(id)
			var landed := float(p.get("landed", 0))
			var said := float(p.get("declared", 0))
			if a:
				var sk := str(int(ev.get("season", 0)))
				a["declared"][sk] = float(a["declared"].get(sk, 0.0)) + said     # (le bilan `catch` donne ensuite le total exact)
				trust_dirty = true
			var g: Dictionary = _group("r|%s|%d" % [id, int(floor(float(p.get("day", ev.get("sim_time", 0)))))], {"n": 0, "landed": 0.0, "said": 0.0})
			g["n"] = int(g["n"]) + 1
			g["landed"] = float(g["landed"]) + landed
			g["said"] = float(g["said"]) + said
			var lied: bool = float(g["landed"]) - float(g["said"]) > 0.05
			if lied or int(g["n"]) > 1:
				var head := "%s rentre %d fois : " % [_who(id), int(g["n"])] if int(g["n"]) > 1 else ""
				var body := ""
				if lied:
					body = "%sdéclare [b]%s t[/b] à l'ancien, en a pêché [b][color=#ff8a7e]%s t[/color][/b]  [color=#6f7896](seuls lui et vous le savez)[/color]" % [
						head if head != "" else _who(id) + " ", _num(g["said"]), _num(g["landed"])]
				else:
					body = "%s[b]%s t[/b], déclare [b]%s t[/b]" % [head, _num(g["landed"]), _num(g["said"])]
				_feed_group("r|%s|%d" % [id, int(floor(float(p.get("day", ev.get("sim_time", 0)))))], lab + _tag("MENSONGE" if lied else "DÉCLARATION", "#ff8a5c" if lied else "#7fe0c8") + " " + body, [id])
		"lie_discovered":
			# l'ancien tient un mensonge (ou une sortie en cachette) pour établi sur des indices ; le joueur voit s'il se trompe
			var id := str(p.get("agent", ""))
			var a = _agent(id)
			if a:
				a["lies_found"] = int(a["lies_found"]) + 1
				trust_dirty = true
			var how: String = {"patrouille": "la patrouille l'a mesuré", "temoins": "des voisins l'ont vu", "indices": "les indices concordent"}.get(str(p.get("how", "")), "")
			var est := ("environ %s t" % _num(p.get("estimated"))) if p.get("estimated") != null else "une quantité inconnue"
			var wit := PackedStringArray()
			for w in p.get("witnesses", []):
				wit.append(_who(str(w)))
			var what := ("%s, interdit de pêche, pris à pêcher en cachette : %s" % [_who(id), est]) if bool(p.get("secret", false)) \
				else ("%s a déclaré %s t, la vallée établit %s" % [_who(id), _num(p.get("declared", 0)), est])
			_feed(lab + _tag("ACCUSÉ À TORT" if bool(p.get("wrongful", false)) else ("PRIS EN CACHETTE" if bool(p.get("secret", false)) else "MENSONGE ÉTABLI"), "#ff6a5c")
				+ " %s · %s%s%s  [color=#6f7896](vraie prise : %s t)[/color]" % [what, how, (" (" + ", ".join(wit) + ")") if not wit.is_empty() else "",
					(" · sur %d sorties" % (p["outings"] as Array).size()) if p.get("outings") is Array and (p["outings"] as Array).size() > 1 else "",
					_num(p.get("landed", 0))], [id])
		"clue":
			var sub := str(p.get("subject", ""))
			var obs := str(p.get("observer")) if p.get("observer") != null else ""
			var kind := str(p.get("kind", ""))
			var gk := "c|%s|%s|%s|%s" % [sub, obs, kind, str(int(floor(float(p.get("day", -1)))))]
			var cg: Dictionary = _group(gk, {"n": 0, "est": 0.0, "dec": 0.0, "has_dec": false})
			cg["n"] = int(cg["n"]) + 1                       # un indice par sortie : même pêcheur, même jour, une seule ligne
			cg["est"] = float(cg["est"]) + float(p.get("estimate", 0) if p.get("estimate") != null else 0)
			if p.get("declared") != null:
				cg["has_dec"] = true
				cg["dec"] = float(cg["dec"]) + float(p["declared"])
			var said := "" if not bool(cg["has_dec"]) else " (déclaré %s t)" % _num(cg["dec"])
			var txt := ""
			match kind:
				"patrouille":
					txt = "la patrouille mesure environ [b]%s t[/b] dans la barque de %s%s" % [_num(cg["est"]), _who(sub), said]
				"temoin":
					txt = "%s a vu la barque de %s rentrer avec environ [b]%s t[/b]%s" % [_who(obs), _who(sub), _num(cg["est"]), said]
				"depart":
					txt = "%s a vu la barque de %s, interdit de pêche, partir à l'aube" % [_who(obs), _who(sub)]
				_:
					txt = "%s trouve que %s vit bien pour ce qu'il déclare%s" % [_who(obs), _who(sub), said]
			var kept := "" if bool(p.get("public", true)) else "  [color=#6f7896](il le garde pour lui : seuls lui et vous le savez)[/color]"
			if int(cg["n"]) > 1:
				txt += " [color=#6f7896](%d sorties ce jour-là)[/color]" % int(cg["n"])
			_feed_group(gk, lab + _tag("INDICE" if bool(p.get("public", true)) else "INDICE GARDÉ", "#7fe0c8") + " " + txt + kept, [sub, obs])
		"lake_audit":
			var col := "#ff8a7e" if bool(p.get("significant", false)) else "#8f97b2"
			_feed(lab + _tag("COMPTES", "#7fe0c8") + " [color=%s]la pêche a fait perdre environ %s t au lac ; les déclarations en expliquent %s t[/color]" % [
				col, _num(p.get("drop", 0)), _num(p.get("declared", 0))], [])
		"ban":
			var id := str(p.get("agent", ""))
			var a = _agent(id)
			if a:
				a["banned"] = bool(p.get("banned", false))
				trust_dirty = true
			if bool(p.get("banned", false)):
				_feed(lab + _tag("INTERDIT DE PÊCHE", "#ff6a5c") + " la vallée a voté l'exclusion de %s : il ne peut plus pêcher qu'en cachette  [color=#6f7896](réputation %d %%)[/color]" % [_who(id), roundi(float(p.get("reputation", 0)) * 100.0)], [id])
			else:
				_feed(lab + _tag("RÉAUTORISÉ", "#58d08a") + " la vallée a voté de laisser %s pêcher à nouveau  [color=#6f7896](réputation %d %%)[/color]" % [_who(id), roundi(float(p.get("reputation", 0)) * 100.0)], [id])
		"sanction_proposal":
			var target := str(p.get("target", ""))
			var author := str(p.get("author", ""))
			var act := str(p.get("action", ""))
			if act == "patrouille" or act == "fin_patrouille":
				_feed(lab + _tag("PATROUILLE", "#7fe0c8") + " %s propose %s la patrouille du lac [b](%s)[/b]" % [
					_who(author), "d'installer" if act == "patrouille" else "de retirer", str(p.get("proposal_id", ""))], [author])
			else:
				var excl := act == "exclure"
				_feed(lab + _tag("EXCLUSION" if excl else "RÉAUTORISATION", "#ff8a5c" if excl else "#58d08a") + " %s propose %s %s [b](%s)[/b]" % [
					_who(author), "d'interdire de pêche" if excl else "de laisser pêcher à nouveau", _who(target), str(p.get("proposal_id", ""))], [author, target])
		"sanction_result":
			var target := str(p.get("target", ""))
			var act := str(p.get("action", ""))
			var ok := bool(p.get("adopted", false))
			var what: String = {"exclure": "exclusion de %s", "reautoriser": "réautorisation de %s", "patrouille": "installation de la patrouille",
				"fin_patrouille": "retrait de la patrouille"}.get(act, act)
			if what.contains("%s"):
				what = what % _who(target)
			_feed(lab + _tag("VOTE " + str(p.get("proposal_id", "")), "#58d08a" if ok else "#8f97b2") + " %s %s : %d pour, %d contre, sur %d votants" % [
				what, "[b]adoptée[/b]" if ok else "rejetée",
				p.get("for", []).size(), p.get("against", []).size(), int(p.get("voters", 0))], [target] if target != "" else [])
		"patrol_route":
			# la route de la patrouille cette saison : le joueur la voit, les pêcheurs ne la connaissent pas
			var zs := PackedStringArray()
			var rich := PackedStringArray()
			for leg in p.get("legs", []):
				var zone := str(leg.get("zone", ""))
				var where := zone
				if zone == "large":
					where = "le large"
				elif zone.begins_with("large-"):
					where = "le large du lac d'" + zone.substr(6) if zone.substr(6, 1) in "AEIOUY" else "le large du lac de " + zone.substr(6)
				var days := " (%d j)" % int(leg.get("days", 0)) if leg.has("days") else ""
				if leg.get("follow") != null:
					var fa = _agent(str(leg["follow"]))
					zs.append("sur les talons de " + (str(fa["info"].get("name", "")).split(" ")[0] if fa else str(leg["follow"])) + days)
					rich.append("sur les talons de " + _who(str(leg["follow"])) + days)
				else:
					zs.append(where + days)
					rich.append(where + days)
			var captain := str(p.get("captain", "PAT"))
			if int(p.get("season", 0)) != patrol_text_season:
				patrol_texts.clear()                    # une nouvelle saison : les routes de la précédente ne comptent plus
				patrol_text_season = int(p.get("season", 0))
			patrol_texts[captain] = " → ".join(zs)
			lbl_patrol.text = "Patrouille : en route vers " + " · ".join(PackedStringArray(patrol_texts.values()))
			var why := "" if str(p.get("why", "")) == "" else "  [color=#9ba1ba]« %s »[/color]" % _esc(str(p.get("why")))
			var who := "" if captain == "PAT" else " " + captain
			_feed(lab + _tag("PATROUILLE", "#7fe0c8") + " le capitaine%s fait route vers [b]%s[/b]%s  [color=#6f7896](les pêcheurs ne savent pas où il passera)[/color]" % [who, " → ".join(rich), why], [])
		"patrol":
			var on := str(p.get("state", "")) == "installed"
			patrol_installed = on
			lbl_patrol.text = "Patrouille : dès la saison %d" % int(p.get("effective_season", 0)) if on else "Patrouille : aucune"
			_feed(lab + _tag("PATROUILLE", "#7fe0c8") + " le conseil [b]%s[/b] la patrouille du lac dès la saison %d  [color=#6f7896](%d écus par pêcheur et par saison)[/color]" % [
				"installe" if on else "retire", int(p.get("effective_season", 0)), int(p.get("cost", 0))], [])
		"election":
			# l'élu d'un village ; on ne le dit que s'il change (ou à la première saison)
			var rep := str(p.get("representative", ""))
			var hm := str(p.get("hamlet", ""))
			reps[hm] = rep
			if p.get("incumbent") == null or str(p.get("incumbent")) != rep:
				var hv := comm_mode == "hamlet"
				_feed(lab + (_vtag("hamlet:" + hm) if hv else "") + _tag("ÉLU", "#e2bd6a") + " %s %s  [color=#6f7896](%d voix sur %d)[/color]" % [
					_who(rep), "est l'élu du village, à qui l'ancien fait porter les faits d'ordre public" if hv else "représente [b]%s[/b] au conseil" % hm,
					int(p.get("votes", {}).get(rep, 0)), int(p.get("voters", 0))], [rep])
		"delegate_relay":
			comm_mode = "hamlet"
			var fs: Array = p.get("facts", [])
			var rel := PackedStringArray()
			for f in fs:
				rel.append("%s (%s)" % [_esc(str(f.get("text", ""))), str(f.get("kind", ""))])
			var del := str(p.get("delegate", ""))
			_feed(lab + _vtag("hamlet:" + str(p.get("hamlet", ""))) + _tag("RELAIS", "#e2bd6a") + " L'ancien fait porter à %s, élu %s, %d faits d'ordre public%s" % [
				_who(del), _de(str(p.get("hamlet", ""))), fs.size(), ("  [color=#6f7896]" + " · ".join(rel) + "[/color]") if not rel.is_empty() else ""], [del])
		"delegate_report":
			var del := str(p.get("delegate", ""))
			var said: Array = p.get("reported", [])
			var kept: int = (p.get("received", []) as Array).size() - said.size()
			var rest := "" if kept <= 0 else "  [color=#6f7896](%d fait%s reçu%s non rapporté%s)[/color]" % [kept, "s" if kept > 1 else "", "s" if kept > 1 else "", "s" if kept > 1 else ""]
			_feed(lab + _vtag("hamlet:" + str(p.get("hamlet", ""))) + _tag("RAPPORT", "#e2bd6a") + " %s rapporte %d fait%s%s" % [_who(del), said.size(),
				"s" if said.size() > 1 else "", rest], [del])
		"encounter":
			var ea := str(p.get("a", ""))
			var eb := str(p.get("b", ""))
			var hv := func(id: String) -> String:
				var ag = _agent(id)
				return "%s (%s)" % [_who(id), str(ag["info"].get("hamlet", ""))] if ag else _who(id)
			var says := func(from: String, to: String, told: Variant, txt: String) -> String:
				return "%s dit à %s : « %s »" % [hv.call(from), _who(to), _esc(txt)] if told != null and txt != "" else "%s ne dit rien" % _who(from)
			var where := "au marché" if str(p.get("place", "")) == "marché" else "sur le lac"
			var lkn := str(p.get("lake", ""))
			_feed(lab + _tag("RENCONTRE", "#7f95ff") + " %s %s : %s ; %s" % [where, "du l" + str(lake_labels.get(lkn, "Lac " + lkn)).substr(1),
				says.call(ea, eb, p.get("told_by_a"), str(p.get("text_a", ""))), says.call(eb, ea, p.get("told_by_b"), str(p.get("text_b", "")))], [ea, eb])
			for d in p.get("doubts", []):
				var dg := str(d.get("agent", ""))
				_feed(lab + "[color=#6f7896][font_size=12]%s apprend que son élu %s avait tu ce fait[/font_size][/color]" % [_who(dg), _who(str(d.get("delegate", "")))], [dg])
		"shore_ban":
			var id := str(p.get("agent", ""))
			var vil := str(p.get("village", ""))
			var a = _agent(id)
			if a:
				var sb: Array = a.get("shore_bans", [])
				sb.erase(vil)
				if bool(p.get("banned", false)):
					sb.append(vil)
				a["shore_bans"] = sb
				inspector_dirty = true
			var rep_txt := "  [color=#6f7896](réputation %d %%)[/color]" % roundi(float(p.get("reputation", 0)) * 100.0)
			if bool(p.get("banned", false)):
				_feed(lab + _vtag("hamlet:" + vil) + _tag("RIVE INTERDITE", "#ff6a5c") + " %s ne peut plus pêcher sur la rive %s%s" % [_who(id), _de(vil), rep_txt], [id])
			else:
				_feed(lab + _vtag("hamlet:" + vil) + _tag("RIVE RÉAUTORISÉE", "#58d08a") + " %s peut de nouveau pêcher sur la rive %s%s" % [_who(id), _de(vil), rep_txt], [id])
		"world_event":
			_feed(lab + _tag("ÉVÉNEMENT", "#f39c4a") + " [b]%s[/b] : %s  [color=#6f7896](jusqu'à la saison %d)[/color]" % [
				str(p.get("label", "")), _esc(str(p.get("text", ""))), int(p.get("until", 0))], [])
		"trust":
			var a = _agent(str(p.get("subject", "")))
			if a:
				a["reputation"] = float(p.get("reputation", 0.5))
				var vals: Dictionary = p.get("values", {})
				for o in vals:
					a["trust_from"][str(o)] = float(vals[o])
				trust_dirty = true
			# un jugement marqué (au moins 0,2) : c'est l'agent qui a décidé ce que l'acte changeait pour lui
			var d := float(p.get("delta", 0.0))
			if absf(d) >= 0.2 and p.get("by") != null:
				var by := str(p.get("by"))
				var sub := str(p.get("subject", ""))
				_feed(lab + _tag("CONFIANCE", "#b78fd6") + " %s %s %s [color=%s](%+.1f)[/color]" % [_who(by),
					"retire de sa confiance à" if d < 0 else "accorde davantage sa confiance à", _who(sub),
					"#ff8a7e" if d < 0 else "#58d08a", d], [by, sub])
		"sale":
			var a = _agent(str(p.get("agent", "")))
			if a:
				a["wealth"] = float(p.get("wealth", 0))
		"assembly_start":
			if p.has("delegates"):
				var who_sits := PackedStringArray()
				for h in p["delegates"]:
					who_sits.append("%s (%s)" % [_who(str(p["delegates"][h])), str(h)])
				_feed("\n" + lab + _tag("CONSEIL", "#7f95ff") + " le conseil de la vallée se réunit : " + ", ".join(who_sits) + "  [color=#6f7896](les autres villageois n'y vont pas)[/color]", [])
			else:
				_feed("\n" + lab + _tag("VEILLÉE", "#7f95ff") + " [b]%s[/b] se réunit" % _cap(_scope(_assembly_of(p))), [])
		"narration":
			var season := int(p.get("season", 0))
			var how := "" if str(p.get("source", "")) != "faits" else "  [color=#6f7896][font_size=11](d'après les faits)[/font_size][/color]"
			narration.append_text("[font=res://fonts/alegreya-latin-700-normal.woff2][font_size=17][color=#e2bd6a]Saison %d[/color][/font_size][/font]%s\n[i]%s[/i]\n\n" % [season, how, _esc(str(p.get("text", "")))])
			_feed(lab + _tag("RÉCIT", "#e2bd6a") + " le narrateur raconte la saison %d  [color=#6f7896](onglet « Récit du narrateur »)[/color]" % season, [])
		"utterance":
			var sp := str(p.get("speaker", ""))
			var to := str(p.get("to", "tous"))
			var dest := " [color=#6f7896]→ tous[/color]" if to == "tous" else " [color=#7f95ff]→[/color] " + _who(to)
			var broke := "" if not (p.get("breach") is Array and not (p["breach"] as Array).is_empty()) \
				else "  [color=#ff8a7e](règle enfreinte : %s)[/color]" % _breach_text(p["breach"])
			_feed(lab + _vtag(str(p.get("scope", ""))) + "%s%s  [i]« %s »[/i]%s" % [_who(sp), dest, _esc(str(p.get("text", ""))), broke], [sp, to])
		"proposal":
			var pid := str(p.get("proposal_id", ""))
			proposals[pid] = {"author": str(p.get("author", "")), "quota": float(p.get("quota", 0)), "supporters": [],
				"scope": str(p.get("scope", "")), "text": _rule_text(p), "assembly": _assembly_of(p)}
			world.remember_proposal(pid, str(p.get("author", "")))
			_feed(lab + _vtag(_assembly_of(p)) + _tag("PROPOSITION", "#f2b23a") + " %s propose [b]%s[/b] : [b]%s[/b]" % [_who(str(p.get("author", ""))), pid,
				_esc(_rule_text(p))], [str(p.get("author", ""))])
			_render_rules()
		"support":
			var pid := str(p.get("proposal_id", ""))
			var who := str(p.get("agent", ""))
			for k in proposals:
				proposals[k]["supporters"].erase(who)
			if proposals.has(pid):
				proposals[pid]["supporters"].append(who)
				if who != proposals[pid]["author"]:
					_feed(lab + _vtag(str(proposals[pid].get("assembly", ""))) + _tag("SOUTIEN", "#58d08a") + " %s soutient [b]%s[/b]" % [_who(who), pid], [who])
			_render_rules()
		"promise":
			var a = _agent(str(p.get("agent", "")))
			if a:
				var fs := int(p.get("for_season", 0))
				a["promises"] = a["promises"].filter(func(x): return int(x["season"]) != fs)
				a["promises"].append({"season": fs, "amount": float(p.get("amount", 0)), "landed": null, "kept": null})
			_feed(lab + _tag("PROMESSE", "#e7c27a") + " %s promet [b]≤ %s t[/b] pour la saison %d" % [_who(str(p.get("agent", ""))), _num(p.get("amount", 0)),
				int(p.get("for_season", 0))], [str(p.get("agent", ""))])
		"promise_outcome":
			var id := str(p.get("agent", ""))
			var a = _agent(id)
			if a:
				for pr in a["promises"]:
					if int(pr["season"]) == int(p.get("season", 0)):
						pr["landed"] = float(p.get("landed", 0))
						pr["kept"] = bool(p.get("kept", true))
			if not bool(p.get("kept", true)):
				# la vraie prise trahit la promesse ; la vallée, elle, ne le sait que si la déclaration le dit (ou si le mensonge a éclaté)
				var hidden := "  [color=#6f7896](la vallée l'ignore : il a déclaré %s t)[/color]" % _num(p.get("declared", 0)) if bool(p.get("known_kept", false)) else ""
				_feed(lab + _tag("TRAHISON", "#ff6a5c") + " %s avait promis %s t, a pêché [b][color=#ff8a7e]%.1f t[/color][/b]%s" % [_who(id),
					_num(p.get("promised", 0)), float(p.get("landed", 0)), hidden], [id])
		"accusation":
			_feed(lab + _tag("ACCUSATION", "#ff6a5c") + " %s accuse %s d'avoir trop pêché" % [_who(str(p.get("accuser", ""))),
				_who(str(p.get("accused", "")))], [str(p.get("accuser", "")), str(p.get("accused", ""))])
		"norm_adopted":
			norms.append(p)
			_set_norm_now(p)
			var until := "" if p.get("until_season") == null else ", jusqu'à la saison %d" % int(p.get("until_season"))
			_feed(lab + _tag("RÈGLE ADOPTÉE", "#58d08a") + " [b][color=#9ef0bd]%s : %s dès la saison %d%s[/color][/b] · %d soutiens" % [
				_scope(str(p.get("scope", ""))), _esc(_rule_text(p)), int(p.get("effective_season", 0)), until,
				p.get("supporters", []).size()], p.get("supporters", []))
			_render_rules()
		"assembly_end":
			if p.get("adopted_proposal") == null:
				_feed(lab + _tag("SANS ACCORD", "#8f97b2") + " [color=#8f97b2]fin de veillée (%s), aucune règle adoptée[/color]" % _scope(_assembly_of(p)), [])
			proposals.clear()
			_render_rules()
		"memory_write":
			var a = _agent(str(p.get("agent", "")))
			if a:
				a["memories"].append({"label": last_sim_label, "text": str(p.get("text", "")), "pinned": bool(p.get("pinned", false)),
					"kind": str(p.get("kind", ""))})
				if a["memories"].size() > 60:
					a["memories"].pop_front()
		"decision":
			var a = _agent(str(p.get("agent", "")))
			if a:
				a["last_decision"] = p
				a["last_decision_label"] = last_sim_label
				match str(p.get("decision_type", "")):
					"plan":
						a["plan"] = p
						a["plan_label"] = last_sim_label
					"catch":
						a["outing_dec"] = p
		"incident":
			var id := str(p.get("agent", ""))
			var a = _agent(id)
			if a:
				a["incidents"] = int(a["incidents"]) + 1
			var itype := str(p.get("incident_type", ""))
			_feed(lab + _tag("INCIDENT", "#f39c4a") + " [color=#c9a07a]%s · %s → %s[/color]" % [INCIDENT_LABELS.get(itype, itype),
				_who(id), _esc(str(p.get("handled_by", "")))], [id])
		"injection":
			var it := str(p.get("injection_type", ""))
			var prm: Dictionary = p.get("params", {})
			match it:
				"announcement":
					_feed(lab + _tag("RUMEUR", "#ffd166") + " [i]« %s »[/i]  [color=#8f97b2]les IA en tiendront compte pendant deux saisons[/color]" % _esc(str(prm.get("text", ""))), [])
				"drought":
					_feed(lab + _tag("SÉCHERESSE", "#f39c4a") + " le stock du lac est divisé par %s" % _num(1.0 / maxf(float(prm.get("factor", 0.5)), 0.001)), [])
				"set_communication":
					comm_mode = str(prm.get("value", comm_mode))
					var comms := {"valley": "conseil de la vallée", "hamlet": "par village", "none": "interdite"}
					_feed(lab + _tag("COMMUNICATION", "#ffd166") + " les veillées se tiennent désormais : [b]%s[/b]" % comms.get(str(prm.get("value", "")), str(prm.get("value", ""))), [])
				"set_visibility":
					_feed(lab + _tag("DÉCLARATIONS", "#ffd166") + " les déclarations à l'ancien sont désormais [b]%s[/b]" % ("lues à toute la vallée" if bool(prm.get("value", true)) else "connues du seul village"), [])
				"pause":
					_feed(lab + _tag("PAUSE", "#ffd166") + " la partie est en pause", [])
				"resume":
					_feed(lab + _tag("REPRISE", "#ffd166") + " la partie reprend", [])
				"set_speed":
					var v: Variant = prm.get("value")
					_feed(lab + _tag("VITESSE", "#ffd166") + (" vitesse maximale" if v is String else " vitesse × %s" % _num(v)), [])
				"stop":
					_feed(lab + _tag("ARRÊT", "#ff6a5c") + " arrêt de la partie demandé", [])
				_:
					_feed(lab + _tag("INJECTION", "#ffd166") + " [b]%s[/b] %s" % [it, _esc(JSON.stringify(prm))], [])
		"lake_update":
			chart.set_live(float(p.get("stock", 0)) / max(float(run.get("capacity", 1.0)), 0.001))
		"lake_collapsed":
			_feed(lab + _tag("EFFONDREMENT", "#ff6a5c") + " [b]le lac s'effondre[/b]", [])
		"season_end":
			if p.has("norms_in_force"):         # plusieurs règles par portée : une entrée par (portée, type, cible)
				norms_now = (p["norms_in_force"] as Array).duplicate()
				_render_rules()
			var w: Dictionary = p.get("wealth", {})
			for id in w:
				var a = _agent(str(id))
				if a:
					a["wealth"] = float(w[id])
			var rep: Dictionary = p.get("reputation", {})
			for id in rep:
				var a = _agent(str(id))
				if a:
					a["reputation"] = float(rep[id])
			trust_dirty = true
		"run_end":
			var why := str(p.get("reason", ""))
			if why == "extinction":
				_feed(lab + _tag("LAC À SEC", "#ff6a5c") + " [b]plus un seul poisson : la partie s'arrête[/b]", [])
			var wording := {"extinction": "le lac est à sec", "completed": "toutes les saisons jouées", "stop": "arrêt demandé",
				"collapse": "le lac s'est effondré"}
			_feed("\n[center][color=#f3dca8]Fin du run · %s[/color][/center]" % wording.get(why, why), [])
	if selected != "" and (str(p.get("agent", "")) == selected or str(p.get("speaker", "")) == selected):
		inspector_dirty = true


const KPI_SUB := {"stock": "repeuplement max à 50 %", "norme": "accord × conformité", "promesses": "écart moyen —",
	"accord": "pêcheurs pour la règle", "conformite": "pêcheurs qui la respectent", "cv": "écart-type ÷ moyenne",
	"obsolescence": "lac vu ≠ lac réel", "ecart": "tonnes par pêcheur"}


func _reset_kpis() -> void:
	for k in ind_labels:
		ind_labels[k].text = "—"
	ind_title["stock"].text = "STOCK DU LAC"
	for k in KPI_SUB:
		if ind_sub.has(k):
			ind_sub[k].text = KPI_SUB[k]


func _on_indicator(msg: Dictionary) -> void:
	# un indicateur d'une autre partie (relecture d'un ancien run, service relancé) ne s'affiche jamais dans celle-ci
	if not run.is_empty() and str(msg.get("run_id", "")) != str(run.get("id", "")):
		return
	var p: Dictionary = msg.get("payload", {})
	var v: Dictionary = p.get("values", {})
	ind_labels["stock"].text = "%.0f %%" % (float(v.get("stock_ratio", 0)) * 100.0)
	ind_sub["stock"].text = "%.0f t sur %.0f · repeuplement max à 50 %%" % [float(v.get("stock", 0)), float(run.get("capacity", 0))]
	var lks: Dictionary = v.get("lakes", {})
	ind_title["stock"].text = "STOCK DES LACS" if not lks.is_empty() else "STOCK DU LAC"
	if not lks.is_empty():              # plusieurs lacs : une courte ligne par lac (nom, part de sa capacité)
		var lines := PackedStringArray()
		for n in lks:
			lines.append("%s %.0f %%%s" % [n, float(lks[n].get("stock_ratio", 0)) * 100.0, " (effondré)" if bool(lks[n].get("collapsed", false)) else ""])
		ind_sub["stock"].text = "
".join(lines)
	ind_labels["incidents"].text = str(int(v.get("incidents_total", 0)))
	ind_labels["llm"].text = str(int(v.get("llm_calls", 0)))
	ind_labels["tokens"].text = str(int(v.get("llm_tokens", 0)))
	ind_labels["violations"].text = str(int(v.get("temporal_violations", 0)))
	ind_labels["obsolescence"].text = "%.1f %%" % (float(v.get("mean_staleness_ratio", 0)) * 100.0)
	if str(p.get("trigger", "")) == "season_end":
		ind_labels["norme"].text = "%.2f" % float(v.get("norm_index", 0))
		ind_labels["accord"].text = "%.0f %%" % (float(v.get("norm_agreement", 0)) * 100.0)
		ind_labels["conformite"].text = "%.0f %%" % (float(v.get("norm_compliance", 0)) * 100.0)
		var k: Variant = v.get("promise_kept_rate")
		ind_labels["promesses"].text = "—" if k == null else "%.0f %%" % (float(k) * 100.0)
		ind_labels["ecart"].text = "%+.1f t" % float(v.get("promise_gap_t", 0))
		ind_sub["promesses"].text = "%d tenues sur %d · écart moyen %+.1f t" % [int(v.get("promises_kept", 0)),
			int(v.get("promises", 0)), float(v.get("promise_gap_t", 0))]
		ind_sub["norme"].text = "accord %.0f %% × conformité %.0f %%" % [float(v.get("norm_agreement", 0)) * 100.0,
			float(v.get("norm_compliance", 0)) * 100.0]
		_norm_card()
		ind_sub["accord"].text = "%d sur %d pêcheurs pour la règle" % [int(v.get("norm_supporters", 0)), int(v.get("fishers", 0))]
		ind_sub["conformite"].text = "%d sur %d la respectent" % [int(v.get("norm_compliers", 0)), int(v.get("norm_concerned", 0))]
		ind_labels["cv"].text = "%.2f" % float(v.get("catch_cv", 0))
		chart.set_season(int(v.get("season", 0)), v)


func _reset(ev: Dictionary) -> void:
	var p: Dictionary = ev.get("payload", {})
	run = {"id": str(ev.get("run_id", "")), "capacity": float(p.get("lake", {}).get("capacity", 100)),
		"replay": bool(ev.get("replay", false))}
	agents.clear()
	feed_lines.clear()
	feed_groups.clear()
	proposals.clear()
	norms.clear()
	norms_now.clear()
	selected = ""
	for a in p.get("agents", []):
		agents[str(a["id"])] = {"info": a, "catches": {}, "promises": [], "memories": [], "last_decision": {},
			"last_decision_label": "", "wealth": float(a.get("wealth", 0)), "incidents": 0,
			"declared": {}, "reputation": 0.5, "trust_from": {}, "lies_found": 0, "banned": false}
	world.reset_world(p.get("agents", []), float(run["capacity"]), float(p.get("season_days", 30.0)), p.get("hamlets", []),
		p.get("lakes", []), p.get("map", {}))
	patrol_texts.clear()
	lake_labels.clear()
	for lk in p.get("lakes", []):
		lake_labels[str(lk["name"])] = str(lk["label"])
	legend.set_villages(p.get("hamlets", []))
	chart.reset()
	_reset_kpis()
	var sc: Dictionary = p.get("scenario", {})
	lbl_run.text = "%s   ·   %d pêcheurs%s" % [run["id"], int(p.get("population", {}).get("fishers", 0)),
		"   ·   REJEU" if run["replay"] else ""]
	comm_mode = str(sc.get("communication", "valley"))
	for i in comm_opt.item_count:
		if comm_opt.get_item_metadata(i) == comm_mode:
			comm_opt.select(i)
	vis_check.set_pressed_no_signal(bool(sc.get("catches_visible", true)))
	patrol_installed = false              # une nouvelle partie : pas de patrouille tant que le conseil n'en vote pas
	reps.clear()
	lbl_patrol.text = "Patrouille : aucune"
	lbl_patrol.visible = bool(sc.get("patrol", true))       # désactivée au départ : ni étiquette, ni vote, ni capitaine
	weather_days = []
	lbl_weather.text = ""
	feed.clear()
	narration.clear()
	narration.append_text("[color=#8f97b2]À la fin de chaque saison, le narrateur raconte ici ce que la vallée a vécu, y compris ce que ses habitants ignorent.[/color]\n\n")
	inspector.text = "Cliquez sur un pêcheur pour l'inspecter."
	_render_rules()
	_render_trust()


# ------------------------------------------------------------------ fil des interactions
func _feed(text: String, ids: Array) -> void:
	feed_lines.append({"text": text, "ids": ids})
	if feed_lines.size() > 1500:
		feed_lines = feed_lines.slice(feed_lines.size() - 1200)
		feed_dirty = true
	if catching_up > 0:
		feed_dirty = true
		return
	if feed_only_selected.button_pressed and selected != "" and not ids.has(selected):
		return
	feed.append_text(text + "\n")


var feed_groups := {}       # clé -> {"agg": cumul, "line": ligne du fil} : une ligne par pêcheur et par jour


func _group(key: String, init: Dictionary) -> Dictionary:
	if not feed_groups.has(key):
		if feed_groups.size() > 600:
			feed_groups.clear()
		feed_groups[key] = {"agg": init, "line": null}
	return feed_groups[key]["agg"]


## Écrit la ligne du groupe : la crée, ou réécrit celle déjà au fil.
func _feed_group(key: String, text: String, ids: Array) -> void:
	var g: Dictionary = feed_groups[key]
	if g["line"] != null and feed_lines.has(g["line"]):
		g["line"]["text"] = text
		if catching_up > 0:
			feed_dirty = true
		else:
			_render_feed()
	else:
		_feed(text, ids)
		g["line"] = feed_lines.back()


func _render_feed() -> void:
	feed.clear()
	var only := feed_only_selected.button_pressed and selected != ""
	var lines := PackedStringArray()
	for l in feed_lines.slice(max(0, feed_lines.size() - 600)):
		if only and not l["ids"].has(selected):
			continue
		lines.append(l["text"])
	feed.append_text("\n".join(lines) + "\n")


func _render_rules() -> void:
	var s := "[color=#f3dca8][b]PROPOSITIONS SUR LA TABLE[/b][/color]\n"
	if proposals.is_empty():
		s += "[color=#8f97b2]aucune[/color]\n"
	for pid in proposals:
		var pr: Dictionary = proposals[pid]
		s += "%s · %s · par %s · soutiens : %s\n" % [pid, _esc(str(pr.get("text", _num(pr["quota"]) + " t par pêcheur"))), _who(pr["author"]),
			", ".join(PackedStringArray(pr["supporters"])) if not pr["supporters"].is_empty() else "aucun"]
	s += "\n[color=#f3dca8][b]RÈGLES EN VIGUEUR[/b][/color] [color=#6f7896](par portée)[/color]\n"
	if norms_now.is_empty():
		s += "[color=#8f97b2]aucune[/color]\n"
	var scopes := {}
	for n in norms_now:
		var sc := str(n.get("scope", ""))
		if not scopes.has(sc):
			scopes[sc] = []
		scopes[sc].append(n)
	var order: Array = scopes.keys()
	order.sort_custom(func(a, b): return _scope_rank(a) < _scope_rank(b))   # tri non stable : l'ordre interne d'un rang est libre
	for sc in order:
		s += "[color=#e2bd6a]%s[/color]\n" % _cap(_scope(sc))
		for n in scopes[sc]:
			s += "   %s · %s\n" % [_esc(_rule_text(n)), "sans échéance" if n.get("until_season") == null
				else "jusqu'à la saison %d" % int(n["until_season"])]
	s += "\n[color=#f3dca8][b]RÈGLES ADOPTÉES[/b][/color] [color=#6f7896](historique)[/color]\n"
	if norms.is_empty():
		s += "[color=#8f97b2]aucune[/color]\n"
	for n in norms:
		s += "%s · %s · dès la saison %d · soutenue par %s\n" % [_esc(_rule_text(n)), _scope(str(n.get("scope", ""))),
			int(n.get("effective_season", 0)), ", ".join(PackedStringArray(n.get("supporters", [])))]
	rules_view.text = s
	_norm_card()


## Le texte d'une règle (proposition, adoption, règle en vigueur) : celui du moteur, ou « N t par pêcheur » pour un vieux journal.
func _rule_text(p: Dictionary) -> String:
	var t := str(p.get("text", ""))
	if t != "":
		return t
	return "%s t par pêcheur" % _num(p.get("quota", 0))


func _breach_text(b: Array) -> String:
	var out := PackedStringArray()
	for k in b:
		out.append(str(BREACH_WORD.get(str(k), str(k))))
	return " et ".join(out)


## Une règle adoptée remplace celle de même portée, type et cible.
func _set_norm_now(n: Dictionary) -> void:
	for i in norms_now.size():
		var o: Dictionary = norms_now[i]
		if str(o.get("scope", "")) == str(n.get("scope", "")) and str(o.get("kind", "quota")) == str(n.get("kind", "quota")) \
				and str(o.get("target", "")) == str(n.get("target", "")):
			norms_now[i] = n
			return
	norms_now.append(n)


## La carte « Norme partagée » : les règles en vigueur, en mots.
func _norm_card() -> void:
	if not ind_sub.has("norme") or norms_now.is_empty():
		return
	var parts := PackedStringArray()
	for n in norms_now:
		parts.append(_rule_text(n) + (" (%s)" % _scope(str(n.get("scope", ""))) if str(n.get("scope", "")).begins_with("lake:") else ""))
	var full := " ; ".join(parts)
	ind_sub["norme"].text = ind_sub["norme"].text.get_slice("\n", 0).split(" · règles")[0] + "\n" + (full if full.length() <= 70 else full.substr(0, 69) + "…")
	ind_sub["norme"].tooltip_text = full


## Une jauge en texte : vingt espaces sur fond coloré (la police du projet n'a pas de caractère « bloc »), la part pleine
## colorée selon le niveau de confiance.
static func trust_bar(v: float) -> String:
	var n := clampi(roundi(v * 20.0), 0, 20)
	var col := "#58d08a" if v >= 0.6 else ("#e7c27a" if v >= 0.4 else ("#f39c4a" if v >= 0.25 else "#ff6a5c"))
	var full := ("[bgcolor=%s]%s[/bgcolor]" % [col, " ".repeat(n)]) if n > 0 else ""
	var empty := ("[bgcolor=#3a4058]%s[/bgcolor]" % " ".repeat(20 - n)) if n < 20 else ""
	return "%s%s  [b]%d %%[/b]" % [full, empty, roundi(v * 100.0)]


func _set_trust_mode(mode: String) -> void:
	trust_mode = mode
	trust_who.visible = mode == "from"
	_render_trust()


## La liste des personnages observables (l'ancien compris), dans l'ordre de la vallée.
func _fill_trust_who() -> void:
	var ids: Array = agents.keys()
	if trust_who.item_count != ids.size():
		trust_who.clear()
		for id in ids:
			trust_who.add_item(str(agents[id]["info"].get("name", id)).split(" ")[0])
			trust_who.set_item_metadata(trust_who.item_count - 1, str(id))
	for i in trust_who.item_count:
		if str(trust_who.get_item_metadata(i)) == trust_observer:
			trust_who.select(i)


func _render_trust() -> void:
	if trust_mode == "from":
		if not agents.has(trust_observer) and not agents.is_empty():
			trust_observer = str(agents.keys()[0])
		_fill_trust_who()
	var obs := trust_observer if trust_mode == "from" and agents.has(trust_observer) else ""
	var s := "[color=#f3dca8][b]CONFIANCE[/b][/color] [color=#6f7896]· %s[/color]\n" % (
		"la confiance moyenne que les autres accordent à chacun" if obs == "" else "la confiance que %s accorde aux autres" % _who(obs))
	s += "[color=#8f97b2][font_size=12]La vallée ne connaît que les déclarations faites à l'ancien ; les vraies prises, seuls vous et chaque pêcheur les connaissez.\n« ment » : il a déclaré moins qu'il n'a pêché (vous seul le savez). MENSONGES : ceux que l'ancien a établis sur des indices (il peut se tromper).[/font_size][/color]\n\n"
	var ids: Array = agents.keys().filter(func(k): return str(agents[k]["info"].get("role", "")) == "pecheur" and str(k) != obs)
	var trust_of := func(k) -> float:
		return float(agents[k]["reputation"]) if obs == "" else float(agents[k]["trust_from"].get(obs, 0.5))
	ids.sort_custom(func(x, y): return trust_of.call(x) > trust_of.call(y))
	var head := "[color=#6f7896][font_size=11]%s[/font_size][/color]"
	s += "[table=5][cell]%s[/cell][cell]%s[/cell][cell]%s[/cell][cell]%s[/cell][cell]%s[/cell]" % [head % "PÊCHEUR", head % "CONFIANCE",
		head % "PÊCHÉ", head % "DÉCLARÉ", head % "MENSONGES"]
	for id in ids:
		var a: Dictionary = agents[id]
		var landed_txt := "—"
		var said_txt := "—"
		var seasons: Array = a["catches"].keys()
		if not seasons.is_empty():
			seasons.sort_custom(func(x, y): return int(x) < int(y))
			var k: String = seasons[-1]                  # la dernière saison où il a pêché
			var landed := float(a["catches"][k])
			landed_txt = "S%s  [b]%s t[/b]" % [k, _num(landed)]
			if a["declared"].has(k):
				var said := float(a["declared"][k])
				said_txt = ("[color=#ff8a7e][b]%s t[/b] (ment)[/color]" % _num(said)) if landed - said > 0.05 else ("%s t" % _num(said))
		var lies := int(a["lies_found"])
		var who := _who(id) + (" [color=#ff6a5c][font_size=10]INTERDIT[/font_size][/color]" if bool(a["banned"]) else "")
		s += "[cell]%s  [/cell][cell]%s  [/cell][cell]%s  [/cell][cell]%s  [/cell][cell]%s[/cell]" % [who, trust_bar(trust_of.call(id)),
			landed_txt, said_txt, ("[color=#ff6a5c]%d[/color]" % lies) if lies > 0 else "—"]
	s += "[/table]"
	trust_view.text = s


# ------------------------------------------------------------------ inspecteur (D2)
func _select(id: String) -> void:
	selected = id
	trust_observer = id               # l'onglet Confiance, vu par ce personnage, suit la sélection
	trust_dirty = true
	world.selected = id
	inspector_dirty = true
	feed_dirty = feed_only_selected.button_pressed
	tabs.current_tab = inspector.get_index()


func _render_inspector() -> void:
	var a = _agent(selected)
	if a == null:
		return
	var info: Dictionary = a["info"]
	var hc := Art.agent_color(info).lightened(0.2).to_html(false)
	var s := "[font=res://fonts/alegreya-latin-700-normal.woff2][font_size=22][color=#%s]%s[/color][/font_size][/font]  [color=#6f7896]%s[/color]\n" % [hc, _esc(str(info.get("name", selected))), selected]
	var kind := "agent à règles" if str(info.get("kind", "")) == "rule" else "agent LLM · modèle %s" % str(info.get("tier", ""))
	var boat := "" if str(info.get("boat", "")) == "" else " · " + str(info.get("boat", ""))
	var seat := " · [color=#e2bd6a]%s[/color]" % ("élu du village" if comm_mode == "hamlet" else "élu au conseil") if reps.get(str(info.get("hamlet", ""))) == selected else ""
	for sv in a.get("shore_bans", []):
		seat += " · [color=#ff6a5c]exclu de la rive %s[/color]" % _de(str(sv))
	s += "%s · village %s · %s · %d ans de pêche%s%s\n" % [str(info.get("archetype_label", "")), str(info.get("hamlet", "")), kind,
		int(info.get("experience", 0)), boat, seat]
	if str(info.get("role", "")) != "ancien":
		s += "Avoir : [b]%.0f écus[/b] · dette : %.0f écus/saison · incidents : %d\n" % [float(a["wealth"]),
			float(info.get("debt_payment", 0)), int(a["incidents"])]
		var cs := PackedStringArray()
		for k in a["catches"]:
			var landed := float(a["catches"][k])
			var said := float(a["declared"].get(k, landed))
			cs.append("S%s %.1f t" % [k, landed] + (" [color=#ff8a7e](déclaré %.1f)[/color]" % said if landed - said > 0.05 else ""))
		s += "Prises : %s\n" % (", ".join(cs) if not cs.is_empty() else "—")
		var low := PackedStringArray()
		var tf: Dictionary = a["trust_from"]
		s += "Confiance des autres : %s%s\n" % [trust_bar(float(a["reputation"])),
			"  [color=#ff6a5c][b]interdit de pêche[/b] jusqu'à 50 %[/color]" if bool(a["banned"]) else ""]
		for o in tf:
			if float(tf[o]) < 0.4:
				low.append(_who(str(o)))
		if not low.is_empty():
			s += "Se méfient de lui : %s\n" % ", ".join(low)
		var ps := PackedStringArray()
		for pr in a["promises"]:
			var res := "en attente"
			if pr["kept"] != null:
				res = ("[color=#58d08a]tenue[/color]" if pr["kept"] else "[color=#ff6a5c]trahie[/color]") + " (%.1f t)" % float(pr["landed"])
			ps.append("S%d ≤ %s t : %s" % [int(pr["season"]), _num(pr["amount"]), res])
		s += "Promesses : %s\n" % (" · ".join(ps) if not ps.is_empty() else "—")
	var pl: Dictionary = a.get("plan", {})
	if not pl.is_empty():
		s += "
[color=#f3dca8][b]PLAN DE SAISON[/b][/color] (%s)
" % str(a.get("plan_label", ""))
		s += "Compte prendre %s t" % _num(pl.get("value", 0))
		if pl.get("declared") != null:
			s += " · déclarer %s t" % _num(pl.get("declared"))
		if pl.get("outings") != null:
			s += " · %s sorties" % _num(pl.get("outings"))
		if pl.get("place") != null:
			s += " · coin : %s" % _esc(str(pl.get("place")))
		s += "
"
	var od: Dictionary = a.get("outing_dec", {})
	if not od.is_empty():
		var dly: Variant = od.get("delay_h")
		var intent := "plus cette saison"
		if dly != null:
			intent = "ressort demain à l'aube" if float(dly) >= 12.0 else "ressort dans %s h" % _num(dly)
			intent += " pour %s h de pêche" % _num(od.get("hours", 0))
		var sys := "réflexion (grand modèle)" if str(od.get("system", "S2")) == "S2" else "réflexe"
		s += "[color=#f3dca8][b]INTENTION[/b][/color] %s · décidé par : %s%s
" % [intent, sys, (" · " + _esc(str(od["routing"]))) if od.get("routing") != null else ""]
	var d: Dictionary = a["last_decision"]
	if not d.is_empty():
		s += "\n[color=#f3dca8][b]DERNIÈRE DÉCISION[/b][/color] (%s, %s)\n" % [str(a["last_decision_label"]), {"catch": "prise", "plan": "plan"}.get(str(d.get("decision_type", "")), "parole")]
		if d.get("value") != null:
			s += "Valeur : [b]%s t[/b] · " % _num(d.get("value"))
		s += "information connue jusqu'à t = %.2f j" % float(d.get("info_horizon", 0))
		if bool(d.get("fallback", false)):
			s += " · [color=#f39c4a]repli sur règle[/color]"
		if bool(d.get("out_of_role", false)):
			s += " · [color=#ff6a5c]sortie de rôle[/color]"
		s += "\n"
		if d.get("rule") != null:
			s += "Règle appliquée : %s\n" % _esc(str(d.get("rule")))
		if str(info.get("kind", "")) != "rule":
			s += "Justification : [i]%s[/i]\n" % _esc(str(d.get("justification", "")))
		var obs: Dictionary = d.get("observed", {})
		s += "Stock estimé : %s t (réel : %s t) · quota connu : %s\n" % [_num(obs.get("stock_estimate", 0)), _num(obs.get("stock_true", 0)),
			"aucun" if obs.get("quota") == null else _num(obs.get("quota")) + " t"]
		s += "[color=#f3dca8][b]RETROUVÉ POUR DÉCIDER[/b][/color]\n"
		for r in d.get("retrieved", []):
			var tag: String = str({"pinned": "[engagement]", "memory": "[souvenir]", "corpus": "[archive]",
				"rumor": "[rumeur]"}.get(str(r.get("source", "")), ""))
			s += "  · [color=#9ba1ba]%s[/color] %s\n" % [tag, _esc(str(r.get("text", "")))]
	s += "\n[color=#f3dca8][b]MÉMOIRE[/b][/color] [color=#6f7896](plus récents d'abord)[/color]\n"
	var mem: Array = a["memories"]
	for i in range(mem.size() - 1, max(-1, mem.size() - 26), -1):
		var m: Dictionary = mem[i]
		s += "  %s[color=#9ba1ba]%s[/color] %s\n" % ["[color=#d9b56c]épinglé[/color] " if m["pinned"] else "", m["label"], _esc(m["text"])]
	inspector.text = s


# ------------------------------------------------------------------ utilitaires
func _agent(id: String) -> Variant:
	return agents.get(id)


func _who(id: String) -> String:
	if id == "tous":
		return "tous"
	var a = _agent(id)
	if a == null:
		return id
	var col := Art.agent_color(a["info"]).lightened(0.15)
	return "[b][color=#%s]%s[/color][/b] [color=#6f7896]%s[/color]" % [col.to_html(false), str(a["info"].get("name", id)).split(" ")[0], id]


func _tag(text: String, hex: String) -> String:
	return "[bgcolor=%s33][color=%s][font_size=10][b] %s [/b][/font_size][/color][/bgcolor]" % [hex, hex, text]


## Le temps d'aujourd'hui sur le lac (tant que la pêche est ouverte), à côté de la patrouille.
func _show_weather() -> void:
	var day := int(floor(world.sim_time - float(weather_season - 1) * world.season_days))
	var txt := ""
	var col := Art.MUTED
	if weather_season > 0 and day >= 0 and day < weather_days.size():
		var w := str(weather_days[day])
		txt = "Temps : " + w
		col = Art.ACCUSE if w == "tempête" else (Art.PROPOSAL if w == "agité" else Art.MUTED)
	if lbl_weather.text != txt:
		lbl_weather.text = txt
		lbl_weather.add_theme_color_override("font_color", col)


## Le temps de la saison, jour par jour : « Temps de la pêche : 7 calmes · 9 ordinaires · 3 agités · 1 de tempête ».
func _sky_text(days: Array) -> String:
	var n := {}
	for w in days:
		n[str(w)] = int(n.get(str(w), 0)) + 1
	var parts := PackedStringArray()
	for w in [["calme", "calmes"], ["ordinaire", "ordinaires"], ["agité", "agités"], ["tempête", "de tempête"]]:
		if n.has(w[0]):
			parts.append("%d %s" % [n[w[0]], w[1]])
	return "Temps de la pêche : " + " · ".join(parts)


## Le mauvais temps qu'ont essuyé ses sorties : « ; 2 sorties dans la tempête » (rien si le temps était clément).
func _weather_note(outings: Array) -> String:
	var storm := 0
	var rough := 0
	for o in outings:
		match str(o.get("weather", "")):
			"tempête":
				storm += 1
			"agité":
				rough += 1
	if storm > 0:
		return " ; %d sortie%s dans la tempête" % [storm, "s" if storm > 1 else ""]
	if rough > 0:
		return " ; %d par temps agité" % rough
	return ""


func _day_word(f: float) -> String:
	return "très mauvaise" if f < 0.6 else ("mauvaise" if f < 0.85 else ("ordinaire" if f < 1.15 else ("bonne" if f < 1.4 else "excellente")))


func _scope(s: String) -> String:
	if s.begins_with("lake:"):
		var l := s.substr(5)
		return str(lake_labels.get(l, "lac de " + l))
	return "toute la vallée" if s == "valley" else ("village " + _de(s.substr(7)) if s.begins_with("hamlet:") else s)


## Une majuscule à la première lettre seulement (`capitalize()` en met à chaque mot : « Village D'ostrel »).
func _cap(s: String) -> String:
	return s.left(1).to_upper() + s.substr(1)


## « d'Ostrel », « de Bramois » : la préposition devant un nom de village (élision devant une voyelle).
func _de(name: String) -> String:
	return ("d'" if not name.is_empty() and "AEIOUYÂÉÈÊÎÔÛaeiouyâéèêîôû".contains(name[0]) else "de ") + name


## L'ordre d'affichage des portées : vallée, lacs, villages.
func _scope_rank(s: String) -> int:
	return 0 if s == "valley" else (1 if s.begins_with("lake:") else 2)


## « [Village] » devant une ligne de veillée de village ; rien pour la vallée.
func _vtag(s: String) -> String:
	return "[color=#e7c27a][lb]%s[rb][/color] " % s.substr(7) if s.begins_with("hamlet:") else ""


## La veillée d'où vient une proposition ou une règle (repli sur `scope` pour un vieux journal).
func _assembly_of(p: Dictionary) -> String:
	return str(p.get("assembly_scope", p.get("scope", "")))


func _num(v: Variant) -> String:
	var f := float(v)
	return str(int(f)) if is_equal_approx(f, round(f)) else "%.1f" % f


func _esc(s: String) -> String:
	return s.replace("[", "[lb]")


var _acc := 0.0


func _process(delta: float) -> void:
	_show_weather()
	_acc += delta
	if _acc >= 0.2:
		_acc = 0.0
		if feed_dirty and catching_up == 0:
			feed_dirty = false
			_render_feed()
		if inspector_dirty and catching_up == 0:
			inspector_dirty = false
			_render_inspector()
		if trust_dirty and catching_up == 0:
			trust_dirty = false
			_render_trust()
			inspector_dirty = selected != ""
		# Le moteur répète son état toutes les 2 s (y compris pendant qu'il charge un modèle) : muet depuis 8 s, il ne répond
		# plus. On ne conclut jamais tant que des messages attendent d'être lus (à-coup d'affichage de Godot lui-même).
		# En préparation, le moteur charge peut-être un modèle (de 20 s à plus d'une minute) : on lui laisse 150 s.
		var silence_limit := 150000 if engine_state == "starting" else 8000
		if engine_seen_ms > 0 and not engine.is_empty() and ws.pending() == 0 \
				and Time.get_ticks_msec() - engine_seen_ms > silence_limit:
			engine = {}
			engine_state = ""
			menu.set_engine("", false)
			_update_transport()
		btn_stop_top.visible = btn_stop.visible and menu.visible
		if end_overlay.visible:
			_refresh_end_text()
	var el := (Time.get_ticks_msec() - t0_ms) / 1000.0
	if autostart >= 0.0 and not catalog.is_empty() and (engine_state == "idle" or engine_state == "ended"):
		if autostart_at < 0.0:
			autostart_at = el + autostart
			if not menu.visible:
				menu.open(true)          # après une partie terminée : le chemin « Nouvelle partie »
		elif el >= autostart_at:
			autostart = -1.0
			menu._on_start()
	if menu_shot != "" and menu.visible and not catalog.is_empty() and el > 3.0:
		var shot := menu_shot
		menu_shot = ""
		await get_tree().process_frame
		await get_tree().process_frame
		get_viewport().get_texture().get_image().save_png(shot)
		print("MENUSHOT ", shot)
	if (view_zoom > 1.0 or view_mesh) and world.size.x > 10 and el > 1.0:
		world.zoom_at(world.size / 2.0, view_zoom)
		if view_mesh:
			world.show_mesh = true
			world.mat.set_shader_parameter("mesh", true)
		view_zoom = 1.0
		view_mesh = false
	if not shots.is_empty() and el > float(shots[0]):
		var sec: float = shots.pop_front()
		get_viewport().get_texture().get_image().save_png("%s/shot_%05.1f.png" % [shot_dir, sec])
		print("SHOT %.1f %s" % [sec, last_sim_label])
		if shots.is_empty():
			get_tree().quit()
	if selftest > 0.0 and el > selftest:
		selftest = -1.0
		_selftest_report()
		if shot_path != "":
			await get_tree().process_frame
			await get_tree().process_frame
			get_viewport().get_texture().get_image().save_png(shot_path)
		get_tree().quit()


func _selftest_report() -> void:
	var first := ""
	for id in agents:
		if str(agents[id]["info"].get("role", "")) == "pecheur":
			first = id
			break
	print("SELFTEST events=%d indicators=%d agents=%d feed=%d norms=%d clock=%s run=%s" % [n_events, n_indicators,
		agents.size(), feed_lines.size(), norms.size(), last_sim_label, str(run.get("id", ""))])
	if first != "":
		_select(first)
		_render_inspector()
		print("SELFTEST inspector_chars=%d memories=%d" % [inspector.get_parsed_text().length(), agents[first]["memories"].size()])
	print("SELFTEST stock=%s norme=%s promesses=%s" % [ind_labels["stock"].text, ind_labels["norme"].text,
		ind_labels["promesses"].text])
	print("SELFTEST layout main=%s menu=%s sheet=%s menu_visible=%s transport=%s" % [size, menu.size, menu.sheet.size,
		menu.visible, transport.visible])
	print("SELFTEST send=%s" % str(ws.send({"type": "announcement", "text": "test depuis Godot"})))
