"""End-to-end orchestration for plan, make, render-job (exit 75 continuation), and pilot."""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

from .animate import animate_shots, rescore_skipped_clips, reshoot_clips, upscale_clips
from .bible import build_bible_assets
from .budget import BudgetLedger
from .config import PILOT_DIR, REPO_ROOT, get_setting, redact
from .conform import conform_film
from .dialogue import process_dialogue
from .director import break_down, merge_manifest_into_bible, write_bible
from .gemini import GeminiClient
from .gflow import AnimeGFlow, BudgetExhausted, Deferred, NeedsReconcile
from .keyframes import generate_keyframes, rescore_skipped_keyframes
from .music import generate_music_beds
from .qc import critique_final_film
from .r2 import download_prefix, sync_dir_up, upload_file
from .schema import Bible, BudgetConfig, ShotPlan, load_manifest, validate_manifest
from .sound_design import resolve_sound_design
from .state import StateStore
from .voice import revoice_dialogue, synthesize_voices

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

TIME_BUDGET_EXIT_CODE = 75


def _ffmpeg() -> str:
    from renderer.mux import ffmpeg_executable

    return ffmpeg_executable()


def _load_capabilities(path: str | Path | None) -> dict[str, Any]:
    if not path:
        return {}
    p = Path(path)
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _check_deadline(deadline: float | None, label: str) -> None:
    if deadline is not None and time.monotonic() >= deadline:
        raise TimeoutError(f"TIME_BUDGET_EXCEEDED:{label}")


def _post_callback(job_id: str, status: str, *, output_key: str | None = None, error: str | None = None) -> None:
    url = get_setting("CALLBACK_URL", "")
    token = get_setting("CALLBACK_TOKEN", "")
    if not url or not token:
        print(f"[callback] CALLBACK_URL/CALLBACK_TOKEN unset; skipping {status} callback", flush=True)
        return
    body: dict[str, Any] = {"job_id": job_id, "status": status}
    if output_key:
        body["output_key"] = output_key
    if error:
        body["error"] = redact(error)[:1000]
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "SoundBookWorker/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        resp.read()


