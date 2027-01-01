#!/usr/bin/env python3
"""Minimal stdlib Streamable HTTP MCP client for Google Flow (`gflow-cli`).

Reads configuration from environment variables:
  - ``GFLOW_MCP_URL``   (default: ``https://gflow.aetherneo.com/mcp``)
  - ``GFLOW_MCP_TOKEN`` (required Bearer token; never hardcoded)

Note: ``gflow.aetherneo.com`` sits behind Cloudflare WAF, which rejects
Python's default ``Python-urllib`` User-Agent with HTTP 403 (error 1010).
All requests therefore send ``User-Agent: SoundBookWorker/1.0``.
"""
from __future__ import annotations

import http.client
import json
import os
import shutil
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


DEFAULT_GFLOW_MCP_URL = "https://gflow.aetherneo.com/mcp"
DEFAULT_GFLOW_MODEL = "veo-lite"
DEFAULT_USER_AGENT = "SoundBookWorker/1.0"
VEO_LITE_DURATIONS = (4, 6, 8)
PROTOCOL_VERSION = "2025-03-26"


def snap_veo_lite_duration(seconds: float | int) -> int:
    """Snap a requested shot duration to the nearest Veo 3.1 Lite clip length (4, 6, or 8s)."""
    try:
        value = float(seconds)
    except (TypeError, ValueError):
        return 6
    if value <= 0:
        return 4
    # Break exact ties toward the longer clip so trimming avoids looping.
    return min(VEO_LITE_DURATIONS, key=lambda d: (abs(d - value), -d))


def parse_mcp_response(raw: str) -> dict[str, Any]:
    """Parse either a plain JSON-RPC body or an SSE ``event: message`` stream."""
    text = (raw or "").strip()
    if not text:
        return {}
    if text.startswith("{"):
        return json.loads(text)
    last_payload: dict[str, Any] | None = None
    for line in text.splitlines():
        if line.startswith("data:"):
            chunk = line[5:].strip()
            if chunk and chunk.startswith("{"):
                last_payload = json.loads(chunk)
    if last_payload is None:
        raise RuntimeError(f"Unrecognized MCP response body: {text[:400]}")
    return last_payload


class SessionExpired(RuntimeError):
    """Raised when the remote MCP server returns HTTP 404 Session not found."""


class GFlowError(RuntimeError):
    """Typed RFC 9457 error raised when a gflow MCP tool reports ``isError``."""

    def __init__(
        self,
        message: str,
        *,
        error_type: str = "",
        title: str = "",
        detail: str = "",
        charged: str = "no",
        next_action: str = "none",
        retryable: bool = False,
        retry_after: float | None = None,
        exit_code: int | None = None,
        operation_id: str | None = None,
        docs: str | None = None,
        task_id: str | None = None,
        raw: Any = None,
    ) -> None:
        super().__init__(message)
        self.type = error_type
        self.title = title
        self.detail = detail
        self.charged = str(charged or "no").lower()
        self.next_action = str(next_action or "none").lower()
        self.retryable = bool(retryable)
        self.retry_after = retry_after
        self.exit_code = exit_code
        self.operation_id = operation_id
        self.docs = docs
        self.task_id = task_id
        self.raw = raw


def _parse_error_payload(detail: Any) -> dict[str, Any]:
    if isinstance(detail, dict):
        inner = detail.get("error")
        if isinstance(inner, dict):
            return inner
        return detail
    if isinstance(detail, list):
        for item in detail:
            if isinstance(item, dict) and item.get("type") == "text":
                txt = str(item.get("text") or "").strip()
                if txt.startswith("{"):
                    try:
                        parsed = json.loads(txt)
                        if isinstance(parsed, dict):
                            return _parse_error_payload(parsed)
                    except json.JSONDecodeError:
                        pass
                return {"detail": txt}
    if isinstance(detail, str):
        txt = detail.strip()
        if txt.startswith("{"):
            try:
                parsed = json.loads(txt)
                if isinstance(parsed, dict):
                    return _parse_error_payload(parsed)
            except json.JSONDecodeError:
                pass
        return {"detail": txt}
    return {"detail": str(detail)}


