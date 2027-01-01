from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from renderer.gflow_client import (
    DEFAULT_GFLOW_MODEL,
    GFlowClient,
    parse_mcp_response,
    resolve_media_to_local,
    snap_veo_lite_duration,
)
from renderer.mux import ffmpeg_executable, probe_video_duration
from renderer.render_gflow import render_gflow_manifest


def test_snap_veo_lite_duration():
    assert snap_veo_lite_duration(2) == 4
    assert snap_veo_lite_duration(3) == 4
    assert snap_veo_lite_duration(4) == 4
    assert snap_veo_lite_duration(5) == 6
    assert snap_veo_lite_duration(6) == 6
    assert snap_veo_lite_duration(7) == 8
    assert snap_veo_lite_duration(8) == 8
    assert snap_veo_lite_duration(12) == 8


def test_parse_mcp_response_supports_json_and_sse():
    plain = parse_mcp_response('{"jsonrpc":"2.0","id":1,"result":{"ok":true}}')
    assert plain["result"]["ok"] is True

    sse = (
        "event: message\r\n"
        'data: {"jsonrpc":"2.0","id":2,"result":{"status":"ok"}}\r\n\r\n'
    )
    assert parse_mcp_response(sse)["result"]["status"] == "ok"


def test_gflow_client_handshake_session_header_and_polling(monkeypatch):
    seen_requests: list[tuple[dict, dict]] = []

    class FakeResp:
        def __init__(self, body: str, headers: dict[str, str] | None = None):
            self._body = body.encode("utf-8")
            self.headers = headers or {}

        def read(self) -> bytes:
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    responses = [
        FakeResp(
            'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-03-26"}}',
            headers={"Mcp-Session-Id": "sess-123"},
        ),
        FakeResp(
            'event: message\ndata: {"jsonrpc":"2.0","id":2,"result":{"isError":false,"structuredContent":{"status":"pending","task_id":"task-42"}}}',
        ),
        FakeResp(
            'event: message\ndata: {"jsonrpc":"2.0","id":3,"result":{"status":"working"}}',
        ),
        FakeResp(
            'event: message\ndata: {"jsonrpc":"2.0","id":4,"result":{"status":"completed","result":{"isError":false,"structuredContent":{"files":["s3://ssw-assets/gflow/clip.mp4"]}}}}',
        ),
    ]

    def fake_urlopen(req, timeout=0):
        payload = json.loads(req.data.decode("utf-8"))
        hdrs = {k.lower(): v for k, v in req.header_items()}
        seen_requests.append((payload, hdrs))
        return responses.pop(0)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    client = GFlowClient(url="https://gflow.aetherneo.com/mcp", token="tok-secret")
    out = client.generate_video(
        "A rainy cyberpunk alley",
        aspect="9:16",
        duration=5,
        poll_interval_s=0.0,
    )

    assert out["files"] == ["s3://ssw-assets/gflow/clip.mp4"]
    assert len(seen_requests) == 4

    # Verify Cloudflare-safe User-Agent, Bearer auth, and session propagation.
    for _, hdrs in seen_requests:
        assert hdrs["user-agent"] == "SoundBookWorker/1.0"
        assert hdrs["authorization"] == "Bearer tok-secret"
    assert "mcp-session-id" not in seen_requests[0][1]
    assert seen_requests[1][1]["mcp-session-id"] == "sess-123"
    assert seen_requests[2][1]["mcp-session-id"] == "sess-123"

    # Verify default free-only veo-lite arguments.
    gen_args = seen_requests[1][0]["params"]["arguments"]
    assert gen_args["model"] == DEFAULT_GFLOW_MODEL
    assert gen_args["max_credits"] == 0
    assert gen_args["duration"] == 6
    assert gen_args["aspect"] == "9:16"
    assert gen_args["wait"] is False

    # Verify tasks/get payload.
    assert seen_requests[2][0]["method"] == "tasks/get"
    assert seen_requests[2][0]["params"] == {"taskId": "task-42"}


def test_resolve_media_to_local_modes(tmp_path: Path):
    # 1. Local file
    src = tmp_path / "src.mp4"
    src.write_bytes(b"mp4-bytes")
    dst_local = tmp_path / "out_local.mp4"
    resolve_media_to_local({"files": [str(src)]}, dst_local)
    assert dst_local.read_bytes() == b"mp4-bytes"

    # 2. S3 / R2 URI
    fake_s3 = MagicMock()
    dst_s3 = tmp_path / "out_s3.mp4"

    def fake_download(bucket, key, dest):
        Path(dest).write_bytes(f"{bucket}/{key}".encode("utf-8"))

    fake_s3.download_file.side_effect = fake_download
    resolve_media_to_local({"files": ["s3://ssw-assets/gflow/abc.mp4"]}, dst_s3, s3_client=fake_s3)
    fake_s3.download_file.assert_called_once_with("ssw-assets", "gflow/abc.mp4", str(dst_s3))
    assert dst_s3.read_bytes() == b"ssw-assets/gflow/abc.mp4"

    # 3. Unreachable server-local path gives actionable error
    with pytest.raises(RuntimeError, match="GFLOW_CLI_STORAGE_URI"):
        resolve_media_to_local(
            {"files": ["/data/outputs/videos/2026-12-23/clip.mp4"]},
            tmp_path / "missing.mp4",
        )


def test_render_gflow_manifest_end_to_end(tmp_path: Path):
    ffmpeg = ffmpeg_executable()
    src_clip = tmp_path / "synthetic.mp4"
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            "color=c=navy:s=320x180:r=24:d=2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(src_clip),
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    fake_client = MagicMock()
    fake_client.generate_video.return_value = {"files": [str(src_clip)]}

    manifest = {
        "version": 1,
        "renderer": "gflow_video",
        "gflow": {"model": "veo-lite", "max_credits": 0},
        "width": 320,
        "height": 180,
        "fps": 24,
        "shots": [
            {"scene_number": 1, "duration": 1.0, "prompt": "Night street"},
            {"scene_number": 2, "duration": 1.5, "description": "Warm lamp glow"},
        ],
        "audio_tracks": [],
    }
    output = tmp_path / "episode.mp4"
    render_gflow_manifest(
        manifest,
        output,
        client=fake_client,
        cache_dir=tmp_path / "cache",
        ffmpeg=ffmpeg,
    )

    assert output.is_file()
    assert output.stat().st_size > 1000
    duration = probe_video_duration(ffmpeg, output)
    assert 2.3 <= duration <= 2.7
    assert fake_client.generate_video.call_count == 2
