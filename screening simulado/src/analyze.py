"""Analisa uma sessão: concordância entre rodadas, latência, tokens, cache, e escolhe a rodada para replay.

Uso:
    python src/analyze.py runs/<session_id>

Gera em runs/<session_id>/analysis/:
    summary.json         todas as métricas em formato máquina
    report.md            relatório legível para o artigo / revisores
    items.csv            decisão de cada item em cada rodada (artigo x conjunto de critérios)
    replay_selection.json rodada escolhida para o replay e o critério de escolha
"""
from __future__ import annotations

import csv
import json
import statistics as st
import sys
from collections import Counter, defaultdict
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):  # console do Windows (cp1252) não imprime acentos/símbolos
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).parent))
from common import read_jsonl, verify_chain  # noqa: E402

CATS = ["include", "exclude", "error"]


def pct(xs, q):
    if not xs:
        return None
    xs = sorted(xs)
    k = (len(xs) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 2)


def dist(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return {}
    return {"n": len(xs), "mean": round(st.mean(xs), 2), "sd": round(st.pstdev(xs), 2),
            "min": round(min(xs), 2), "p50": pct(xs, 0.5), "p95": pct(xs, 0.95), "max": round(max(xs), 2)}


def fleiss_kappa(table: list[list[int]]) -> float | None:
    """table[i][j] = nº de rodadas que puseram o item i na categoria j (mesmo nº de rodadas por item)."""
    if not table:
        return None
    n = sum(table[0])
    if n < 2:
        return None
    N = len(table)
    p_j = [sum(row[j] for row in table) / (N * n) for j in range(len(table[0]))]
    P_i = [(sum(c * c for c in row) - n) / (n * (n - 1)) for row in table]
    P_bar, P_e = sum(P_i) / N, sum(p * p for p in p_j)
    if P_e == 1:
        return 1.0
    return round((P_bar - P_e) / (1 - P_e), 4)


def criterion_stats(records: list[dict], run_key=lambda r: r["run"]) -> dict:
    """Estabilidade de cada critério (yes/no) entre rodadas: por item x critério."""
    cells = defaultdict(dict)  # (criteria_set, paper_id, code) -> {run: yes/no}
    for r in records:
        for code, v in (r.get("criteria_answers") or {}).items():
            cells[(r["criteria_set"], r["paper_id"], code)][run_key(r)] = v
    n_runs = len({run_key(r) for r in records})
    out = {}
    for code in sorted({k[2] for k in cells}, key=lambda c: (c[:2] != "IC", c)):
        items = {k: v for k, v in cells.items() if k[2] == code}
        table, dev, calls, unan, yes_items = [], 0, 0, 0, 0
        for v in items.values():
            c = Counter(v.values())
            maj = c.most_common(1)[0][0]
            dev += sum(n for val, n in c.items() if val != maj)
            calls += sum(c.values())
            unan += len(c) == 1
            yes_items += maj == "Yes"
            if len(v) == n_runs:
                table.append([c.get("Yes", 0), c.get("No", 0), c.get("error", 0)])
        out[code] = {"n_items": len(items), "unanimous_items_pct": round(100 * unan / len(items), 2) if items else None,
                     "items_majority_yes": yes_items, "calls_deviating_from_majority": dev, "n_calls": calls,
                     "fleiss_kappa": fleiss_kappa(table)}
    return out


def res_meta(rec, key):
    meta = rec.get("provider_meta") or {}
    return (meta.get("result") or {}).get(key)


def isolation(recs):
    """Para o provedor claude_code: mostra o que a sessão carregou (deve ser nada além do nosso prompt)."""
    tools, mcp, plugins, versions, turns = set(), set(), set(), set(), Counter()
    seen = False
    for x in recs:
        init = (x.get("provider_meta") or {}).get("init")
        if not init:
            continue
        seen = True
        tools.update(init.get("tools") or [])
        mcp.update(str(m.get("name")) for m in (init.get("mcp_servers") or []))
        plugins.update(str(p.get("name")) for p in (init.get("plugins") or []))
        versions.add(init.get("claude_code_version"))
        turns[res_meta(x, "num_turns")] += 1
    if not seen:
        return None
    return {"tools_loaded": sorted(tools), "mcp_servers_loaded": sorted(mcp), "plugins_loaded": sorted(plugins),
            "claude_code_versions": sorted(v for v in versions if v), "num_turns_distribution": dict(turns)}


def main():
    session = Path(sys.argv[1]).resolve()
    manifest = json.loads((session / "manifest.json").read_text(encoding="utf-8"))
    out_dir = session / "analysis"
    out_dir.mkdir(exist_ok=True)

    integrity, ok_records, all_records = {}, [], []
    for run_dir in sorted(session.glob("run_*")):
        ok, n, msg = verify_chain(run_dir / "calls.jsonl")
        integrity[run_dir.name] = {"chain_ok": ok, "records": n, "message": msg}
        recs = read_jsonl(run_dir / "calls.jsonl")
        all_records += recs
        ok_records += [x for x in recs if x["status"] == "ok"]

    runs = sorted({x["run"] for x in ok_records})
    by_item = defaultdict(dict)
    for x in ok_records:
        by_item[(x["criteria_set"], x["paper_id"])][x["run"]] = x["decision"]
    complete = {k: v for k, v in by_item.items() if len(v) == len(runs)}

    # Concordância entre rodadas
    table, unanimous, flips, items_rows = [], 0, 0, []
    majority = {}
    for key, dec in sorted(complete.items()):
        c = Counter(dec.values())
        table.append([c.get(cat, 0) for cat in CATS])
        maj = c.most_common(1)[0][0]
        majority[key] = maj
        unanimous += len(c) == 1
        flips += ("include" in c and "exclude" in c)
        items_rows.append({"criteria_set": key[0], "paper_id": key[1], "majority": maj,
                           "agreement": round(c[maj] / len(runs), 3),
                           **{f"run_{r:02d}": dec[r] for r in runs}})
    n_items = len(complete)
    agreement = {
        "n_items_complete": n_items,
        "n_runs": len(runs),
        "unanimous_items_pct": round(100 * unanimous / n_items, 2) if n_items else None,
        "include_exclude_flip_items_pct": round(100 * flips / n_items, 2) if n_items else None,
        "fleiss_kappa_across_runs": fleiss_kappa(table),
        "decision_distribution_overall": dict(Counter(x["decision"] for x in ok_records)),
        "format_strict_pct": round(100 * sum(1 for x in ok_records if x.get("format_strict")) / len(ok_records), 2)
                             if ok_records else None,
        "parse_errors": sum(1 for x in ok_records if x["decision"] == "error"),
    }
    per_criterion = criterion_stats(ok_records)

    # Métricas por rodada
    run_meta = {r["run"]: r for r in manifest["runs"]}
    per_run = {}
    for r in runs:
        recs = [x for x in ok_records if x["run"] == r]
        u = [x["usage"] for x in recs]
        agree = sum(1 for x in recs if majority.get((x["criteria_set"], x["paper_id"])) == x["decision"])
        per_run[r] = {
            "wall_time_s": run_meta.get(r, {}).get("wall_time_s"),
            "latency_total_ms": dist([x["total_ms"] for x in recs]),
            "ttft_ms": dist([x["ttft_ms"] for x in recs]),
            "api_duration_ms": dist([res_meta(x, "duration_api_ms") for x in recs]),
            "cost_usd_estimate": round(sum(res_meta(x, "total_cost_usd") or 0 for x in recs), 4),
            "tokens": {
                "input": sum(x["input_tokens"] or 0 for x in u),
                "output": sum(x["output_tokens"] or 0 for x in u),
                "cache_creation_input": sum(x["cache_creation_input_tokens"] or 0 for x in u),
                "cache_read_input": sum(x["cache_read_input_tokens"] or 0 for x in u),
            },
            "error_attempts": run_meta.get(r, {}).get("n_error_attempts"),
            "models_returned": sorted({x["model_returned"] for x in recs if x["model_returned"]}),
            "stop_reasons": dict(Counter(x["stop_reason"] for x in recs)),
            "agreement_with_majority_pct": round(100 * agree / len(recs), 2) if recs else None,
        }

    walls = [p["wall_time_s"] for p in per_run.values() if p["wall_time_s"] is not None]
    overall = {
        "latency_total_ms": dist([x["total_ms"] for x in ok_records]),
        "ttft_ms": dist([x["ttft_ms"] for x in ok_records]),
        "api_duration_ms": dist([res_meta(x, "duration_api_ms") for x in ok_records]),
        "cost_usd_estimate_total": round(sum(res_meta(x, "total_cost_usd") or 0 for x in ok_records), 4),
        "isolation_check": isolation(ok_records),
        "wall_time_per_run_s": dist(walls),
        "output_tokens_per_call": dist([x["usage"]["output_tokens"] for x in ok_records]),
        "input_tokens_per_call": dist([x["usage"]["input_tokens"] for x in ok_records]),
        "error_attempts_total": sum(1 for x in all_records if x["status"] == "error"),
        "models_returned": sorted({x["model_returned"] for x in ok_records if x["model_returned"]}),
    }

    # Escolha da rodada para replay: a mais próxima da decisão majoritária; desempate pelo tempo total mais próximo da mediana.
    med_wall = st.median(walls) if walls else 0
    ranked = sorted(runs, key=lambda r: (-per_run[r]["agreement_with_majority_pct"],
                                          abs((per_run[r]["wall_time_s"] or 0) - med_wall)))
    chosen = ranked[0] if ranked else None
    selection = {
        "session_id": manifest["session_id"],
        "chosen_run": chosen,
        "rule": "maior concordância com a decisão majoritária entre as N rodadas; desempate pelo tempo total "
                "de rodada mais próximo da mediana",
        "chosen_run_agreement_with_majority_pct": per_run[chosen]["agreement_with_majority_pct"] if chosen else None,
        "chosen_run_wall_time_s": per_run[chosen]["wall_time_s"] if chosen else None,
        "median_wall_time_s": med_wall,
        "chosen_run_calls_jsonl_sha256": run_meta.get(chosen, {}).get("calls_jsonl_sha256"),
        "ranking": ranked,
    }

    summary = {"session_id": manifest["session_id"], "is_mock": manifest["is_mock"],
               "model": manifest["model_config"], "integrity": integrity, "agreement": agreement,
               "per_criterion": per_criterion,
               "overall": overall, "per_run": per_run, "replay_selection": selection}
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "replay_selection.json").write_text(json.dumps(selection, indent=2, ensure_ascii=False),
                                                   encoding="utf-8")
    if items_rows:
        with open(out_dir / "items.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(items_rows[0]))
            w.writeheader()
            w.writerows(items_rows)

    # Relatório legível
    L = []
    if manifest["is_mock"]:
        L.append("> **ATENÇÃO: sessão MOCK — dados simulados, não usar no experimento.**\n")
    L += [f"# Relatório da sessão {manifest['session_id']}", "",
          f"- Modelo solicitado: `{manifest['model_config']['id']}`; retornado: {', '.join(overall['models_returned'])}",
          f"- Parâmetros: {json.dumps({k: v for k, v in manifest['model_config'].items() if k != 'id'})}",
          f"- Prompt caching: {manifest['prompt_caching']}; pausa entre rodadas: {manifest['pause_between_runs_s']} s",
          f"- Rodadas: {len(runs)}; itens por rodada: {n_items} "
          f"({len(manifest['criteria_sets'])} conjuntos de critérios × {manifest['n_papers']} artigos)",
          f"- Integridade da cadeia de hashes: "
          f"{'OK em todas as rodadas' if all(v['chain_ok'] for v in integrity.values()) else 'FALHOU — ver summary.json'}",
          "", "## Estabilidade das decisões entre rodadas", "",
          f"- Itens com decisão unânime: {agreement['unanimous_items_pct']}%",
          f"- Itens com inversão include↔exclude em alguma rodada: {agreement['include_exclude_flip_items_pct']}%",
          f"- Fleiss' κ entre rodadas: {agreement['fleiss_kappa_across_runs']}",
          f"- Respostas com algum critério sem Yes/No válido (error): {agreement['parse_errors']}; "
          f"respostas só com o JSON, sem texto extra: {agreement['format_strict_pct']}%",
          "", "## Estabilidade por critério (Yes/No)", "",
          "| Critério | Itens unânimes | Itens com maioria Yes | Chamadas divergentes | Fleiss' κ |", "|---|---|---|---|---|",
          *[f"| {c} | {v['unanimous_items_pct']}% | {v['items_majority_yes']} de {v['n_items']} | "
            f"{v['calls_deviating_from_majority']} de {v['n_calls']} | {v['fleiss_kappa']} |" for c, v in per_criterion.items()],
          "", "Respostas lidas por prompt.parse_criteria_response e decisão por prompt.is_selected (módulo do sistema).",
          "", "## Tempo e tokens", "",
          "| Rodada | Tempo total (s) | Latência p50 (ms) | p95 (ms) | TTFT p50 (ms) | Tokens in | Tokens out | Cache write | Cache read | Erros | Concordância c/ maioria |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in runs:
        p = per_run[r]
        L.append(f"| {r} | {p['wall_time_s']} | {p['latency_total_ms'].get('p50')} | {p['latency_total_ms'].get('p95')} | "
                 f"{p['ttft_ms'].get('p50')} | {p['tokens']['input']} | {p['tokens']['output']} | "
                 f"{p['tokens']['cache_creation_input']} | {p['tokens']['cache_read_input']} | {p['error_attempts']} | "
                 f"{p['agreement_with_majority_pct']}% |")
    wt = overall["wall_time_per_run_s"]
    L += ["", f"Tempo total por rodada: média {wt.get('mean')} s (dp {wt.get('sd')}), "
              f"mín {wt.get('min')} s, máx {wt.get('max')} s.",
          "", f"Duração reportada pela API (p50): {overall['api_duration_ms'].get('p50')} ms; "
              f"custo estimado total: US$ {overall['cost_usd_estimate_total']}.",
          "", "## Isolamento da sessão (claude_code)", "",
          (f"- Ferramentas carregadas: {overall['isolation_check']['tools_loaded'] or 'nenhuma'}; "
           f"MCP: {overall['isolation_check']['mcp_servers_loaded'] or 'nenhum'}; "
           f"plugins: {overall['isolation_check']['plugins_loaded'] or 'nenhum'}; "
           f"versões do Claude Code: {overall['isolation_check']['claude_code_versions']}; "
           f"turnos por chamada: {overall['isolation_check']['num_turns_distribution']}")
          if overall["isolation_check"] else "- não se aplica a este provedor",
          (f"- Calibração (prompt mínimo): {manifest['calibration_probe'].get('total_input_tokens')} tokens de entrada; "
           f"variáveis de ambiente aplicadas: {manifest.get('provider_env_overrides')}")
          if manifest.get("calibration_probe") else "- Calibração: não executada",
          "", "## Rodada escolhida para replay", "",
          f"- Rodada **{chosen}** — {selection['rule']}.",
          f"- SHA-256 do calls.jsonl dessa rodada: `{selection['chosen_run_calls_jsonl_sha256']}`", ""]
    (out_dir / "report.md").write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    main()
