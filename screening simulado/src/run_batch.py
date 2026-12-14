"""Executa N rodadas independentes de triagem e registra cada chamada com tempo, tokens, cache e resposta bruta.

Uso:
    export ANTHROPIC_API_KEY=...
    python src/run_batch.py --config config/experiment.yaml
    python src/run_batch.py --config config/experiment.yaml --provider mock --runs 3 --pause 0   # teste

Saída (uma sessão por invocação):
    runs/<session_id>/manifest.json         configuração, hashes de entradas/código, ambiente, resumo por rodada
    runs/<session_id>/session.log           log textual de tudo que foi impresso
    runs/<session_id>/run_XX/calls.jsonl    um registro por tentativa de chamada, encadeados por SHA-256

Independência: cada chamada é uma requisição nova e sem histórico (sem conversa compartilhada entre artigos ou rodadas).
"""
from __future__ import annotations

import argparse
import csv
import json
import platform
import random
import socket
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

if hasattr(sys.stdout, "reconfigure"):  # console do Windows (cp1252) não imprime acentos/símbolos
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).parent))
from common import GENESIS, seal, sha256_file, sha256_text  # noqa: E402
from providers import make_provider  # noqa: E402
import prompt as contract  # noqa: E402  (módulo do sistema, copiado sem alteração)

ROOT = Path(__file__).resolve().parent.parent


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Tee:
    def __init__(self, path: Path):
        self.f = open(path, "a", encoding="utf-8")

    def __call__(self, msg: str):
        line = f"[{now_iso()}] {msg}"
        print(line, flush=True)
        self.f.write(line + "\n")
        self.f.flush()


def format_strict(text: str) -> bool:
    """Só observação para o log: a resposta veio apenas com o objeto JSON, sem texto extra?
    Não interfere na leitura, que é feita por prompt.parse_criteria_response."""
    t = text.strip()
    return t.startswith("{") and t.endswith("}")


