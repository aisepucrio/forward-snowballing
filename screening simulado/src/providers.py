"""Adaptadores de provedor. Todos emitem o mesmo fluxo normalizado de eventos:

    ("start", {"response_id", "model_returned", "request_id", "usage_start"})
    ("delta", "texto")
    ("end",   {"stop_reason", "usage_end"})

Para adicionar outro provedor (OpenAI, Gemini, local...), implemente uma classe com o mesmo método stream().
"""
from __future__ import annotations

import hashlib
import random
import time


class AnthropicProvider:
    name = "anthropic"

    def __init__(self):
        import anthropic  # importado aqui para o modo mock não exigir o SDK

        self.sdk_version = anthropic.__version__
        # A chave vem da variável de ambiente ANTHROPIC_API_KEY e nunca é registrada nos logs.
        self.client = anthropic.Anthropic(max_retries=0)  # retries são feitos e registrados por nós

    def stream(self, *, model: dict, system_text: str, user_text: str, use_cache: bool):
        system_block = {"type": "text", "text": system_text}
        if use_cache:
            system_block["cache_control"] = {"type": "ephemeral"}
        params = {
            "model": model["id"],
            "max_tokens": model["max_tokens"],
            "system": [system_block],
            "messages": [{"role": "user", "content": user_text}],
            "stream": True,
        }
        for key in ("temperature", "top_p", "top_k"):
            if key in model:
                params[key] = model[key]

        stream = self.client.messages.create(**params)
        request_id = stream.response.headers.get("request-id")
        try:
            for event in stream:
                if event.type == "message_start":
                    msg = event.message
                    yield "start", {
                        "response_id": msg.id,
                        "model_returned": msg.model,
                        "request_id": request_id,
                        "usage_start": msg.usage.model_dump(),
                    }
                elif event.type == "content_block_delta" and getattr(event.delta, "type", "") == "text_delta":
                    yield "delta", event.delta.text
                elif event.type == "message_delta":
                    yield "end", {
                        "stop_reason": event.delta.stop_reason,
                        "usage_end": event.usage.model_dump(),
                    }
        finally:
            stream.close()


