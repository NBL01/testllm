"""The `http` target: a configured JSON request template and response paths behind the normalized result."""

from __future__ import annotations

import base64
import json
import os
import re
import ssl
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

import httpx

from llm_reliability_analytics.models.config import RUN_SLOTS, SAVED_KEY, HttpTarget, Settings, TargetConfig
from llm_reliability_analytics.runner.llm_client import (
    BaseLLMClient,
    LLMAuthenticationError,
    LLMClientError,
    LLMConnectionError,
    LLMGeneration,
    LLMModelNotFoundError,
    LLMRequestError,
    LLMServiceUnavailableError,
    streamed_documents,
)
from llm_reliability_analytics.runner.resend import BUSY_STATUS, RESENDS, send

SNIPPET = 300
MAX_BODY_BYTES = 1_048_576
_SLOT = re.compile(r"\{\{(\w+)\}\}")
_STEP = re.compile(r"\[(\d+|\*)\]|([^.\[\]$\s]+)")


class _Mismatch(Exception):
    """The response does not have the configured shape; the text names expected and received."""


def _secret(target_id: str, field_name: str, var: str) -> str:
    where = f"targets.{target_id}.http.auth.{field_name}"
    value = os.getenv(var, "").strip()
    if not value:
        raise ValueError(f"{where}: environment variable {var} is not set")
    if not (value.isascii() and value.isprintable()):
        raise ValueError(f"{where}: environment variable {var} must hold printable ASCII")
    return value


def _ssl_context(target_id: str, http: HttpTarget) -> ssl.SSLContext | bool:
    if not (http.ca_bundle or http.client_cert):
        return True
    for key in ("ca_bundle", "client_cert", "client_key"):
        path = getattr(http, key)
        if path and not os.path.isfile(path):
            raise ValueError(f"targets.{target_id}.http.{key}: cannot load {path}: file not found")
    try:
        context = ssl.create_default_context(cafile=http.ca_bundle) if http.ca_bundle else httpx.create_ssl_context()
    except OSError as exc:
        raise ValueError(f"targets.{target_id}.http.ca_bundle: cannot load {http.ca_bundle}: {exc.strerror or type(exc).__name__}") from None
    if http.client_cert:
        try:
            context.load_cert_chain(http.client_cert, http.client_key, password="")
        except OSError:
            raise ValueError(f"targets.{target_id}.http.client_cert: cannot load {http.client_cert}: invalid certificate or key, "
                             "or an encrypted key (not supported)") from None
    return context


def build_http_client(target: TargetConfig, timeout_seconds: float = 30.0, settings: Settings | None = None,
                      temperature: float = 0.0, max_tokens: int = 128) -> HttpTargetClient:
    """Reads the env-var secrets and TLS files now, so a missing one fails before any request."""
    http = target.http
    if http is None:
        raise ValueError(f"targets.{target.id}.http: required for provider http")
    settings = target.settings if settings is None else settings
    if settings.keys() - http.setting_slots() or http.setting_slots() - settings.keys() - RUN_SLOTS:
        raise ValueError(f"targets.{target.id}.http.body has the slots {sorted(http.setting_slots())}, but the job has the settings "
                         f"{sorted(settings)}; the target changed, so create a new job.")
    auth, headers, secrets = http.auth, {}, []
    key_source = f"targets.{target.id}.http.auth"
    if auth is not None and auth.type == "basic":
        user = _secret(target.id, "username_env", auth.username_env)
        password = _secret(target.id, "password_env", auth.password_env)
        if ":" in user:
            raise ValueError(f"targets.{target.id}.http.auth.username_env: environment variable {auth.username_env} must not contain ':'")
        credential = base64.b64encode(f"{user}:{password}".encode()).decode()
        headers, secrets = {"Authorization": f"Basic {credential}"}, [password, credential]
        key_source = f"{auth.username_env} and {auth.password_env} ({key_source})"
    elif auth is not None:
        token = target.saved_key or _secret(target.id, "token_env", auth.token_env)
        headers = {"Authorization": f"Bearer {token}"} if auth.type == "bearer" else {auth.header: token}
        secrets = [token]
        key_source = SAVED_KEY if target.saved_key else f"{auth.token_env} ({key_source}.token_env)"
    return HttpTargetClient(
        target_id=target.id, model_name=target.model, http=http, timeout_seconds=timeout_seconds, key_source=key_source,
        values={"temperature": temperature, "max_tokens": max_tokens, **settings},
        auth_headers=headers, secrets=sorted(secrets, key=len, reverse=True), verify=_ssl_context(target.id, http))


