"""Agnes API client (OpenAI-compatible chat completions).

* The key stays server-side (environment / local .env); it is never sent to the browser.
* 429 and 5xx responses and network errors are retried with bounded exponential backoff
  (honouring Retry-After up to a cap), then the call fails with a typed AgnesError.
* Every call is recorded: task, requested and returned model ID, prompt version, latency,
  HTTP status, retries, tokens and cost (when prices are configured).
* A fault injector lets tests and the demo trigger API errors and malformed output on purpose.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any

import httpx

from .config import Settings

RETRY_STATUS = {429, 500, 502, 503, 504}
FAULT_MODES = ("none", "http_503", "http_429_then_ok", "malformed_json", "bad_quote", "timeout")


@dataclass
class CallRecord:
    task: str
    prompt_version: str
    model_requested: str
    model_returned: str | None = None
    status: str = "ok"  # ok | error
    http_status: int | None = None
    retries: int = 0
    latency_ms: float = 0.0
    tokens_in: int | None = None
    tokens_out: int | None = None
    cost_usd: float | None = None
    error: str | None = None
    fault: str = "none"

    def to_dict(self) -> dict:
        return asdict(self)


class AgnesError(Exception):
    def __init__(self, kind: str, detail: str, record: CallRecord | None = None, raw: str | None = None):
        super().__init__(f"{kind}: {detail}")
        self.kind = kind  # not_configured | http | timeout | network | invalid_json | schema
        self.detail = detail
        self.record = record
        self.raw = raw  # the model's reply, when it was received but failed validation


class AgnesClient:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None,
                 on_call: Callable[[CallRecord], None] | None = None, sleep: Callable[[float], None] = time.sleep):
        self.s = settings
        self.transport = transport
        self.on_call = on_call
        self.sleep = sleep
        self.fault = "none"
        self._fault_count = 0

    @property
    def configured(self) -> bool:
        return bool(self.s.agnes_api_key) or self.transport is not None

    def set_fault(self, mode: str) -> None:
        if mode not in FAULT_MODES:
            raise ValueError(f"fault must be one of {FAULT_MODES}")
        self.fault, self._fault_count = mode, 0

    # ------------------------------------------------------------------ core call
    def chat(self, task: str, prompt_version: str, messages: list[dict], max_tokens: int = 2000,
             parse: Callable[[str], Any] | None = None) -> tuple[Any, CallRecord]:
        """One Agnes call. With `parse`, the reply is validated inside the call, so a reply that fails
        validation is logged as an error (kind "schema") rather than as a successful call."""
        rec = CallRecord(task=task, prompt_version=prompt_version, model_requested=self.s.agnes_model, fault=self.fault)
        if not self.configured and self.fault == "none":
            rec.status, rec.error = "error", "AGNES_API_KEY is not set"
            self._emit(rec)
            raise AgnesError("not_configured", "Agnes API key is not configured on the server", rec)
        body = {"model": self.s.agnes_model, "messages": messages, "temperature": 0, "max_tokens": max_tokens}
        if parse is not None and self.s.agnes_json_mode:
            body["response_format"] = {"type": "json_object"}
        t0 = time.perf_counter()
        attempt = 0
        try:
            while True:
                try:
                    resp = self._post(body)
                except httpx.TimeoutException as e:
                    if attempt < self.s.agnes_max_retries:
                        attempt += 1
                        self.sleep(min(8.0, 2 ** (attempt - 1)))
                        continue
                    raise AgnesError("timeout", f"Agnes did not answer within {self.s.agnes_timeout_s}s ({e})", rec) from e
                except httpx.TransportError as e:
                    if attempt < self.s.agnes_max_retries:
                        attempt += 1
                        self.sleep(min(8.0, 2 ** (attempt - 1)))
                        continue
                    raise AgnesError("network", f"Could not reach Agnes: {e}", rec) from e
                rec.http_status = resp.status_code
                if resp.status_code in RETRY_STATUS and attempt < self.s.agnes_max_retries:
                    attempt += 1
                    ra = resp.headers.get("retry-after")
                    delay = float(ra) if ra and ra.replace(".", "", 1).isdigit() else 2 ** (attempt - 1)
                    self.sleep(min(10.0, delay))
                    continue
                if resp.status_code != 200:
                    raise AgnesError("http", f"Agnes returned HTTP {resp.status_code}: {resp.text[:200]}", rec)
                data = resp.json()
                text = data["choices"][0]["message"]["content"] or ""
                rec.model_returned = data.get("model")
                usage = data.get("usage") or {}
                rec.tokens_in, rec.tokens_out = usage.get("prompt_tokens"), usage.get("completion_tokens")
                if (self.s.agnes_price_in_per_mtok is not None and self.s.agnes_price_out_per_mtok is not None
                        and rec.tokens_in is not None and rec.tokens_out is not None):
                    rec.cost_usd = round(rec.tokens_in / 1e6 * self.s.agnes_price_in_per_mtok
                                         + rec.tokens_out / 1e6 * self.s.agnes_price_out_per_mtok, 6)
                if parse is None:
                    return text, rec
                try:
                    return parse(text), rec
                except Exception as e:  # noqa: BLE001 - any parse/validation failure is a schema error
                    raise AgnesError("schema", f"Invalid structured output: {str(e)[:300]}", rec, raw=text) from e
        except AgnesError as e:
            rec.status, rec.error = "error", e.detail
            raise
        except (KeyError, IndexError, ValueError) as e:
            rec.status, rec.error = "error", f"Unexpected response shape: {e}"
            raise AgnesError("invalid_json", rec.error, rec) from e
        finally:
            rec.retries = attempt
            rec.latency_ms = round((time.perf_counter() - t0) * 1000, 1)
            self._emit(rec)

    def _emit(self, rec: CallRecord) -> None:
        if self.on_call:
            self.on_call(rec)

    def _post(self, body: dict) -> httpx.Response:
        if self.fault != "none":
            injected = self._inject(body)
            if injected is not None:
                return injected
        with httpx.Client(transport=self.transport, timeout=self.s.agnes_timeout_s) as c:
            return c.post(f"{self.s.agnes_base_url}/chat/completions", json=body,
                          headers={"Authorization": f"Bearer {self.s.agnes_api_key or 'test'}"})

    def _inject(self, body: dict) -> httpx.Response | None:
        """Deterministic faults for tests and the demo. Labelled in every call record."""
        self._fault_count += 1
        req = httpx.Request("POST", f"{self.s.agnes_base_url}/chat/completions")
        if self.fault == "http_503":
            return httpx.Response(503, text="Service Unavailable (injected)", request=req)
        if self.fault == "http_429_then_ok" and self._fault_count == 1:
            return httpx.Response(429, headers={"retry-after": "0"}, text="Too Many Requests (injected)", request=req)
        if self.fault == "timeout":
            raise httpx.ReadTimeout("injected timeout", request=req)
        if self.fault in ("malformed_json", "bad_quote"):
            content = ('{"claims": [{"zone_id": "A", "need_type": "rescue", "quote": ' if self.fault == "malformed_json"
                       else json.dumps({"claims": [{"zone_id": "A", "need_type": "water", "quantity": 900, "unit": "litres",
                                                    "urgency": "critical", "quote": "900 litres of water needed urgently"}]}))
            return httpx.Response(200, json={"model": "fault-injector", "choices": [{"message": {"content": content}}],
                                             "usage": {"prompt_tokens": 0, "completion_tokens": 0}}, request=req)
        return None


def parse_json_object(text: str) -> dict:
    """Extract one JSON object from a model reply (tolerates ```json fences and surrounding prose)."""
    t = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if fence:
        t = fence.group(1).strip()
    if not t.startswith("{"):
        i, j = t.find("{"), t.rfind("}")
        if i == -1 or j <= i:
            raise ValueError("no JSON object in the reply")
        t = t[i: j + 1]
    obj = json.loads(t)
    if not isinstance(obj, dict):
        raise ValueError("reply is not a JSON object")
    return obj


def chat_json(client: AgnesClient, task: str, prompt_version: str, messages: list[dict],
              parse: Callable[[str], Any], max_tokens: int = 2000, repairs: int = 1) -> tuple[Any, CallRecord]:
    """Structured call with at most `repairs` re-asks when the reply fails validation.
    Each attempt is logged separately; a repair attempt carries the prompt version "<v>+repair"."""
    msgs = list(messages)
    version = prompt_version
    for attempt in range(repairs + 1):
        try:
            return client.chat(task, version, msgs, max_tokens, parse=parse)
        except AgnesError as e:
            if e.kind != "schema" or attempt == repairs or e.raw is None:
                raise
            msgs = messages + [
                {"role": "assistant", "content": e.raw[:6000]},
                {"role": "user", "content": f"That reply could not be used ({e.detail[:200]}). "
                                            "Reply again with only the corrected JSON object, nothing else."},
            ]
            version = f"{prompt_version}+repair"
    raise AssertionError("unreachable")