def _build_gflow_error(tool_name: str, detail: Any, *, task_id: str | None = None) -> GFlowError:
    err = _parse_error_payload(detail)
    retry_after_raw = err.get("retry_after")
    retry_after: float | None = None
    if retry_after_raw is not None:
        try:
            retry_after = float(retry_after_raw)
        except (TypeError, ValueError):
            retry_after = None
    exit_code_raw = err.get("exit_code")
    exit_code: int | None = None
    if exit_code_raw is not None:
        try:
            exit_code = int(exit_code_raw)
        except (TypeError, ValueError):
            exit_code = None
    error_type = str(err.get("type") or "")
    title = str(err.get("title") or "")
    msg_detail = str(err.get("detail") or err.get("message") or detail)
    charged = str(err.get("charged") or "no").lower()
    next_action = str(err.get("next_action") or "none").lower()
    return GFlowError(
        f"gflow tool {tool_name} failed: {detail}",
        error_type=error_type,
        title=title,
        detail=msg_detail,
        charged=charged,
        next_action=next_action,
        retryable=bool(err.get("retryable")),
        retry_after=retry_after,
        exit_code=exit_code,
        operation_id=str(err["operation_id"]) if err.get("operation_id") else None,
        docs=str(err["docs"]) if err.get("docs") else None,
        task_id=task_id,
        raw=detail,
    )


def _unwrap_tool_result(envelope: dict[str, Any], *, tool_name: str) -> dict[str, Any]:
    if "error" in envelope and envelope["error"]:
        err = envelope["error"]
        raise RuntimeError(f"MCP error calling {tool_name}: {err}")
    result = envelope.get("result")
    if not isinstance(result, dict):
        return {"raw": result}
    structured = result.get("structuredContent")
    if result.get("isError"):
        detail = structured if structured is not None else result.get("content")
        raise _build_gflow_error(tool_name, detail)
    if isinstance(structured, dict):
        return structured
    content = result.get("content")
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                txt = str(item.get("text") or "").strip()
                if txt.startswith("{"):
                    try:
                        parsed = json.loads(txt)
                        if isinstance(parsed, dict):
                            return parsed
                    except json.JSONDecodeError:
                        pass
                return {"text": txt}
    return result


