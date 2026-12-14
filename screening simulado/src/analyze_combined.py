"""Análise conjunta de várias sessões rodadas com a MESMA configuração (ex.: 1 sessão de 10 rodadas + 10 sessões de 10).

Uso:
    python src/analyze_combined.py runs/20261212T211119Z runs/2026121*T*Z ...
    python src/analyze_combined.py --all          # todas as sessões em runs/ (ignora _piloto, _descartadas e *_MOCK)

Antes de juntar, confere que todas as sessões usaram exatamente os mesmos arquivos de entrada, config e código
(comparando os SHA-256 registrados em cada manifest) e que as cadeias de hash estão íntegras.

Gera em runs/_combinado/<timestamp>/: summary.json, report.md, items.csv
"""
from __future__ import annotations

import csv
import json
import math
import statistics as st
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from analyze import criterion_stats, dist, fleiss_kappa, res_meta  # noqa: E402
from common import read_jsonl, sha256_file, verify_chain  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CATS = ["include", "exclude", "error"]


def binom_cdf(k: int, n: int, p: float) -> float:
    return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k + 1))


def clopper_pearson_upper(k: int, n: int, alpha: float = 0.05) -> float:
    """Limite superior unilateral exato (Clopper-Pearson) para a proporção k/n."""
    if n == 0:
        return 1.0
    if k == 0:
        return 1 - alpha ** (1 / n)
    lo, hi = k / n, 1.0
    for _ in range(100):
        mid = (lo + hi) / 2
        if binom_cdf(k, n, mid) > alpha:
            lo = mid
        else:
            hi = mid
    return hi


def norm(rel: str) -> str:
    return rel.replace("\\", "/")


