"""High-level serialized gflow adapter with RFC 9457 error policy and download priority."""
from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .config import REPO_ROOT, load_gflow_credentials, load_gflow_outputs_url

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from renderer.gflow_client import (  # noqa: E402
    DEFAULT_USER_AGENT,
    GFlowClient,
    GFlowError,
    resolve_media_to_local,
    snap_veo_lite_duration,
)

PROVIDERS_DIR = REPO_ROOT / "godot_pixel" / "asset_pipeline" / "providers"
if str(PROVIDERS_DIR) not in sys.path:
    sys.path.insert(0, str(PROVIDERS_DIR))

from gflow_outputs import fetch_gflow_download, fetch_gflow_output  # noqa: E402


class AnimeGFlowError(RuntimeError):
    """Base error raised by AnimeGFlow after applying retry/billing policy."""

    def __init__(self, message: str, *, error: GFlowError | None = None) -> None:
        super().__init__(message)
        self.error = error


class NeedsReconcile(AnimeGFlowError):
    """Flow may have charged or accepted the request — NEVER resend automatically."""


class Deferred(AnimeGFlowError):
    """Quota pool exhausted (exit 47) or wait condition — stop cleanly and resume later."""


class OverCap(AnimeGFlowError):
    """Pre-submit credit quote exceeded max_credits (exit 45, charged=no)."""


class ContentPolicy(AnimeGFlowError):
    """Content safety filter rejected prompt or media (exit 41/5, charged=no)."""


class BudgetExhausted(AnimeGFlowError):
    """Film credit budget cannot cover the fallback model — stop cleanly without overspending."""


class ReferenceInvalid(AnimeGFlowError):
    """Reference media UUID is missing, expired, uncatalogued, or cross-project (charged=no)."""


def make_idempotency_key(job_id: str, asset_id: str, take: int | str, prompt: str, model: str) -> str:
    payload = f"{job_id}|{asset_id}|{take}|{prompt}|{model}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:32]


def extract_media_id(result: dict[str, Any]) -> str | None:
    for key in ("flow_media_id", "media_id", "mediaId", "id"):
        val = result.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    media = result.get("media")
    if isinstance(media, list) and media and isinstance(media[0], dict):
        for key in ("flow_media_id", "media_id", "id", "name"):
            val = media[0].get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    ids = result.get("media_ids") or result.get("completed_media_ids")
    if isinstance(ids, list) and ids and isinstance(ids[0], str):
        return ids[0].strip()
    return None