def load_criteria(inp: dict) -> dict[str, dict]:
    """Lê o CSV de critérios no formato do sistema (prompt.py):
    {"Inclusion": {"IC1": texto, ...}, "Exclusion": {"EC1": texto, ...}}. O texto entra sem alteração."""
    criteria = {}
    for name, spec in (inp.get("criteria_csv") or {}).items():
        cols = spec["columns"]
        with open(ROOT / spec["path"], encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        groups = {contract.INCLUSION_KEY: {}, contract.EXCLUSION_KEY: {}}
        for row in rows:
            tipo = row[cols["type"]].strip().lower()
            key = contract.INCLUSION_KEY if tipo.startswith("inclus") else \
                contract.EXCLUSION_KEY if tipo.startswith("exclus") else None
            if key is None:
                sys.exit(f"Tipo de critério desconhecido em {spec['path']}: {row[cols['type']]!r}")
            groups[key][row[cols["code"]].strip()] = row[cols["text"]].strip()
        criteria[name] = groups
    if not criteria:
        sys.exit("Nenhum conjunto de critérios encontrado (criteria_csv).")
    return criteria


def load_inputs(cfg: dict):
    inp = cfg["inputs"]
    cols = inp.get("columns", {})
    c_id, c_title, c_abs = cols.get("id"), cols.get("title", "title"), cols.get("abstract", "abstract")
    with open(ROOT / inp["papers_csv"], encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    width = len(str(len(rows)))
    papers = []
    for i, row in enumerate(rows, 1):
        # Sem coluna de ID, o ID é a posição da linha no CSV (estável: o hash do CSV fica no manifest)
        pid = row[c_id].strip() if c_id else f"{inp.get('id_prefix', 'S')}{i:0{width}d}"
        papers.append({"paper_id": pid, "title": row[c_title].strip(), "abstract": row[c_abs].strip()})
    if len({p["paper_id"] for p in papers}) != len(papers):
        sys.exit("IDs de artigo duplicados no CSV.")
    return papers, load_criteria(inp)


def input_hashes(cfg: dict, config_path: Path) -> dict:
    inp = cfg["inputs"]
    hashes = {config_path.relative_to(ROOT).as_posix(): sha256_file(config_path)}
    hashes[inp["papers_csv"]] = sha256_file(ROOT / inp["papers_csv"])
    for spec in (inp.get("criteria_csv") or {}).values():
        hashes[spec["path"]] = sha256_file(ROOT / spec["path"])
    for p in sorted((ROOT / "src").glob("*.py")):
        hashes[p.relative_to(ROOT).as_posix()] = sha256_file(p)
    return hashes


def call_once(provider, model, system_text, user_text, use_cache, state: dict):
    """Executa uma chamada em streaming e mede tudo em relação ao envio da requisição (ou ao início do processo,
    no provedor claude_code). `state` acumula o fluxo bruto e os metadados mesmo se a chamada falhar no meio."""
    sent_at = now_iso()
    t0 = time.perf_counter()
    chunks, start, end, ttft, first_any = [], {}, {}, None, None
    state.update(raw_lines=[], thinking_chunks=[], meta=None, sent_at=sent_at)
    for kind, payload in provider.stream(model=model, system_text=system_text, user_text=user_text, use_cache=use_cache):
        t_ms = round((time.perf_counter() - t0) * 1000, 2)
        if kind == "start":
            start = payload
        elif kind == "delta":
            if ttft is None:
                ttft = t_ms
            if first_any is None:
                first_any = t_ms
            chunks.append({"t_ms": t_ms, "text": payload})
        elif kind == "thinking_delta":
            if first_any is None:
                first_any = t_ms
            state["thinking_chunks"].append({"t_ms": t_ms, "text": payload})
        elif kind == "end":
            end = payload
        elif kind == "raw_line":
            payload["t_ms"] = t_ms
            state["raw_lines"].append(payload)
        elif kind == "meta":
            state["meta"] = payload
    total_ms = round((time.perf_counter() - t0) * 1000, 2)
    us, ue = start.get("usage_start", {}), end.get("usage_end", {})
    usage = {
        "input_tokens": us.get("input_tokens"),
        "output_tokens": ue.get("output_tokens", us.get("output_tokens")),
        "cache_creation_input_tokens": us.get("cache_creation_input_tokens"),
        "cache_read_input_tokens": us.get("cache_read_input_tokens"),
        "raw_usage_start": us,
        "raw_usage_end": ue,
    }
    return {
        "sent_at": sent_at,
        "received_at": now_iso(),
        "ttft_ms": ttft,
        "first_output_any_ms": first_any,
        "total_ms": total_ms,
        "response_id": start.get("response_id"),
        "request_id": start.get("request_id"),
        "model_returned": start.get("model_returned"),
        "stop_reason": end.get("stop_reason"),
        "usage": usage,
        "chunks": chunks,
        "thinking_chunks": state["thinking_chunks"],
        "provider_meta": state["meta"],
        "raw_response": "".join(c["text"] for c in chunks),
    }


def write_raw(run_dir: Path, seq: int, attempt: int, state: dict) -> dict:
    """Grava o fluxo bruto do provedor (cada linha com seu instante) e devolve caminho + hash para o registro."""
    lines = state.get("raw_lines") or []
    if not lines:
        return {}
    raw_dir = run_dir / "raw"
    raw_dir.mkdir(exist_ok=True)
    path = raw_dir / f"{seq:04d}_a{attempt}.jsonl"
    with open(path, "w", encoding="utf-8") as f:
        for item in lines:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")
    return {"raw_stream_file": path.relative_to(run_dir).as_posix(), "raw_stream_sha256": sha256_file(path)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config/experiment.yaml")
    ap.add_argument("--provider", help="sobrescreve provider do config (ex.: mock)")
    ap.add_argument("--runs", type=int, help="sobrescreve runs.n")
    ap.add_argument("--pause", type=float, help="sobrescreve runs.pause_between_runs_s")
    args = ap.parse_args()

    config_path = (ROOT / args.config).resolve()
    cfg = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    provider_name = args.provider or cfg["provider"]
    n_runs = args.runs or cfg["runs"]["n"]
    pause = cfg["runs"]["pause_between_runs_s"] if args.pause is None else args.pause
    model = cfg["model"]
    use_cache = bool(cfg["prompt_caching"]["enabled"])
    base_seed = int(cfg["runs"]["base_seed"])

    if provider_name != "mock" and model["id"].startswith("PREENCHER"):
        sys.exit("Defina model.id em config/experiment.yaml com o identificador completo do modelo (ex.: claude-opus-5-5).")

    papers, criteria = load_inputs(cfg)
    extra_prompt = cfg.get("extra_prompt", "")
    provider = make_provider(provider_name, seed=base_seed, cfg=cfg, root=ROOT)

    session_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + ("_MOCK" if provider_name == "mock" else "")
    session_dir = ROOT / cfg["output"]["runs_dir"] / session_id
    session_dir.mkdir(parents=True)
    log = Tee(session_dir / "session.log")

    manifest = {
        "experiment_id": cfg["experiment_id"],
        "session_id": session_id,
        "is_mock": provider_name == "mock",
        "provider": provider_name,
        "sdk_version": provider.sdk_version,
        "executable": getattr(provider, "executable_path", None),
        "provider_env_overrides": getattr(provider, "env_overrides", {}),
        "model_config": model,
        "prompt_caching": use_cache,
        "n_runs_planned": n_runs,
        "pause_between_runs_s": pause,
        "base_seed": base_seed,
        "n_papers": len(papers),
        "criteria_sets": list(criteria),
        "config": cfg,
        "input_sha256": input_hashes(cfg, config_path),
        "prompt_contract": {"file": "src/prompt.py", "sha256": sha256_file(ROOT / "src" / "prompt.py"),
                            "extra_prompt": cfg.get("extra_prompt", "")},
        "environment": {
            "python": sys.version,
            "platform": platform.platform(),
            "host_sha256": sha256_text(socket.gethostname())[:16],  # identifica a máquina sem expor o nome
        },
        "session_started_at": now_iso(),
        "runs": [],
    }
    manifest_path = session_dir / "manifest.json"

    def save_manifest():
        manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

    probe_cfg = cfg.get("calibration_probe") or {}
    if probe_cfg.get("enabled") and provider_name != "mock":
        # Chamada mínima para medir quantos tokens de contexto o ambiente acrescenta além do nosso prompt
        state: dict = {}
        try:
            pr = call_once(provider, model, probe_cfg["system"], probe_cfg["user"], use_cache, state)
            u = pr["usage"]
            total_in = sum(u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
            manifest["calibration_probe"] = {"system": probe_cfg["system"], "user": probe_cfg["user"],
                                             "total_input_tokens": total_in, "usage": u,
                                             "raw_response": pr["raw_response"], "total_ms": pr["total_ms"],
                                             "provider_meta": pr["provider_meta"]}
            log(f"calibração: prompt mínimo consumiu {total_in} tokens de entrada (contexto do ambiente + prompt mínimo)")
        except Exception as e:
            manifest["calibration_probe"] = {"error": f"{type(e).__name__}: {e}", "provider_meta": state.get("meta")}
            log(f"calibração falhou: {type(e).__name__}: {e}")
    save_manifest()
    log(f"sessão {session_id} | provider={provider_name} | model={model['id']} | runs={n_runs} | "
        f"{len(criteria)} conjuntos de critérios x {len(papers)} artigos")

    for r in range(1, n_runs + 1):
        run_dir = session_dir / f"run_{r:02d}"
        run_dir.mkdir()
        items = [(cs, p) for cs in criteria for p in papers]
        run_seed = base_seed + r
        if cfg["runs"]["shuffle_order"]:
            random.Random(run_seed).shuffle(items)

        run_info = {"run": r, "seed": run_seed, "started_at": now_iso(), "n_items": len(items)}
        t_run = time.perf_counter()
        prev, n_ok, n_err = GENESIS, 0, 0
        log(f"run {r:02d}: início ({len(items)} classificações)")

        with open(run_dir / "calls.jsonl", "w", encoding="utf-8") as out:
            for seq, (cs, paper) in enumerate(items, 1):
                # Mensagens montadas pelo módulo do sistema (src/prompt.py), sem alteração
                messages = contract.generate_messages({"title": paper["title"], "abstract": paper["abstract"]},
                                                      criteria[cs], extra_prompt)
                assert [m["role"] for m in messages] == ["system", "user"]
                system_text, user_text = messages[0]["content"], messages[1]["content"]
                base = {
                    "session_id": session_id, "run": r, "seq": seq,
                    "criteria_set": cs, "paper_id": paper["paper_id"], "paper_title": paper["title"],
                    "provider": provider_name, "model_requested": model["id"],
                    "params": {k: v for k, v in model.items() if k != "id"},
                    "prompt_caching": use_cache,
                    "system_sha256": sha256_text(system_text),
                    "user_sha256": sha256_text(user_text),
                }
                for attempt in range(1, cfg["runs"]["max_retries"] + 1):
                    state: dict = {}
                    try:
                        res = call_once(provider, model, system_text, user_text, use_cache, state)
                        # Leitura e decisão pelas funções do sistema (src/prompt.py)
                        answers = contract.parse_criteria_response(res["raw_response"], criteria[cs])
                        selected = contract.is_selected(criteria[cs], answers)
                        decision = {True: "include", False: "exclude", None: "error"}[selected]
                        rec = {**base, "attempt": attempt, "status": "ok", **res,
                               "criteria_answers": answers, "selected": selected, "decision": decision,
                               "format_strict": format_strict(res["raw_response"]),
                               **write_raw(run_dir, seq, attempt, state)}
                        sealed = seal(rec, prev)
                        out.write(json.dumps(sealed, ensure_ascii=False) + "\n")
                        out.flush()
                        prev = sealed["record_sha256"]
                        n_ok += 1
                        u = res["usage"]
                        ans = " ".join(f"{k}={v}" for k, v in answers.items())
                        log(f"run {r:02d} #{seq:04d} {cs}/{paper['paper_id']}: {ans} -> {decision} | "
                            f"{res['total_ms']:.0f} ms | in={u['input_tokens']} out={u['output_tokens']} "
                            f"cache_w={u['cache_creation_input_tokens']} cache_r={u['cache_read_input_tokens']}")
                        break
                    except Exception as e:  # toda falha fica registrada, inclusive as que tiveram retry com sucesso
                        rec = {**base, "attempt": attempt, "status": "error", "sent_at": state.get("sent_at"),
                               "failed_at": now_iso(), "error_type": type(e).__name__, "error": str(e)[:2000],
                               "provider_meta": state.get("meta"), **write_raw(run_dir, seq, attempt, state)}
                        sealed = seal(rec, prev)
                        out.write(json.dumps(sealed, ensure_ascii=False) + "\n")
                        out.flush()
                        prev = sealed["record_sha256"]
                        n_err += 1
                        log(f"run {r:02d} #{seq:04d} {cs}/{paper['paper_id']}: ERRO tentativa {attempt}: "
                            f"{type(e).__name__}: {str(e)[:200]}")
                        time.sleep(min(2 ** attempt, 30))

        run_info.update({
            "ended_at": now_iso(),
            "wall_time_s": round(time.perf_counter() - t_run, 3),
            "n_ok": n_ok,
            "n_error_attempts": n_err,
            "calls_jsonl_sha256": sha256_file(run_dir / "calls.jsonl"),
            "last_record_sha256": prev,
        })
        manifest["runs"].append(run_info)
        save_manifest()
        log(f"run {r:02d}: fim em {run_info['wall_time_s']} s | ok={n_ok} erros={n_err}")

        if r < n_runs and pause > 0:
            log(f"pausa de {pause} s (cache frio na próxima rodada)")
            time.sleep(pause)

    manifest["session_ended_at"] = now_iso()
    save_manifest()
    log(f"sessão concluída. Rode: python src/analyze.py {session_dir.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