def main():
    args = sys.argv[1:]
    if args == ["--all"] or not args:
        sessions = sorted(p for p in (ROOT / "runs").glob("2*") if p.is_dir() and not p.name.endswith("_MOCK"))
    else:
        sessions = [Path(a).resolve() for a in args]
    if not sessions:
        sys.exit("Nenhuma sessão encontrada.")

    manifests = {s.name: json.loads((s / "manifest.json").read_text(encoding="utf-8")) for s in sessions}

    # 1) Mesmas condições em todas as sessões? Compara os hashes dos arquivos presentes em todos os manifests.
    hash_maps = {name: {norm(k): v for k, v in m["input_sha256"].items()} for name, m in manifests.items()}
    common_keys = set.intersection(*(set(h) for h in hash_maps.values()))
    mismatches = {k: {n: h[k] for n, h in hash_maps.items()} for k in sorted(common_keys)
                  if len({h[k] for h in hash_maps.values()}) > 1}
    extra_files = {n: sorted(set(h) - common_keys) for n, h in hash_maps.items() if set(h) - common_keys}
    same_model = len({json.dumps(m["model_config"], sort_keys=True) for m in manifests.values()}) == 1
    same_env = len({json.dumps(m.get("provider_env_overrides"), sort_keys=True) for m in manifests.values()}) == 1
    versions = sorted({m.get("sdk_version") for m in manifests.values()})

    # 2) Integridade e carregamento
    integrity, ok_records, all_records = {}, [], []
    for s in sessions:
        for run_dir in sorted(s.glob("run_*")):
            ok, n, msg = verify_chain(run_dir / "calls.jsonl")
            integrity[f"{s.name}/{run_dir.name}"] = ok
            recs = read_jsonl(run_dir / "calls.jsonl")
            for r in recs:
                r["_run_key"] = f"{s.name}/{run_dir.name}"
            all_records += recs
            ok_records += [r for r in recs if r["status"] == "ok"]

    run_keys = sorted({r["_run_key"] for r in ok_records})
    by_item = defaultdict(dict)
    for r in ok_records:
        by_item[(r["criteria_set"], r["paper_id"])][r["_run_key"]] = r
    n_runs = len(run_keys)

    # 3) Concordância
    table_complete, rows, deviations, n_calls = [], [], 0, 0
    for key, runs in sorted(by_item.items()):
        decs = Counter(r["decision"] for r in runs.values())
        maj, maj_n = decs.most_common(1)[0]
        deviations += sum(runs_n for d, runs_n in decs.items() if d != maj)
        n_calls += sum(decs.values())
        if len(runs) == n_runs:
            table_complete.append([decs.get(c, 0) for c in CATS])
        texts = Counter(r["raw_response"] for r in runs.values())
        rows.append({"criteria_set": key[0], "paper_id": key[1],
                     "title": next(iter(runs.values())).get("paper_title", ""),
                     "n_runs_ok": len(runs), "majority": maj, "agreement": round(maj_n / len(runs), 4),
                     **{f"n_{c}": decs.get(c, 0) for c in CATS},
                     **{f"maj_{code}": Counter(r["criteria_answers"][code] for r in runs.values() if r.get("criteria_answers")).most_common(1)[0][0]
                        for code in (next(iter(runs.values())).get("criteria_answers") or {})},
                     "distinct_texts": len(texts),
                     "latency_p50_ms": dist([r["total_ms"] for r in runs.values()]).get("p50")})
    upper = clopper_pearson_upper(deviations, n_calls)
    agreement = {
        "n_sessions": len(sessions), "n_runs": n_runs, "n_items": len(by_item), "n_calls_ok": n_calls,
        "n_error_attempts": sum(1 for r in all_records if r["status"] == "error"),
        "items_missing_some_run": [f"{k[0]}/{k[1]}" for k, v in by_item.items() if len(v) < n_runs],
        "unanimous_items_pct": round(100 * sum(1 for x in rows if x["agreement"] == 1) / len(rows), 2),
        "calls_deviating_from_item_majority": deviations,
        "deviation_rate": round(deviations / n_calls, 6) if n_calls else None,
        "deviation_rate_upper95_clopper_pearson": round(upper, 6),
        "fleiss_kappa_complete_items": fleiss_kappa(table_complete),
        "n_items_in_kappa": len(table_complete),
        "distinct_texts_per_item": dist([x["distinct_texts"] for x in rows]),
    }

    per_criterion = criterion_stats(ok_records, run_key=lambda r: r["_run_key"])
    for v in per_criterion.values():
        v["deviation_upper95_clopper_pearson"] = round(clopper_pearson_upper(v["calls_deviating_from_majority"], v["n_calls"]), 6)
    walls = [r.get("wall_time_s") for m in manifests.values() for r in m["runs"]]
    overall = {
        "latency_total_ms": dist([r["total_ms"] for r in ok_records]),
        "ttft_ms": dist([r["ttft_ms"] for r in ok_records]),
        "api_duration_ms": dist([res_meta(r, "duration_api_ms") for r in ok_records]),
        "wall_time_per_run_s": dist(walls),
        "input_tokens_per_call": dist([r["usage"]["input_tokens"] for r in ok_records]),
        "output_tokens_per_call": dist([r["usage"]["output_tokens"] for r in ok_records]),
        "cache_creation_total": sum(r["usage"]["cache_creation_input_tokens"] or 0 for r in ok_records),
        "cache_read_total": sum(r["usage"]["cache_read_input_tokens"] or 0 for r in ok_records),
        "cost_usd_estimate_total": round(sum(res_meta(r, "total_cost_usd") or 0 for r in ok_records), 4),
        "calibration_tokens_by_session": {n: (m.get("calibration_probe") or {}).get("total_input_tokens")
                                          for n, m in manifests.items()},
        "models_returned": sorted({r["model_returned"] for r in ok_records if r["model_returned"]}),
    }

    conditions = {"identical_inputs_config_code": not mismatches, "hash_mismatches": mismatches,
                  "files_only_in_some_sessions": extra_files, "same_model_config": same_model,
                  "same_env_overrides": same_env, "claude_code_versions": versions,
                  "all_chains_ok": all(integrity.values())}

    out = ROOT / "runs" / "_combinado" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out.mkdir(parents=True)
    summary = {"sessions": [s.name for s in sessions], "conditions": conditions, "agreement": agreement,
               "per_criterion": per_criterion,
               "overall": overall,
               "session_files_sha256": {s.name: {f"run_{r['run']:02d}": r["calls_jsonl_sha256"]
                                                 for r in manifests[s.name]["runs"]} for s in sessions}}
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    with open(out / "items.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    lt, tt, wt = overall["latency_total_ms"], overall["ttft_ms"], overall["wall_time_per_run_s"]
    L = [f"# Análise conjunta: {len(sessions)} sessões, {n_runs} rodadas, {n_calls} chamadas", "",
         "## Condições", "",
         f"- Entradas, config e código idênticos em todas as sessões: {'sim' if not mismatches else 'NÃO — ver summary.json'}",
         f"- Mesma configuração de modelo: {'sim' if same_model else 'NÃO'}; mesmas variáveis de ambiente: {'sim' if same_env else 'NÃO'}",
         f"- Versões do Claude Code: {versions}; modelo retornado: {overall['models_returned']}",
         f"- Cadeias de hash íntegras: {'sim' if conditions['all_chains_ok'] else 'NÃO'}",
         f"- Calibração (tokens do prompt mínimo) por sessão: {sorted(set(overall['calibration_tokens_by_session'].values()), key=str)}",
         "", "## Estabilidade das decisões", "",
         f"- Itens com decisão unânime em todas as rodadas: {agreement['unanimous_items_pct']}% ({len(rows)} itens)",
         f"- Chamadas que divergiram da decisão majoritária do item: {deviations} de {n_calls} "
         f"(taxa {agreement['deviation_rate']}; limite superior 95% Clopper-Pearson: {agreement['deviation_rate_upper95_clopper_pearson']})",
         f"- Fleiss' κ entre rodadas: {agreement['fleiss_kappa_complete_items']} ({agreement['n_items_in_kappa']} itens completos)",
         f"- Respostas textualmente distintas por item: mediana {agreement['distinct_texts_per_item'].get('p50')} de {n_runs}",
         f"- Tentativas com erro: {agreement['n_error_attempts']}; itens com rodada faltando: {len(agreement['items_missing_some_run'])}",
         f"- Respostas com algum critério sem Yes/No válido (error): {sum(1 for r in ok_records if r['decision'] == 'error')}; "
         f"respostas só com o JSON: {round(100 * sum(1 for r in ok_records if r.get('format_strict')) / len(ok_records), 2)}%",
         "", "## Estabilidade por critério (Yes/No)", "",
         "| Critério | Itens unânimes | Itens com maioria Yes | Chamadas divergentes | Limite sup. 95% | Fleiss' κ |",
         "|---|---|---|---|---|---|",
         *[f"| {c} | {v['unanimous_items_pct']}% | {v['items_majority_yes']} de {v['n_items']} | "
           f"{v['calls_deviating_from_majority']} de {v['n_calls']} | {v['deviation_upper95_clopper_pearson']} | {v['fleiss_kappa']} |"
           for c, v in per_criterion.items()],
         "", "## Tempo e tokens", "",
         f"- Latência por chamada: p50 {lt.get('p50')} ms, p95 {lt.get('p95')} ms, máx {lt.get('max')} ms",
         f"- TTFT: p50 {tt.get('p50')} ms, p95 {tt.get('p95')} ms",
         f"- Tempo por rodada: média {wt.get('mean')} s (dp {wt.get('sd')}), mín {wt.get('min')} s, máx {wt.get('max')} s",
         f"- Tokens de entrada por chamada: {overall['input_tokens_per_call'].get('min')}–{overall['input_tokens_per_call'].get('max')}; "
         f"saída: p50 {overall['output_tokens_per_call'].get('p50')}",
         f"- Cache gravado/lido (total): {overall['cache_creation_total']} / {overall['cache_read_total']}",
         f"- Custo estimado pelo cliente: US$ {overall['cost_usd_estimate_total']}", "",
         "## Por item", "",
         "| Item | Título | Maioria | Concordância | Textos distintos | Latência p50 (ms) |", "|---|---|---|---|---|---|"]
    for x in rows:
        L.append(f"| {x['paper_id']} | {x['title'][:60]} | {x['majority']} | {x['agreement']} | "
                 f"{x['distinct_texts']} | {x['latency_p50_ms']} |")
    (out / "report.md").write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L))
    print(f"\nSaída: {out.relative_to(ROOT).as_posix()}")


if __name__ == "__main__":
    main()