class GFlowClient:
    """Streamable HTTP client for a remote ``gflow serve`` MCP endpoint."""

    def __init__(
        self,
        url: str | None = None,
        token: str | None = None,
        *,
        user_agent: str = DEFAULT_USER_AGENT,
        request_timeout_s: float = 120.0,
    ) -> None:
        self.url = (url or os.environ.get("GFLOW_MCP_URL") or DEFAULT_GFLOW_MCP_URL).strip()
        self.token = (token if token is not None else os.environ.get("GFLOW_MCP_TOKEN", "")).strip()
        self.user_agent = user_agent
        self.request_timeout_s = request_timeout_s
        self.session_id: str | None = None
        self._next_id = 1
        self._initialized = False

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": self.user_agent,
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        return headers

    def _post_jsonrpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        req_id = self._next_id
        self._next_id += 1
        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
        }
        if params is not None:
            payload["params"] = params
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self.url, data=body, headers=self._headers(), method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.request_timeout_s) as resp:
                sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
                if sid:
                    self.session_id = sid.strip()
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            msg = f"gflow MCP HTTP {exc.code} on {method}: {detail}"
            if exc.code == 404 and "Session not found" in detail:
                raise SessionExpired(msg) from exc
            raise RuntimeError(msg) from exc
        return parse_mcp_response(raw)

    def initialize(self) -> dict[str, Any]:
        if not self.token:
            raise RuntimeError("GFLOW_MCP_TOKEN is not set; cannot authenticate to gflow MCP server")
        envelope = self._post_jsonrpc(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {
                    "extensions": {
                        "io.modelcontextprotocol/tasks": {},
                    }
                },
                "clientInfo": {"name": "soundbook-worker", "version": "1.0"},
            },
        )
        if "error" in envelope and envelope["error"]:
            raise RuntimeError(f"gflow MCP initialize failed: {envelope['error']}")
        self._initialized = True
        return envelope.get("result") if isinstance(envelope.get("result"), dict) else {}

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        args = arguments or {}
        if not self._initialized:
            self.initialize()
        has_idem = bool(args.get("idempotency_key"))
        backoffs = (5.0, 15.0, 45.0)
        attempt = 0
        session_replayed = False
        while True:
            try:
                if not self._initialized:
                    self.initialize()
                envelope = self._post_jsonrpc(
                    "tools/call",
                    {"name": name, "arguments": args},
                )
                return _unwrap_tool_result(envelope, tool_name=name)
            except SessionExpired:
                if session_replayed:
                    raise
                session_replayed = True
                self._initialized = False
                self.session_id = None
                self.initialize()
                continue
            except (http.client.RemoteDisconnected, ConnectionResetError, urllib.error.URLError) as exc:
                if (
                    not has_idem
                    or isinstance(exc, urllib.error.HTTPError)
                    or attempt >= len(backoffs)
                ):
                    raise
                time.sleep(backoffs[attempt])
                attempt += 1
                self._initialized = False
                self.session_id = None

    def poll_task(
        self,
        task_id: str,
        *,
        timeout_s: float = 600.0,
        poll_interval_s: float = 5.0,
    ) -> dict[str, Any]:
        """Poll SEP-2663 ``tasks/get`` until the background generation finishes."""
        if not self._initialized:
            self.initialize()
        deadline = time.monotonic() + max(1.0, timeout_s)
        transient_errors = 0
        while True:
            try:
                envelope = self._post_jsonrpc("tasks/get", {"taskId": task_id})
                transient_errors = 0
            except SessionExpired:
                transient_errors += 1
                if transient_errors > 8 or time.monotonic() >= deadline:
                    raise
                self._initialized = False
                self.session_id = None
                self.initialize()
                continue
            except (urllib.error.URLError, TimeoutError, OSError):
                transient_errors += 1
                if transient_errors > 8 or time.monotonic() >= deadline:
                    raise
                time.sleep(min(20.0, 2.0 * transient_errors))
                continue
            if "error" in envelope and envelope["error"]:
                raise RuntimeError(f"gflow tasks/get failed for {task_id}: {envelope['error']}")
            result = envelope.get("result") if isinstance(envelope.get("result"), dict) else {}
            task = result.get("task") if isinstance(result.get("task"), dict) else result
            status = str(task.get("status") or "").lower()
            if status in ("completed", "done", "succeeded"):
                inner = task.get("result")
                if isinstance(inner, dict):
                    if inner.get("isError"):
                        detail = inner.get("structuredContent")
                        if detail is None:
                            detail = inner.get("content", inner)
                        raise _build_gflow_error(f"task:{task_id}", detail, task_id=task_id)
                    sc = inner.get("structuredContent")
                    if isinstance(sc, dict):
                        return sc
                    return _unwrap_tool_result({"result": inner}, tool_name=f"task:{task_id}")
                return task
            if status in ("failed", "cancelled", "canceled", "error"):
                raise GFlowError(
                    f"gflow task {task_id} ended with status={status}: {task.get('statusMessage') or task}",
                    error_type=status,
                    detail=str(task.get("statusMessage") or task),
                    charged=str(task.get("charged") or "no"),
                    next_action=str(task.get("next_action") or "none"),
                    task_id=task_id,
                    raw=task,
                )
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Timed out waiting for gflow task {task_id} (last status={status!r})")
            time.sleep(max(0.0, poll_interval_s))

    def generate_video(
        self,
        prompt: str,
        *,
        aspect: str = "16:9",
        duration: int = 6,
        model: str = DEFAULT_GFLOW_MODEL,
        max_credits: int = 0,
        mode: str = "t2v",
        initial_frame: str | None = None,
        end_frame: str | None = None,
        reference_images: list[str] | None = None,
        reference_entities: list[str] | None = None,
        reference_entity_names: list[str] | None = None,
        project: str | None = None,
        project_name: str | None = None,
        idempotency_key: str | None = None,
        count: int = 1,
        resolution: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        ui_mode: str | None = None,
        browser_visibility: str | None = None,
        out_file: str | None = None,
        wait: bool = False,
        timeout_s: float = 600.0,
        poll_interval_s: float = 5.0,
    ) -> dict[str, Any]:
        """Generate a video via ``gflow_generate_video``.

        Defaults to ``model='veo-lite'`` and ``max_credits=0`` so paid credits
        are never spent unless explicitly requested.
        """
        veo_duration = snap_veo_lite_duration(duration) if "lite" in model else int(duration)
        args: dict[str, Any] = {
            "prompt": prompt,
            "mode": mode,
            "aspect": aspect,
            "model": model,
            "duration": veo_duration,
            "max_credits": max(0, int(max_credits)),
            "count": max(1, int(count)),
            "wait": bool(wait),
        }
        if initial_frame:
            args["initial_frame"] = initial_frame
            if mode == "t2v":
                args["mode"] = "i2v"
        if end_frame:
            args["end_frame"] = end_frame
        if reference_images:
            args["reference_images"] = list(reference_images)
        if reference_entities:
            args["reference_entities"] = list(reference_entities)
        if reference_entity_names:
            args["reference_entity_names"] = list(reference_entity_names)
        if project:
            args["project"] = project
        elif project_name:
            args["project_name"] = project_name
        if idempotency_key:
            args["idempotency_key"] = idempotency_key
        if resolution:
            args["resolution"] = resolution
        if tools:
            args["tools"] = tools
        if ui_mode:
            args["ui_mode"] = ui_mode
        if browser_visibility:
            args["browser_visibility"] = browser_visibility
        if out_file:
            args["out_file"] = out_file
        result = self.call_tool("gflow_generate_video", args)
        if str(result.get("status") or "").lower() == "pending" and result.get("task_id"):
            return self.poll_task(
                str(result["task_id"]),
                timeout_s=timeout_s,
                poll_interval_s=poll_interval_s,
            )
        return result

    def generate_image(
        self,
        prompt: str,
        *,
        aspect: str = "16:9",
        model: str = "nano3",
        count: int = 1,
        reference_images: list[str] | None = None,
        reference_entities: list[str] | None = None,
        reference_entity_names: list[str] | None = None,
        project: str | None = None,
        project_name: str | None = None,
        collection: str | None = None,
        idempotency_key: str | None = None,
        resolution: str | None = None,
        thinking_level: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        ui_mode: str | None = None,
        browser_visibility: str | None = None,
        out_file: str | None = None,
        wait: bool = False,
        timeout_s: float = 300.0,
        poll_interval_s: float = 4.0,
    ) -> dict[str, Any]:
        """Generate 1-4 images via ``gflow_generate_image``."""
        args: dict[str, Any] = {
            "prompt": prompt,
            "aspect": aspect,
            "model": model,
            "count": max(1, min(4, int(count))),
            "wait": bool(wait),
        }
        if reference_images:
            args["reference_images"] = list(reference_images)
        if reference_entities:
            args["reference_entities"] = list(reference_entities)
        if reference_entity_names:
            args["reference_entity_names"] = list(reference_entity_names)
        if project:
            args["project"] = project
        elif project_name:
            args["project_name"] = project_name
        if collection:
            args["collection"] = collection
        if idempotency_key:
            args["idempotency_key"] = idempotency_key
        if resolution:
            args["resolution"] = resolution
        if thinking_level:
            args["thinking_level"] = thinking_level
        if tools:
            args["tools"] = tools
        if ui_mode:
            args["ui_mode"] = ui_mode
        if browser_visibility:
            args["browser_visibility"] = browser_visibility
        if out_file:
            args["out_file"] = out_file
        result = self.call_tool("gflow_generate_image", args)
        if str(result.get("status") or "").lower() == "pending" and result.get("task_id"):
            return self.poll_task(
                str(result["task_id"]),
                timeout_s=timeout_s,
                poll_interval_s=poll_interval_s,
            )
        return result

    def upscale_video(
        self,
        media_id: str,
        *,
        scale: str = "1080p",
        project: str | None = None,
        out_dir: str | None = None,
    ) -> dict[str, Any]:
        args: dict[str, Any] = {"media_id": media_id, "scale": scale}
        if project:
            args["project"] = project
        if out_dir:
            args["out_dir"] = out_dir
        return self.call_tool("gflow_upscale_video", args)

    def get_credits(self) -> dict[str, Any]:
        return self.call_tool("gflow_get_credits", {})

    def list_models(self) -> dict[str, Any]:
        return self.call_tool("gflow_list_models", {})

    def auth_status(self) -> dict[str, Any]:
        return self.call_tool("gflow_auth_status", {})

    def reconcile_task(self, task_id: str) -> dict[str, Any]:
        """Settle a lost ``wait=false`` task by reading its Flow project (0 credits, never resubmits)."""
        return self.call_tool("gflow_reconcile_task", {"task_id": task_id})

    def download_media(self, media_id: str, *, out_dir: str | None = None) -> dict[str, Any]:
        """Download an already-generated video clip from Flow by media ID (0 credits)."""
        args: dict[str, Any] = {"media_id": media_id}
        if out_dir:
            args["out_dir"] = out_dir
        return self.call_tool("gflow_download_media", args)

    def upload_image(
        self,
        path: str,
        *,
        project: str | None = None,
        collection: str | None = None,
    ) -> dict[str, Any]:
        """Upload one local image into a Google Flow project (0 credits) and return its media_id."""
        args: dict[str, Any] = {"path": path}
        if project:
            args["project"] = project
        if collection:
            args["collection"] = collection
        return self.call_tool("gflow_upload_image", args)

    def show_media(self, media_id: str) -> dict[str, Any]:
        """Inspect what the local gflow SQLite catalog recorded for one image or video media ID (0 credits)."""
        return self.call_tool("gflow_show_media", {"media_id": media_id})

    def character_create(
        self,
        *,
        name: str,
        image: str | None = None,
        body_image: str | None = None,
        face_prompt: str | None = None,
        body_prompt: str | None = None,
        personality: str | None = None,
        voice: str | None = None,
        project: str | None = None,
    ) -> dict[str, Any]:
        args: dict[str, Any] = {"name": name}
        if image:
            args["image"] = image
        if body_image:
            args["body_image"] = body_image
        if face_prompt:
            args["face_prompt"] = face_prompt
        if body_prompt:
            args["body_prompt"] = body_prompt
        if personality:
            args["personality"] = personality
        if voice:
            args["voice"] = voice
        if project:
            args["project"] = project
        return self.call_tool("gflow_character_create", args)

    def generate_audio(
        self,
        plan: str,
        *,
        dry_run: bool = False,
        force: bool = False,
        max_credits: int | None = None,
        allow_public_clips: bool = False,
    ) -> dict[str, Any]:
        args: dict[str, Any] = {
            "plan": plan,
            "dry_run": bool(dry_run),
            "force": bool(force),
            "allow_public_clips": bool(allow_public_clips),
        }
        if max_credits is not None:
            args["max_credits"] = int(max_credits)
        return self.call_tool("gflow_generate_audio", args)


