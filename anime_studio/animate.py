"""Video animation stage: veo-lite (cap 0) and hero omni-1.2-flash with QC and 1080p upscale."""
from __future__ import annotations

import math
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .bible import _try_upload_candidates
from .budget import BudgetLedger, read_credits_balance
from .config import REPO_ROOT
from .director import load_motion_suffix, rewrite_prompt
from .gemini import GeminiClient
from .gflow import (
    AnimeGFlow,
    AnimeGFlowError,
    BudgetExhausted,
    ContentPolicy,
    Deferred,
    NeedsReconcile,
    OverCap,
    ReferenceInvalid,
    extract_media_id,
    extract_server_paths,
    make_idempotency_key,
)
from .qc import score_clip
from .schema import Bible, Shot, ShotPlan
from .state import AssetRecord, StateStore

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
from renderer.gflow_client import VEO_LITE_DURATIONS  # noqa: E402


def snap_veo_duration_ceil(seconds: float) -> int:
    """Snap up to the smallest Veo 3.1 Lite duration >= seconds (capped at 8)."""
    for d in VEO_LITE_DURATIONS:
        if d >= seconds - 1e-6:
            return d
    return VEO_LITE_DURATIONS[-1]


SPOKEN_LANGUAGE_LABELS: dict[str, tuple[str, str]] = {
    "zh": ("Mandarin Chinese (普通话)", "Mandarin"),
    "en": ("natural English", "English"),
    "ja": ("natural Japanese (日本語)", "Japanese"),
    "ko": ("natural Korean (한국어)", "Korean"),
    "yue": ("natural Cantonese (粤语)", "Cantonese"),
    "es": ("natural Spanish (Español)", "Spanish"),
}

CHARACTER_DESCRIPTORS = {
    "lin_xia": "the young woman with the short dark bob and yellow hairpin",
    "林夏": "the young woman with the short dark bob and yellow hairpin",
    "lu_chuan": "the young man with the film camera",
    "陆川": "the young man with the film camera",
}


def _norm_prompt_lang(language: str | None) -> str:
    raw = (language or "zh").strip().lower().replace("_", "-")
    base = raw.split("-", 1)[0]
    if base in ("zh", "cmn"):
        return "zh"
    if base == "jp":
        return "ja"
    if base == "kr":
        return "ko"
    return base or "zh"


def _concise_visual_descriptor(text: str, name: str) -> str:
    cleaned = (text or "").strip()
    if name:
        cleaned = re.sub(re.escape(name), "", cleaned, flags=re.IGNORECASE).strip(" ,.;:")
    words = cleaned.split()
    if not words:
        return "the character"
    snippet = " ".join(words[:14]).strip(" ,.;:")
    if not snippet.lower().startswith(("the ", "a ", "an ")):
        snippet = f"the {snippet[0].lower() + snippet[1:]}" if len(snippet) > 1 else snippet
    return snippet


def _build_character_descriptors(bible: Bible | None) -> dict[str, str]:
    descs = dict(CHARACTER_DESCRIPTORS)
    if bible is None:
        return descs
    for ch in bible.characters:
        if ch.id not in descs:
            descs[ch.id] = _concise_visual_descriptor(ch.canonical_prompt or ch.appearance, ch.name)
        if ch.name and ch.name not in descs:
            descs[ch.name] = descs[ch.id]
    return descs


def _scrub_character_names(text: str, bible: Bible | None, *, fallback_label: str | None = None) -> str:
    if not text or bible is None:
        return text
    descs = _build_character_descriptors(bible)
    pairs: list[tuple[str, str]] = []
    for ch in bible.characters:
        rep = fallback_label if fallback_label is not None else descs.get(ch.id, "the character")
        if ch.name and len(ch.name) >= 2:
            pairs.append((ch.name, rep))
        if ch.id and len(ch.id) >= 3 and "_" in ch.id:
            pairs.append((ch.id, rep))
    out = text
    for name, rep in sorted(pairs, key=lambda kv: len(kv[0]), reverse=True):
        if re.search(r"^[A-Za-z0-9_ ]+$", name):
            out = re.sub(rf"\b{re.escape(name)}\b", rep, out, flags=re.IGNORECASE)
        else:
            out = out.replace(name, rep)
    return out