def extract_media_ids(result: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for key in ("media_ids", "completed_media_ids"):
        val = result.get(key)
        if isinstance(val, list):
            for item in val:
                if isinstance(item, str) and item.strip():
                    out.append(item.strip())
    if not out:
        single = extract_media_id(result)
        if single:
            out.append(single)
    return out


def extract_server_paths(result: dict[str, Any]) -> list[str]:
    out: list[str] = []
    files = result.get("files")
    if isinstance(files, list):
        for item in files:
            if isinstance(item, str) and item.strip():
                out.append(item.strip())
            elif isinstance(item, dict):
                for k in ("path", "file", "server_path"):
                    v = item.get(k)
                    if isinstance(v, str) and v.strip():
                        out.append(v.strip())
                        break
    if not out:
        for k in ("file", "path", "server_path"):
            v = result.get(k)
            if isinstance(v, str) and v.strip():
                out.append(v.strip())
                break
    return out


def extract_project_id(result: dict[str, Any]) -> str | None:
    for key in ("flow_project_id", "project_id", "projectId", "project"):
        val = result.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def parse_quoted_credits(text: str) -> int | None:
    patterns = (
        r"quote[d]?(?:\s+cost)?\s*(?:is|=|:|of)?\s*(\d+)\s*(?:credit)?",
        r"(\d+)\s+credits?\s*(?:exceed|above|over|>)",
        r"cost\s*(?:is|=|:)\s*(\d+)",
        r"required\s*(\d+)\s*credits?",
    )
    low = text or ""
    for pat in patterns:
        m = re.search(pat, low, flags=re.IGNORECASE)
        if m:
            try:
                return int(m.group(1))
            except ValueError:
                pass
    return None


def classify_error(exc: GFlowError) -> AnimeGFlowError:
    """Map a typed ``GFlowError`` to our policy exception hierarchy."""
    charged = (exc.charged or "no").lower()
    action = (exc.next_action or "none").lower()
    code = exc.exit_code
    err_type = (exc.type or "").lower()
    detail_text = f"{exc.title} {exc.detail} {exc}"

    # Golden rule: NEVER auto-resend ambiguous or charged requests.
    if charged in ("maybe", "yes") or action == "reconcile":
        return NeedsReconcile(
            f"gflow request requires manual reconciliation (charged={charged}, next_action={action}): {exc.detail}",
            error=exc,
        )
    if code == 45 or "creditcap" in err_type or "credit-cap" in err_type or "over_cap" in err_type:
        return OverCap(f"gflow quote exceeded max_credits: {exc.detail}", error=exc)
    if code == 47 or "quota" in err_type or "modelquotareached" in err_type:
        return Deferred(f"gflow model quota reached: {exc.detail}", error=exc)
    if action == "wait" or code in (4, 37, 40) or "insufficientcredits" in err_type:
        return Deferred(f"gflow requires wait/deferred retry: {exc.detail}", error=exc)
    detail_low = detail_text.lower()
    if (
        code in (5, 41)
        or "contentpolicy" in err_type
        or "content-policy" in err_type
        or "safety" in detail_low
        or "audio_filtered" in detail_low
        or "prominent_people" in detail_low
    ):
        return ContentPolicy(f"gflow content policy rejection: {exc.detail}", error=exc)
    if (
        code == 32
        or "reference-not-found" in err_type
        or "reference_not_found" in err_type
        or "referencenotfound" in err_type
        or "reference not found" in detail_low
        or "reference not usable" in detail_low
        or "unknown id" in detail_low
        or "uncatalogued" in detail_low
        or (
            code == 36
            and any(k in detail_low for k in ("reference", "uuid", "cross-project", "uncaptioned", "picker"))
        )
    ):
        return ReferenceInvalid(f"gflow reference invalid or expired: {exc.detail}", error=exc)
    return AnimeGFlowError(str(exc), error=exc)


def _curl_download(url: str, dest: Path, *, bearer: str | None = None, timeout_s: float = 180.0) -> bool:
    curl = shutil.which("curl.exe") or shutil.which("curl")
    if not curl:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    max_resume_tries = 6
    last_err = ""
    for attempt in range(max_resume_tries):
        cmd = [
            curl, "-fsSL",
            "--max-time", str(max(45, int(timeout_s))),
            "--speed-limit", "1024",
            "--speed-time", "25",
            "-A", DEFAULT_USER_AGENT,
        ]
        if part.is_file() and part.stat().st_size > 0:
            cmd.extend(["-C", "-"])
        if bearer:
            cmd.extend(["-H", f"Authorization: Bearer {bearer}"])
        cmd.extend(["-o", str(part), url])
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        if proc.returncode == 0 and part.is_file() and part.stat().st_size > 0:
            part.replace(dest)
            return True
        err = proc.stderr.decode("utf-8", "replace")[:200]
        last_err = f"curl download failed ({proc.returncode}): {err}"
        # Exit 33 = range not supported; 416 = already complete / mismatch -> restart clean.
        if proc.returncode == 33 or "416" in err:
            part.unlink(missing_ok=True)
            continue
        # Resumable transfer errors: timeout (28), partial file (18), recv failure (56), SSL EOF (35).
        if proc.returncode in (18, 28, 35, 52, 56) and attempt + 1 < max_resume_tries:
            time.sleep(2.0)
            continue
        # Non-resumable error (e.g. 404/401)
        part.unlink(missing_ok=True)
        break
    raise RuntimeError(last_err)


def download_result(
    result: dict[str, Any],
    dest_path: Path | str,
    *,
    index: int = 0,
    token: str | None = None,
    outputs_base_url: str | None = None,
    s3_client: Any = None,
    r2_bucket: str | None = None,
    timeout_s: float = 180.0,
) -> Path:
    """Download a gflow artifact using priority:

    1. ``downloads[index]`` signed ``url`` / ``download_url`` (or ``bearer_url``)
    2. ``/data/outputs/...`` server path via authenticated ``/files/`` (or fallback ``/outputs/``) proxy
    3. ``s3://`` URI via boto3
    4. existing local file path

    Uses ``curl`` when available (reliable HTTP/2 + wall-clock timeout against Cloudflare stalls).
    """
    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    bearer = token
    if bearer is None:
        try:
            _, bearer = load_gflow_credentials()
        except RuntimeError:
            bearer = ""
    base_url = outputs_base_url or load_gflow_outputs_url()

    # 1. Signed downloads[] entry
    downloads = result.get("downloads")
    if isinstance(downloads, list) and downloads:
        chosen = downloads[index] if index < len(downloads) else downloads[0]
        if isinstance(chosen, dict) and (chosen.get("url") or chosen.get("download_url") or chosen.get("bearer_url")):
            return fetch_gflow_download(chosen, dest, token=bearer or None, timeout_s=timeout_s)

    # 2. Server-local path via authenticated /files/ (or fallback /outputs/) reverse proxy
    paths = extract_server_paths(result)
    if paths:
        server_path = paths[index] if index < len(paths) else paths[0]
        if server_path.startswith("/data/outputs/"):
            rel = server_path[len("/data/outputs/") :].lstrip("/")
            bases = [base_url]
            for alt in ("https://gflow.aetherneo.com/files", "https://gflow.aetherneo.com/outputs"):
                if alt.rstrip("/") not in {b.rstrip("/") for b in bases}:
                    bases.append(alt)
            last_exc: Exception | None = None
            for b in bases:
                url = f"{b.rstrip('/')}/{rel}"
                try:
                    if _curl_download(url, dest, bearer=bearer or None, timeout_s=timeout_s):
                        return dest
                except Exception as exc:
                    last_exc = exc
                    # Only try alternate proxy path (/outputs) if primary returned 404.
                    if "404" in str(exc):
                        continue
                    break
                try:
                    return fetch_gflow_output(
                        server_path,
                        dest,
                        base_url=b,
                        token=bearer or None,
                        timeout_s=timeout_s,
                    )
                except Exception as exc:
                    last_exc = exc
                    if "404" in str(exc):
                        continue
                    break
            if last_exc is not None:
                raise last_exc
        if server_path.startswith("s3://") or server_path.startswith(("http://", "https://")):
            return resolve_media_to_local(
                {"files": [server_path]}, dest, s3_client=s3_client, r2_bucket=r2_bucket
            )
        cand = Path(server_path)
        if cand.is_file():
            if cand.resolve() != dest.resolve():
                shutil.copy2(cand, dest)
            return dest

    # 3/4. Fallback to generic resolver (s3://, https://, local file)
    return resolve_media_to_local(result, dest, s3_client=s3_client, r2_bucket=r2_bucket)


class AnimeGFlow:
    """Serialized, policy-enforcing wrapper around ``renderer.gflow_client.GFlowClient``."""

    def __init__(
        self,
        client: GFlowClient | None = None,
        *,
        url: str | None = None,
        token: str | None = None,
        outputs_base_url: str | None = None,
        max_retries: int = 2,
        sleep_fn: Any = time.sleep,
    ) -> None:
        if client is None:
            env_url, env_token = load_gflow_credentials()
            self.url = url or env_url
            self.token = token or env_token
            self.client = GFlowClient(url=self.url, token=self.token, user_agent=DEFAULT_USER_AGENT)
        else:
            self.client = client
            self.url = getattr(client, "url", "")
            self.token = token if token is not None else getattr(client, "token", "")
        self.outputs_base_url = outputs_base_url or load_gflow_outputs_url()
        self.max_retries = max(0, int(max_retries))
        self._sleep = sleep_fn
        # gflow serializes jobs on a single browser profile.
        self._lock = threading.Lock()

    def _try_reconcile(
        self,
        task_id: str,
        *,
        is_video: bool,
        poll_s: float = 20.0,
        max_wait_s: float = 600.0,
    ) -> dict[str, Any] | None:
        """Attempt 0-credit recovery via ``gflow_reconcile_task``. NEVER resubmits."""
        deadline = time.monotonic() + max(1.0, max_wait_s)
        while True:
            try:
                rec = self.client.reconcile_task(task_id)
            except Exception:
                return None
            outcome = str(rec.get("outcome") or "").lower()
            if outcome == "completed":
                out = dict(rec)
                mid = extract_media_id(out)
                if is_video and mid and not extract_server_paths(out):
                    try:
                        dl = self.client.download_media(mid)
                        if isinstance(dl, dict):
                            for k in ("files", "file", "path", "downloads"):
                                if dl.get(k) and not out.get(k):
                                    out[k] = dl[k]
                    except Exception:
                        pass
                return out
            if outcome == "running" and time.monotonic() < deadline:
                self._sleep(max(0.0, poll_s))
                continue
            return None

    def _run_with_policy(self, fn, *, is_video: bool = False, allow_reconcile: bool = False):
        attempt = 0
        while True:
            try:
                with self._lock:
                    return fn()
            except GFlowError as exc:
                action = (exc.next_action or "none").lower()
                charged = (exc.charged or "no").lower()
                # Never resubmit if charged is maybe/yes or reconcile is required.
                if charged in ("maybe", "yes") or action == "reconcile":
                    if allow_reconcile and exc.task_id:
                        with self._lock:
                            recovered = self._try_reconcile(exc.task_id, is_video=is_video)
                        if recovered is not None:
                            return recovered
                    raise classify_error(exc) from exc
                if action == "retry_after" and attempt < self.max_retries:
                    delay = float(exc.retry_after) if exc.retry_after is not None else 5.0 * (attempt + 1)
                    self._sleep(max(0.5, min(delay, 120.0)))
                    attempt += 1
                    continue
                if action == "retry" and exc.retryable and attempt < self.max_retries:
                    self._sleep(2.0 * (attempt + 1))
                    attempt += 1
                    continue
                raise classify_error(exc) from exc

    def auth_status(self) -> dict[str, Any]:
        return self._run_with_policy(lambda: self.client.auth_status())

    def get_credits(self) -> dict[str, Any]:
        return self._run_with_policy(lambda: self.client.get_credits())

    def list_models(self) -> dict[str, Any]:
        return self._run_with_policy(lambda: self.client.list_models())

    def upload_image(
        self,
        path: str,
        *,
        project: str | None = None,
        collection: str | None = None,
    ) -> dict[str, Any]:
        return self._run_with_policy(
            lambda: self.client.upload_image(path, project=project, collection=collection)
        )

    def show_media(self, media_id: str) -> dict[str, Any]:
        return self._run_with_policy(lambda: self.client.show_media(media_id))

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
        idempotency_key: str | None = None,
        resolution: str | None = None,
        browser_visibility: str | None = None,
        wait: bool = False,
        timeout_s: float = 360.0,
    ) -> dict[str, Any]:
        return self._run_with_policy(
            lambda: self.client.generate_image(
                prompt,
                aspect=aspect,
                model=model,
                count=count,
                reference_images=reference_images,
                reference_entities=reference_entities,
                reference_entity_names=reference_entity_names,
                project=project,
                project_name=project_name,
                idempotency_key=idempotency_key,
                resolution=resolution,
                browser_visibility=browser_visibility,
                wait=wait,
                timeout_s=timeout_s,
            ),
            is_video=False,
            allow_reconcile=True,
        )

    def generate_video(
        self,
        prompt: str,
        *,
        aspect: str = "16:9",
        duration: int = 6,
        model: str = "veo-lite",
        max_credits: int = 0,
        mode: str = "i2v",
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
        browser_visibility: str | None = None,
        wait: bool = False,
        timeout_s: float = 600.0,
    ) -> dict[str, Any]:
        # Hard guard: never combine start/end frame with references.
        if (initial_frame or end_frame) and (reference_images or reference_entities):
            raise ValueError("Cannot combine initial_frame/end_frame with reference_images/reference_entities")
        dur = snap_veo_lite_duration(duration) if "lite" in model else int(duration)
        if "omni" in model:
            dur = max(3, min(10 if end_frame else 15, dur))
        return self._run_with_policy(
            lambda: self.client.generate_video(
                prompt,
                aspect=aspect,
                duration=dur,
                model=model,
                max_credits=max_credits,
                mode=mode,
                initial_frame=initial_frame,
                end_frame=end_frame,
                reference_images=reference_images,
                reference_entities=reference_entities,
                reference_entity_names=reference_entity_names,
                project=project,
                project_name=project_name,
                idempotency_key=idempotency_key,
                count=count,
                resolution=resolution,
                browser_visibility=browser_visibility,
                wait=wait,
                timeout_s=timeout_s,
            ),
            is_video=True,
            allow_reconcile=True,
        )

    def upscale_video(
        self,
        media_id: str,
        *,
        scale: str = "1080p",
        project: str | None = None,
    ) -> dict[str, Any]:
        return self._run_with_policy(
            lambda: self.client.upscale_video(media_id, scale=scale, project=project)
        )

    def character_create(
        self,
        *,
        name: str,
        image: str | None = None,
        body_image: str | None = None,
        personality: str | None = None,
        voice: str | None = None,
        project: str | None = None,
    ) -> dict[str, Any]:
        return self._run_with_policy(
            lambda: self.client.character_create(
                name=name,
                image=image,
                body_image=body_image,
                personality=personality,
                voice=voice,
                project=project,
            )
        )

    def generate_audio(self, plan: str, *, max_credits: int | None = None) -> dict[str, Any]:
        return self._run_with_policy(lambda: self.client.generate_audio(plan, max_credits=max_credits))

    def download(self, result: dict[str, Any], dest_path: Path | str, *, index: int = 0) -> Path:
        return download_result(
            result,
            dest_path,
            index=index,
            token=self.token or None,
            outputs_base_url=self.outputs_base_url,
        )

    def download_with_retry(
        self,
        result: dict[str, Any],
        dest_path: Path | str,
        *,
        index: int = 0,
        max_attempts: int = 3,
    ) -> Path:
        """Retry downloads up to ``max_attempts`` times with backoff so remote assets are not regenerated."""
        last_exc: Exception | None = None
        for attempt in range(max(1, max_attempts)):
            try:
                return self.download(result, dest_path, index=index)
            except Exception as exc:
                last_exc = exc
                if attempt + 1 < max_attempts:
                    self._sleep(3.0 * (2 ** attempt))
        assert last_exc is not None
        raise last_exc