def _extract_media_ref(result: dict[str, Any]) -> str | None:
    files = result.get("files")
    if isinstance(files, list) and files:
        first = files[0]
        if isinstance(first, str) and first.strip():
            return first.strip()
        if isinstance(first, dict):
            for key in ("path", "file", "uri", "url"):
                val = first.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
    for key in ("file", "path", "uri", "url", "cloud_uri"):
        val = result.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _default_s3_client():
    import boto3

    endpoint = os.environ.get("R2_ENDPOINT") or os.environ.get("AWS_ENDPOINT_URL")
    kwargs: dict[str, Any] = {"region_name": os.environ.get("AWS_REGION") or "auto"}
    if endpoint:
        kwargs["endpoint_url"] = endpoint
    return boto3.client("s3", **kwargs)


def resolve_media_to_local(
    result: dict[str, Any],
    dest_path: Path,
    *,
    s3_client: Any = None,
    r2_bucket: str | None = None,
) -> Path:
    """Materialize a ``gflow_generate_video`` result onto ``dest_path``."""
    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    ref = _extract_media_ref(result)
    if not ref:
        raise RuntimeError(f"gflow result did not include an output file or URI: {result}")

    if ref.startswith("s3://"):
        parsed = urlparse(ref)
        bucket = parsed.netloc or (r2_bucket or os.environ.get("R2_BUCKET") or "")
        key = parsed.path.lstrip("/")
        if not bucket or not key:
            raise RuntimeError(f"Invalid s3:// URI from gflow: {ref}")
        client = s3_client if s3_client is not None else _default_s3_client()
        client.download_file(bucket, key, str(dest))
        return dest

    if ref.startswith(("http://", "https://")):
        req = urllib.request.Request(ref, headers={"User-Agent": DEFAULT_USER_AGENT})
        with urllib.request.urlopen(req, timeout=180) as resp:
            dest.write_bytes(resp.read())
        return dest

    candidate = Path(ref)
    if candidate.is_file():
        if candidate.resolve() != dest.resolve():
            shutil.copy2(candidate, dest)
        return dest

    raise RuntimeError(
        f"gflow returned a path that is not accessible from this worker: {ref}. "
        "Because gflow.aetherneo.com writes to server-local storage (e.g. /data/outputs/...), "
        "configure GFLOW_CLI_STORAGE_URI=s3://ssw-assets/gflow/ on the gflow server so remote "
        "workers can fetch generated MP4 clips from R2."
    )