def compose_motion_prompt(
    shot: Shot,
    *,
    override_motion: str | None = None,
    language: str = "zh",
    bible: Bible | None = None,
    scrub_names: bool = False,
    props: list[str] | None = None,
) -> str:
    from .voice import display_text

    body = (override_motion or shot.motion_prompt).strip()
    if bible is not None:
        body = _scrub_character_names(body, bible)
    suffix = load_motion_suffix()
    has_props = any(str(p).strip() for p in (props or []))
    prop_guard = "Keep foreground set props solid and unchanged throughout the shot. " if has_props else ""
    move = f"Camera: {shot.camera_move}. " if shot.camera_move else ""
    lang_code = _norm_prompt_lang(language)
    spoken_phrase, short_label = SPOKEN_LANGUAGE_LABELS.get(lang_code, SPOKEN_LANGUAGE_LABELS["en"])
    descs = _build_character_descriptors(bible)
    if shot.native_dialogue and shot.dialogue:
        suffix = re.sub(
            r"Audio:.*$",
            f"Audio: only that spoken {short_label} line plus natural ambient sound; no music, no other voices.",
            suffix,
        )
        dlg_parts: list[str] = []
        for dl in shot.dialogue:
            desc = descs.get(dl.speaker, dl.speaker or "the character")
            if bible is not None and desc == dl.speaker:
                desc = _scrub_character_names(desc, bible)
            line_txt = display_text(dl.text)
            if scrub_names and bible is not None:
                line_txt = _scrub_character_names(line_txt, bible, fallback_label="you" if lang_code == "en" else "你")
            style_s = (dl.style or "natural, expressive").strip()
            dlg_parts.append(
                f'Dialogue, spoken aloud in {spoken_phrase} with accurate lip sync: '
                f'{desc} says "{line_txt}" — {style_s}.'
            )
        if len(shot.characters) >= 2:
            dlg_parts.append("The other person stays silent with mouth closed.")
        return f"{move}{body} {' '.join(dlg_parts)} {prop_guard}{suffix}".strip()
    if shot.characters:
        return f"{move}{body} All characters keep their mouths closed and do not speak. {prop_guard}{suffix}".strip()
    return f"{move}{body} {prop_guard}{suffix}".strip()


def _extract_last_frame(clip_path: Path, dst_png: Path, ffmpeg: str) -> Path | None:
    dst_png.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-nostdin",
            "-sseof",
            "-0.15",
            "-i",
            str(clip_path),
            "-update",
            "1",
            "-frames:v",
            "1",
            str(dst_png),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode == 0 and dst_png.is_file() and dst_png.stat().st_size > 0:
        return dst_png
    return None


def _should_chain_last_frame(prev_shot: Shot, shot: Shot) -> bool:
    if not shot.setup_group or prev_shot.setup_group != shot.setup_group:
        return False
    if shot.transition_in == "match":
        return True
    return prev_shot.size == shot.size and prev_shot.characters == shot.characters


def _format_gflow_err(exc: AnimeGFlowError) -> str:
    err = exc.error
    if err is None:
        return str(exc)[:800]
    parts = [
        f"type={err.type}" if err.type else "",
        f"exit={err.exit_code}" if err.exit_code is not None else "",
        f"detail={err.detail}" if err.detail else "",
        f"raw={err.raw}" if err.raw else "",
    ]
    txt = " | ".join(p for p in parts if p) or str(exc)
    return txt[:800]


