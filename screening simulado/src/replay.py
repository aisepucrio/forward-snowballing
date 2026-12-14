"""Replay das respostas gravadas, reproduzindo o conteúdo E o ritmo do streaming original.

Uso na aplicação do experimento (síncrono):
    from replay import Replayer
    rp = Replayer("runs/<session_id>")                    # usa a rodada de analysis/replay_selection.json
    for chunk in rp.stream("user_01", "P001", participant_id="p07"):
        enviar_para_interface(chunk)

Assíncrono (FastAPI, websockets...):
    async for chunk in rp.astream("user_01", "P001", participant_id="p07"): ...

Sem streaming na interface: rp.respond(...) espera o total_ms gravado e devolve a resposta inteira.

Cada resposta servida é registrada em runs/<session_id>/replay_served.jsonl (encadeado por SHA-256), com o
participante, o horário e o record_sha256 do registro original — assim os revisores podem cruzar exatamente
o que cada participante viu com a chamada real à API.

Demonstração pelo terminal:
    python src/replay.py runs/<session_id> user_01 P001
"""
from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):  # console do Windows (cp1252) não imprime acentos/símbolos
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).parent))
from common import GENESIS, read_jsonl, seal, verify_chain  # noqa: E402


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Replayer:
    def __init__(self, session_dir: str | Path, run: int | None = None, speed: float = 1.0):
        self.session = Path(session_dir).resolve()
        if run is None:
            run = json.loads((self.session / "analysis" / "replay_selection.json").read_text(encoding="utf-8"))["chosen_run"]
        self.run = run
        path = self.session / f"run_{run:02d}" / "calls.jsonl"
        ok, _, msg = verify_chain(path)
        if not ok:
            raise RuntimeError(f"cadeia de hashes inválida em {path}: {msg}")
        self.records = {(x["criteria_set"], x["paper_id"]): x
                        for x in read_jsonl(path) if x["status"] == "ok"}
        self.speed = speed  # mantenha 1.0 no experimento; outros valores só para depuração
        self._log_path = self.session / "replay_served.jsonl"
        self._lock = threading.Lock()
        self._prev = read_jsonl(self._log_path)[-1]["record_sha256"] if self._log_path.exists() and self._log_path.stat().st_size else GENESIS

    def _log(self, rec: dict, participant_id: str | None, mode: str):
        entry = {"served_at": _now(), "participant_id": participant_id, "mode": mode, "run": self.run,
                 "criteria_set": rec["criteria_set"], "paper_id": rec["paper_id"],
                 "source_record_sha256": rec["record_sha256"], "decision": rec["decision"],
                 "recorded_total_ms": rec["total_ms"]}
        with self._lock:
            sealed = seal(entry, self._prev)
            with open(self._log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(sealed, ensure_ascii=False) + "\n")
            self._prev = sealed["record_sha256"]

    def get(self, criteria_set: str, paper_id: str) -> dict:
        return self.records[(criteria_set, paper_id)]

    def stream(self, criteria_set, paper_id, participant_id=None):
        rec = self.get(criteria_set, paper_id)
        self._log(rec, participant_id, "stream")
        t0 = time.perf_counter()
        for c in rec["chunks"]:
            wait = c["t_ms"] / 1000 / self.speed - (time.perf_counter() - t0)
            if wait > 0:
                time.sleep(wait)
            yield c["text"]
        rest = rec["total_ms"] / 1000 / self.speed - (time.perf_counter() - t0)
        if rest > 0:
            time.sleep(rest)

    async def astream(self, criteria_set, paper_id, participant_id=None):
        rec = self.get(criteria_set, paper_id)
        self._log(rec, participant_id, "astream")
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        for c in rec["chunks"]:
            wait = c["t_ms"] / 1000 / self.speed - (loop.time() - t0)
            if wait > 0:
                await asyncio.sleep(wait)
            yield c["text"]
        rest = rec["total_ms"] / 1000 / self.speed - (loop.time() - t0)
        if rest > 0:
            await asyncio.sleep(rest)

    def respond(self, criteria_set, paper_id, participant_id=None) -> dict:
        rec = self.get(criteria_set, paper_id)
        self._log(rec, participant_id, "respond")
        time.sleep(rec["total_ms"] / 1000 / self.speed)
        return {"decision": rec["decision"], "parsed": rec["parsed"], "raw_response": rec["raw_response"]}


if __name__ == "__main__":
    session, cs, pid = sys.argv[1:4]
    rp = Replayer(session)
    t0 = time.perf_counter()
    for chunk in rp.stream(cs, pid, participant_id="demo"):
        print(chunk, end="", flush=True)
    rec = rp.get(cs, pid)
    print(f"\n\nreplay: {(time.perf_counter() - t0) * 1000:.0f} ms | gravado: {rec['total_ms']:.0f} ms | rodada {rp.run}")
