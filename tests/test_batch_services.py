"""Services du batch Kafka : lancer ce qui manque, n'arrêter que ce qu'on a lancé (bouchons, sans Kafka)."""
import pytest

from filets.services.keeper import GROUPS, ServiceKeeper


class FakeProc:
    def __init__(self, cmd, **kw):
        self.cmd, self.alive, self.killed = cmd, True, False

    def poll(self):
        return None if self.alive else 1

    def terminate(self):
        self.alive = False

    def wait(self, timeout=None):
        pass


def make(tmp_path, running, popen_log, **kw):
    """`running` : groupes déjà actifs ; un service lancé par le keeper rejoint son groupe aussitôt."""
    def popen(cmd, **k):
        p = FakeProc(cmd)
        popen_log.append(p)
        running.add(GROUPS[cmd[2].rsplit(".", 1)[1]])
        return p
    return ServiceKeeper("c.yaml", "x:1", tmp_path, tmp_path, active=lambda b, g: g in running,
                         popen=popen, sleep=lambda s: None, **kw)


def test_lance_seulement_ce_qui_manque_et_n_arrete_que_les_siens(tmp_path):
    running, log = {GROUPS["store"]}, []          # `store` lancé à la main par l'utilisateur
    k = make(tmp_path, running, log)
    assert k.start() == ["indicators"]
    assert len(log) == 1 and log[0].cmd[-2:] == ["--config", "c.yaml"]
    k.stop()
    assert not log[0].alive and running >= {GROUPS["store"]}


def test_rien_a_lancer_si_tout_tourne(tmp_path):
    log = []
    k = make(tmp_path, set(GROUPS.values()), log)
    assert k.start() == [] and log == []
    k.stop()


def test_store_lance_ici_archive_tout_avant_d_etre_arrete(tmp_path):
    log, lags = [], [5, 2, 0]                       # ce qu'il reste à archiver, lu seconde après seconde
    k = make(tmp_path, set(), log, events_topic="ev", lag=lambda b, g, t: lags.pop(0))
    k.start()
    store = next(p for p in log if p.cmd[2].endswith("store"))
    k.stop()
    assert lags == [] and not store.alive          # arrêté seulement une fois l'archivage à jour


def test_arret_sans_attendre_si_le_retard_est_inconnu(tmp_path):
    log = []
    k = make(tmp_path, set(), log, events_topic="ev", lag=lambda b, g, t: None)
    k.start()
    k.stop()
    assert all(not p.alive for p in log)


def test_service_qui_ne_rejoint_pas_son_groupe(tmp_path):
    log = []
    k = ServiceKeeper("c.yaml", "x:1", tmp_path, tmp_path, timeout=0, active=lambda b, g: False,
                      popen=lambda cmd, **kw: log.append(FakeProc(cmd)) or log[-1], sleep=lambda s: None)
    with pytest.raises(SystemExit, match="rejoint"):
        k.start()
    assert all(not p.alive for p in log)           # ce qui a été lancé est arrêté avant de sortir