def animate_shots(
    *,
    plan: ShotPlan,
    clips_dir: Path,
    gf: AnimeGFlow,
    gemini: GeminiClient,
    state: StateStore,
    budget: BudgetLedger,
    job_id: str,
    aspect: str = "16:9",
    capabilities: dict[str, Any] | None = None,
    ffmpeg: str | None = None,
    bible: Bible | None = None,
) -> None:
    clips_dir.mkdir(parents=True, exist_ok=True)
    recs = (capabilities or {}).get("recommendations") or {}
    base_model = recs.get("base_video_model") or budget.config.base_model
    input_kind = recs.get("i2v_input_kind") or "server_path"
    can_upscale = bool(recs.get("upscale_1080p", True))
    project_id = state.meta.get("flow_project_id")
    prev_shot_done: tuple[Shot, Path] | None = None

    for shot in plan.shots:
        asset_id = f"clip:{shot.id}"
        final_path = clips_dir / f"{shot.id}.mp4"
        if state.is_done(asset_id, require_local=True):
            if final_path.is_file():
                prev_shot_done = (shot, final_path)
            continue
        if state.is_needs_reconcile(asset_id):
            raise NeedsReconcile(f"Clip {asset_id} needs manual reconciliation; aborting retry")
        pending_rec = state.get(asset_id)
        if pending_rec and pending_rec.status == "deferred" and "reconciled" in (pending_rec.error or ""):
            print(f"[anim] skipping {shot.id}: deferred after reconciliation ({pending_rec.error})", flush=True)
            continue
        if pending_rec and pending_rec.status == "pending" and (pending_rec.server_path or pending_rec.media_id):
            dl_fn = getattr(gf, "download_with_retry", gf.download)
            if pending_rec.server_path:
                dl_fn({"files": [pending_rec.server_path]}, final_path)
            elif pending_rec.media_id:
                dl_res = gf.client.download_media(pending_rec.media_id)
                dl_fn(dl_res, final_path)
            state.update(asset_id, status="done", local_path=str(final_path), error=None)
            if final_path.is_file():
                prev_shot_done = (shot, final_path)
            continue

        kf_rec = state.get(f"kf:{shot.id}")
        if not kf_rec or kf_rec.status != "done":
            print(f"[anim] skipping {shot.id}: keyframe not ready", flush=True)
            continue
        start_ref = (
            (kf_rec.media_id or kf_rec.server_path)
            if input_kind == "uuid"
            else (kf_rec.server_path or kf_rec.media_id)
        )
        if not start_ref:
            print(f"[anim] skipping {shot.id}: no remote keyframe ref", flush=True)
            continue
        kf_local = Path(kf_rec.local_path) if kf_rec.local_path else None
        if prev_shot_done is not None and ffmpeg and hasattr(gf, "upload_image"):
            prev_shot, prev_clip = prev_shot_done
            if _should_chain_last_frame(prev_shot, shot) and prev_clip.is_file():
                chain_png = clips_dir / f"{shot.id}_chain_start.png"
                extracted = _extract_last_frame(prev_clip, chain_png, ffmpeg)
                if extracted is not None:
                    chain_mid, new_pid = _try_upload_candidates(
                        gf, [str(extracted)], project_id=project_id
                    )
                    if chain_mid:
                        if new_pid:
                            project_id = new_pid
                            state.meta["flow_project_id"] = new_pid
                        start_ref = chain_mid
                        kf_local = extracted
                        print(f"[anim] {shot.id}: chained last frame from {prev_shot.id}", flush=True)

        end_rec = state.get(f"kf_end:{shot.id}")
        end_ref = (
            (
                (end_rec.media_id or end_rec.server_path)
                if input_kind == "uuid"
                else (end_rec.server_path or end_rec.media_id)
            )
            if (end_rec and end_rec.status == "done")
            else None
        )

        choice = budget.choose_model(hero=shot.hero, base_model=base_model)
        model = choice.model
        shot_cap = choice.max_credits
        is_lp = "lp" in model
        takes = 1 if (choice.is_hero_tier or not is_lp) else budget.config.takes
        downgraded_reason = choice.downgraded_reason

        motion_override: str | None = None
        rewrite_hints = state.meta.get("clip_rewrite_hints")
        if isinstance(rewrite_hints, dict) and shot.id in rewrite_hints:
            hint_text = str(rewrite_hints.pop(shot.id) or "").strip()
            state.save()
            if hint_text:
                _, rewritten = rewrite_prompt(gemini, shot, hint_text, mode="video_qc")
                motion_override = rewritten
        best_choice: tuple[float, dict[str, Any], Path, str | None, str, str, int] | None = None
        accepted = False
        skip_shot = False
        skip_error: str | None = None
        scrub_names = False
        force_silent_mouth = False
        silent_retry_pending = False
        kf_ref_repaired = False
        attempt_counter = 0

        for round_idx in range(2):
            prompt = compose_motion_prompt(
                shot,
                override_motion=motion_override,
                language=plan.language,
                bible=bible,
                scrub_names=scrub_names,
                props=plan.props_for_shot(shot),
            )
            dur = (
                max(3, min(10 if end_ref else 15, int(math.ceil(shot.duration_s))))
                if "omni" in model
                else snap_veo_duration_ceil(shot.duration_s)
            )
            use_end = end_ref if ("omni" in model and end_ref) else None
            take_count = takes if round_idx == 0 else 1

            for take in range(1, take_count + 1):
                attempt_counter += 1
                cand_path = clips_dir / f"{shot.id}_r{round_idx + 1}_t{take}.mp4"
                idem = make_idempotency_key(job_id, asset_id, attempt_counter, f"{prompt}|start={start_ref}|end={use_end or ''}", model)
                credits_before = read_credits_balance(gf) if shot_cap > 0 else None
                res = None
                try:
                    res = gf.generate_video(
                        prompt,
                        aspect=aspect,
                        duration=dur,
                        model=model,
                        max_credits=shot_cap,
                        mode="i2v",
                        initial_frame=start_ref,
                        end_frame=use_end,
                        project=project_id,
                        idempotency_key=idem,
                        wait=False,
                    )
                except OverCap as exc:
                    if shot_cap > 0 and "omni" in model:
                        # Hero omni OverCap -> drop to free veo-lite-lp, then paid veo-lite if LP fails.
                        print(f"[anim] {shot.id} OverCap on {model} ({exc}); downgrading to {base_model}", flush=True)
                        model = base_model
                        shot_cap = 0
                        use_end = None
                        downgraded_reason = "over_cap"
                        dur = snap_veo_duration_ceil(shot.duration_s)
                        idem_lp = make_idempotency_key(job_id, asset_id, f"{attempt_counter}lp", f"{prompt}|start={start_ref}|end=", model)
                        try:
                            res = gf.generate_video(
                                prompt,
                                aspect=aspect,
                                duration=dur,
                                model=model,
                                max_credits=0,
                                mode="i2v",
                                initial_frame=start_ref,
                                project=project_id,
                                idempotency_key=idem_lp,
                                wait=False,
                            )
                        except (OverCap, AnimeGFlowError) as lp_exc:
                            if isinstance(lp_exc, (NeedsReconcile, ContentPolicy)):
                                raise
                            if isinstance(lp_exc, Deferred):
                                raise
                            fb = budget.choose_paid_fallback(reason="over_cap_lp_unavailable")
                            model = fb.model
                            shot_cap = fb.max_credits
                            takes = 1
                            downgraded_reason = fb.downgraded_reason
                            credits_before = read_credits_balance(gf)
                            idem_fb = make_idempotency_key(job_id, asset_id, f"{attempt_counter}fb", f"{prompt}|start={start_ref}|end=", model)
                            res = gf.generate_video(
                                prompt,
                                aspect=aspect,
                                duration=dur,
                                model=model,
                                max_credits=shot_cap,
                                mode="i2v",
                                initial_frame=start_ref,
                                project=project_id,
                                idempotency_key=idem_fb,
                                wait=False,
                            )
                    elif shot_cap == 0 and model == budget.config.base_model:
                        fb = budget.choose_paid_fallback(reason="lp_over_cap")
                        print(f"[anim] {shot.id} {model} OverCap ({exc}); falling back to {fb.model} (cap={fb.max_credits})", flush=True)
                        model = fb.model
                        shot_cap = fb.max_credits
                        takes = 1
                        downgraded_reason = fb.downgraded_reason
                        credits_before = read_credits_balance(gf)
                        dur = snap_veo_duration_ceil(shot.duration_s)
                        idem_fb = make_idempotency_key(job_id, asset_id, f"{attempt_counter}fb", f"{prompt}|start={start_ref}|end=", model)
                        res = gf.generate_video(
                            prompt,
                            aspect=aspect,
                            duration=dur,
                            model=model,
                            max_credits=shot_cap,
                            mode="i2v",
                            initial_frame=start_ref,
                            project=project_id,
                            idempotency_key=idem_fb,
                            wait=False,
                        )
                    else:
                        state.update(asset_id, status="deferred", error=str(exc))
                        raise Deferred(f"Model {model} refused OverCap: {exc}") from exc
                except BudgetExhausted:
                    raise
                except NeedsReconcile as exc:
                    err_up = str(exc).upper()
                    if shot_cap == 0 and ("AUDIO_FILTERED" in err_up or "PROMINENT_PEOPLE" in err_up):
                        # Never resend; defer this single 0-credit filtered shot so remaining shots finish cleanly.
                        state.update(
                            asset_id,
                            status="deferred",
                            idempotency_key=idem,
                            model=model,
                            prompt=prompt,
                            error=f"reconciled_filter: {exc}",
                        )
                        skip_error = f"reconciled_filter: {exc}"
                        skip_shot = True
                        res = None
                        print(f"[anim] {shot.id} deferred after filter ({skip_error[:180]}); continuing episode", flush=True)
                        break
                    state.update(asset_id, status="needs_reconcile", idempotency_key=idem, model=model, prompt=prompt, error=str(exc))
                    raise
                except Deferred as exc:
                    state.update(asset_id, status="deferred", error=str(exc))
                    raise
                except ContentPolicy as exc:
                    if shot.native_dialogue and not force_silent_mouth:
                        # Retry once silently with scrubbed names; dialogue stage will redub via IndexTTS-2.5.
                        force_silent_mouth = True
                        silent_retry_pending = True
                        scrub_names = True
                        shot.native_dialogue = False
                        print(
                            f"[anim] {shot.id} hit ContentPolicy on native_dialogue ({exc}); "
                            "retrying silent-mouth with scrubbed names for IndexTTS-2.5 redub",
                            flush=True,
                        )
                        break
                    _, mp_new = rewrite_prompt(gemini, shot, str(exc), mode="content_policy")
                    motion_override = mp_new
                    scrub_names = True
                    break
                except ReferenceInvalid as exc:
                    if kf_ref_repaired or not hasattr(gf, "upload_image"):
                        raise
                    kf_ref_repaired = True
                    new_start, new_pid = _try_upload_candidates(
                        gf, [kf_rec.server_path, kf_rec.local_path], project_id=project_id
                    )
                    if not new_start:
                        raise
                    if new_pid:
                        project_id = new_pid
                        state.meta["flow_project_id"] = new_pid
                    state.update(f"kf:{shot.id}", media_id=new_start)
                    start_ref = new_start
                    if use_end and end_rec:
                        new_end, _ = _try_upload_candidates(
                            gf, [end_rec.server_path, end_rec.local_path], project_id=project_id
                        )
                        if new_end:
                            state.update(f"kf_end:{shot.id}", media_id=new_end)
                            use_end = new_end
                        else:
                            use_end = None
                    attempt_counter += 1
                    idem_retry = make_idempotency_key(
                        job_id,
                        asset_id,
                        attempt_counter,
                        f"{prompt}|start={start_ref}|end={use_end or ''}",
                        model,
                    )
                    res = gf.generate_video(
                        prompt,
                        aspect=aspect,
                        duration=dur,
                        model=model,
                        max_credits=shot_cap,
                        mode="i2v",
                        initial_frame=start_ref,
                        end_frame=use_end,
                        project=project_id,
                        idempotency_key=idem_retry,
                        wait=False,
                    )
                except AnimeGFlowError as exc:
                    gf_err = exc.error
                    next_act = (gf_err.next_action if gf_err else "none").lower()
                    exit_code = getattr(gf_err, "exit_code", None)
                    if next_act == "fix_input" or exit_code in (11, 32, 36):
                        err_detail_low = ((gf_err.detail if gf_err else "") + " " + str(exc)).lower()
                        if exit_code == 11 and "duration" in err_detail_low and "omni" not in model and dur != 6:
                            print(
                                f"[anim] {shot.id} exit=11 missing {dur}s duration control on {model}; retrying once with duration=6",
                                flush=True,
                            )
                            idem_d6 = make_idempotency_key(
                                job_id,
                                asset_id,
                                f"{attempt_counter}d6",
                                f"{prompt}|start={start_ref}|end=|dur=6",
                                model,
                            )
                            try:
                                res = gf.generate_video(
                                    prompt,
                                    aspect=aspect,
                                    duration=6,
                                    model=model,
                                    max_credits=shot_cap,
                                    mode="i2v",
                                    initial_frame=start_ref,
                                    project=project_id,
                                    idempotency_key=idem_d6,
                                    wait=False,
                                )
                                dur = 6
                            except AnimeGFlowError as d6_exc:
                                if isinstance(d6_exc, (NeedsReconcile, Deferred, ContentPolicy)):
                                    raise
                                skip_error = _format_gflow_err(d6_exc)
                                print(f"[anim] {shot.id} duration=6 retry failed ({skip_error}); skipping shot", flush=True)
                                skip_shot = True
                                res = None
                                break
                        elif kf_rec.server_path and start_ref != kf_rec.server_path:
                            print(
                                f"[anim] {shot.id} ref rejected (exit={exit_code}, next_action={next_act}); "
                                "retrying once with server_path",
                                flush=True,
                            )
                            retry_end = (
                                end_rec.server_path
                                if (end_rec and end_rec.status == "done" and "omni" in model)
                                else None
                            )
                            idem_sp = make_idempotency_key(
                                job_id,
                                asset_id,
                                f"{attempt_counter}sp",
                                f"{prompt}|start={kf_rec.server_path}|end={retry_end or ''}",
                                model,
                            )
                            try:
                                res = gf.generate_video(
                                    prompt,
                                    aspect=aspect,
                                    duration=dur,
                                    model=model,
                                    max_credits=shot_cap,
                                    mode="i2v",
                                    initial_frame=kf_rec.server_path,
                                    end_frame=retry_end,
                                    project=project_id,
                                    idempotency_key=idem_sp,
                                    wait=False,
                                )
                                start_ref = kf_rec.server_path
                                use_end = retry_end
                            except AnimeGFlowError as sp_exc:
                                if isinstance(sp_exc, (NeedsReconcile, Deferred, ContentPolicy)):
                                    raise
                                skip_error = _format_gflow_err(sp_exc)
                                print(f"[anim] {shot.id} server_path retry failed ({skip_error}); skipping shot", flush=True)
                                skip_shot = True
                                res = None
                                break
                        else:
                            skip_error = _format_gflow_err(exc)
                            print(
                                f"[anim] {shot.id} input rejected (exit={exit_code}, next_action={next_act}): "
                                f"{skip_error}; skipping shot without paid fallback",
                                flush=True,
                            )
                            skip_shot = True
                            res = None
                            break
                    # Non-reconcile error with next_action != retry/fix_input on free LP -> fall back to paid veo-lite.
                    elif shot_cap == 0 and model == budget.config.base_model and next_act not in ("retry", "fix_input") and exit_code not in (32, 36):
                        fb = budget.choose_paid_fallback(reason="lp_unavailable")
                        print(f"[anim] {shot.id} {model} unavailable ({exc}); falling back to {fb.model} (cap={fb.max_credits})", flush=True)
                        model = fb.model
                        shot_cap = fb.max_credits
                        takes = 1
                        downgraded_reason = fb.downgraded_reason
                        credits_before = read_credits_balance(gf)
                        dur = snap_veo_duration_ceil(shot.duration_s)
                        idem_fb = make_idempotency_key(job_id, asset_id, f"{attempt_counter}fb", f"{prompt}|start={start_ref}|end=", model)
                        res = gf.generate_video(
                            prompt,
                            aspect=aspect,
                            duration=dur,
                            model=model,
                            max_credits=shot_cap,
                            mode="i2v",
                            initial_frame=start_ref,
                            project=project_id,
                            idempotency_key=idem_fb,
                            wait=False,
                        )
                    else:
                        raise

                if res is None:
                    continue
                credits_after = read_credits_balance(gf) if shot_cap > 0 else None
                spent = budget.record_spend(credits_before=credits_before, credits_after=credits_after)
                vid_id = extract_media_id(res)
                vid_paths = extract_server_paths(res)
                vid_sp = vid_paths[0] if vid_paths else None
                # Save pending record before download so a timeout resumes download only (never regenerates).
                state.put(
                    asset_id,
                    AssetRecord(
                        status="pending",
                        media_id=vid_id,
                        server_path=vid_sp,
                        project_id=project_id,
                        idempotency_key=idem,
                        take=attempt_counter,
                        model=model,
                        prompt=prompt,
                        credits=spent,
                    ),
                )
                dl_fn = getattr(gf, "download_with_retry", gf.download)
                try:
                    dl_fn(res, cand_path)
                except Exception as dl_exc:
                    state.update(asset_id, status="pending", error=f"download_failed: {dl_exc}")
                    raise

                try:
                    qc = score_clip(
                        gemini,
                        clip_path=cand_path,
                        keyframe_path=kf_local,
                        motion_prompt=prompt,
                        ffmpeg=ffmpeg,
                    )
                except Exception as exc:
                    qc = {"overall": 6.5, "accept": True, "issues": [f"qc_skipped: {exc}"], "fix_hint": ""}

                sc = float(qc.get("overall") or 0.0)
                if best_choice is None or sc > best_choice[0]:
                    best_choice = (sc, qc, cand_path, vid_id, model, prompt, spent)
                if qc.get("accept"):
                    accepted = True
                    break

            if skip_shot or accepted or round_idx == 1:
                break
            if silent_retry_pending:
                silent_retry_pending = False
                continue
            if shot_cap > 0 and budget.remaining < 5:
                print(f"[anim] {shot.id} skipping QC retry due to low remaining budget ({budget.remaining})", flush=True)
                break
            hint = best_choice[1].get("fix_hint") if best_choice else ""
            _, simplified = rewrite_prompt(
                gemini, shot, f"Simplify motion cleanly. Previous issue: {hint}", mode="video_qc"
            )
            motion_override = simplified

        if best_choice is None:
            cur_rec = state.get(asset_id)
            if cur_rec and cur_rec.status == "deferred" and "reconciled" in (cur_rec.error or ""):
                continue
            state.update(asset_id, status="failed", error=skip_error or "No video candidates generated")
            continue

        sc, qc, chosen_path, chosen_vid, chosen_model, chosen_prompt, spent = best_choice
        # Attempt free 1080p upscale when available.
        upscaled = False
        if can_upscale and chosen_vid:
            try:
                up_res = gf.upscale_video(chosen_vid, scale="1080p", project=project_id)
                gf.download(up_res, final_path)
                upscaled = True
            except Exception as exc:
                print(f"[anim] 1080p upscale unavailable for {shot.id}, keeping 720p: {exc}", flush=True)
        if not upscaled:
            final_path.write_bytes(chosen_path.read_bytes())

        flags: list[str] = []
        if downgraded_reason:
            flags.append(f"downgraded:{downgraded_reason}")
        if not accepted:
            flags.append(f"low_qc:{sc:.1f}")
        if not upscaled:
            flags.append("res:720p")
        state.put(
            asset_id,
            AssetRecord(
                status="done",
                media_id=chosen_vid,
                local_path=str(final_path),
                project_id=project_id,
                take=attempt_counter,
                model=chosen_model,
                prompt=chosen_prompt,
                qc=qc,
                credits=spent,
                flagged=bool(flags),
                flag_reason=";".join(flags) if flags else None,
            ),
        )
        if final_path.is_file():
            prev_shot_done = (shot, final_path)


