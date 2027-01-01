"""Pre-production bible asset generation: character model sheets, portraits, location key art."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from .director import load_look_prompt
from .gemini import GeminiClient
from .gflow import (
    AnimeGFlow,
    AnimeGFlowError,
    Deferred,
    NeedsReconcile,
    ReferenceInvalid,
    classify_error,
    extract_media_id,
    extract_project_id,
    extract_server_paths,
    make_idempotency_key,
)
from renderer.gflow_client import GFlowError
from .qc import score_keyframe
from .schema import Bible, CharacterSpec, LocationSpec, ShotPlan
from .state import AssetRecord, StateStore


def _save_bible(bible: Bible, bible_path: Path | None) -> None:
    if bible_path is None:
        return
    bible_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = bible_path.with_suffix(bible_path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(bible.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(bible_path)


def _character_sheet_prompt(ch: CharacterSpec) -> str:
    return (
        "Original high-end Japanese theatrical anime character turnaround model sheet on a flat "
        f"neutral light-grey background. {ch.canonical_prompt}. Show full-body front view, "
        "three-quarter view, side profile, and back view side-by-side at matching height, plus "
        "three small facial expression busts (neutral, gentle smile, surprised/emotional). "
        "Clean thin lineart, two-tone cel shading, consistent outfit and proportions across all views. "
        "No text, no labels, no watermark, no 3D CG."
    )


def _location_key_art_prompt(loc: LocationSpec, look_prefix: str) -> str:
    return (
        f"{look_prefix} Empty environment establishing key art, no people, no characters. "
        f"Time of day: {loc.time_of_day}. {loc.key_art_prompt}"
    )


def _try_upload_candidates(
    gf: AnimeGFlow,
    paths: list[str | None],
    *,
    project_id: str | None = None,
) -> tuple[str | None, str | None]:
    """Attempt to upload the first usable image path via gflow_upload_image (0 credits)."""
    if not hasattr(gf, "upload_image"):
        return None, None
    seen: set[str] = set()
    for raw in paths:
        cand = str(raw or "").strip()
        if not cand or cand in seen:
            continue
        seen.add(cand)
        is_server_path = cand.startswith("/data/")
        if not is_server_path and not Path(cand).is_file():
            continue
        try:
            res = gf.upload_image(cand, project=project_id)
        except Exception as exc:
            print(f"[bible] upload_image failed for {cand}: {exc}", flush=True)
            continue
        mid = extract_media_id(res)
        if mid:
            return mid, extract_project_id(res)
    return None, None


def refresh_character_sheet_ref(
    *,
    ch: CharacterSpec,
    bible: Bible,
    bible_path: Path | None,
    assets_dir: Path | None,
    gf: AnimeGFlow,
    gemini: GeminiClient,
    state: StateStore,
    job_id: str,
) -> str | None:
    """Refresh an expired or uncatalogued character sheet media_id across 3 tiers."""
    project_id = bible.flow_project_id or state.meta.get("flow_project_id")
    asset_id = f"bible:char_sheet:{ch.id}"
    old_sheet_mid = ch.sheet_media_id

    # Tier 1: re-upload existing sheet image (0 credits, pixel-identical).
    mid, new_pid = _try_upload_candidates(
        gf, [ch.sheet_server_path, ch.sheet_local_path], project_id=project_id
    )
    if mid:
        ch.sheet_media_id = mid
        if new_pid:
            bible.flow_project_id = new_pid
            state.meta["flow_project_id"] = new_pid
        existing = state.get(asset_id)
        state.put(
            asset_id,
            AssetRecord(
                status="done",
                media_id=mid,
                server_path=ch.sheet_server_path or (existing.server_path if existing else None),
                local_path=ch.sheet_local_path or (existing.local_path if existing else None),
                project_id=bible.flow_project_id or project_id,
            ),
        )
        _save_bible(bible, bible_path)
        return mid

    # Tier 2: preserve Day-1 face via portrait UUID or re-uploaded portrait (0 credits).
    if ch.portrait_media_id and ch.portrait_media_id != old_sheet_mid:
        port_mid: str | None = None
        if hasattr(gf, "show_media"):
            try:
                gf.show_media(ch.portrait_media_id)
                port_mid = ch.portrait_media_id
            except Exception:
                port_mid = None
        if not port_mid:
            port_mid, new_pid = _try_upload_candidates(
                gf, [ch.portrait_server_path, ch.portrait_local_path], project_id=project_id
            )
            if port_mid and new_pid:
                bible.flow_project_id = new_pid
                state.meta["flow_project_id"] = new_pid
        if port_mid:
            ch.portrait_media_id = port_mid
            ch.sheet_media_id = port_mid
            existing = state.get(asset_id)
            state.put(
                asset_id,
                AssetRecord(
                    status="done",
                    media_id=port_mid,
                    server_path=ch.sheet_server_path or (existing.server_path if existing else None),
                    local_path=ch.sheet_local_path or (existing.local_path if existing else None),
                    project_id=bible.flow_project_id or project_id,
                ),
            )
            _save_bible(bible, bible_path)
            return port_mid

    # Tier 3: regenerate 1-take character sheet from locked canonical_prompt (0 Veo credits).
    if assets_dir is not None:
        assets_dir.mkdir(parents=True, exist_ok=True)
        out_path = assets_dir / f"char_{ch.id}_sheet.png"
        prompt = _character_sheet_prompt(ch)
        idem = make_idempotency_key(
            job_id, f"{asset_id}:refresh", int(time.time()), ch.canonical_prompt, "nano3"
        )
        res = gf.generate_image(
            prompt,
            aspect="16:9",
            model="nano3",
            count=1,
            project=project_id,
            project_name=None if project_id else (bible.flow_project_name or f"anime-{bible.story_id}"),
            idempotency_key=idem,
        )
        new_mid = extract_media_id(res)
        paths = extract_server_paths(res)
        sp = paths[0] if paths else None
        resolved_project = extract_project_id(res) or project_id
        if resolved_project:
            bible.flow_project_id = resolved_project
            state.meta["flow_project_id"] = resolved_project
        dl_fn = getattr(gf, "download_with_retry", gf.download)
        dl_fn(res, out_path)
        ch.sheet_media_id = new_mid
        ch.sheet_server_path = sp
        ch.sheet_local_path = str(out_path)
        state.put(
            asset_id,
            AssetRecord(
                status="done",
                media_id=new_mid,
                server_path=sp,
                local_path=str(out_path),
                project_id=resolved_project,
                idempotency_key=idem,
                take=1,
                model="nano3",
                prompt=prompt,
                route=res.get("route"),
                visibility=res.get("visibility"),
            ),
        )
        _save_bible(bible, bible_path)
        return new_mid

    return None


def refresh_location_ref(
    *,
    loc: LocationSpec,
    bible: Bible,
    bible_path: Path | None,
    assets_dir: Path | None,
    gf: AnimeGFlow,
    gemini: GeminiClient,
    state: StateStore,
    job_id: str,
    aspect: str = "16:9",
) -> str | None:
    """Refresh an expired or uncatalogued location media_id via upload then 1-take nano3 regen."""
    project_id = bible.flow_project_id or state.meta.get("flow_project_id")
    asset_id = f"bible:loc:{loc.id}"

    mid, new_pid = _try_upload_candidates(
        gf, [loc.server_path, loc.local_path], project_id=project_id
    )
    if mid:
        loc.media_id = mid
        if new_pid:
            bible.flow_project_id = new_pid
            state.meta["flow_project_id"] = new_pid
        existing = state.get(asset_id)
        state.put(
            asset_id,
            AssetRecord(
                status="done",
                media_id=mid,
                server_path=loc.server_path or (existing.server_path if existing else None),
                local_path=loc.local_path or (existing.local_path if existing else None),
                project_id=bible.flow_project_id or project_id,
            ),
        )
        _save_bible(bible, bible_path)
        return mid

    if assets_dir is not None:
        assets_dir.mkdir(parents=True, exist_ok=True)
        out_path = assets_dir / f"loc_{loc.id}.png"
        prompt = _location_key_art_prompt(loc, load_look_prompt())
        idem = make_idempotency_key(
            job_id, f"{asset_id}:refresh", int(time.time()), loc.key_art_prompt, "nano3"
        )
        res = gf.generate_image(
            prompt,
            aspect=aspect,
            model="nano3",
            count=1,
            project=project_id,
            project_name=None if project_id else (bible.flow_project_name or f"anime-{bible.story_id}"),
            idempotency_key=idem,
        )
        new_mid = extract_media_id(res)
        paths = extract_server_paths(res)
        sp = paths[0] if paths else None
        resolved_project = extract_project_id(res) or project_id
        if resolved_project:
            bible.flow_project_id = resolved_project
            state.meta["flow_project_id"] = resolved_project
        dl_fn = getattr(gf, "download_with_retry", gf.download)
        dl_fn(res, out_path)
        loc.media_id = new_mid
        loc.server_path = sp
        loc.local_path = str(out_path)
        state.put(
            asset_id,
            AssetRecord(
                status="done",
                media_id=new_mid,
                server_path=sp,
                local_path=str(out_path),
                project_id=resolved_project,
                idempotency_key=idem,
                take=1,
                model="nano3",
                prompt=prompt,
                route=res.get("route"),
                visibility=res.get("visibility"),
            ),
        )
        _save_bible(bible, bible_path)
        return new_mid

    return None


def _is_missing_ref_error(exc: Exception) -> bool:
    if isinstance(exc, ReferenceInvalid):
        return True
    if isinstance(exc, GFlowError):
        return isinstance(classify_error(exc), ReferenceInvalid)
    if isinstance(exc, AnimeGFlowError):
        if exc.error and exc.error.exit_code == 32:
            return True
        msg = str(exc).lower()
        return any(k in msg for k in ("reference not found", "not found", "exit=32", "unknown id", "uncatalogued"))
    return False


def ensure_bible_references_live(
    *,
    plan: ShotPlan,
    bible: Bible,
    bible_path: Path | None,
    assets_dir: Path | None,
    gf: AnimeGFlow,
    gemini: GeminiClient,
    state: StateStore,
    job_id: str,
    aspect: str = "16:9",
) -> dict[str, int]:
    """Check referenced character sheets and locations via show_media; refresh expired UUIDs."""
    if not hasattr(gf, "show_media"):
        return {"checked": 0, "live": 0, "refreshed": 0, "failed": 0}

    checked = 0
    live = 0
    refreshed = 0
    failed = 0
    seen_chars: set[str] = set()
    seen_locs: set[str] = set()

    for shot in plan.shots:
        for key in shot.characters:
            ch = bible.character_by_id_or_name(key)
            if ch is None or ch.id in seen_chars or not ch.sheet_media_id:
                continue
            seen_chars.add(ch.id)
            checked += 1
            try:
                gf.show_media(ch.sheet_media_id)
                live += 1
            except Exception as exc:
                if not _is_missing_ref_error(exc):
                    print(f"[bible] show_media transient warning for char {ch.id}: {exc}", flush=True)
                    continue
                new_mid = refresh_character_sheet_ref(
                    ch=ch,
                    bible=bible,
                    bible_path=bible_path,
                    assets_dir=assets_dir,
                    gf=gf,
                    gemini=gemini,
                    state=state,
                    job_id=job_id,
                )
                if new_mid:
                    refreshed += 1
                else:
                    failed += 1

        loc = bible.location_by_id_or_name(shot.location)
        if loc is None or loc.id in seen_locs or not loc.media_id:
            continue
        seen_locs.add(loc.id)
        checked += 1
        try:
            gf.show_media(loc.media_id)
            live += 1
        except Exception as exc:
            if not _is_missing_ref_error(exc):
                print(f"[bible] show_media transient warning for loc {loc.id}: {exc}", flush=True)
                continue
            new_mid = refresh_location_ref(
                loc=loc,
                bible=bible,
                bible_path=bible_path,
                assets_dir=assets_dir,
                gf=gf,
                gemini=gemini,
                state=state,
                job_id=job_id,
                aspect=aspect,
            )
            if new_mid:
                refreshed += 1
            else:
                failed += 1

    return {"checked": checked, "live": live, "refreshed": refreshed, "failed": failed}


def _pick_best_image(
    gemini: GeminiClient,
    candidates: list[tuple[Path, str | None, str | None]],
    desc: str,
) -> tuple[int, dict[str, Any]]:
    if len(candidates) == 1:
        return 0, {"overall": 8.0, "accept": True, "issues": []}
    best_idx = 0
    best_score = -1.0
    best_qc: dict[str, Any] = {}
    for idx, (path, _mid, _sp) in enumerate(candidates):
        if not path.is_file():
            continue
        try:
            qc = score_keyframe(gemini, candidate_path=path, ref_images=[], shot_description=desc)
        except Exception as exc:
            qc = {"overall": 7.0, "accept": True, "issues": [f"qc_error: {exc}"]}
        sc = float(qc.get("overall") or 0.0)
        if sc > best_score:
            best_score = sc
            best_idx = idx
            best_qc = qc
    return best_idx, best_qc


def _ensure_image_asset(
    *,
    gf: AnimeGFlow,
    gemini: GeminiClient,
    state: StateStore,
    job_id: str,
    asset_id: str,
    prompt: str,
    aspect: str,
    out_path: Path,
    project_id: str | None,
    project_name: str | None,
    takes: int = 2,
    qc_desc: str,
) -> tuple[AssetRecord, str | None]:
    if state.is_done(asset_id):
        rec = state.get(asset_id)
        assert rec is not None
        return rec, rec.project_id or project_id
    if state.is_needs_reconcile(asset_id):
        rec = state.get(asset_id)
        assert rec is not None
        raise NeedsReconcile(f"Asset {asset_id} is marked needs_reconcile; skipping resubmission")

    cands: list[tuple[Path, str | None, str | None, dict[str, Any]]] = []
    resolved_project = project_id
    for take in range(1, max(1, takes) + 1):
        sub_id = f"{asset_id}_t{take}"
        cand_path = out_path.with_name(f"{out_path.stem}_t{take}{out_path.suffix}")
        sub_rec = state.get(sub_id)
        if state.is_done(sub_id, require_local=True):
            assert sub_rec is not None
            resolved_project = resolved_project or sub_rec.project_id
            cands.append((Path(sub_rec.local_path), sub_rec.media_id, sub_rec.server_path, {}))
            continue
        if sub_rec and sub_rec.status == "pending" and sub_rec.server_path:
            # Already generated on server; only re-download without regenerating.
            dl_fn = getattr(gf, "download_with_retry", gf.download)
            dl_fn({"files": [sub_rec.server_path]}, cand_path)
            resolved_project = resolved_project or sub_rec.project_id
            state.update(sub_id, status="done", local_path=str(cand_path), error=None)
            cands.append((cand_path, sub_rec.media_id, sub_rec.server_path, {}))
            continue
        idem = make_idempotency_key(job_id, asset_id, take, prompt, "nano3")
        try:
            res = gf.generate_image(
                prompt,
                aspect=aspect,
                model="nano3",
                count=1,
                project=resolved_project,
                project_name=None if resolved_project else project_name,
                idempotency_key=idem,
            )
        except NeedsReconcile as exc:
            state.update(
                asset_id,
                status="needs_reconcile",
                idempotency_key=idem,
                take=take,
                model="nano3",
                prompt=prompt,
                error=str(exc),
            )
            raise
        except Deferred as exc:
            state.update(asset_id, status="deferred", error=str(exc))
            raise
        mid = extract_media_id(res)
        paths = extract_server_paths(res)
        sp = paths[0] if paths else None
        resolved_project = resolved_project or extract_project_id(res)
        if resolved_project:
            state.meta["flow_project_id"] = resolved_project
            state.save()
        # Persist remote handle before download so a timeout never regenerates.
        state.put(
            sub_id,
            AssetRecord(
                status="pending",
                media_id=mid,
                server_path=sp,
                project_id=resolved_project,
                idempotency_key=idem,
                take=take,
                model="nano3",
                prompt=prompt,
                route=res.get("route"),
                visibility=res.get("visibility"),
            ),
        )
        dl_fn = getattr(gf, "download_with_retry", gf.download)
        try:
            dl_fn(res, cand_path)
        except Exception as dl_exc:
            state.update(sub_id, status="pending", error=f"download_failed: {dl_exc}")
            raise
        state.update(sub_id, status="done", local_path=str(cand_path), error=None)
        cands.append((cand_path, mid, sp, res))

    best_idx, best_qc = _pick_best_image(
        gemini, [(c[0], c[1], c[2]) for c in cands], qc_desc
    )
    chosen_path, chosen_mid, chosen_sp, chosen_res = cands[best_idx]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if chosen_path.resolve() != out_path.resolve():
        out_path.write_bytes(chosen_path.read_bytes())
    rec = state.put(
        asset_id,
        AssetRecord(
            status="done",
            media_id=chosen_mid,
            server_path=chosen_sp,
            local_path=str(out_path),
            project_id=resolved_project,
            take=best_idx + 1,
            model="nano3",
            prompt=prompt,
            route=chosen_res.get("route"),
            visibility=chosen_res.get("visibility"),
            qc=best_qc,
        ),
    )
    return rec, resolved_project


def _seed_restored_asset(
    state: StateStore,
    asset_id: str,
    *,
    media_id: str | None,
    server_path: str | None,
    expected_file: Path,
    project_id: str | None,
) -> bool:
    """Reuse shared story-bible PNGs restored from R2 on a fresh runner without regenerating."""
    if state.is_done(asset_id):
        return True
    if (media_id or server_path) and expected_file.is_file() and expected_file.stat().st_size > 1000:
        state.put(
            asset_id,
            AssetRecord(
                status="done",
                media_id=media_id,
                server_path=server_path,
                local_path=str(expected_file),
                project_id=project_id,
            ),
        )
        return True
    return False


def build_bible_assets(
    *,
    bible: Bible,
    bible_path: Path,
    assets_dir: Path,
    gf: AnimeGFlow,
    gemini: GeminiClient,
    state: StateStore,
    job_id: str,
    aspect: str = "16:9",
    enable_entities: bool = False,
) -> Bible:
    assets_dir.mkdir(parents=True, exist_ok=True)
    look_prefix = load_look_prompt()
    project_id = bible.flow_project_id or state.meta.get("flow_project_id")
    project_name = bible.flow_project_name or f"anime-{bible.story_id}"

    # 1. Look master frame
    look_file = assets_dir / "look_master.png"
    _seed_restored_asset(
        state,
        "bible:look_master",
        media_id=bible.look_master_media_id,
        server_path=bible.look_master_server_path,
        expected_file=look_file,
        project_id=project_id,
    )
    look_prompt = (
        f"{look_prefix} Master visual moodboard and color-script keyframe: {bible.look}. "
        f"Color palette: {bible.palette}. Lighting: {bible.lighting_notes}. No characters required."
    )
    look_rec, project_id = _ensure_image_asset(
        gf=gf,
        gemini=gemini,
        state=state,
        job_id=job_id,
        asset_id="bible:look_master",
        prompt=look_prompt,
        aspect=aspect,
        out_path=look_file,
        project_id=project_id,
        project_name=project_name,
        takes=1,
        qc_desc="Master anime film color-script / visual mood frame; zero text or watermarks.",
    )
    bible.flow_project_id = project_id
    bible.look_master_media_id = look_rec.media_id
    bible.look_master_server_path = look_rec.server_path
    bible.look_master_local_path = look_rec.local_path

    # 2. Character model sheets (16:9) + portraits (1:1)
    for ch in bible.characters:
        sheet_file = assets_dir / f"char_{ch.id}_sheet.png"
        _seed_restored_asset(
            state,
            f"bible:char_sheet:{ch.id}",
            media_id=ch.sheet_media_id,
            server_path=ch.sheet_server_path,
            expected_file=sheet_file,
            project_id=project_id,
        )
        sheet_prompt = _character_sheet_prompt(ch)
        sheet_rec, project_id = _ensure_image_asset(
            gf=gf,
            gemini=gemini,
            state=state,
            job_id=job_id,
            asset_id=f"bible:char_sheet:{ch.id}",
            prompt=sheet_prompt,
            aspect="16:9",
            out_path=sheet_file,
            project_id=project_id,
            project_name=project_name,
            takes=2,
            qc_desc=f"Character model sheet for {ch.name}: {ch.canonical_prompt}. Clean turnaround, consistent outfit, zero text.",
        )
        ch.sheet_media_id = sheet_rec.media_id
        ch.sheet_server_path = sheet_rec.server_path
        ch.sheet_local_path = sheet_rec.local_path

        port_file = assets_dir / f"char_{ch.id}_portrait.png"
        _seed_restored_asset(
            state,
            f"bible:char_portrait:{ch.id}",
            media_id=ch.portrait_media_id,
            server_path=ch.portrait_server_path,
            expected_file=port_file,
            project_id=project_id,
        )
        portrait_prompt = (
            "Original theatrical anime close-up head-and-shoulders portrait on a soft neutral pale grey "
            f"background, facing slightly three-quarter toward camera. {ch.canonical_prompt}. "
            "Expressive eyes with crisp specular catchlights, clean thin lineart, two-tone cel shading. "
            "No text, no watermark."
        )
        port_rec, project_id = _ensure_image_asset(
            gf=gf,
            gemini=gemini,
            state=state,
            job_id=job_id,
            asset_id=f"bible:char_portrait:{ch.id}",
            prompt=portrait_prompt,
            aspect="1:1",
            out_path=port_file,
            project_id=project_id,
            project_name=project_name,
            takes=2,
            qc_desc=f"Close-up anime portrait for {ch.name}: {ch.canonical_prompt}. Clear face, zero text.",
        )
        ch.portrait_media_id = port_rec.media_id
        ch.portrait_server_path = port_rec.server_path
        ch.portrait_local_path = port_rec.local_path

        if enable_entities and ch.portrait_server_path and not ch.entity_id and project_id:
            try:
                ent = gf.character_create(
                    name=ch.id,
                    image=ch.portrait_server_path,
                    personality=ch.personality or ch.voice_style,
                    project=project_id,
                )
                ch.entity_id = ent.get("entity_id") or ent.get("id")
                ch.entity_name = ch.id
            except Exception as exc:
                print(f"[bible] entity create skipped for {ch.id}: {exc}", flush=True)

    # 3. Location key art (16:9 or matching aspect)
    for loc in bible.locations:
        loc_file = assets_dir / f"loc_{loc.id}.png"
        _seed_restored_asset(
            state,
            f"bible:loc:{loc.id}",
            media_id=loc.media_id,
            server_path=loc.server_path,
            expected_file=loc_file,
            project_id=project_id,
        )
        loc_prompt = _location_key_art_prompt(loc, look_prefix)
        loc_rec, project_id = _ensure_image_asset(
            gf=gf,
            gemini=gemini,
            state=state,
            job_id=job_id,
            asset_id=f"bible:loc:{loc.id}",
            prompt=loc_prompt,
            aspect=aspect,
            out_path=loc_file,
            project_id=project_id,
            project_name=project_name,
            takes=1,
            qc_desc=f"Location key art for {loc.name} ({loc.time_of_day}): {loc.key_art_prompt}. No characters, no text.",
        )
        loc.media_id = loc_rec.media_id
        loc.server_path = loc_rec.server_path
        loc.local_path = loc_rec.local_path

    bible.flow_project_id = project_id
    _save_bible(bible, bible_path)
    return bible