def run_plan(manifest: dict[str, Any], out_dir: Path, *, gemini: GeminiClient | None = None) -> tuple[Bible, ShotPlan]:
    out_dir.mkdir(parents=True, exist_ok=True)
    bible_path = out_dir / "bible.json"
    plan_path = out_dir / "plan.json"
    gm = gemini or GeminiClient()

    if bible_path.is_file():
        bible = Bible.from_dict(json.loads(bible_path.read_text(encoding="utf-8")))
        before_c, before_l = len(bible.characters), len(bible.locations)
        bible, merged = merge_manifest_into_bible(manifest, bible)
        if merged:
            bible_path.write_text(json.dumps(bible.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(
                f"[plan] merged new cast/locations into {bible_path}: "
                f"+{len(bible.characters) - before_c} chars, +{len(bible.locations) - before_l} locs",
                flush=True,
            )
        else:
            print(f"[plan] loaded cached {bible_path}", flush=True)
    else:
        bible = write_bible(gm, manifest)
        bible_path.write_text(json.dumps(bible.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[plan] wrote {bible_path} ({len(bible.characters)} chars, {len(bible.locations)} locs)", flush=True)

    if plan_path.is_file():
        plan = ShotPlan.from_dict(json.loads(plan_path.read_text(encoding="utf-8")))
        print(f"[plan] loaded cached {plan_path} ({len(plan.shots)} shots)", flush=True)
    else:
        plan = break_down(gm, manifest, bible, cache_dir=out_dir / "plan_scenes")
        plan_path.write_text(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        heroes = sum(1 for s in plan.shots if s.hero)
        print(f"[plan] wrote {plan_path} ({len(plan.shots)} shots, {heroes} hero)", flush=True)

    return bible, plan


def run_pipeline(
    manifest: dict[str, Any],
    out_dir: Path,
    *,
    stage: str = "all",
    job_id: str | None = None,
    max_credits: int | None = None,
    takes: int | None = None,
    shots: list[str] | None = None,
    capabilities_path: str | Path | None = None,
    output_mp4: Path | None = None,
    time_budget_min: float | None = None,
    gf: AnimeGFlow | None = None,
    gemini: GeminiClient | None = None,
    sync_fn: Any = None,
) -> dict[str, Any]:
    """Run all or a single stage of the anime_studio pipeline.

    Returns a summary dict containing ``exit_code`` (0, 75 on time budget, or 2 on deferred/reconcile).
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = validate_manifest(manifest)
    anime = manifest["anime"]
    budget_cfg = BudgetConfig.from_dict(anime.get("budget"))
    if max_credits is not None:
        budget_cfg.max_credits = max(0, int(max_credits))
    if takes is not None:
        budget_cfg.takes = max(1, min(4, int(takes)))

    jid = job_id or f"local-{anime['story_id']}"
    state = StateStore(out_dir / "state.json")
    state.meta["job_id"] = jid
    state.meta["credits_cap"] = budget_cfg.max_credits
    state.save()

    deadline = (time.monotonic() + time_budget_min * 60.0) if time_budget_min else None
    gm = gemini or GeminiClient()
    gflow = gf  # lazy-init only for stages that need gflow
    caps = _load_capabilities(capabilities_path)
    ffmpeg = _ffmpeg()
    aspect = manifest["aspect"]
    width = int(manifest["width"])
    height = int(manifest["height"])
    is_film = anime["format"] == "film"
    audio_cfg = anime.get("audio") or {}

    bible_path = out_dir / "bible.json"
    plan_path = out_dir / "plan.json"
    final_mp4 = Path(output_mp4) if output_mp4 else (out_dir / "final.mp4")
    srt_path = out_dir / "final.srt" if output_mp4 is None else final_mp4.with_suffix(".srt")
    sheet_path = out_dir / "contact_sheet.jpg" if output_mp4 is None else final_mp4.with_name("contact_sheet.jpg")
    report_path = out_dir / "report.json" if output_mp4 is None else final_mp4.with_name("report.json")

    def _gf() -> AnimeGFlow:
        nonlocal gflow
        if gflow is None:
            gflow = AnimeGFlow()
        return gflow

    def _sync() -> None:
        if sync_fn:
            sync_fn(out_dir)

    try:
        bible, plan = run_plan(manifest, out_dir, gemini=gm)

        if stage in ("all", "bible"):
            _check_deadline(deadline, "bible")
            print("[stage] bible assets", flush=True)
            bible = build_bible_assets(
                bible=bible,
                bible_path=bible_path,
                assets_dir=out_dir / "bible",
                gf=_gf(),
                gemini=gm,
                state=state,
                job_id=jid,
                aspect=aspect,
            )
            _sync()

        if stage == "voice":
            _check_deadline(deadline, "voice")
            print("[stage] voice synthesis (legacy standalone)", flush=True)
            plan = synthesize_voices(
                plan=plan,
                bible=bible,
                voice_dir=out_dir / "voice",
                gemini=gm,
                state=state,
                ffmpeg=ffmpeg,
                tts_provider=str(audio_cfg.get("tts") or "local_indextts"),
            )
            plan_path.write_text(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            _sync()

        if stage == "revoice":
            _check_deadline(deadline, "revoice")
            print("[stage] revoice", flush=True)
            voice_summary = revoice_dialogue(
                plan=plan,
                bible=bible,
                voice_dir=out_dir / "voice",
                gemini=gm,
                state=state,
                ffmpeg=ffmpeg,
                ab_dir=out_dir / "voice_ab",
                tts_provider=str(audio_cfg.get("tts") or "gemini"),
            )
            plan_path.write_text(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            (out_dir / "voice_report.json").write_text(
                json.dumps(voice_summary, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            _sync()
            return {"exit_code": 0, "report": voice_summary, "needs_reconcile": state.needs_reconcile_list()}

        if stage == "dialogue":
            _check_deadline(deadline, "dialogue")
            print("[stage] dialogue", flush=True)
            dlg_summary = process_dialogue(
                plan=plan,
                bible=bible,
                state=state,
                out_dir=out_dir,
                ffmpeg=ffmpeg,
                engine=str(audio_cfg.get("tts") or "local_indextts"),
                gemini=gm,
            )
            plan_path.write_text(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            (out_dir / "voice_report.json").write_text(
                json.dumps(dlg_summary, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            _sync()
            return {"exit_code": 0, "report": dlg_summary, "needs_reconcile": state.needs_reconcile_list()}

        if stage == "qc_keys":
            _check_deadline(deadline, "qc_keys")
            print("[stage] qc_keys", flush=True)
            qc_keys_summary = rescore_skipped_keyframes(
                plan=plan,
                bible=bible,
                keys_dir=out_dir / "keys",
                gemini=gm,
                state=state,
            )
            (out_dir / "qc_keys_report.json").write_text(
                json.dumps(qc_keys_summary, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            _sync()
            return {"exit_code": 0, "report": qc_keys_summary, "needs_reconcile": state.needs_reconcile_list()}

        if stage in ("all", "keys"):
            _check_deadline(deadline, "keys")
            print("[stage] keyframes", flush=True)
            generate_keyframes(
                plan=plan,
                bible=bible,
                keys_dir=out_dir / "keys",
                gf=_gf(),
                gemini=gm,
                state=state,
                job_id=jid,
                aspect=aspect,
                capabilities=caps,
                candidates_per_attempt=max(1, min(2, budget_cfg.takes)),
                bible_path=bible_path,
                assets_dir=out_dir / "bible",
            )
            plan_path.write_text(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            _sync()

        if stage in ("all", "anim"):
            _check_deadline(deadline, "anim")
            print("[stage] animation", flush=True)
            budget = BudgetLedger(budget_cfg, state)
            animate_shots(
                plan=plan,
                clips_dir=out_dir / "clips",
                gf=_gf(),
                gemini=gm,
                state=state,
                budget=budget,
                job_id=jid,
                aspect=aspect,
                capabilities=caps,
                ffmpeg=ffmpeg,
                bible=bible,
            )
            _sync()

        if stage == "all":
            _check_deadline(deadline, "dialogue")
            print("[stage] dialogue (IndexTTS-2.5 + native keep/accomp)", flush=True)
            dlg_summary = process_dialogue(
                plan=plan,
                bible=bible,
                state=state,
                out_dir=out_dir,
                ffmpeg=ffmpeg,
                engine=str(audio_cfg.get("tts") or "local_indextts"),
                gemini=gm,
            )
            plan_path.write_text(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            (out_dir / "voice_report.json").write_text(
                json.dumps(dlg_summary, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            _sync()

        if stage == "reshoot":
            _check_deadline(deadline, "reshoot")
            target_shots = [s.strip() for s in (shots or []) if s.strip()]
            if not target_shots:
                raise ValueError("--shots is required for --stage reshoot")
            print(f"[stage] reshoot: {target_shots}", flush=True)
            budget = BudgetLedger(budget_cfg, state)
            reshoot_summary = reshoot_clips(
                shot_ids=target_shots,
                plan=plan,
                clips_dir=out_dir / "clips",
                gf=_gf(),
                gemini=gm,
                state=state,
                budget=budget,
                job_id=jid,
                aspect=aspect,
                capabilities=caps,
                ffmpeg=ffmpeg,
                bible=bible,
            )
            (out_dir / "reshoot_report.json").write_text(
                json.dumps(reshoot_summary, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            _sync()
            return {"exit_code": 0, "report": reshoot_summary, "needs_reconcile": state.needs_reconcile_list()}

        if stage == "upscale":
            _check_deadline(deadline, "upscale")
            print("[stage] upscale", flush=True)
            up_summary = upscale_clips(
                plan=plan,
                clips_dir=out_dir / "clips",
                gf=_gf(),
                state=state,
                project_id=state.meta.get("flow_project_id"),
                hero_first=True,
                ffmpeg=ffmpeg,
            )
            _sync()
            return {"exit_code": 0, "report": up_summary, "needs_reconcile": state.needs_reconcile_list()}

        if stage == "qc_clips":
            _check_deadline(deadline, "qc_clips")
            print("[stage] qc_clips", flush=True)
            qc_clips_summary = rescore_skipped_clips(
                plan=plan,
                clips_dir=out_dir / "clips",
                gemini=gm,
                state=state,
                ffmpeg=ffmpeg,
                bible=bible,
            )
            (out_dir / "qc_clips_report.json").write_text(
                json.dumps(qc_clips_summary, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            _sync()
            return {"exit_code": 0, "report": qc_clips_summary, "needs_reconcile": state.needs_reconcile_list()}

        music_tracks: dict[int, Path] = {}
        if stage in ("all", "music"):
            _check_deadline(deadline, "music")
            print("[stage] music", flush=True)
            music_tracks = generate_music_beds(
                plan=plan,
                music_dir=out_dir / "music",
                gemini=gm,
                state=state,
                ffmpeg=ffmpeg,
                provider=str(audio_cfg.get("music") or "lyria"),
            )
            _sync()
        else:
            for rec_id, rec in state.assets.items():
                if rec_id.startswith("music:s") and rec.status == "done" and rec.local_path and Path(rec.local_path).is_file():
                    try:
                        music_tracks[int(rec_id.split("music:s")[1])] = Path(rec.local_path)
                    except ValueError:
                        pass

        report: dict[str, Any] = {}
        if stage in ("all", "conform"):
            _check_deadline(deadline, "conform")
            print("[stage] conform", flush=True)
            sd_resolved: dict[str, Any] | None = None
            sd_path = out_dir / "sound_design.json"
            if sd_path.is_file():
                try:
                    sd_spec = json.loads(sd_path.read_text(encoding="utf-8"))
                    sd_resolved = resolve_sound_design(sd_spec, out_dir / "sfx", ffmpeg=ffmpeg)
                    print(
                        f"[sound_design] resolved {len(sd_resolved.get('beds') or [])} beds, "
                        f"{len(sd_resolved.get('spots') or [])} spots",
                        flush=True,
                    )
                except Exception as exc:
                    print(f"[sound_design] WARNING: failed to resolve {sd_path}: {exc}; falling back", flush=True)
                    sd_resolved = None
            native_accomp: dict[str, Path] = {}
            stems_native = out_dir / "stems_native"
            if stems_native.is_dir():
                for ap in stems_native.glob("*_accomp.wav"):
                    if ap.is_file() and ap.stat().st_size > 1000:
                        native_accomp[ap.name[: -len("_accomp.wav")]] = ap
                if native_accomp:
                    print(f"[conform] loaded {len(native_accomp)} native accompaniment stems", flush=True)
            report = conform_film(
                plan=plan,
                state=state,
                music_tracks=music_tracks,
                output_mp4=final_mp4,
                srt_path=srt_path,
                contact_sheet_path=sheet_path,
                report_path=report_path,
                ffmpeg=ffmpeg,
                width=width,
                height=height,
                fps=24,
                is_film=is_film,
                sound_design=sd_resolved,
                native_accomp=native_accomp or None,
            )
            _sync()

        if stage in ("all", "qc") and sheet_path.is_file():
            try:
                if not report and report_path.is_file():
                    loaded = json.loads(report_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        loaded.pop("final_critique", None)
                        report = loaded
                critique = critique_final_film(
                    gm,
                    contact_sheet_path=sheet_path,
                    sample_frames=[],
                    title=plan.title,
                    shot_ids=[s.id for s in plan.shots],
                )
                report["final_critique"] = critique
                report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            except Exception as exc:
                print(f"[qc] final critique skipped: {exc}", flush=True)

        reconcile = state.needs_reconcile_list()
        return {"exit_code": 0, "report": report, "needs_reconcile": reconcile}

    except TimeoutError as exc:
        print(f"[pipeline] {exc}; syncing state and exiting {TIME_BUDGET_EXIT_CODE}", flush=True)
        _sync()
        return {"exit_code": TIME_BUDGET_EXIT_CODE, "reason": str(exc)}
    except Deferred as exc:
        print(f"[pipeline] DEFERRED: {exc}; resume later with the same command", flush=True)
        _sync()
        return {"exit_code": 2, "status": "deferred", "reason": str(exc)}
    except BudgetExhausted as exc:
        print(f"[pipeline] BUDGET_EXHAUSTED: {exc}; stopped cleanly without overspending", flush=True)
        _sync()
        return {"exit_code": 2, "status": "budget_exhausted", "reason": str(exc)}
    except NeedsReconcile as exc:
        print(f"[pipeline] NEEDS_RECONCILE: {exc}; do NOT resend automatically", flush=True)
        _sync()
        return {"exit_code": 2, "status": "needs_reconcile", "reason": str(exc)}


def cmd_plan(args: Any) -> int:
    manifest = load_manifest(args.input)
    run_plan(manifest, Path(args.out))
    return 0


def cmd_make(args: Any) -> int:
    manifest = load_manifest(args.input)
    shot_list = [s.strip() for s in str(getattr(args, "shots", "") or "").split(",") if s.strip()]
    result = run_pipeline(
        manifest,
        Path(args.out),
        stage=args.stage,
        max_credits=args.max_credits,
        takes=args.takes,
        shots=shot_list or None,
        capabilities_path=args.capabilities,
    )
    return int(result["exit_code"])


def cmd_render_job(args: Any) -> int:
    manifest = load_manifest(args.manifest)
    work_dir = Path(args.work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    state_prefix = args.state_r2
    bible_key = str(manifest["anime"].get("bible_key") or "")

    # Pull prior job state and shared story bible from R2 when configured.
    if state_prefix:
        try:
            n = download_prefix(state_prefix, work_dir)
            print(f"[render-job] restored {n} state files from {state_prefix}", flush=True)
        except Exception as exc:
            print(f"[render-job] state restore skipped: {exc}", flush=True)
    if bible_key and not (work_dir / "bible.json").is_file():
        bible_prefix = bible_key.rsplit("/", 1)[0]
        try:
            n = download_prefix(bible_prefix, work_dir / "bible_shared")
            if (work_dir / "bible_shared" / "bible.json").is_file():
                (work_dir / "bible.json").write_bytes((work_dir / "bible_shared" / "bible.json").read_bytes())
            shared_bible_imgs = work_dir / "bible_shared" / "bible"
            if shared_bible_imgs.is_dir():
                dst_bible_imgs = work_dir / "bible"
                dst_bible_imgs.mkdir(parents=True, exist_ok=True)
                for png in shared_bible_imgs.glob("*.png"):
                    target = dst_bible_imgs / png.name
                    if not target.is_file():
                        target.write_bytes(png.read_bytes())
            shared_refs = work_dir / "bible_shared" / "voice_refs"
            if shared_refs.is_dir():
                dst_refs = work_dir / "voice_refs"
                dst_refs.mkdir(parents=True, exist_ok=True)
                for wav in shared_refs.glob("*.wav"):
                    target = dst_refs / wav.name
                    if not target.is_file():
                        target.write_bytes(wav.read_bytes())
            print(f"[render-job] restored {n} shared bible files from {bible_prefix}", flush=True)
        except Exception as exc:
            print(f"[render-job] bible restore skipped: {exc}", flush=True)

    def _sync(d: Path) -> None:
        if state_prefix:
            try:
                sync_dir_up(d, state_prefix)
            except Exception as exc:
                print(f"[render-job] state sync warning: {exc}", flush=True)
        if bible_key and (d / "bible.json").is_file():
            try:
                upload_file(d / "bible.json", bible_key, content_type="application/json")
            except Exception as exc:
                print(f"[render-job] bible upload warning: {exc}", flush=True)
        bible_imgs_dir = d / "bible"
        if bible_key and bible_imgs_dir.is_dir():
            bible_prefix = bible_key.rsplit("/", 1)[0]
            for png in sorted(bible_imgs_dir.glob("*.png")):
                if png.stem.endswith(("_t1", "_t2", "_t3", "_t4")):
                    continue
                try:
                    upload_file(png, f"{bible_prefix}/bible/{png.name}", content_type="image/png")
                except Exception as exc:
                    print(f"[render-job] bible image upload warning ({png.name}): {exc}", flush=True)
        refs_dir = d / "voice_refs"
        if bible_key and refs_dir.is_dir():
            bible_prefix = bible_key.rsplit("/", 1)[0]
            for wav in sorted(refs_dir.glob("*.wav")):
                if wav.name.endswith(".tmp.wav") or ".seed." in wav.name:
                    continue
                try:
                    upload_file(wav, f"{bible_prefix}/voice_refs/{wav.name}", content_type="audio/wav")
                except Exception as exc:
                    print(f"[render-job] voice_ref upload warning ({wav.name}): {exc}", flush=True)

    output_mp4 = Path(args.out)
    output_key = f"renders/{args.job_id}/output.mp4"
    try:
        res = run_pipeline(
            manifest,
            work_dir,
            stage="all",
            job_id=args.job_id,
            output_mp4=output_mp4,
            time_budget_min=args.time_budget_min,
            sync_fn=_sync,
        )
        code = int(res["exit_code"])
        if code == 0 and args.callback:
            prefix = f"renders/{args.job_id}"
            upload_file(output_mp4, output_key, content_type="video/mp4")
            for p, name, ct in (
                (output_mp4.with_suffix(".srt"), "output.srt", "application/x-subrip"),
                (output_mp4.with_name("report.json"), "report.json", "application/json"),
                (output_mp4.with_name("contact_sheet.jpg"), "contact_sheet.jpg", "image/jpeg"),
            ):
                if p.is_file():
                    upload_file(p, f"{prefix}/{name}", content_type=ct)
            _post_callback(args.job_id, "succeeded", output_key=output_key)
        elif code != 0 and code != TIME_BUDGET_EXIT_CODE and args.callback:
            _post_callback(args.job_id, "failed", error=str(res.get("reason") or f"exit {code}"))
        return code
    except Exception as exc:
        _sync(work_dir)
        if args.callback:
            try:
                _post_callback(args.job_id, "failed", error=str(exc))
            except Exception:
                pass
        raise


def write_pilot_manifest(path: Path) -> Path:
    doc = {
        "version": 1,
        "renderer": "gflow_anime",
        "language": "zh",
        "title": "雨后的光",
        "episode_number": 1,
        "episode_title": "雨后的光",
        "width": 1920,
        "height": 1080,
        "fps": 24,
        "anime": {
            "story_id": "after-the-rain-pilot",
            "format": "episode",
            "orientation": "landscape",
            "runner": "local",
            "bible_key": "anime/after-the-rain-pilot/bible.json",
            "look": (
                "Coastal Japanese-inspired summer town at dusk right after a rainstorm. "
                "Luminous towering cumulus clouds shifting from cool slate-blue overcast to "
                "intense golden-amber and coral sunset rays, wet asphalt mirror reflections, "
                "soft neon tram-stop glow, delicate halation and subtle lens flare."
            ),
            "budget": {
                "base_model": "veo-lite-lp",
                "fallback_model": "veo-lite",
                "hero_model": "omni-1.2-flash",
                "max_credits": 1500,
                "takes": 2,
                "hero_ratio": 0.15,
            },
            "audio": {"tts": "local_indextts", "music": "lyria"},
            "characters": [
                {
                    "id": "lin_xia",
                    "name": "林夏",
                    "appearance": (
                        "Adult woman age 20, art-college student. Slender build, dark espresso chin-length bob hair "
                        "with light side-swept bangs, a small bright yellow rectangular hairpin on her left temple, "
                        "large expressive dark-amber eyes. Wearing a deep navy knit cardigan buttoned over a crisp "
                        "white collared blouse, dark charcoal pleated midi skirt, brown leather loafers, carrying a "
                        "transparent plastic umbrella with a curved white handle."
                    ),
                    "personality": "Gentle, observant, slightly guarded emotionally.",
                    "voice_hint": "soft, clear, restrained young adult female voice with subtle warmth",
                },
                {
                    "id": "lu_chuan",
                    "name": "陆川",
                    "appearance": (
                        "Adult man age 21, photographer. Tall lean build, slightly messy short black hair "
                        "with damp forehead strands, gentle dark brown eyes. Wearing a slightly damp white "
                        "button-down cotton shirt with sleeves rolled to the forearms, dark slate trousers, "
                        "worn canvas sneakers, and a vintage silver-and-black 35mm film camera hanging on a "
                        "brown leather neck strap."
                    ),
                    "personality": "Quiet, warm, earnest, slightly hesitant before parting.",
                    "voice_hint": "calm, sincere, slightly low young adult male voice",
                },
            ],
        },
        "scenes": [
            {
                "scene_number": 1,
                "title": "雨歇",
                "location": "coastal_tram_street",
                "time_of_day": "late afternoon overcast turning dusk",
                "beat": (
                    "Three quiet pillow shots: rain thinning over the coastal city skyline and distant sea, "
                    "slow water droplets sliding off wet power lines against silver clouds, and a vintage cream-and-green "
                    "tram gliding past reflected in a wide street puddle. No dialogue."
                ),
                "shots": [
                    {"description": "EWS coastal skyline under towering blue-grey storm clouds as rain thins", "camera": "slow pan", "duration": 4.5, "hero": False},
                    {"description": "INSERT raindrops sliding along sagging overhead power lines with soft bokeh city lights", "camera": "static macro", "duration": 3.5, "hero": False},
                    {"description": "WS cream-and-green tram gliding across a wet crossing, mirrored in glowing puddles", "camera": "low locked tracking", "duration": 5.0, "hero": False},
                ],
                "dialogues": [],
            },
            {
                "scene_number": 2,
                "title": "站台重逢",
                "location": "tram_stop_shelter",
                "time_of_day": "dusk rain tapering off",
                "beat": (
                    "Inside the warm fluorescent glow of the glass tram-stop shelter. Lin Xia stands holding her clear umbrella, "
                    "watching the wet street. Lu Chuan jogs into the shelter, shoulders damp, shaking water off his hair. "
                    "Use shot/reverse-shot dialogue respecting the 180-degree rule."
                ),
                "shots": [
                    {"description": "WS tram-stop shelter glowing amber against blue dusk rain, Lin Xia waiting alone", "camera": "static", "duration": 4.5, "hero": False},
                    {"description": "MS Lu Chuan jogs under the shelter canopy wiping damp hair, camera on strap", "camera": "gentle pan", "duration": 4.0, "hero": False},
                    {"description": "MCU Lin Xia looks toward him with quiet reproach, holding clear umbrella", "camera": "static", "duration": 4.5, "hero": False},
                    {"description": "MCU reverse shot Lu Chuan smiles sheepishly, rainwater glistening on white shirt collar", "camera": "static", "duration": 4.5, "hero": False},
                ],
                "dialogues": [
                    {"speaker": "lin_xia", "text": "你又没带伞。", "emotion": "softly teasing, restrained"},
                    {"speaker": "lu_chuan", "text": "我在等雨停……也在等你。", "emotion": "warm, slightly breathless, sincere"},
                ],
            },
            {
                "scene_number": 3,
                "title": "告别的话",
                "location": "tram_stop_shelter",
                "time_of_day": "blue-hour dusk",
                "beat": (
                    "The quiet stillness after his smile fades. Insert on his fingers gripping the leather camera strap. "
                    "He confesses he is leaving tomorrow morning. Lin Xia pauses, hurt yet holding composure."
                ),
                "shots": [
                    {"description": "INSERT Lu Chuan's fingers tightening around the worn leather strap of his film camera", "camera": "static", "duration": 3.5, "hero": False},
                    {"description": "MCU Lu Chuan lowers his gaze, speaking quietly into the cooling blue light", "camera": "slow push-in", "duration": 5.0, "hero": False},
                    {"description": "CU Lin Xia stills, yellow hairpin catching shelter light, eyes wavering quietly", "camera": "static", "duration": 5.0, "hero": False},
                    {"description": "WS two-shot profile at opposite ends of the glass shelter bench, rain mist drifting between", "camera": "static", "duration": 4.5, "hero": False},
                ],
                "dialogues": [
                    {"speaker": "lu_chuan", "text": "明天早上七点的车，我要走了。", "emotion": "quiet, regretful, steady"},
                    {"speaker": "lin_xia", "text": "……为什么现在才说？", "emotion": "hurt whisper after a pause, holding back emotion"},
                ],
            },
            {
                "scene_number": 4,
                "title": "破云",
                "location": "wet_coastal_road",
                "time_of_day": "overcast breaking into blazing golden sunset",
                "beat": (
                    "HERO lighting transformation: towering clouds tear open directly above the wet street, flooding the "
                    "blue asphalt with breathtaking golden-amber and coral crepuscular rays. Lin Xia lowers her umbrella and "
                    "runs out toward the sea embankment; Lu Chuan follows a beat behind. No dialogue."
                ),
                "shots": [
                    {"description": "EWS HERO overcast clouds tearing open into blazing golden-amber sunset rays flooding wet street", "camera": "slow tilt up and wide reveal", "duration": 7.0, "hero": True},
                    {"description": "INSERT clear umbrella folding closed, last raindrops sparkling gold in sunlight", "camera": "static", "duration": 3.5, "hero": False},
                    {"description": "FS Lin Xia running joyfully toward the glowing sea horizon, wind catching her bob hair", "camera": "tracking follow", "duration": 4.5, "hero": False},
                    {"description": "MS Lu Chuan stepping into the golden flood, watching her run before jogging after her", "camera": "gentle dolly", "duration": 4.0, "hero": False},
                ],
                "dialogues": [],
            },
            {
                "scene_number": 5,
                "title": "最好的光",
                "location": "sea_embankment",
                "time_of_day": "brilliant golden hour over sparkling ocean",
                "beat": (
                    "At the coastal concrete embankment, golden sunlight blazes across wet rails and ocean waves. "
                    "Lu Chuan raises his vintage film camera. Lin Xia turns back against the luminous backlight (HERO shot), "
                    "wind sweeping her hair and yellow hairpin glowing. Shutter clicks, dissolving gracefully to a printed film photograph."
                ),
                "shots": [
                    {"description": "WS sea embankment overlooking glowing golden ocean under towering sunlit clouds", "camera": "static", "duration": 4.5, "hero": False},
                    {"description": "MCU Lu Chuan raises the silver 35mm camera to his eye, warm flare grazing the lens", "camera": "slow push-in", "duration": 4.0, "hero": False},
                    {"description": "MCU Lin Xia shields her face half-smiling in golden rim light, embarrassed yet glowing", "camera": "static", "duration": 5.0, "hero": False},
                    {"description": "HERO CU Lin Xia turns fully into sunset backlight, hair floating, specular catchlights, warm lens flare", "camera": "slow orbital drift", "duration": 6.5, "hero": True},
                    {"description": "INSERT shutter button presses down, soft golden flash dissolving into a warm vintage film print", "camera": "static", "duration": 4.0, "hero": False},
                ],
                "dialogues": [
                    {"speaker": "lin_xia", "text": "别拍了……我现在一定很难看。", "emotion": "shy, laughing softly through bittersweet feelings"},
                    {"speaker": "lu_chuan", "text": "不，这是我见过最好看的光。", "emotion": "gentle, awed, deeply sincere"},
                ],
            },
            {
                "scene_number": 6,
                "title": "翌晨",
                "location": "tram_stop_shelter",
                "time_of_day": "crisp clear morning",
                "beat": (
                    "The following clear morning. The empty tram-stop shelter washed in pure cerulean light. "
                    "The developed sunset photograph is tucked neatly inside the metal glass-panel frame. "
                    "Lin Xia notices it, smiles faintly under the bright blue sky. Lingering sky pillow shot."
                ),
                "shots": [
                    {"description": "WS empty tram-stop shelter in crisp clear morning sunlight, sparkling blue sky above", "camera": "static", "duration": 4.5, "hero": False},
                    {"description": "INSERT sunset film photograph of Lin Xia tucked into the shelter window frame, fluttering slightly", "camera": "slow push-in", "duration": 4.5, "hero": False},
                    {"description": "CU Lin Xia touches the corner of the photo, a gentle quiet smile forming in morning sun", "camera": "static", "duration": 4.5, "hero": False},
                    {"description": "EWS lingering upward tilt to vast luminous cerulean sky and drifting white morning clouds", "camera": "slow tilt up", "duration": 5.0, "hero": False},
                ],
                "dialogues": [],
            },
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def cmd_pilot(args: Any) -> int:
    pilot_json = write_pilot_manifest(PILOT_DIR / "after_the_rain.json")
    manifest = load_manifest(pilot_json)
    result = run_pipeline(
        manifest,
        Path(args.out),
        stage=args.stage,
        max_credits=args.max_credits,
        takes=args.takes,
        capabilities_path=args.capabilities,
    )
    return int(result["exit_code"])
