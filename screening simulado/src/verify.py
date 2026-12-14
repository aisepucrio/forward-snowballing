"""Verificação independente de uma sessão (para os revisores).

Uso:
    python src/verify.py runs/<session_id>

Confere: (1) cadeia de hashes de cada calls.jsonl; (2) SHA-256 de cada calls.jsonl contra o manifest;
(3) hashes dos prompts, critérios, artigos e código atuais contra os registrados no manifest.
Sai com código 1 se algo não conferir.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):  # console do Windows (cp1252) não imprime acentos/símbolos
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).parent))
from common import read_jsonl, sha256_file, verify_chain  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def main():
    session = Path(sys.argv[1]).resolve()
    manifest = json.loads((session / "manifest.json").read_text(encoding="utf-8"))
    failures = 0

    for run in manifest["runs"]:
        path = session / f"run_{run['run']:02d}" / "calls.jsonl"
        ok, n, msg = verify_chain(path)
        file_ok = sha256_file(path) == run["calls_jsonl_sha256"]
        raw_bad = 0
        for rec in read_jsonl(path):
            if rec.get("raw_stream_file"):
                rp = path.parent / rec["raw_stream_file"].replace("\\", "/")
                if not rp.exists() or sha256_file(rp) != rec["raw_stream_sha256"]:
                    raw_bad += 1
        if raw_bad:
            print(f"run_{run['run']:02d}: {raw_bad} arquivo(s) de fluxo bruto ausente(s) ou alterado(s)")
        status = "OK" if ok and file_ok and not raw_bad else "FALHA"
        failures += status != "OK"
        print(f"run_{run['run']:02d}: cadeia={msg} ({n} registros) | sha256 arquivo vs manifest={'ok' if file_ok else 'DIFERENTE'} -> {status}")

    print("\nEntradas e código (atual vs registrado no manifest):")
    for rel, expected in manifest["input_sha256"].items():
        p = ROOT / rel.replace("\\", "/")  # sessões gravadas no Windows usam "\\"
        if not p.exists():
            print(f"  {rel}: ausente")
            failures += 1
            continue
        same = sha256_file(p) == expected
        failures += not same
        print(f"  {rel}: {'ok' if same else 'DIFERENTE do usado na sessão'}")

    print("\nRESULTADO:", "tudo confere" if failures == 0 else f"{failures} divergência(s)")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
