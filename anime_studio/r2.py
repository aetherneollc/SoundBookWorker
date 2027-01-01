"""Optional R2 sync helper (lazy-imports boto3 so local runs work without it)."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any


def _make_s3_client():
    import boto3

    endpoint = os.environ.get("R2_ENDPOINT") or os.environ.get("AWS_ENDPOINT_URL")
    kwargs: dict[str, Any] = {"region_name": os.environ.get("AWS_REGION") or "auto"}
    if endpoint:
        kwargs["endpoint_url"] = endpoint
    return boto3.client("s3", **kwargs)


def _bucket() -> str:
    b = (os.environ.get("R2_BUCKET") or "").strip()
    if not b:
        raise RuntimeError("R2_BUCKET is not set")
    return b


def download_prefix(prefix: str, local_dir: Path, *, s3_client: Any = None, bucket: str | None = None) -> int:
    s3 = s3_client if s3_client is not None else _make_s3_client()
    bkt = bucket or _bucket()
    norm = prefix.strip("/") + "/"
    count = 0
    token = None
    while True:
        params: dict[str, Any] = {"Bucket": bkt, "Prefix": norm}
        if token:
            params["ContinuationToken"] = token
        resp = s3.list_objects_v2(**params)
        for obj in resp.get("Contents") or []:
            key = obj["Key"]
            rel = key[len(norm) :]
            if not rel:
                continue
            dest = local_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            s3.download_file(bkt, key, str(dest))
            count += 1
        if not resp.get("IsTruncated"):
            break
        token = resp.get("NextContinuationToken")
    return count


def upload_file(local_path: Path, key: str, *, content_type: str = "application/octet-stream", s3_client: Any = None, bucket: str | None = None) -> None:
    if not local_path.is_file():
        return
    s3 = s3_client if s3_client is not None else _make_s3_client()
    bkt = bucket or _bucket()
    s3.upload_file(str(local_path), bkt, key.lstrip("/"), ExtraArgs={"ContentType": content_type})


def sync_dir_up(local_dir: Path, prefix: str, *, s3_client: Any = None, bucket: str | None = None) -> int:
    if not local_dir.is_dir():
        return 0
    s3 = s3_client if s3_client is not None else _make_s3_client()
    bkt = bucket or _bucket()
    norm = prefix.strip("/")
    count = 0
    for path in sorted(local_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(local_dir).as_posix()
        key = f"{norm}/{rel}"
        ct = "application/json" if path.suffix == ".json" else "video/mp4" if path.suffix == ".mp4" else "image/png" if path.suffix == ".png" else "application/octet-stream"
        s3.upload_file(str(path), bkt, key, ExtraArgs={"ContentType": ct})
        count += 1
    return count