def _probe_video_resolution(video_path: Path, ffmpeg: str) -> tuple[int, int] | None:
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(video_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    for line in (proc.stderr or "").splitlines():
        if "Video:" in line:
            m = re.search(r"\b(\d{2,5})x(\d{2,5})\b", line)
            if m:
                return int(m.group(1)), int(m.group(2))
    return None


def upscale_clips(
    *,
    plan: ShotPlan,
    clips_dir: Path,
    gf: AnimeGFlow,
    state: StateStore,
    project_id: str | None = None,
    hero_first: bool = True,
    ffmpeg: str | None = None,
) -> dict[str, Any]:
    """Best-effort deferred 1080p upscale pass for done clips still flagged ``res:720p``."""
    clips_dir.mkdir(parents=True, exist_ok=True)
    if not ffmpeg:
        from renderer.mux import ffmpeg_executable

        ffmpeg = ffmpeg_executable()
    pid = project_id or state.meta.get("flow_project_id")
    ordered = (
        sorted(plan.shots, key=lambda s: (0 if s.hero else 1, s.scene, s.order))
        if hero_first
        else list(plan.shots)
    )
    dl_fn = getattr(gf, "download_with_retry", gf.download)
    upscaled: list[str] = []
    skipped: list[str] = []
    failed: list[str] = []

    for shot in ordered:
        asset_id = f"clip:{shot.id}"
        rec = state.get(asset_id)
        if not rec or rec.status != "done" or not rec.media_id:
            skipped.append(shot.id)
            continue
        flags = [f for f in (rec.flag_reason or "").split(";") if f]
        if "res:720p" not in flags:
            skipped.append(shot.id)
            continue
        final_path = Path(rec.local_path) if rec.local_path else (clips_dir / f"{shot.id}.mp4")
        tmp_path = clips_dir / f"{shot.id}_1080.mp4.tmp"
        try:
            up_res = gf.upscale_video(rec.media_id, scale="1080p", project=pid)
            dl_fn(up_res, tmp_path)
            dims = _probe_video_resolution(tmp_path, ffmpeg)
            if not dims or max(dims) < 1920 or min(dims) < 1080:
                raise RuntimeError(f"upscaled output dimensions not 1080p: {dims}")
            tmp_path.replace(final_path)
            new_flags = [f for f in flags if f != "res:720p"]
            state.update(
                asset_id,
                local_path=str(final_path),
                flagged=bool(new_flags),
                flag_reason=";".join(new_flags) if new_flags else None,
            )
            upscaled.append(shot.id)
            print(f"[upscale] {shot.id}: OK {dims[0]}x{dims[1]}", flush=True)
        except Exception as exc:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            failed.append(f"{shot.id}: {exc}")
            print(f"[upscale] {shot.id}: FAILED ({exc}); keeping 720p", flush=True)

    summary = {
        "upscaled_count": len(upscaled),
        "failed_count": len(failed),
        "skipped_count": len(skipped),
        "upscaled": upscaled,
        "failed": failed,
    }
    print(
        f"[upscale] done: upscaled={len(upscaled)} failed={len(failed)} skipped={len(skipped)}",
        flush=True,
    )
    return summary


def rescore_skipped_clips(
    *,
    plan: ShotPlan,
    clips_dir: Path,
    gemini: GeminiClient,
    state: StateStore,
    ffmpeg: str | None = None,
    bible: Bible | None = None,
) -> dict[str, Any]:
    """Re-score done clips whose previous QC hit ``qc_skipped`` (report only, no regeneration)."""
    if not ffmpeg:
        from renderer.mux import ffmpeg_executable

        ffmpeg = ffmpeg_executable()
    rescored: list[dict[str, Any]] = []
    failed: list[str] = []

    for shot in plan.shots:
        asset_id = f"clip:{shot.id}"
        rec = state.get(asset_id)
        if not rec or rec.status != "done":
            continue
        clip_path = Path(rec.local_path) if rec.local_path else (clips_dir / f"{shot.id}.mp4")
        if not clip_path.is_file():
            continue
        issues_str = str((rec.qc or {}).get("issues") or "")
        if "qc_skipped" not in issues_str:
            continue
        kf_rec = state.get(f"kf:{shot.id}")
        kf_local = Path(kf_rec.local_path) if (kf_rec and kf_rec.local_path and Path(kf_rec.local_path).is_file()) else None
        prompt = rec.prompt or compose_motion_prompt(shot, language=plan.language, bible=bible)
        try:
            qc = score_clip(
                gemini,
                clip_path=clip_path,
                keyframe_path=kf_local,
                motion_prompt=prompt,
                ffmpeg=ffmpeg,
            )
        except Exception as exc:
            print(f"[qc_clips] {shot.id} failed: {exc}", flush=True)
            failed.append(f"{shot.id}: {exc}")
            continue
        sc = float(qc.get("overall") or 0.0)
        flags = [f for f in (rec.flag_reason or "").split(";") if f and not f.startswith("low_qc:")]
        if not qc.get("accept"):
            flags.append(f"low_qc:{sc:.1f}")
        state.update(
            asset_id,
            qc=qc,
            flagged=bool(flags),
            flag_reason=";".join(flags) if flags else None,
        )
        backend = getattr(gemini, "last_backend", "")
        print(
            f"[qc_clips] {shot.id}: overall={sc:.2f} accept={qc.get('accept')} backend={backend} "
            f"issues={len(qc.get('issues') or [])}",
            flush=True,
        )
        rescored.append(
            {
                "shot_id": shot.id,
                "overall": sc,
                "accept": bool(qc.get("accept")),
                "issues": list(qc.get("issues") or []),
                "fix_hint": str(qc.get("fix_hint") or ""),
                "backend": backend,
            }
        )

    scores = [r["overall"] for r in rescored]
    avg = round(sum(scores) / len(scores), 2) if scores else None
    summary = {
        "rescored_count": len(rescored),
        "failed_count": len(failed),
        "avg_overall": avg,
        "accepted_count": sum(1 for r in rescored if r["accept"]),
        "failed": failed,
        "results": rescored,
    }
    print(
        f"[qc_clips] done: rescored={len(rescored)} failed={len(failed)} avg={avg} "
        f"accepted={summary['accepted_count']}",
        flush=True,
    )
    return summary


def reshoot_clips(
    *,
    shot_ids: list[str],
    plan: ShotPlan,
    clips_dir: Path,
    gf: AnimeGFlow,
    gemini: GeminiClient,
    state: StateStore,
    budget: BudgetLedger,
    job_id: str,
    aspect: str = "16:9",
    capabilities: dict[str, Any] | None = None,
    ffmpeg: str | None = None,
    bible: Bible | None = None,
) -> dict[str, Any]:
    """Reshoot selected clips using previous QC fix_hints, keeping the higher-scoring take."""
    clips_dir.mkdir(parents=True, exist_ok=True)
    shot_map = {s.id: s for s in plan.shots}
    prev_map = state.meta.setdefault("clip_prev", {})
    hints_map = state.meta.setdefault("clip_rewrite_hints", {})
    results: list[dict[str, Any]] = []

    for sid in shot_ids:
        shot = shot_map.get(sid)
        if shot is None:
            results.append({"shot_id": sid, "status": "missing_in_plan"})
            continue
        asset_id = f"clip:{sid}"
        cur_rec = state.get(asset_id)
        cur_path = Path(cur_rec.local_path) if (cur_rec and cur_rec.local_path) else (clips_dir / f"{sid}.mp4")
        prev_path = clips_dir / f"{sid}_prev.mp4"

        old_rec_dict: dict[str, Any] | None = None
        if cur_rec and cur_rec.status == "done" and cur_path.is_file():
            shutil.copy2(cur_path, prev_path)
            old_rec_dict = cur_rec.to_dict()
            prev_map[sid] = old_rec_dict
            old_hint = str((cur_rec.qc or {}).get("fix_hint") or "").strip()
            if old_hint:
                hints_map[sid] = old_hint
            state.assets.pop(asset_id, None)
            state.save()
        elif sid in prev_map and isinstance(prev_map[sid], dict):
            old_rec_dict = prev_map[sid]

        old_score = float(((old_rec_dict or {}).get("qc") or {}).get("overall") or 0.0) if old_rec_dict else None
        sub_plan = ShotPlan(title=plan.title, language=plan.language, shots=[shot])
        try:
            animate_shots(
                plan=sub_plan,
                clips_dir=clips_dir,
                gf=gf,
                gemini=gemini,
                state=state,
                budget=budget,
                job_id=f"{job_id}-reshoot",
                aspect=aspect,
                capabilities=capabilities,
                ffmpeg=ffmpeg,
                bible=bible,
            )
        except Exception as exc:
            print(f"[reshoot] {sid} raised ({exc}); restoring previous clip if available", flush=True)
            if old_rec_dict and prev_path.is_file():
                shutil.copy2(prev_path, cur_path)
                state.put(asset_id, AssetRecord.from_dict(old_rec_dict))
                results.append({"shot_id": sid, "old_score": old_score, "new_score": None, "kept": "prev", "error": str(exc)})
                continue
            raise

        new_rec = state.get(asset_id)
        new_score = (
            float((new_rec.qc or {}).get("overall") or 0.0)
            if (new_rec and new_rec.status == "done")
            else None
        )
        if old_rec_dict and prev_path.is_file() and (new_score is None or (old_score is not None and new_score < old_score)):
            shutil.copy2(prev_path, cur_path)
            state.put(asset_id, AssetRecord.from_dict(old_rec_dict))
            kept = "prev"
            print(f"[reshoot] {sid}: new={new_score} < old={old_score}; restored prev", flush=True)
        else:
            kept = "new"
            print(f"[reshoot] {sid}: new={new_score} vs old={old_score}; kept new", flush=True)
        results.append(
            {
                "shot_id": sid,
                "old_score": old_score,
                "new_score": new_score,
                "kept": kept,
                "prev_path": str(prev_path) if prev_path.is_file() else None,
            }
        )

    return {
        "count": len(results),
        "kept_new": sum(1 for r in results if r.get("kept") == "new"),
        "kept_prev": sum(1 for r in results if r.get("kept") == "prev"),
        "results": results,
    }
