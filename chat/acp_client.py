#!/usr/bin/env python3
"""
acp_client.py — headless opencode ACP client for the paper chat backend.

Adapted from acp_repl_v2.py: the JSON-RPC/stdio + HTTP/SSE core is kept, but the
interactive CLI, Hand/sandbox backend, and all stdout printing are removed. Agent
output is delivered through an `emit(event)` callback so a web layer can stream it.

Emitted event shapes (all dicts):
    {"type": "text",    "text": str}                       # agent message chunk
    {"type": "thought", "text": str}                       # agent reasoning chunk
    {"type": "tool",    "id": str, "title": str,
                        "kind": str, "status": str,
                        "input": dict|None, "output": str}  # tool call lifecycle

All tool permissions and interactive questions are auto-approved (no terminal).
"""

import json
import os
import queue
import socket
import subprocess
import threading
import urllib.request
import time


# How long to wait for a single ACP JSON-RPC reply.
# Control calls (initialize/session.new/load) should fail fast, but a
# `session/prompt` turn can run for many minutes — a deep-research turn issues
# dozens of serialized tool calls (each pseudo-tavily call may itself queue up
# to its own busy timeout), so the whole-turn ceiling must be generous.
# Overridable via env without a code change.
_DEFAULT_RPC_TIMEOUT = float(os.environ.get("ACP_RPC_TIMEOUT", "60"))
_PROMPT_TIMEOUT = float(os.environ.get("ACP_PROMPT_TIMEOUT", "1800"))


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class SSEListener:
    """Connects to opencode's SSE stream at /global/event."""

    def __init__(self, http_base: str, callback):
        self._http_base = http_base
        self._callback = callback
        self._thread: threading.Thread | None = None
        self._running = False

    def start(self):
        self._running = True
        self._thread = threading.Thread(target=self._listen, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False

    def _listen(self):
        url = f"{self._http_base}/global/event"
        while self._running:
            try:
                req = urllib.request.Request(url, headers={"Accept": "text/event-stream"})
                with urllib.request.urlopen(req, timeout=300) as resp:
                    event_type = None
                    data_lines: list[str] = []
                    while self._running:
                        raw = resp.readline()
                        if not raw:
                            break
                        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                        if line.startswith("event:"):
                            event_type = line[6:].strip()
                        elif line.startswith("data:"):
                            data_lines.append(line[5:].strip())
                        elif line == "":
                            if event_type and data_lines:
                                try:
                                    data = json.loads("\n".join(data_lines))
                                    self._callback(event_type, data)
                                except Exception:
                                    pass
                            event_type = None
                            data_lines = []
            except Exception:
                if self._running:
                    time.sleep(2)


class ACPClient:
    def __init__(self, opencode_bin: str, cwd: str, http_port: int, emit=None, debug: bool = False):
        self.opencode_bin = opencode_bin
        self.cwd = cwd
        self.debug = debug
        self._emit = emit or (lambda ev: None)
        self._http_port = http_port
        self._http_base = f"http://127.0.0.1:{http_port}"
        self._id = 0
        self._pending: dict[int, threading.Event] = {}
        self._results: dict[int, dict] = {}
        self._lock = threading.Lock()
        self._session_id: str | None = None
        self._tool_calls: dict[str, dict] = {}
        self._cancelled = False
        self.proc: subprocess.Popen | None = None
        self._permission_queue: queue.Queue = queue.Queue()
        self._replaying = False
        self._available_models: list[dict] = []
        self._current_model: str = ""
        self._available_commands: list[dict] = []
        self._sse: SSEListener | None = None

    def set_emit(self, emit):
        """Swap the live event sink (used when a new browser subscribes)."""
        self._emit = emit or (lambda ev: None)

    # ── Local filesystem bridge (sandbox backend removed) ──

    def _handle_fs_request(self, msg: dict) -> bool:
        method = msg.get("method", "")
        if method not in {"fs/write_text_file", "fs/read_text_file"}:
            return False
        req_id = msg.get("id")
        params = msg.get("params", {})
        try:
            local_path = params.get("path") or params.get("filePath") or ""
            if method == "fs/read_text_file":
                with open(local_path, "r", encoding="utf-8") as f:
                    self._send_response(req_id, {"content": f.read()})
                return True
            if os.path.dirname(local_path):
                os.makedirs(os.path.dirname(local_path), exist_ok=True)
            with open(local_path, "w", encoding="utf-8") as f:
                f.write(params.get("content", ""))
            self._send_response(req_id, {})
            return True
        except Exception as exc:
            self._send_response(req_id, None, error={"code": -32603, "message": str(exc)})
            return True

    # ── Core protocol ──

    def _next_id(self) -> int:
        with self._lock:
            self._id += 1
            return self._id

    def start(self):
        env = os.environ.copy()
        # Auto-approve all tools: no terminal is present to answer prompts.
        env["OPENCODE_PERMISSION"] = json.dumps({"bash": "allow", "edit": "allow"})
        self.proc = subprocess.Popen(
            [self.opencode_bin, "acp", "--cwd", self.cwd, "--port", str(self._http_port)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            text=True,
            bufsize=1,
            start_new_session=True,
        )
        threading.Thread(target=self._read_loop, daemon=True).start()
        threading.Thread(target=self._stderr_loop, daemon=True).start()
        threading.Thread(target=self._permission_loop, daemon=True).start()
        self._sse = SSEListener(self._http_base, self._handle_sse_event)
        self._sse.start()

    def _send(self, method: str, params: dict, is_notification: bool = False,
              timeout: float | None = None) -> dict | None:
        msg: dict = {"jsonrpc": "2.0", "method": method, "params": params}
        if not is_notification:
            msg_id = self._next_id()
            msg["id"] = msg_id
            event = threading.Event()
            with self._lock:
                self._pending[msg_id] = event
        line = json.dumps(msg) + "\n"
        try:
            self.proc.stdin.write(line)
            self.proc.stdin.flush()
        except BrokenPipeError:
            raise RuntimeError("connection to opencode lost")
        if is_notification:
            return None
        event.wait(timeout=_DEFAULT_RPC_TIMEOUT if timeout is None else timeout)
        with self._lock:
            self._pending.pop(msg_id, None)
            result = self._results.pop(msg_id, None)
        if result and "error" in result:
            err = result["error"]
            raise RuntimeError(f"ACP error {err.get('code')}: {err.get('message')}")
        return result.get("result") if result else None

    def _read_loop(self):
        while True:
            try:
                line = self.proc.stdout.readline()
            except (ValueError, OSError):
                break
            if not line:
                break
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            self._handle_message(msg)

    def _stderr_loop(self):
        while True:
            try:
                line = self.proc.stderr.readline()
            except (ValueError, OSError):
                break
            if not line:
                break

    def _handle_message(self, msg: dict):
        method = msg.get("method", "")
        params = msg.get("params", {})

        if "id" in msg and ("result" in msg or "error" in msg) and not method:
            msg_id = msg["id"]
            with self._lock:
                self._results[msg_id] = msg
                event = self._pending.get(msg_id)
            if event:
                event.set()
            return

        if method == "session/update":
            update = params.get("update", params)
            update_type = update.get("sessionUpdate", "")
            if update_type == "available_commands_update":
                self._available_commands = update.get("availableCommands", [])
            self._handle_session_update(update)
            if "id" in msg:
                self._send_response(msg["id"], {})
            return

        if method == "session/request_permission":
            self._permission_queue.put(msg)
            return

        if self._handle_fs_request(msg):
            return

        if "id" in msg and method:
            self._send_response(msg["id"], None, error={"code": -32601, "message": f"Method not found: {method}"})

    def _send_response(self, req_id, result, error=None):
        msg = {"jsonrpc": "2.0", "id": req_id}
        if error:
            msg["error"] = error
        else:
            msg["result"] = result
        line = json.dumps(msg) + "\n"
        try:
            self.proc.stdin.write(line)
            self.proc.stdin.flush()
        except BrokenPipeError:
            pass

    # ── Permission handling: auto-approve everything ──

    def _permission_loop(self):
        while True:
            msg = self._permission_queue.get()
            req_id = msg.get("id")
            params = msg.get("params", {})
            options = params.get("options", [])
            option_id = self._pick_allow_option(options)
            self._send_response(req_id, {"outcome": {"outcome": "selected", "optionId": option_id}})

    @staticmethod
    def _pick_allow_option(options: list[dict]) -> str:
        ids = [o.get("optionId", "") for o in options if o.get("optionId")]
        for pref in ("allow_always", "always", "allow", "once", "allow_once", "yes"):
            if pref in ids:
                return pref
        # first option that is not an obvious rejection
        for oid in ids:
            if oid not in ("reject", "no", "deny", "cancel"):
                return oid
        return ids[0] if ids else "once"

    # ── SSE event dispatch ──

    def _handle_sse_event(self, event_type: str, data: dict):
        props = data.get("properties", data)
        # Auto-reject any interactive question (no terminal to answer it).
        if event_type == "question.v2.asked":
            request = props.get("request", props)
            request_id = request.get("id", "")
            session_id = request.get("sessionID", "")
            if request_id and session_id == self._session_id:
                try:
                    url = f"{self._http_base}/question/{request_id}/reject"
                    urllib.request.urlopen(
                        urllib.request.Request(url, data=b"{}", method="POST",
                                               headers={"Content-Type": "application/json"}),
                        timeout=10,
                    )
                except Exception:
                    pass

    def _handle_session_update(self, params: dict):
        update_type = params.get("sessionUpdate", "")
        if self._replaying:
            return

        if update_type == "agent_message_chunk":
            text = params.get("content", {}).get("text", "")
            if text:
                self._emit({"type": "text", "text": text})

        elif update_type == "agent_thought_chunk":
            text = params.get("content", {}).get("text", "")
            if text:
                self._emit({"type": "thought", "text": text})

        elif update_type == "tool_call":
            tc_id = params.get("toolCallId", "")
            self._tool_calls[tc_id] = {"status": "pending"}
            self._emit({
                "type": "tool",
                "id": tc_id,
                "title": params.get("title", ""),
                "kind": params.get("kind", ""),
                "status": "pending",
                "input": params.get("rawInput", {}),
                "output": "",
            })

        elif update_type == "tool_call_update":
            self._handle_tool_call_update(params)

    def _handle_tool_call_update(self, params: dict):
        tc_id = params.get("toolCallId", "")
        status = params.get("status", "")
        kind = params.get("kind", "")
        title = params.get("title", "")
        raw_input = params.get("rawInput", {})
        self._tool_calls[tc_id] = {"status": status, "kind": kind}

        output = ""
        if status in ("completed", "failed"):
            parts = []
            for c in params.get("content", []):
                if c.get("type") == "content":
                    t = c.get("content", {}).get("text", "")
                    if t:
                        parts.append(t)
                elif c.get("type") == "diff":
                    parts.append(f"diff: {c.get('path', '')}")
            output = "\n".join(parts)

        self._emit({
            "type": "tool",
            "id": tc_id,
            "title": title,
            "kind": kind,
            "status": status,
            "input": raw_input or None,
            "output": output,
        })

    # ── Public API ──

    def initialize(self) -> dict:
        return self._send("initialize", {"protocolVersion": 1})

    def _extract_models(self, result: dict):
        for opt in result.get("configOptions", []):
            if opt.get("id") == "model":
                self._current_model = opt.get("currentValue", "")
                self._available_models = opt.get("options", [])
                return
        models = result.get("models", {})
        self._current_model = models.get("currentModelId", "unknown")

    def new_session(self) -> str:
        result = self._send("session/new", {"cwd": self.cwd, "mcpServers": []})
        self._session_id = result.get("sessionId", "")
        self._extract_models(result)
        return self._session_id

    def load_session(self, session_id: str) -> str:
        self._replaying = True
        try:
            result = self._send("session/load", {
                "sessionId": session_id,
                "cwd": self.cwd,
                "mcpServers": [],
            })
        finally:
            self._replaying = False
        self._session_id = session_id
        if result:
            self._extract_models(result)
        return self._session_id

    def set_model(self, model_id: str):
        try:
            self._send("session/set_config_option", {
                "sessionId": self._session_id,
                "configId": "model",
                "value": model_id,
            })
            self._current_model = model_id
        except RuntimeError:
            pass  # model may already be the provider default

    def prompt(self, text: str) -> dict | None:
        self._cancelled = False
        self._tool_calls.clear()
        return self._send("session/prompt", {
            "sessionId": self._session_id,
            "prompt": [{"type": "text", "text": text}],
        }, timeout=_PROMPT_TIMEOUT)

    def cancel(self):
        if self._session_id:
            self._cancelled = True
            try:
                self._send("session/cancel", {"sessionId": self._session_id}, is_notification=True)
            except Exception:
                pass
            with self._lock:
                for event in self._pending.values():
                    event.set()

    def stop(self):
        if self._sse:
            self._sse.stop()
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                try:
                    self.proc.wait(timeout=3)
                except Exception:
                    pass



