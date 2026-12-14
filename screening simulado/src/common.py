"""Utilitários compartilhados: hashing, JSON canônico e cadeia de hashes dos logs."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

GENESIS = "0" * 64  # hash "anterior" do primeiro registro de cada arquivo


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(Path(path).read_bytes())


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def canonical(obj) -> str:
    """JSON determinístico (chaves ordenadas, sem espaços) para hashing."""
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def seal(record: dict, prev_hash: str) -> dict:
    """Encadeia o registro ao anterior: qualquer edição posterior quebra a cadeia."""
    record = dict(record)
    record["prev_record_sha256"] = prev_hash
    record.pop("record_sha256", None)
    record["record_sha256"] = sha256_text(canonical(record))
    return record


def verify_chain(path: Path) -> tuple[bool, int, str]:
    """Retorna (ok, n_registros, mensagem)."""
    prev = GENESIS
    n = 0
    with open(path, encoding="utf-8") as f:
        for line_no, line in enumerate(f, 1):
            rec = json.loads(line)
            claimed = rec.get("record_sha256")
            if rec.get("prev_record_sha256") != prev:
                return False, n, f"linha {line_no}: prev_record_sha256 não confere"
            body = {k: v for k, v in rec.items() if k != "record_sha256"}
            if sha256_text(canonical(body)) != claimed:
                return False, n, f"linha {line_no}: record_sha256 não confere (registro alterado)"
            prev = claimed
            n += 1
    return True, n, "ok"


def read_jsonl(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]
