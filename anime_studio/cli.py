"""CLI entry point for anime_studio: probe, plan, make, render-job, pilot."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from .config import PILOT_DIR, redact
from .gflow import (
    AnimeGFlow,
    AnimeGFlowError,
    Deferred,
    OverCap,
    extract_media_id,
    extract_project_id,
    extract_server_paths,
    make_idempotency_key,
    parse_quoted_credits,
)


def _record_probe(
    caps: dict[str, Any],
    key: str,
    *,
    ok: bool,
    detail: dict[str, Any] | None = None,
    error: Exception | None = None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {"ok": ok}
    if detail:
        entry.update(detail)
    if error is not None:
        entry["error_class"] = type(error).__name__
        entry["error"] = redact(str(error))[:600]
        gf_err = getattr(error, "error", None)
        if gf_err is not None:
            entry["error_type"] = gf_err.type
            entry["charged"] = gf_err.charged
            entry["next_action"] = gf_err.next_action
            entry["exit_code"] = gf_err.exit_code
    caps["routes"][key] = entry
    return entry


def cmd_probe(args: argparse.Namespace) -> int:
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    gf = AnimeGFlow()
    caps: dict[str, Any] = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "spend_free": bool(args.spend_free),
        "project_id": None,
        "routes": {},
        "recommendations": {},
    }

    # Free metadata checks
    for name, fn in (
        ("auth_status", gf.auth_status),
        ("get_credits", gf.get_credits),
        ("list_models", gf.list_models),
    ):
        try:
            res = fn()
            _record_probe(caps, name, ok=True, detail={"result": res})
            print(f"[probe] {name}: OK", flush=True)
        except Exception as exc:
            _record_probe(caps, name, ok=False, error=exc)
            print(f"[probe] {name}: FAIL ({type(exc).__name__})", flush=True)

    if args.spend_free:
        run_tag = str(int(time.time()))
        project_id: str | None = None

        # 1. nano3 t2i 16:9 count=1 (character sheet)
        sheet_prompt = (
            "Original theatrical anime character model sheet on a flat neutral grey background: "
            "young adult woman age 20, dark chin-length bob hair, small yellow hairpin, "
            "navy blue knit cardigan over white blouse, pleated dark skirt. Front, three-quarter, "
            "side, and back views plus three small facial expressions. Clean thin lineart, "
            "two-tone cel shading, no text, no watermark."
        )
        sheet_id: str | None = None
        sheet_path: str | None = None
        try:
            res = gf.generate_image(
                sheet_prompt,
                aspect="16:9",
                model="nano3",
                count=1,
                project_name="anime-probe",
                idempotency_key=make_idempotency_key("probe", "sheet", run_tag, sheet_prompt, "nano3"),
            )
            project_id = extract_project_id(res) or project_id
            caps["project_id"] = project_id
            sheet_id = extract_media_id(res)
            paths = extract_server_paths(res)
            sheet_path = paths[0] if paths else None
            local_file = out_dir / "01_nano3_sheet.png"
            try:
                gf.download(res, local_file)
                dl_ok = True
            except Exception as dl_exc:
                dl_ok = False
                print(f"[probe] download sheet failed: {dl_exc}", flush=True)
            _record_probe(
                caps,
                "nano3_t2i_16x9",
                ok=True,
                detail={
                    "media_id": sheet_id,
                    "server_path": sheet_path,
                    "project_id": project_id,
                    "route": res.get("route"),
                    "visibility": res.get("visibility"),
                    "downloaded": dl_ok,
                    "local_path": str(local_file) if dl_ok else None,
                },
            )
            print(f"[probe] nano3_t2i_16x9: OK media_id={sheet_id} route={res.get('route')}", flush=True)
        except Exception as exc:
            _record_probe(caps, "nano3_t2i_16x9", ok=False, error=exc)
            print(f"[probe] nano3_t2i_16x9: FAIL {exc}", flush=True)

        # 2. nano3 i2i 1 same-project ref UUID
        keyframe_id: str | None = None
        keyframe_path: str | None = None
        if sheet_id and project_id:
            kf_prompt = (
                "Original theatrical anime film frame. A young adult woman matching the reference sheet "
                "stands under a rainy coastal city tram-stop shelter at dusk holding a clear umbrella, "
                "warm shelter lights reflecting off wet asphalt, towering luminous clouds behind her. "
                "Clean thin lineart, two-tone cel shading, no text, no watermark."
            )
            try:
                res = gf.generate_image(
                    kf_prompt,
                    aspect="16:9",
                    model="nano3",
                    count=1,
                    reference_images=[sheet_id],
                    project=project_id,
                    idempotency_key=make_idempotency_key("probe", "kf1", run_tag, kf_prompt, "nano3"),
                )
                keyframe_id = extract_media_id(res)
                paths = extract_server_paths(res)
                keyframe_path = paths[0] if paths else None
                local_file = out_dir / "02_nano3_i2i_1ref.png"
                dl_ok = False
                try:
                    gf.download(res, local_file)
                    dl_ok = True
                except Exception as dl_exc:
                    print(f"[probe] download kf1 failed: {dl_exc}", flush=True)
                _record_probe(
                    caps,
                    "nano3_i2i_1ref_uuid",
                    ok=True,
                    detail={
                        "media_id": keyframe_id,
                        "server_path": keyframe_path,
                        "route": res.get("route"),
                        "visibility": res.get("visibility"),
                        "downloaded": dl_ok,
                    },
                )
                print(f"[probe] nano3_i2i_1ref_uuid: OK media_id={keyframe_id} route={res.get('route')}", flush=True)
            except Exception as exc:
                _record_probe(caps, "nano3_i2i_1ref_uuid", ok=False, error=exc)
                print(f"[probe] nano3_i2i_1ref_uuid: FAIL {exc}", flush=True)

        # 3. nano3 i2i 2 same-project refs UUID
        if sheet_id and keyframe_id and project_id:
            kf2_prompt = (
                "Original theatrical anime film close-up frame. The same young adult woman from the "
                "reference sheets turns slightly toward the glowing dusk street, raindrops glistening "
                "on her hair and clear umbrella, golden twilight rim light. No text, no watermark."
            )
            try:
                res = gf.generate_image(
                    kf2_prompt,
                    aspect="16:9",
                    model="nano3",
                    count=1,
                    reference_images=[sheet_id, keyframe_id],
                    project=project_id,
                    idempotency_key=make_idempotency_key("probe", "kf2", run_tag, kf2_prompt, "nano3"),
                )
                local_file = out_dir / "03_nano3_i2i_2ref.png"
                dl_ok = False
                try:
                    gf.download(res, local_file)
                    dl_ok = True
                except Exception:
                    pass
                _record_probe(
                    caps,
                    "nano3_i2i_2ref_uuid",
                    ok=True,
                    detail={
                        "media_id": extract_media_id(res),
                        "route": res.get("route"),
                        "visibility": res.get("visibility"),
                        "downloaded": dl_ok,
                    },
                )
                print(f"[probe] nano3_i2i_2ref_uuid: OK route={res.get('route')}", flush=True)
            except Exception as exc:
                _record_probe(caps, "nano3_i2i_2ref_uuid", ok=False, error=exc)
                print(f"[probe] nano3_i2i_2ref_uuid: FAIL {exc}", flush=True)

        # 4. nano2 with 1 ref
        if sheet_id and project_id:
            n2_prompt = (
                "Original theatrical anime film medium shot. The young adult woman from the reference "
                "sheet stands by a wet coastal railing at dusk, soft breeze in her hair. No text."
            )
            try:
                res = gf.generate_image(
                    n2_prompt,
                    aspect="16:9",
                    model="nano2",
                    count=1,
                    reference_images=[sheet_id],
                    project=project_id,
                    idempotency_key=make_idempotency_key("probe", "n2", run_tag, n2_prompt, "nano2"),
                )
                if not keyframe_id:
                    keyframe_id = extract_media_id(res)
                    paths = extract_server_paths(res)
                    keyframe_path = paths[0] if paths else None
                local_file = out_dir / "04_nano2_i2i_1ref.png"
                dl_ok = False
                try:
                    gf.download(res, local_file)
                    dl_ok = True
                except Exception:
                    pass
                _record_probe(
                    caps,
                    "nano2_i2i_1ref_uuid",
                    ok=True,
                    detail={
                        "media_id": extract_media_id(res),
                        "route": res.get("route"),
                        "visibility": res.get("visibility"),
                        "downloaded": dl_ok,
                    },
                )
                print(f"[probe] nano2_i2i_1ref_uuid: OK route={res.get('route')}", flush=True)
            except Exception as exc:
                _record_probe(caps, "nano2_i2i_1ref_uuid", ok=False, error=exc)
                print(f"[probe] nano2_i2i_1ref_uuid: FAIL {exc}", flush=True)

        # 5. veo-lite i2v from keyframe UUID (fallback to server path)
        i2v_prompt = (
            "Preserve the exact art style, linework, colors and character design of the start frame; "
            "gentle rain falls, hair sways slightly in evening breeze, warm reflections shimmer on wet "
            "asphalt; slow subtle push-in; no morphing, no flicker, no text. Audio: soft rain ambience only."
        )
        video_id: str | None = None
        i2v_input_kind: str | None = None

        def _try_i2v(model_name: str, route_key: str, frame_ref: str, ref_kind: str) -> tuple[bool, str | None]:
            try:
                res = gf.generate_video(
                    i2v_prompt,
                    aspect="16:9",
                    duration=6,
                    model=model_name,
                    max_credits=0,
                    mode="i2v",
                    initial_frame=frame_ref,
                    project=project_id,
                    idempotency_key=make_idempotency_key("probe", route_key, run_tag, i2v_prompt, model_name),
                    wait=False,
                )
                vid = extract_media_id(res)
                local_file = out_dir / f"05_{route_key}.mp4"
                dl_ok = False
                try:
                    gf.download(res, local_file)
                    dl_ok = True
                except Exception as dl_exc:
                    print(f"[probe] download {route_key} failed: {dl_exc}", flush=True)
                _record_probe(
                    caps,
                    route_key,
                    ok=True,
                    detail={
                        "media_id": vid,
                        "input_kind": ref_kind,
                        "route": res.get("route"),
                        "visibility": res.get("visibility"),
                        "downloaded": dl_ok,
                        "local_path": str(local_file) if dl_ok else None,
                    },
                )
                print(f"[probe] {route_key}: OK media_id={vid} route={res.get('route')}", flush=True)
                return True, vid
            except Exception as exc:
                _record_probe(caps, route_key, ok=False, detail={"input_kind": ref_kind}, error=exc)
                print(f"[probe] {route_key}: FAIL {exc}", flush=True)
                return False, None

        if keyframe_id:
            ok, video_id = _try_i2v("veo-lite", "veo_lite_i2v_uuid", keyframe_id, "uuid")
            if ok:
                i2v_input_kind = "uuid"
        if not video_id and keyframe_path:
            ok, video_id = _try_i2v("veo-lite", "veo_lite_i2v_server_path", keyframe_path, "server_path")
            if ok:
                i2v_input_kind = "server_path"

        # 6. veo-lite-lp fallback only if veo-lite failed
        if not video_id and keyframe_id:
            ok, video_id = _try_i2v("veo-lite-lp", "veo_lite_lp_i2v_uuid", keyframe_id, "uuid")
            if ok:
                i2v_input_kind = "uuid"
        if not video_id and keyframe_path:
            ok, video_id = _try_i2v("veo-lite-lp", "veo_lite_lp_i2v_server_path", keyframe_path, "server_path")
            if ok:
                i2v_input_kind = "server_path"

        # 7. upscale 1080p (free)
        if video_id:
            try:
                res = gf.upscale_video(video_id, scale="1080p", project=project_id)
                local_file = out_dir / "07_upscale_1080p.mp4"
                dl_ok = False
                try:
                    gf.download(res, local_file)
                    dl_ok = True
                except Exception:
                    pass
                _record_probe(
                    caps,
                    "upscale_1080p",
                    ok=True,
                    detail={"scale": res.get("scale", "1080p"), "route": res.get("route"), "downloaded": dl_ok},
                )
                print(f"[probe] upscale_1080p: OK", flush=True)
            except Exception as exc:
                _record_probe(caps, "upscale_1080p", ok=False, error=exc)
                print(f"[probe] upscale_1080p: FAIL {exc}", flush=True)

        # 8. omni-1.2-flash quote only (max_credits=1 expects OverCap / exit 45, 0 spent)
        if keyframe_id:
            try:
                res = gf.generate_video(
                    i2v_prompt,
                    aspect="16:9",
                    duration=6,
                    model="omni-1.2-flash",
                    max_credits=1,
                    mode="i2v",
                    initial_frame=keyframe_id,
                    project=project_id,
                    idempotency_key=make_idempotency_key("probe", "omni_quote", run_tag, i2v_prompt, "omni-1.2-flash"),
                    wait=False,
                )
                _record_probe(
                    caps,
                    "omni_1_2_flash_quote",
                    ok=True,
                    detail={"note": "succeeded_within_1_credit", "media_id": extract_media_id(res)},
                )
            except OverCap as exc:
                quoted = parse_quoted_credits(str(exc))
                _record_probe(
                    caps,
                    "omni_1_2_flash_quote",
                    ok=True,
                    detail={"expected_over_cap": True, "quoted_credits": quoted, "charged": "no", "message": redact(str(exc))[:400]},
                )
                print(f"[probe] omni_1_2_flash_quote: quoted={quoted} (0 spent)", flush=True)
            except Exception as exc:
                quoted = parse_quoted_credits(str(exc))
                _record_probe(
                    caps,
                    "omni_1_2_flash_quote",
                    ok=False,
                    detail={"quoted_credits": quoted},
                    error=exc,
                )
                print(f"[probe] omni_1_2_flash_quote: {type(exc).__name__} {exc}", flush=True)

        # Derive recommendations
        caps["recommendations"] = {
            "i2v_input_kind": i2v_input_kind,
            "base_video_model": (
                "veo-lite"
                if (caps["routes"].get("veo_lite_i2v_uuid", {}).get("ok") or caps["routes"].get("veo_lite_i2v_server_path", {}).get("ok"))
                else "veo-lite-lp"
                if (caps["routes"].get("veo_lite_lp_i2v_uuid", {}).get("ok") or caps["routes"].get("veo_lite_lp_i2v_server_path", {}).get("ok"))
                else None
            ),
            "image_ref_ladder": [
                k
                for k in ("nano3_i2i_2ref_uuid", "nano3_i2i_1ref_uuid", "nano2_i2i_1ref_uuid")
                if caps["routes"].get(k, {}).get("ok")
            ],
            "upscale_1080p": bool(caps["routes"].get("upscale_1080p", {}).get("ok")),
        }

    caps_path = out_dir / "capabilities.json"
    caps_path.write_text(json.dumps(caps, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[probe] wrote {caps_path}", flush=True)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="anime_studio", description="gflow-first anime production studio")
    sub = parser.add_subparsers(dest="command", required=True)

    p_probe = sub.add_parser("probe", help="Probe gflow capabilities (free checks, optional --spend-free)")
    p_probe.add_argument("--spend-free", action="store_true", help="Run 0-credit image quota and veo-lite probes")
    p_probe.add_argument("--out", default="outputs/anime_probe", help="Output directory")

    p_plan = sub.add_parser("plan", help="Run director stage only (no gflow calls)")
    p_plan.add_argument("input", help="Path to input project/manifest JSON")
    p_plan.add_argument("--out", required=True, help="Output directory")

    p_make = sub.add_parser("make", help="Run full resumable production pipeline")
    p_make.add_argument("input", help="Path to input project/manifest JSON")
    p_make.add_argument("--out", required=True, help="Output directory")
    p_make.add_argument("--stage", default="all", choices=("bible", "voice", "revoice", "dialogue", "keys", "qc_keys", "anim", "reshoot", "upscale", "qc_clips", "music", "conform", "qc", "all"))
    p_make.add_argument("--shots", default="", help="Comma-separated shot IDs for --stage reshoot")
    p_make.add_argument("--max-credits", type=int, default=None)
    p_make.add_argument("--takes", type=int, default=None)
    p_make.add_argument("--capabilities", default="outputs/anime_probe/capabilities.json")

    p_job = sub.add_parser("render-job", help="Run CI/Colab job with R2 state sync and time budget")
    p_job.add_argument("--job-id", required=True)
    p_job.add_argument("--manifest", required=True)
    p_job.add_argument("--out", required=True)
    p_job.add_argument("--work-dir", default="outputs/anime_job")
    p_job.add_argument("--state-r2", default=None)
    p_job.add_argument("--time-budget-min", type=float, default=270.0)
    p_job.add_argument("--callback", action="store_true")

    p_pilot = sub.add_parser("pilot", help="Write and run the After the Rain pilot film")
    p_pilot.add_argument("--out", default="outputs/anime_pilot")
    p_pilot.add_argument("--stage", default="all", choices=("bible", "voice", "revoice", "dialogue", "keys", "qc_keys", "anim", "reshoot", "upscale", "qc_clips", "music", "conform", "qc", "all"))
    p_pilot.add_argument("--max-credits", type=int, default=1500)
    p_pilot.add_argument("--takes", type=int, default=2)
    p_pilot.add_argument("--capabilities", default="outputs/anime_probe/capabilities.json")

    p_exp = sub.add_parser("export-tts-bundle", help="Export lines and speaker refs as a Colab IndexTTS-2.5 ZIP")
    p_exp.add_argument("--out", required=True, help="Output directory containing plan.json and voice_report.json")
    p_exp.add_argument("--zip", required=True, help="Destination ZIP path")
    p_exp.add_argument("--include-all-native", action="store_true", help="Also include native_dialogue kept lines")

    p_imp = sub.add_parser("import-tts-bundle", help="Import Colab IndexTTS-2.5 output ZIP into out/voice/ cache")
    p_imp.add_argument("--out", required=True, help="Output directory containing voice/")
    p_imp.add_argument("--zip", required=True, help="Colab tts_outputs.zip path")

    p_cs = sub.add_parser("colab-status", help="Audit local google-colab-cli, env presence, and R2 migration readiness")
    p_cs.add_argument("--json", action="store_true", help="Output JSON (default pretty JSON)")

    p_ct = sub.add_parser("colab-tts", help="Run IndexTTS-2.5 batch synthesis on a remote Colab GPU via API")
    p_ct.add_argument("--out", required=True, help="Output directory containing plan.json and voice_report.json")
    p_ct.add_argument("--gpu", default="T4", choices=("T4", "L4", "G4", "A100", "H100"))
    p_ct.add_argument("--model", default="IndexTeam/IndexTTS-2.5")
    p_ct.add_argument("--include-all-native", action="store_true")
    p_ct.add_argument("--dry-run", action="store_true")

    p_sw = sub.add_parser("colab-switch", help="Clear cached local Colab OAuth2 token to migrate accounts")
    p_sw.add_argument("--to", required=True, help="Target Google account email (e.g. hero@aetherneo.com)")
    p_sw.add_argument("--dry-run", action="store_true")

    p_exp_sec = sub.add_parser(
        "colab-export-secret",
        help="Export cached Colab OAuth2 token as ADC authorized_user JSON for GitHub Secret COLAB_OAUTH_TOKEN_JSON",
    )
    p_exp_sec.add_argument("--out", required=True, help="Destination JSON file path (keep outside git!)")
    p_exp_sec.add_argument("--allow-missing-scope", action="store_true")

    p_crj = sub.add_parser(
        "colab-render-job",
        help="Dispatch a full anime_studio render-job onto a Colab GPU runtime via google-colab-cli",
    )
    p_crj.add_argument("--job-id", required=True)
    p_crj.add_argument("--manifest", required=True)
    p_crj.add_argument("--out", required=True)
    p_crj.add_argument("--state-r2", default=None)
    p_crj.add_argument("--gpu", default="T4", choices=("T4", "L4", "G4", "A100", "H100"))
    p_crj.add_argument("--time-budget-min", type=float, default=270.0)
    p_crj.add_argument("--callback", action="store_true")
    p_crj.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "probe":
        return cmd_probe(args)
    if args.command == "export-tts-bundle":
        from .colab_tts import export_tts_bundle

        res = export_tts_bundle(
            Path(args.out),
            Path(args.zip),
            include_all_native=bool(args.include_all_native),
        )
        print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
        return 0
    if args.command == "import-tts-bundle":
        from .colab_tts import import_tts_bundle

        res = import_tts_bundle(Path(args.zip), Path(args.out))
        print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
        return 0
    if args.command == "colab-status":
        from .colab_api import colab_env_audit

        print(json.dumps(colab_env_audit(), ensure_ascii=False, indent=2), flush=True)
        return 0
    if args.command == "colab-tts":
        from .colab_api import run_colab_tts_via_api

        res = run_colab_tts_via_api(
            out_dir=Path(args.out),
            gpu=args.gpu,
            model_repo=args.model,
            dry_run=bool(args.dry_run),
            include_all_native=bool(args.include_all_native),
        )
        print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
        return 0
    if args.command == "colab-switch":
        from .colab_api import switch_colab_account

        res = switch_colab_account(target_email=args.to, dry_run=bool(args.dry_run))
        print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
        return 0 if res.get("ok") else 1
    if args.command == "colab-export-secret":
        from .colab_api import export_colab_adc_secret

        res = export_colab_adc_secret(
            out_path=Path(args.out),
            allow_missing_scope=bool(args.allow_missing_scope),
        )
        print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
        return 0 if res.get("ok") else 1
    if args.command == "colab-render-job":
        from .colab_api import run_colab_render_job_via_api

        res = run_colab_render_job_via_api(
            job_id=args.job_id,
            manifest_path=Path(args.manifest),
            out_mp4=Path(args.out),
            state_r2=args.state_r2,
            gpu=args.gpu,
            time_budget_min=float(args.time_budget_min),
            callback=bool(args.callback),
            dry_run=bool(args.dry_run),
        )
        print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
        return int(res.get("exit_code", 0 if res.get("ok") else 1))
    if args.command in ("plan", "make", "render-job", "pilot"):
        from .pipeline import cmd_make, cmd_pilot, cmd_plan, cmd_render_job

        if args.command == "plan":
            return cmd_plan(args)
        if args.command == "make":
            return cmd_make(args)
        if args.command == "render-job":
            return cmd_render_job(args)
        if args.command == "pilot":
            return cmd_pilot(args)
    return 1
