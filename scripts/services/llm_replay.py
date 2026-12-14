"""Modo replay da triagem: serve respostas reais gravadas em vez de chamar a LLM.

Ativado por LLM_REPLAY_SESSION no .env, com o caminho de uma sessao gravada
pelo pacote "screening simulado" (ex.: screening simulado/runs/20261213T135123Z).
Nesse modo nenhuma chamada a OpenRouter/Gemini e feita: cada artigo recebe a
resposta bruta da rodada escolhida em analysis/replay_selection.json, lida pelo
mesmo parse_criteria_response do modo ao vivo, depois de esperar o total_ms
gravado daquela chamada. Assim todos os participantes veem as mesmas respostas,
com a latencia real observada.

O pacote gravado nao e alterado: o Replayer dele verifica a cadeia de hashes da
rodada e registra cada resposta servida em <sessao>/replay_served.jsonl.

Regras de correspondencia:
- Criterios: cada criterio digitado e ligado ao criterio gravado mais parecido
  do mesmo tipo (data/criterios.csv do pacote), com semelhanca minima de
  LLM_REPLAY_CRITERIA_MIN_SIMILARITY (padrao 0.85). Maiusculas, espacos, ponto
  final e o prefixo "IC1:" da tela sao ignorados; erro de digitacao e ordem
  diferente sao aceitos, e as respostas voltam com os IDs da tela. Quantidade
  diferente ou criterio sem correspondente param a analise com erro: as
  respostas gravadas valem so para aqueles criterios. A correspondencia e a
  semelhanca vao para cada registro do log (e o texto digitado, quando nao e
  identico).
- Artigos: pelo titulo normalizado. Artigo sem gravacao recebe Yes/No sorteado
  em cada criterio, com uma latencia sorteada entre as da rodada, sem chamar a
  LLM. Cada caso vai para <sessao>/replay_unmatched.jsonl (encadeado por hash,
  com o artigo e os criterios) e para o console do servidor, para ser
  classificado de verdade e reportado depois do experimento.
"""
from __future__ import annotations

import csv
import json
import os
import random
import re
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path