def _render(node: Any, values: dict[str, Any]) -> Any:
    if isinstance(node, str):
        whole = _SLOT.fullmatch(node)
        return values[whole.group(1)] if whole else _SLOT.sub(lambda match: str(values[match.group(1)]), node)
    if isinstance(node, dict):
        return {key: _render(value, values) for key, value in node.items()}
    if isinstance(node, list):
        return [_render(value, values) for value in node]
    return node


def _describe(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "a boolean"
    if isinstance(value, (int, float)):
        return "a number"
    if isinstance(value, str):
        return "a string"
    if isinstance(value, list):
        return f"an array of {len(value)} items"
    return f"an object with keys {', '.join(list(value)[:10])}" if value else "an empty object"


def _walk(body: Any, path: str) -> tuple[Any, str]:
    """The value at the path and where it was found; with [*] the list of everything the path reaches."""
    nodes = [(body, "$")]
    for index, key in _STEP.findall(path):
        found, problem = [], None
        for node, here in nodes:
            if index == "*" and isinstance(node, list):
                found += [(item, f"{here}[{number}]") for number, item in enumerate(node)]
            elif index not in ("", "*") and isinstance(node, list) and int(index) < len(node):
                found.append((node[int(index)], f"{here}[{index}]"))
            elif key and isinstance(node, dict) and key in node:
                found.append((node[key], f"{here}.{key}"))
            else:
                wanted = f"an object with key '{key}'" if key else "an array" if index == "*" else f"an array with index {index}"
                problem = problem or f"expected {wanted} at {here}, received {_describe(node)}"
        if problem and not found:
            raise _Mismatch(problem)
        nodes = found  # items of a [*] list without the next key are skipped, as long as one has it
    return ([node for node, _ in nodes], path) if "[*]" in path else nodes[0]


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _document(text: str) -> tuple[Any, bool]:
    """The reply, and whether it is the list of events of a stream."""
    try:
        return json.loads(text), False
    except json.JSONDecodeError:
        if not (events := streamed_documents(text)):
            raise
        return events, True


def _output(body: Any, path: str, streamed: bool = False) -> str:
    try:
        value, here = _walk(body, path)
        if value is None:
            raise _Mismatch(f"expected a value at {here}, received null")
    except _Mismatch as exc:
        raise _Mismatch(f"response.output path '{path}': {exc}") from None
    if "[*]" not in path:
        return _text(value)
    items = [item for item in value if item is not None]
    return "".join(item if isinstance(item, str) else _text(item) for item in items).strip() if streamed else "\n".join(map(_text, items))


def _array(body: Any, path: str | None, label: str, missing: dict[str, str] | None = None, empty: bool = False) -> list[Any] | None:
    if path is None:
        return None
    try:
        value, here = _walk(body, path)
    except _Mismatch as exc:
        if missing is not None:
            missing[label] = f"response.{label} path '{path}': {exc}" + (" (counted as none used)" if empty else "")
        return [] if empty else None
    if value is not None and not isinstance(value, list):
        raise _Mismatch(f"response.{label} path '{path}': expected an array at {here}, received {_describe(value)}")
    return [item for item in value if item not in (None, "")] if "[*]" in path else value


def _tls_failure(exc: BaseException | None) -> bool:
    while exc is not None:
        if isinstance(exc, ssl.SSLCertVerificationError):
            return True
        exc = exc.__cause__ or exc.__context__
    return False


@dataclass
class HttpTargetClient(BaseLLMClient):
    """Sends the configured JSON request per prompt; credentials come from env vars and are scrubbed from every response."""

    target_id: str
    model_name: str
    http: HttpTarget
    timeout_seconds: float
    key_source: str
    values: dict[str, Any]
    auth_headers: dict[str, str] = field(repr=False)
    secrets: list[str] = field(repr=False)
    verify: ssl.SSLContext | bool = field(repr=False)

    def generate(self, prompt: str) -> str:
        return self.generate_with_metadata(prompt).text

    def _scrub(self, text: str) -> str:
        for secret in self.secrets:
            text = text.replace(secret, "[redacted]")
        return text

    def _error(self, error_class: type[LLMClientError], text: str, *, body: str | None = None,
               status: int | None = None, tries: int = 1) -> LLMClientError:
        snippet = f"; body: {body[:SNIPPET]}" if body else ""
        error = error_class(f"http target '{self.target_id}': {text}{snippet}")
        error.generation = LLMGeneration(text="", raw=body, metadata={"status_code": status, "tries": tries})
        return error

    def _accepts(self, status: int) -> bool:
        return status in self.http.validate_status if self.http.validate_status else 200 <= status < 300

    def generate_with_metadata(self, prompt: str, seed: int | None = None) -> LLMGeneration:
        url, timeout = self.http.url, self.timeout_seconds
        body = _render(self.http.body, {"session_id": str(uuid4()), **self.values, "prompt": prompt, "seed": seed})
        headers = {**self.http.headers, **self.auth_headers}
        try:
            with httpx.Client(timeout=timeout, verify=self.verify) as client:
                response, tries = send(lambda: client.request(self.http.method, url, json=body, headers=headers), self._accepts)
        except httpx.ConnectTimeout:
            raise self._error(LLMConnectionError, f"no connection to {url} within {timeout:g} s") from None
        except httpx.TimeoutException:
            raise self._error(LLMServiceUnavailableError, f"timed out after {timeout:g} s") from None
        except (httpx.NetworkError, httpx.ProxyError, httpx.RemoteProtocolError) as exc:
            name, tries = type(exc).__name__, RESENDS + 1
            if not isinstance(exc, (httpx.ConnectError, httpx.ProxyError)):
                raise self._error(LLMServiceUnavailableError, f"the connection failed {tries} times ({name})", tries=tries) from None
            if _tls_failure(exc):
                text = f"TLS certificate verification failed for {url}; set targets.{self.target_id}.http.ca_bundle or SSL_CERT_FILE"
            else:
                text = f"not reachable at {url} ({name}); for an internal host check NO_PROXY"
            raise self._error(LLMConnectionError, text, tries=tries) from None
        except httpx.HTTPError as exc:
            raise self._error(LLMRequestError, f"the request failed ({type(exc).__name__})") from None
        status, text = response.status_code, self._scrub(response.text)

        def fail(error_class: type[LLMClientError], message: str) -> LLMClientError:
            return self._error(error_class, message, body=text, status=status, tries=tries)

        if not self._accepts(status):
            if status in (401, 403):
                raise fail(LLMAuthenticationError, f"rejected the credentials (HTTP {status}); check {self.key_source}")
            if status == 404:
                raise fail(LLMModelNotFoundError, f"HTTP 404 from {url}; check targets.{self.target_id}.http.url")
            wanted = ", ".join(map(str, self.http.validate_status)) if self.http.validate_status else "2xx"
            after = f" after {tries} tries" if tries > 1 else ""
            raise fail(LLMServiceUnavailableError if status in BUSY_STATUS else LLMRequestError,
                       f"expected HTTP {wanted}, received HTTP {status}{after}")
        if len(response.content) > MAX_BODY_BYTES:
            raise fail(LLMRequestError, f"expected a body of at most {MAX_BODY_BYTES} bytes, received {len(response.content)}")
        try:
            document, streamed = _document(text)
        except (ValueError, RecursionError):
            content_type = self._scrub(response.headers.get("content-type", "none"))[:100]
            raise fail(LLMRequestError, f"expected a JSON body, received Content-Type {content_type}") from None
        try:
            answer, missing = _output(document, self.http.response.output, streamed), {}
            contexts = _array(document, self.http.response.contexts, "contexts", missing, self.http.response.missing_is_empty)
            tool_calls = _array(document, self.http.response.tool_calls, "tool_calls", missing, self.http.response.missing_is_empty)
        except _Mismatch as exc:
            hint = f"; the reply is a stream of {len(document)} events, so paths start with [*]" if streamed else ""
            raise fail(LLMRequestError, f"{exc}{hint}") from None
        return LLMGeneration(text=answer, metadata={"status_code": status, "tries": tries, **({"missing": missing} if missing else {})},
                             raw=text, contexts=contexts, tool_calls=tool_calls)