class MockProvider:
    """Provedor falso, só para testar o pipeline sem custo. NUNCA usar como dado do experimento."""

    name = "mock"
    sdk_version = "mock"

    def __init__(self, seed: int = 0):
        self.rng = random.Random(seed)

    def stream(self, *, model: dict, system_text: str, user_text: str, use_cache: bool):
        h = int(hashlib.sha256((system_text + user_text).encode()).hexdigest(), 16)
        base = ["include", "exclude", "uncertain"][h % 3]
        decision = base if self.rng.random() > 0.15 else self.rng.choice(["include", "exclude", "uncertain"])
        text = '{"decision": "%s", "criteria_triggered": ["IC1"], "justification": "resposta simulada"}' % decision
        time.sleep(self.rng.uniform(0.05, 0.15))
        in_tok = len((system_text + user_text).split())
        yield "start", {
            "response_id": f"mock_{h % 10**8}",
            "model_returned": model["id"],
            "request_id": f"mockreq_{self.rng.randrange(10**8)}",
            "usage_start": {"input_tokens": in_tok, "output_tokens": 1,
                            "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0},
        }
        for i in range(0, len(text), 8):
            time.sleep(self.rng.uniform(0.005, 0.02))
            yield "delta", text[i:i + 8]
        yield "end", {"stop_reason": "end_turn", "usage_end": {"output_tokens": len(text) // 4}}


class ClaudeCodeError(RuntimeError):
    pass


class ClaudeCodeProvider:
    """Roda cada classificação como uma sessão nova de `claude -p` (assinatura do Claude Code, sem chave de API).

    Garantias de isolamento usadas:
      --system-prompt-file   substitui TODO o prompt de sistema padrão do Claude Code pelo nosso
      --disallowedTools "*"  remove todas as ferramentas do contexto
      --strict-mcp-config    não carrega servidores MCP
      --disable-slash-commands, --setting-sources project (num diretório vazio): não carrega hooks/skills do usuário
      --no-session-persistence, --max-turns 1: sessão descartável de um único turno
    O evento system/init (ferramentas, MCP, plugins, versão) e o fluxo bruto completo são gravados para auditoria.

    Limitação a declarar no artigo: o Claude Code não expõe temperature/top_p; o esforço (--effort) é fixado e registrado.
    """

    name = "claude_code"

    def __init__(self, cfg: dict, root):
        import os
        import shutil
        import subprocess
        from pathlib import Path

        cc = cfg.get("claude_code", {})
        exe = cc.get("executable", "claude")
        if isinstance(exe, list):  # caminhos relativos ao projeto viram absolutos (o processo roda no workdir)
            self.cmd = [str(Path(root) / x) if (Path(root) / x).exists() else x for x in exe]
        else:
            found = shutil.which(exe) or (exe if Path(exe).is_file() else None)
            if not found and exe == "claude":
                home = Path.home()
                appdata = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
                localapp = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
                for cand in (home / ".local" / "bin" / "claude.exe", home / ".local" / "bin" / "claude",
                             appdata / "npm" / "claude.cmd", localapp / "npm" / "claude.cmd",
                             home / ".claude" / "local" / "claude.exe", home / ".claude" / "local" / "claude"):
                    if cand.is_file():
                        found = str(cand)
                        break
            if not found:
                raise SystemExit(
                    f"Executável do Claude Code não encontrado ('{exe}').\n"
                    "No PowerShell, rode:  Get-Command claude  (ou  where.exe claude)\n"
                    "e coloque o caminho completo em config/experiment.yaml -> claude_code.executable.\n"
                    "Se não aparecer nada, o CLI não está instalado: veja https://code.claude.com/docs/en/setup")
            self.cmd = [found]
        self.effort = cc.get("effort")
        self.setting_sources = cc.get("setting_sources", "project")
        self.extra_args = cc.get("extra_args", [])
        self.env_overrides = {str(k): str(v) for k, v in (cc.get("env") or {}).items()}
        self.env = {**os.environ, **self.env_overrides}
        self.workdir = Path(root) / cc.get("workdir", "runs/_cc_workdir")
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.tmpdir = Path(root) / "runs" / "_cc_tmp"
        self.tmpdir.mkdir(parents=True, exist_ok=True)
        try:
            out = subprocess.run(self.cmd + ["--version"], capture_output=True, text=True,
                                 encoding="utf-8", timeout=60, env=self.env)
        except Exception as e:
            raise SystemExit(f"Não consegui executar {self.cmd[0]} --version: {type(e).__name__}: {e}")
        if out.returncode != 0:
            raise SystemExit(f"{self.cmd[0]} --version falhou (exit={out.returncode}): {out.stderr.strip()[:500]}")
        self.sdk_version = (out.stdout or out.stderr).strip()
        self.executable_path = self.cmd[0]

    def build_args(self, model: dict, system_file) -> list[str]:
        args = ["-p", "--model", model["id"],
                "--system-prompt-file", str(system_file),
                "--disallowedTools", "*",
                "--strict-mcp-config", "--disable-slash-commands",
                "--setting-sources", self.setting_sources,
                "--no-session-persistence", "--max-turns", "1",
                "--output-format", "stream-json", "--verbose", "--include-partial-messages"]
        if self.effort:
            args += ["--effort", self.effort]
        return args + list(self.extra_args)

    def stream(self, *, model: dict, system_text: str, user_text: str, use_cache: bool):
        import json
        import os
        import subprocess
        import tempfile

        fd, sys_path = tempfile.mkstemp(suffix=".md", dir=self.tmpdir)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(system_text)
        args = self.build_args(model, sys_path)
        raw_lines, result, init, retries = [], None, None, []
        started = False
        try:
            proc = subprocess.Popen(self.cmd + args, cwd=self.workdir, env=self.env, stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, encoding="utf-8", bufsize=1)
            proc.stdin.write(user_text)  # a mensagem do usuário vai por stdin: sem problemas de aspas no Windows
            proc.stdin.close()
            for line in proc.stdout:
                line = line.rstrip("\n")
                if not line.strip():
                    continue
                raw_lines.append({"t_ms": None, "line": line})  # t_ms preenchido por call_once
                yield "raw_line", raw_lines[-1]
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                t = ev.get("type")
                if t == "system" and ev.get("subtype") == "init":
                    init = ev
                elif t == "system" and ev.get("subtype") == "api_retry":
                    retries.append(ev)
                elif t == "stream_event" and ev.get("parent_tool_use_id") is None:
                    e = ev.get("event", {})
                    et = e.get("type")
                    if et == "message_start":
                        m = e.get("message", {})
                        started = True
                        yield "start", {"response_id": m.get("id"), "model_returned": m.get("model"),
                                        "request_id": None, "usage_start": m.get("usage", {})}
                    elif et == "content_block_delta":
                        d = e.get("delta", {})
                        if d.get("type") == "text_delta":
                            yield "delta", d.get("text", "")
                        elif d.get("type") == "thinking_delta":
                            yield "thinking_delta", d.get("thinking", "")
                    elif et == "message_delta":
                        yield "end", {"stop_reason": e.get("delta", {}).get("stop_reason"),
                                      "usage_end": e.get("usage", {})}
                elif t == "result":
                    result = ev
            stderr = proc.stderr.read()
            code = proc.wait()
        finally:
            try:
                os.remove(sys_path)
            except OSError:
                pass

        meta = {
            "cli_args": args[:args.index("--system-prompt-file") + 1] + ["<arquivo temporário>"]
                        + args[args.index("--system-prompt-file") + 2:],
            "env_overrides": self.env_overrides,
            "exit_code": code,
            "stderr": stderr[-4000:],
            "init": {k: init.get(k) for k in ("model", "tools", "mcp_servers", "plugins", "claude_code_version",
                                              "permissionMode", "session_id", "apiKeySource", "slash_commands",
                                              "output_style")} if init else None,
            "api_retries": retries,
            "result": {k: result.get(k) for k in ("subtype", "is_error", "duration_ms", "duration_api_ms",
                                                  "num_turns", "total_cost_usd", "usage", "modelUsage",
                                                  "session_id", "permission_denials")} if result else None,
        }
        yield "meta", meta
        if code != 0 or not result or result.get("is_error") or not started:
            reason = (result or {}).get("result") or (result or {}).get("subtype") or stderr[-500:] or "sem resultado"
            raise ClaudeCodeError(f"claude -p falhou (exit={code}): {reason}")


def make_provider(name: str, seed: int = 0, cfg: dict | None = None, root=None):
    if name == "anthropic":
        return AnthropicProvider()
    if name == "claude_code":
        return ClaudeCodeProvider(cfg or {}, root)
    if name == "mock":
        return MockProvider(seed)
    raise ValueError(f"provedor desconhecido: {name}")