from services.normalize import normalize_title
from services.prompt import (
    ANSWER_NO,
    ANSWER_YES,
    EXCLUSION_KEY,
    INCLUSION_KEY,
    expected_criteria_ids,
    is_selected,
    parse_criteria_response,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_VAR = "LLM_REPLAY_SESSION"
# Semelhanca minima (difflib, 0 a 1) entre o criterio digitado e o gravado.
SIMILARITY_ENV_VAR = "LLM_REPLAY_CRITERIA_MIN_SIMILARITY"
DEFAULT_MIN_SIMILARITY = 0.85
_rng = random.SystemRandom()


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class ReplayCriteriaMismatch(RuntimeError):
    pass


def session_dir() -> Path | None:
    raw = os.getenv(ENV_VAR, "").strip().strip('"')
    if not raw:
        return None
    path = Path(raw)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    if not path.is_dir():
        raise RuntimeError(f"{ENV_VAR} aponta para uma pasta que nao existe: {path}")
    return path.resolve()


def _normalize_criterion(text: str) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip().lower()
    # A tela de criterios envia "IC1: <texto>"; o CSV gravado tem so o texto.
    text = re.sub(r"^(?:ic|ec)\d+\s*:\s*", "", text)
    return text.rstrip(" .;")


def _package_root(session: Path) -> Path:
    # <pacote>/runs/<sessao>
    return session.parent.parent


def _load_replayer_class(session: Path):
    src = str(_package_root(session) / "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    from replay import Replayer  # noqa: E402  (modulo do pacote gravado)

    return Replayer


def _recorded_criteria(session: Path) -> dict[str, dict[str, str]]:
    path = _package_root(session) / "data" / "criterios.csv"
    criteria = {INCLUSION_KEY: {}, EXCLUSION_KEY: {}}
    with open(path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            kind = row["Tipo"].strip().lower()
            key = INCLUSION_KEY if kind.startswith("inclus") else EXCLUSION_KEY
            criteria[key][row["Código"].strip()] = row["Critério (original, inglês)"].strip()
    return criteria


def _min_similarity() -> float:
    try:
        return min(max(float(os.getenv(SIMILARITY_ENV_VAR, "")), 0.0), 1.0)
    except ValueError:
        return DEFAULT_MIN_SIMILARITY


def _match_criteria(requested, recorded):
    """Liga cada criterio digitado ao criterio gravado mais parecido do mesmo
    tipo. Tolera erro de digitacao e ordem diferente; recusa criterio que nao
    se parece com nenhum dos gravados e quantidade diferente. Devolve
    {id digitado: id gravado} e {id digitado: semelhanca}."""
    threshold = _min_similarity()
    mapping, similarity = {}, {}
    for key, label in ((INCLUSION_KEY, "inclusao"), (EXCLUSION_KEY, "exclusao")):
        typed = requested.get(key, {})
        stored = {rid: _normalize_criterion(text) for rid, text in recorded.get(key, {}).items()}
        if len(typed) != len(stored):
            raise ReplayCriteriaMismatch(
                f"Foram digitados {len(typed)} criterio(s) de {label}, mas o experimento "
                f"tem {len(stored)}. Use os criterios definidos para a sessao."
            )
        free = dict(stored)
        for tid, text in typed.items():
            norm = _normalize_criterion(text)
            ratio, rid = max((SequenceMatcher(None, norm, s).ratio(), r) for r, s in free.items())
            if ratio < threshold:
                raise ReplayCriteriaMismatch(
                    f"O criterio {tid} digitado nao corresponde a nenhum criterio de {label} "
                    f"do experimento (semelhanca maxima {ratio:.0%}, minimo {threshold:.0%}). "
                    "Use os criterios definidos para a sessao."
                )
            del free[rid]
            mapping[tid], similarity[tid] = rid, round(ratio, 4)
    return mapping, similarity


@contextmanager
def _file_lock(path: Path):
    """Trava exclusiva entre processos: cada lote de triagem e um processo
    Python separado, e participantes simultaneos escrevem no mesmo log."""
    with open(path, "a+b") as handle:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            while True:
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                    break
                except OSError:  # LK_LOCK desiste apos ~10 s; continua esperando
                    continue
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _last_record_hash(path: Path, genesis: str) -> str:
    if not path.exists():
        return genesis
    last = None
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                last = line
    return json.loads(last)["record_sha256"] if last else genesis


class AppReplayer:
    def __init__(self, session: Path):
        Replayer = _load_replayer_class(session)
        from common import GENESIS, seal  # noqa: E402  (modulo do pacote gravado)

        self._genesis, self._seal = GENESIS, seal
        self.log_path = session / "replay_served.jsonl"
        self.lock_path = session / "replay_served.lock"
        # O construtor do pacote le a ultima linha do log: sob a trava, nunca
        # pega uma linha pela metade de outro processo.
        with _file_lock(self.lock_path):
            self.replayer = Replayer(session)  # verifica a cadeia de hashes da rodada
        self.recorded_criteria = _recorded_criteria(session)
        self.by_title = {}
        for rec in self.replayer.records.values():
            self.by_title[normalize_title(rec["paper_title"])] = rec
        self.unmatched_path = session / "replay_unmatched.jsonl"
        self.recorded_latencies = [rec["total_ms"] for rec in self.replayer.records.values()]

    def check_criteria(self, criteria):
        self.criteria_map, self.criteria_similarity = _match_criteria(criteria, self.recorded_criteria)
        # So vai para o log quando o texto digitado nao e identico ao gravado
        # (erro de digitacao ou outra ordem), para o relatorio do experimento.
        exact = all(v == 1.0 for v in self.criteria_similarity.values()) and all(
            tid == rid for tid, rid in self.criteria_map.items())
        self.criteria_typed = None if exact else {
            tid: text for group in criteria.values() for tid, text in group.items()}

    def _append_chained(self, path, entry):
        """Acrescenta o registro encadeado ao anterior. O hash anterior e relido
        do arquivo sob uma trava entre processos: o Replayer do pacote o guarda
        em memoria, o que quebra a cadeia quando dois processos gravam."""
        with _file_lock(self.lock_path):
            sealed = self._seal(entry, _last_record_hash(path, self._genesis))
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(sealed, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())

    def _log(self, rec, participant_id):
        # Mesmos campos do Replayer._log do pacote, mais a correspondencia dos
        # criterios digitados com os gravados.
        entry = {
            "served_at": _now(), "participant_id": participant_id, "mode": "respond",
            "run": self.replayer.run, "criteria_set": rec["criteria_set"], "paper_id": rec["paper_id"],
            "source_record_sha256": rec["record_sha256"], "decision": rec["decision"],
            "recorded_total_ms": rec["total_ms"],
            "criteria_map": self.criteria_map, "criteria_similarity": self.criteria_similarity}
        if self.criteria_typed:
            entry["criteria_typed"] = self.criteria_typed
        self._append_chained(self.log_path, entry)

    def _unmatched(self, article, criteria, participant_id):
        """Artigo sem resposta gravada: Yes/No sorteado por criterio, com uma
        latencia sorteada entre as da rodada, para a tela se comportar como nos
        demais. Cada caso fica em replay_unmatched.jsonl, com o artigo completo
        e os criterios, para ser classificado de verdade e reportado depois."""
        started = time.perf_counter()
        results = {cid: _rng.choice((ANSWER_YES, ANSWER_NO)) for cid in expected_criteria_ids(criteria)}
        latency_ms = _rng.choice(self.recorded_latencies)
        self._append_chained(self.unmatched_path, {
            "served_at": _now(), "participant_id": participant_id, "run": self.replayer.run,
            "article": article, "criteria": criteria,
            "random_answers": results, "random_selected": is_selected(criteria, results),
            "random_latency_ms": latency_ms})
        print(f"[REPLAY] sem resposta gravada (Yes/No sorteado, registrado em "
              f"{self.unmatched_path.name}): participante={participant_id} "
              f"titulo={article.get('title', '')[:100]!r}", file=sys.stderr, flush=True)
        time.sleep(max(0.0, latency_ms / 1000 - (time.perf_counter() - started)))
        return results

    def classify(self, article, criteria, participant_id=None):
        title = article.get("title", "")
        rec = self.by_title.get(normalize_title(title))
        if rec is None:
            return {
                "title": title,
                "results": self._unmatched(article, criteria, participant_id),
                "replay": {"run": self.replayer.run, "paper_id": None},
            }

        # A espera conta desde o inicio: o tempo na fila da trava do log entra
        # nos total_ms gravados, em vez de somar a eles.
        started = time.perf_counter()
        self._log(rec, participant_id)
        time.sleep(max(0.0, rec["total_ms"] / 1000 - (time.perf_counter() - started)))
        # A resposta gravada usa os IDs gravados; devolve com os IDs da tela.
        answers = parse_criteria_response(rec["raw_response"], self.recorded_criteria)
        return {
            "title": title,
            "results": {tid: answers[rid] for tid, rid in self.criteria_map.items()},
            "replay": {"run": self.replayer.run, "paper_id": rec["paper_id"]},
        }
