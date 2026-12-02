"""Services du batch Kafka : vérifier que `indicators` et `store` tournent, lancer ceux qui manquent, n'arrêter que les siens.

Un service « tourne » quand son groupe de consommateurs Kafka a des membres actifs.
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

GROUPS = {"indicators": "filets-indicators", "store": "filets-store"}


def group_active(bootstrap: str, group: str) -> bool:
    """Le groupe a-t-il au moins un membre actif ? (faux si le groupe est inconnu ou le broker muet)"""
    from confluent_kafka.admin import AdminClient

    try:
        admin = AdminClient({"bootstrap.servers": bootstrap})   # à garder vivant : sinon le futur ne se résout jamais
        fut = admin.describe_consumer_groups([group])[group]
        return bool(fut.result(timeout=10).members)
    except Exception:
        return False


def group_lag(bootstrap: str, group: str, topic: str) -> int | None:
    """Messages de `topic` que le groupe n'a pas encore validés ; None si on ne peut pas le savoir. Lit seulement les
    positions validées (sans `subscribe`, le groupe n'est ni rejoint ni rééquilibré)."""
    from confluent_kafka import Consumer, TopicPartition

    c = Consumer({"bootstrap.servers": bootstrap, "group.id": group, "enable.auto.commit": False})
    try:
        parts = c.list_topics(topic, timeout=10).topics[topic].partitions
        lag = 0
        for tp in c.committed([TopicPartition(topic, p) for p in parts], timeout=10):
            lo, hi = c.get_watermark_offsets(tp, timeout=10)
            lag += hi - (tp.offset if tp.offset >= 0 else lo)
        return lag
    except Exception:
        return None
    finally:
        c.close()


class ServiceKeeper:
    """Lance les services absents ; `stop()` n'arrête que ceux lancés ici (par leur `Popen`, jamais par nom)."""

    def __init__(self, config: str, bootstrap: str, log_dir: Path, cwd: Path, timeout: float = 90.0,
                 active=group_active, popen=subprocess.Popen, sleep=time.sleep, events_topic: str | None = None,
                 lag=group_lag, drain_timeout: float = 120.0):
        self.config, self.bootstrap, self.log_dir, self.cwd = config, bootstrap, Path(log_dir), cwd
        self.timeout, self.active, self.popen, self.sleep = timeout, active, popen, sleep
        self.events_topic, self.lag, self.drain_timeout = events_topic, lag, drain_timeout
        self.procs: dict[str, object] = {}
        self._logs = []

    def start(self) -> list[str]:
        """Lance les services manquants et attend qu'ils aient rejoint leur groupe ; renvoie leurs noms."""
        missing = [n for n, g in GROUPS.items() if not self.active(self.bootstrap, g)]
        self.log_dir.mkdir(parents=True, exist_ok=True)
        for name in missing:
            log = open(self.log_dir / f"service-{name}.log", "ab")
            self._logs.append(log)
            self.procs[name] = self.popen([sys.executable, "-m", f"filets.services.{name}", "--config", self.config],
                                          cwd=self.cwd, stdout=log, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + self.timeout
        waiting = list(missing)
        while waiting:
            waiting = [n for n in waiting if not self.active(self.bootstrap, GROUPS[n])]
            if not waiting:
                break
            dead = [n for n in waiting if self.procs[n].poll() is not None]
            if dead or time.monotonic() > deadline:
                self.stop(drain=False)
                why = "s'est arrêté" if dead else f"n'a pas rejoint son groupe en {self.timeout:.0f} s"
                sys.exit(f"le service {(dead or waiting)[0]} {why} : voir {self.log_dir}/service-{(dead or waiting)[0]}.log")
            self.sleep(1)
        return missing

    def drain(self) -> None:
        """Avant d'arrêter un `store` lancé ici, le laisser archiver tout ce qui est dans Kafka : sous Windows, `terminate`
        coupe net, et ce qu'il n'aurait pas encore lu manquerait dans PostgreSQL jusqu'à son prochain démarrage."""
        p = self.procs.get("store")
        if p is None or p.poll() is not None or not self.events_topic:
            return
        deadline = time.monotonic() + self.drain_timeout
        while time.monotonic() < deadline:
            left = self.lag(self.bootstrap, GROUPS["store"], self.events_topic)
            if not left:                          # 0 : tout est archivé ; None : on ne peut pas le savoir
                return
            self.sleep(1)
        print(f"archivage : {left} événement(s) pas encore dans PostgreSQL ; ils y entreront au prochain lancement de store")

    def stop(self, drain: bool = True) -> None:
        if drain:
            self.drain()
        for p in self.procs.values():
            if p.poll() is None:
                p.terminate()
        for p in self.procs.values():
            try:
                p.wait(timeout=10)
            except Exception:
                p.kill()
        for f in self._logs:
            f.close()
        self.procs.clear()
        self._logs.clear()
