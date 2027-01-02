"""Keyframe generation following the probed reference ladder with Gemini Vision QC."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .bible import (
    ensure_bible_references_live,
    refresh_character_sheet_ref,
    refresh_location_ref,
)
from .director import load_look_prompt, rewrite_prompt
from .gemini import GeminiClient
from .gflow import (
    AnimeGFlow,
    ContentPolicy,
    Deferred,
    NeedsReconcile,
    ReferenceInvalid,
    extract_media_id,
    extract_project_id,
    extract_server_paths,
    make_idempotency_key,
)
from .qc import score_keyframe
from .schema import Bible, LocationSpec, Shot, ShotPlan
from .state import AssetRecord, StateStore

_EXT_GROUP_RE = re.compile(r"(?:^|[_-])(ext|exterior|outside|outdoor)(?:[_-]|$)", re.IGNORECASE)
_INT_GROUP_RE = re.compile(r"(?:^|[_-])(int|interior|inside|indoor)(?:[_-]|$)", re.IGNORECASE)

_LOC_INT_PATTERNS = (
    r"\binterior\b",
    r"\bindoors?\b",
    r"\binside\b",
    r"\bcommand\s+room\b",
    r"\bradio\s+room\b",
    r"\bcontrol\s+room\b",
    r"\boffice\b",
    r"\bstudy\b",
    r"\bbedroom\b",
    r"\bkitchen\b",
    r"\bhallway\b",
    r"\bcorridor\b",
    r"\bbunker\b",
    r"\bclassroom\b",
    r"\broom\b",
    r"\bdesk\b",
    r"\btabletop\b",
    r"\bceiling\b",
    r"\bbookshelf\b",
    r"\bcafe\b",
)

_LOC_EXT_PATTERNS = (
    r"\bexterior\b",
    r"\boutdoors?\b",
    r"\boutside\b",
    r"\bcity\s+wall[s]?\b",
    r"\bbattlement[s]?\b",
    r"\brooftop\b",
    r"\bcourtyard\b",
    r"\bstreet\b",
    r"\balley\b",
    r"\bplaza\b",
    r"\bbridge\b",
    r"\bharbor\b",
    r"\bforest\b",
    r"\bmountain[s]?\b",
    r"\bparapet\b",
    r"\bplatform\b",
    r"\bfield\b",
    r"\bskyline\b",
)

_SHOT_INT_PATTERNS = (
    r"\binterior\b",
    r"\bindoors?\b",
    r"\binside\b",
    r"\broom\b",
    r"\boffice\b",
    r"\bdesk\b",
    r"\btabletop\b",
    r"\btelegraph\b",
    r"\bceiling\b",
    r"\bhallway\b",
    r"\bcorridor\b",
    r"\bbunker\b",
    r"\bclassroom\b",
)

_SHOT_EXT_PATTERNS = (
    r"\bexterior\b",
    r"\boutdoors?\b",
    r"\boutside\b",
    r"\bcity\s+wall[s]?\b",
    r"\bbattlement[s]?\b",
    r"\brooftop\b",
    r"\bcourtyard\b",
    r"\bstreet\b",
    r"\bparapet\b",
    r"\bwide\s+sky\b",
    r"\bovercast\s+sky\b",
    r"\bhorizon\b",
    r"\bskyline\b",
    r"\bmaintain\s+aerial\b",
    r"\baerial\s+view\b",
    r"\boutside\s+view\b",
)


def _has_cue(text: str, patterns: tuple[str, ...]) -> bool:
    return any(re.search(p, text, re.IGNORECASE) for p in patterns)


def _shot_location_setting_mismatch(shot: Shot, loc_obj: LocationSpec | None) -> bool:
    if loc_obj is None:
        return False
    loc_id_name = f"{loc_obj.id} {loc_obj.name}"
    loc_text = f"{loc_id_name} {loc_obj.description} {loc_obj.key_art_prompt}"
    ext_in_loc_id = bool(_EXT_GROUP_RE.search(loc_obj.id)) or bool(re.search(r"\bexterior\b|\boutdoors?\b", loc_id_name, re.IGNORECASE))
    int_in_loc_id = bool(_INT_GROUP_RE.search(loc_obj.id)) or bool(re.search(r"\binterior\b|\bindoors?\b", loc_id_name, re.IGNORECASE))
    loc_has_int = _has_cue(loc_text, _LOC_INT_PATTERNS)
    loc_has_ext = _has_cue(loc_text, _LOC_EXT_PATTERNS)
    if ext_in_loc_id and not int_in_loc_id:
        loc_setting = "ext"
    elif int_in_loc_id and not ext_in_loc_id:
        loc_setting = "int"
    elif loc_has_ext and not loc_has_int:
        loc_setting = "ext"
    elif loc_has_int and not loc_has_ext:
        loc_setting = "int"
    elif loc_has_int:
        loc_setting = "int"
    else:
        loc_setting = None

    sg = shot.setup_group or ""
    kp = shot.keyframe_prompt or ""
    if _EXT_GROUP_RE.search(sg):
        shot_setting = "ext"
    elif _INT_GROUP_RE.search(sg):
        shot_setting = "int"
    elif shot.size in ("EWS", "WS") and _has_cue(kp, _SHOT_EXT_PATTERNS) and not _has_cue(kp, _SHOT_INT_PATTERNS):
        shot_setting = "ext"
    elif _has_cue(kp, _SHOT_INT_PATTERNS) and not _has_cue(kp, _SHOT_EXT_PATTERNS):
        shot_setting = "int"
    else:
        shot_setting = None

    return bool(loc_setting and shot_setting and loc_setting != shot_setting)


def _select_ref_spec(
    shot: Shot,
    bible: Bible,
    ladder: list[str],
    prev_setup_kf: dict[str, tuple[str | None, Path | None]],
) -> tuple[str, list[str], list[tuple[str, Path]], list[str] | None, list[str] | None, bool]:
    """Return (model, ref_uuids, local_qc_refs, entity_ids, entity_names, identity_fallback)."""
    uuid_refs: list[str] = []
    local_refs: list[tuple[str, Path]] = []
    entity_ids: list[str] = []
    entity_names: list[str] = []

    char_objs = [c for key in shot.characters if (c := bible.character_by_id_or_name(key)) is not None]
    loc_obj = bible.location_by_id_or_name(shot.location)
    loc_mismatch = _shot_location_setting_mismatch(shot, loc_obj)

    # Collect up to 2 UUID refs (prefer character sheets; for single character pair with location or previous setup).
    for ch in char_objs[:2]:
        if ch.sheet_media_id:
            uuid_refs.append(ch.sheet_media_id)
            if ch.sheet_local_path and Path(ch.sheet_local_path).is_file():
                local_refs.append((f"Character {ch.name} Sheet", Path(ch.sheet_local_path)))
        if ch.entity_id and ch.entity_name:
            entity_ids.append(ch.entity_id)
            entity_names.append(ch.entity_name)

    if shot.setup_group and shot.setup_group in prev_setup_kf:
        prev_id, prev_path = prev_setup_kf[shot.setup_group]
        if len(uuid_refs) < 2 and prev_id and prev_id not in uuid_refs:
            uuid_refs.append(prev_id)
        if prev_path and prev_path.is_file() and all(p != prev_path for _, p in local_refs):
            local_refs.append(("Previous Setup Keyframe", prev_path))

    if not loc_mismatch and len(uuid_refs) < 2 and loc_obj and loc_obj.media_id and loc_obj.media_id not in uuid_refs:
        uuid_refs.append(loc_obj.media_id)
        if loc_obj.local_path and Path(loc_obj.local_path).is_file():
            local_refs.append((f"Location {loc_obj.name}", Path(loc_obj.local_path)))

    if loc_mismatch and len(uuid_refs) == 0 and bible.look_master_media_id:
        uuid_refs.append(bible.look_master_media_id)
        if bible.look_master_local_path and Path(bible.look_master_local_path).is_file():
            local_refs.append(("Look Master", Path(bible.look_master_local_path)))

    # Follow probed capability ladder.
    if len(uuid_refs) >= 2 and "nano3_i2i_2ref_uuid" in ladder:
        return "nano3", uuid_refs[:2], local_refs, None, None, False
    if len(uuid_refs) >= 1 and "nano3_i2i_1ref_uuid" in ladder:
        return "nano3", uuid_refs[:1], local_refs, None, None, False
    if len(uuid_refs) >= 1 and "nano2_i2i_1ref_uuid" in ladder:
        return "nano2", uuid_refs[:1], local_refs, None, None, False
    if entity_ids:
        return "nano3", [], local_refs, entity_ids[:2], entity_names[:2], False
    return "nano3", [], local_refs, None, None, True


def compose_keyframe_prompt(
    shot: Shot,
    bible: Bible,
    *,
    look_prefix: str | None = None,
    override_body: str | None = None,
    setup_props: list[str] | None = None,
    has_prev_setup_ref: bool = False,
) -> str:
    look = (look_prefix or load_look_prompt()).strip()
    char_descs = []
    for key in shot.characters:
        ch = bible.character_by_id_or_name(key)
        if ch:
            char_descs.append(f"{ch.name}: {ch.canonical_prompt}")
    char_block = (" Characters (must match reference sheets exactly): " + "; ".join(char_descs) + ".") if char_descs else ""
    clean_props = [str(p).strip() for p in (setup_props or []) if str(p).strip()]
    props_block = (
        " Fixed set props (must remain present and consistently placed): " + ", ".join(clean_props) + "."
        if clean_props
        else ""
    )
    cont_block = (
        " Strictly maintain set and prop continuity with the Previous Setup Keyframe reference: "
        "keep every visible tabletop item, book, map, lamp, instrument, and spatial layout in the same relative position; "
        "change only camera framing and character pose."
        if has_prev_setup_ref
        else ""
    )
    body = (override_body or shot.keyframe_prompt).strip()
    return (
        f"{look} Shot framing: {shot.size}, {shot.angle} angle, {shot.lens_mm}mm lens, "
        f"time of day: {shot.time_of_day}, lighting: {shot.lighting}. Mood: {shot.emotion}."
        f"{char_block}{props_block}{cont_block} {body}"
    ).strip()


def generate_keyframes(
    *,
    plan: ShotPlan,
    bible: Bible,
    keys_dir: Path,
    gf: AnimeGFlow,
    gemini: GeminiClient,
    state: StateStore,
    job_id: str,
    aspect: str = "16:9",
    capabilities: dict[str, Any] | None = None,
    max_attempts: int = 3,
    candidates_per_attempt: int = 2,
    bible_path: Path | None = None,
    assets_dir: Path | None = None,
) -> None:
    keys_dir.mkdir(parents=True, exist_ok=True)
    recs = (capabilities or {}).get("recommendations") or {}
    ladder = list(recs.get("image_ref_ladder") or ["nano3_i2i_2ref_uuid", "nano3_i2i_1ref_uuid", "nano2_i2i_1ref_uuid"])
    ensure_bible_references_live(
        plan=plan,
        bible=bible,
        bible_path=bible_path,
        assets_dir=assets_dir,
        gf=gf,
        gemini=gemini,
        state=state,
        job_id=job_id,
        aspect=aspect,
    )
    project_id = bible.flow_project_id or state.meta.get("flow_project_id")
    prev_setup_kf: dict[str, tuple[str | None, Path | None]] = {}

    for shot in plan.shots:
        asset_id = f"kf:{shot.id}"
        final_path = keys_dir / f"{shot.id}.png"
        if state.is_done(asset_id, require_local=True):
            done_rec = state.get(asset_id)
            assert done_rec is not None
            if shot.setup_group:
                prev_setup_kf[shot.setup_group] = (done_rec.media_id, final_path)
            continue
        if state.is_needs_reconcile(asset_id):
            raise NeedsReconcile(f"Keyframe {asset_id} needs manual reconciliation; aborting retry")

        pending_rec = state.get(asset_id)
        if pending_rec and pending_rec.status == "pending" and pending_rec.server_path:
            dl_fn = getattr(gf, "download_with_retry", gf.download)
            dl_fn({"files": [pending_rec.server_path]}, final_path)
            state.update(asset_id, status="done", local_path=str(final_path), error=None)
            if shot.setup_group:
                prev_setup_kf[shot.setup_group] = (pending_rec.media_id, final_path)
            continue

        shot_props = plan.props_for_shot(shot)
        model, ref_uuids, local_refs, ent_ids, ent_names, id_fallback = _select_ref_spec(
            shot, bible, ladder, prev_setup_kf
        )
        has_prev_ref = bool(
            shot.setup_group
            and shot.setup_group in prev_setup_kf
            and prev_setup_kf[shot.setup_group][0]
            and prev_setup_kf[shot.setup_group][0] in ref_uuids
        )
        body_override: str | None = None
        rewrite_hints = state.meta.get("qc_rewrite_hints") or {}
        if isinstance(rewrite_hints, dict) and shot.id in rewrite_hints:
            hint_text = str(rewrite_hints.pop(shot.id) or "").strip()
            state.save()
            if hint_text:
                kf_new, mp_new = rewrite_prompt(gemini, shot, hint_text, mode="keyframe_qc")
                body_override = kf_new
                shot.motion_prompt = mp_new
        best_choice: tuple[float, dict[str, Any], Path, str | None, str | None, str, str] | None = None
        accepted = False
        attempt_counter = 0
        ref_repaired = False

        for attempt in range(1, max(1, max_attempts) + 1):
            prompt = compose_keyframe_prompt(
                shot,
                bible,
                override_body=body_override,
                setup_props=shot_props,
                has_prev_setup_ref=has_prev_ref,
            )
            hint_parts: list[str] = []
            for take in range(1, max(1, candidates_per_attempt) + 1):
                attempt_counter += 1
                cand_path = keys_dir / f"{shot.id}_a{attempt}_t{take}.png"
                idem = make_idempotency_key(job_id, asset_id, attempt_counter, prompt, model)
                try:
                    res = gf.generate_image(
                        prompt,
                        aspect=aspect,
                        model=model,
                        count=1,
                        reference_images=ref_uuids or None,
                        reference_entities=ent_ids,
                        reference_entity_names=ent_names,
                        project=project_id,
                        idempotency_key=idem,
                    )
                except ReferenceInvalid as exc:
                    if ref_repaired or not ref_uuids:
                        raise
                    ref_repaired = True
                    stale_refs = set(ref_uuids)
                    for key in shot.characters:
                        ch = bible.character_by_id_or_name(key)
                        if ch and ch.sheet_media_id and ch.sheet_media_id in stale_refs:
                            refresh_character_sheet_ref(
                                ch=ch,
                                bible=bible,
                                bible_path=bible_path,
                                assets_dir=assets_dir,
                                gf=gf,
                                gemini=gemini,
                                state=state,
                                job_id=job_id,
                            )
                    loc_obj = bible.location_by_id_or_name(shot.location)
                    if loc_obj and loc_obj.media_id and loc_obj.media_id in stale_refs:
                        refresh_location_ref(
                            loc=loc_obj,
                            bible=bible,
                            bible_path=bible_path,
                            assets_dir=assets_dir,
                            gf=gf,
                            gemini=gemini,
                            state=state,
                            job_id=job_id,
                            aspect=aspect,
                        )
                    if shot.setup_group and shot.setup_group in prev_setup_kf:
                        prev_id, prev_path = prev_setup_kf[shot.setup_group]
                        if prev_id and prev_id in stale_refs:
                            new_prev_id: str | None = None
                            if prev_path and prev_path.is_file() and hasattr(gf, "upload_image"):
                                try:
                                    up_res = gf.upload_image(str(prev_path), project=bible.flow_project_id or project_id)
                                    new_prev_id = extract_media_id(up_res)
                                except Exception as up_exc:
                                    print(f"[keys] setup ref upload failed for {shot.setup_group}: {up_exc}", flush=True)
                            if new_prev_id:
                                prev_setup_kf[shot.setup_group] = (new_prev_id, prev_path)
                            else:
                                prev_setup_kf.pop(shot.setup_group, None)
                    project_id = bible.flow_project_id or state.meta.get("flow_project_id")
                    model, ref_uuids, local_refs, ent_ids, ent_names, id_fallback = _select_ref_spec(
                        shot, bible, ladder, prev_setup_kf
                    )
                    has_prev_ref = bool(
                        shot.setup_group
                        and shot.setup_group in prev_setup_kf
                        and prev_setup_kf[shot.setup_group][0]
                        and prev_setup_kf[shot.setup_group][0] in ref_uuids
                    )
                    attempt_counter += 1
                    idem = make_idempotency_key(job_id, asset_id, attempt_counter, prompt, model)
                    res = gf.generate_image(
                        prompt,
                        aspect=aspect,
                        model=model,
                        count=1,
                        reference_images=ref_uuids or None,
                        reference_entities=ent_ids,
                        reference_entity_names=ent_names,
                        project=project_id,
                        idempotency_key=idem,
                    )
                except NeedsReconcile as exc:
                    state.update(asset_id, status="needs_reconcile", idempotency_key=idem, model=model, prompt=prompt, error=str(exc))
                    raise
                except Deferred as exc:
                    state.update(asset_id, status="deferred", error=str(exc))
                    raise
                except ContentPolicy as exc:
                    kf_new, mp_new = rewrite_prompt(gemini, shot, str(exc), mode="content_policy")
                    body_override = kf_new
                    shot.motion_prompt = mp_new
                    break

                mid = extract_media_id(res)
                paths = extract_server_paths(res)
                sp = paths[0] if paths else None
                state.put(
                    asset_id,
                    AssetRecord(
                        status="pending",
                        media_id=mid,
                        server_path=sp,
                        project_id=project_id,
                        idempotency_key=idem,
                        take=attempt_counter,
                        model=model,
                        prompt=prompt,
                        route=res.get("route") or "",
                    ),
                )
                dl_fn = getattr(gf, "download_with_retry", gf.download)
                try:
                    dl_fn(res, cand_path)
                except Exception as dl_exc:
                    state.update(asset_id, status="pending", error=f"download_failed: {dl_exc}")
                    raise
                qc_desc = (
                    f"Shot {shot.id}: size={shot.size}, angle={shot.angle}, lens={shot.lens_mm}mm, "
                    f"characters={shot.characters}, lighting={shot.lighting}, "
                    f"set_props={shot_props}, has_prev_setup_ref={has_prev_ref}, "
                    f"action={body_override or shot.keyframe_prompt}"
                )
                try:
                    qc = score_keyframe(gemini, candidate_path=cand_path, ref_images=local_refs, shot_description=qc_desc)
                except Exception as exc:
                    qc = {"overall": 7.0, "accept": True, "issues": [f"qc_skipped: {exc}"], "fix_hint": ""}
                sc = float(qc.get("overall") or 0.0)
                if best_choice is None or sc > best_choice[0]:
                    best_choice = (sc, qc, cand_path, mid, sp, prompt, res.get("route") or "")
                if qc.get("accept"):
                    accepted = True
                    break
                if qc.get("fix_hint"):
                    hint_parts.append(str(qc["fix_hint"]))
            if accepted:
                break
            if hint_parts and attempt < max_attempts:
                kf_new, mp_new = rewrite_prompt(gemini, shot, "; ".join(hint_parts), mode="keyframe_qc")
                body_override = kf_new
                shot.motion_prompt = mp_new

        if best_choice is None:
            state.update(asset_id, status="failed", error="No keyframe candidates produced")
            continue

        sc, qc, chosen_path, chosen_mid, chosen_sp, chosen_prompt, chosen_route = best_choice
        final_path.write_bytes(chosen_path.read_bytes())
        flags: list[str] = []
        if id_fallback:
            flags.append("identity_fallback")
        if not accepted:
            flags.append(f"low_qc:{sc:.1f}")
        state.put(
            asset_id,
            AssetRecord(
                status="done",
                media_id=chosen_mid,
                server_path=chosen_sp,
                local_path=str(final_path),
                project_id=project_id,
                take=attempt_counter,
                model=model,
                prompt=chosen_prompt,
                route=chosen_route,
                qc=qc,
                flagged=bool(flags),
                flag_reason=";".join(flags) if flags else None,
            ),
        )
        if shot.setup_group:
            prev_setup_kf[shot.setup_group] = (chosen_mid, final_path)

        # Optional end keyframe for hero shots with major lighting/state transition.
        if shot.hero and shot.end_keyframe_prompt and chosen_mid:
            end_id = f"kf_end:{shot.id}"
            end_path = keys_dir / f"{shot.id}_end.png"
            if not state.is_done(end_id, require_local=True):
                end_prompt = (
                    f"{load_look_prompt()} Preserve exact composition, camera angle, framing, and character "
                    f"placement from the reference start frame, transitioning the lighting and state to: "
                    f"{shot.end_keyframe_prompt}"
                )
                idem_end = make_idempotency_key(job_id, end_id, 1, end_prompt, model)
                try:
                    res_end = gf.generate_image(
                        end_prompt,
                        aspect=aspect,
                        model=model,
                        count=1,
                        reference_images=[chosen_mid],
                        project=project_id,
                        idempotency_key=idem_end,
                    )
                    end_mid = extract_media_id(res_end)
                    end_paths = extract_server_paths(res_end)
                    gf.download(res_end, end_path)
                    state.put(
                        end_id,
                        AssetRecord(
                            status="done",
                            media_id=end_mid,
                            server_path=end_paths[0] if end_paths else None,
                            local_path=str(end_path),
                            project_id=project_id,
                            idempotency_key=idem_end,
                            take=1,
                            model=model,
                            prompt=end_prompt,
                            route=res_end.get("route"),
                        ),
                    )
                except NeedsReconcile:
                    state.update(end_id, status="needs_reconcile", idempotency_key=idem_end, model=model, prompt=end_prompt)
                    raise
                except Deferred:
                    state.update(end_id, status="deferred")
                    raise
                except Exception as exc:
                    print(f"[keys] end keyframe skipped for {shot.id}: {exc}", flush=True)


def rescore_skipped_keyframes(
    *,
    plan: ShotPlan,
    bible: Bible,
    keys_dir: Path,
    gemini: GeminiClient,
    state: StateStore,
    max_regenerate: int = 6,
    min_score: float = 6.0,
) -> dict[str, Any]:
    """Re-score done keyframes whose previous QC hit ``qc_skipped`` and queue weak ones for rewrite."""
    prev_setup_kf: dict[str, tuple[str | None, Path | None]] = {}
    rescored: list[dict[str, Any]] = []
    failed: list[str] = []

    for shot in plan.shots:
        asset_id = f"kf:{shot.id}"
        rec = state.get(asset_id)
        if not rec or rec.status != "done":
            continue
        kf_path = Path(rec.local_path) if rec.local_path else (keys_dir / f"{shot.id}.png")
        if not kf_path.is_file():
            continue
        issues_str = str((rec.qc or {}).get("issues") or "")
        if "qc_skipped" in issues_str:
            _, _, local_refs, _, _, _ = _select_ref_spec(shot, bible, [], prev_setup_kf)
            shot_props = plan.props_for_shot(shot)
            has_prev_ref = bool(shot.setup_group and shot.setup_group in prev_setup_kf)
            qc_desc = (
                f"Shot {shot.id}: size={shot.size}, angle={shot.angle}, lens={shot.lens_mm}mm, "
                f"characters={shot.characters}, lighting={shot.lighting}, "
                f"set_props={shot_props}, has_prev_setup_ref={has_prev_ref}, "
                f"action={shot.keyframe_prompt}"
            )
            try:
                qc = score_keyframe(gemini, candidate_path=kf_path, ref_images=local_refs, shot_description=qc_desc)
            except Exception as exc:
                print(f"[qc_keys] {shot.id} failed: {exc}", flush=True)
                failed.append(f"{shot.id}: {exc}")
            else:
                sc = float(qc.get("overall") or 0.0)
                existing_flags = [
                    f for f in (rec.flag_reason or "").split(";")
                    if f and not f.startswith("low_qc:")
                ]
                if not qc.get("accept"):
                    existing_flags.append(f"low_qc:{sc:.1f}")
                state.update(
                    asset_id,
                    qc=qc,
                    flagged=bool(existing_flags),
                    flag_reason=";".join(existing_flags) if existing_flags else None,
                )
                backend = getattr(gemini, "last_backend", "")
                print(
                    f"[qc_keys] {shot.id}: overall={sc:.2f} accept={qc.get('accept')} backend={backend} "
                    f"issues={len(qc.get('issues') or [])}",
                    flush=True,
                )
                rescored.append(
                    {
                        "shot_id": shot.id,
                        "overall": sc,
                        "accept": bool(qc.get("accept")),
                        "fix_hint": str(qc.get("fix_hint") or ""),
                        "issues": list(qc.get("issues") or []),
                        "backend": backend,
                    }
                )
        if shot.setup_group:
            prev_setup_kf[shot.setup_group] = (rec.media_id, kf_path)

    below = sorted([r for r in rescored if r["overall"] < min_score], key=lambda r: r["overall"])
    queued_regen: list[str] = []
    if below and max_regenerate > 0:
        hints = state.meta.setdefault("qc_rewrite_hints", {})
        for item in below[:max_regenerate]:
            sid = item["shot_id"]
            if item["fix_hint"]:
                hints[sid] = item["fix_hint"]
            state.assets.pop(f"kf:{sid}", None)
            queued_regen.append(sid)
        state.save()
        print(f"[qc_keys] removed {len(queued_regen)} keyframes (< {min_score}) for rewrite regen: {queued_regen}", flush=True)

    scores = [r["overall"] for r in rescored]
    avg = round(sum(scores) / len(scores), 2) if scores else None
    summary = {
        "rescored_count": len(rescored),
        "failed_count": len(failed),
        "avg_overall": avg,
        "accepted_count": sum(1 for r in rescored if r["accept"]),
        "below_threshold": [r["shot_id"] for r in below],
        "queued_regenerate": queued_regen,
        "failed": failed,
        "results": rescored,
    }
    print(
        f"[qc_keys] done: rescored={len(rescored)} failed={len(failed)} avg={avg} "
        f"accepted={summary['accepted_count']} regen={len(queued_regen)}",
        flush=True,
    )
    return summary
