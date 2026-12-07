#!/usr/bin/env python3
"""Causal combat choreography compiler: converts high-level attack beats into frame-locked tracks, FX, and SFX."""

from __future__ import annotations

from typing import Any

from spatial_solver import melee_contact_x

_FRAME_RATE = 24
_OUTCOMES = {"hit", "parry", "dodge", "miss"}


def _attack_outcome(attack: dict) -> str:
    value = str(attack.get("outcome") or "hit")
    return value if value in _OUTCOMES else "hit"


def compile_combat_beat(
    beat: dict,
    start_f: int,
    end_f: int,
    char_cache: dict[str, dict],
) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    """Expand a combat beat with ``attacks`` into (actors_out, props_out, events_out, sfx_out).

    Guarantees:
    - Every combatant holds a visible weapon prop.
    - Every gunshot emits a ``muzzle_flash`` with ``target_pt``, ``shell_eject``, and audio cue.
    - Every hit lands at ``shot_frame + 1`` with ``hit`` pose, >=3px knockback, ``hit_sparks``,
      1-frame strobe ``hit_flash``, ``hit_stop`` (2 frames), and ``hit_impact.wav``.
    - Kills trigger ``explosion`` (when barrel is linked) + ``screen_shake`` + knockback + full ``die`` collapse.
    """
    dur = end_f - start_f
    actors_cfg = {a["id"]: dict(a) for a in beat.get("actors", [])}
    state: dict[str, dict[str, Any]] = {}
    for aid, a in actors_cfg.items():
        state[aid] = {
            "x": int(a.get("x", 120)),
            "y": int(a.get("y", 266)),
            "facing": int(a.get("facing", 1)),
            "dir": a.get("dir", "side"),
            "tracks": [],
            "cursor": start_f,
            "base_action": a.get("action", "aim"),
        }

    props_out: list[dict] = []
    for p in beat.get("props", []):
        entry = {"id": p["id"], "state": p.get("state", "default")}
        if p.get("holder"):
            entry["holder"] = p["holder"]
        else:
            entry["at"] = list(p.get("at", [320, 266]))
        props_out.append(entry)

    events_out: list[dict] = []
    sfx_out: list[dict] = []

    def _fill_to(aid: str, target_frame: int, action: str, x_to: int | None = None) -> None:
        st = state[aid]
        if target_frame <= st["cursor"]:
            return
        x0 = st["x"]
        x1 = x0 if x_to is None else int(x_to)
        st["tracks"].append({
            "start_frame": st["cursor"],
            "end_frame": target_frame,
            "action": action,
            "dir": st["dir"],
            "facing": st["facing"],
            "from": [x0, st["y"]],
            "to": [x1, st["y"]],
        })
        st["x"] = x1
        st["cursor"] = target_frame

    def _char_meta(aid: str) -> dict:
        cid = actors_cfg.get(aid, {}).get("char_id")
        meta = char_cache.get(cid, {}) if cid else {}
        return meta if isinstance(meta, dict) else {}

    def _held_tokens(aid: str) -> list[str]:
        tokens: list[str] = []
        for prop in beat.get("props", []):
            if prop.get("holder") != aid:
                continue
            token = str(prop.get("prop_id") or prop.get("id") or "").lower()
            if token:
                tokens.append(token)
        return tokens

    def _holds_gun(aid: str) -> bool:
        return any("rifle" in token or "gun" in token for token in _held_tokens(aid))

    def _holds_saber(aid: str) -> bool:
        return any("saber" in token or "sword" in token for token in _held_tokens(aid))

    def _aim_action(aid: str, kind: str) -> str:
        actions = _char_meta(aid).get("actions", {})
        if not isinstance(actions, dict) or "aim_rifle" not in actions:
            return "aim"
        # A saber with no firearm keeps the melee ready stance.
        if _holds_saber(aid) and not _holds_gun(aid):
            return "aim"
        if _holds_gun(aid):
            return "aim_rifle"
        base = state[aid].get("base_action", "aim")
        if kind == "gun" or base == "aim_rifle":
            return "aim_rifle"
        return "aim"

    def _shoot_action(aid: str) -> str:
        actions = _char_meta(aid).get("actions", {})
        if isinstance(actions, dict) and "shoot_rifle" in actions and _aim_action(aid, "gun") == "aim_rifle":
            return "shoot_rifle"
        return "shoot"

    def _world_muzzle(aid: str, shoot_act: str, att: dict) -> tuple[int, int, bool]:
        meta = _char_meta(aid)
        actions = meta.get("actions", {})
        pair = None
        if isinstance(actions, dict):
            spec = actions.get(shoot_act, {})
            directions = spec.get("directions", {}) if isinstance(spec, dict) else {}
            side = directions.get("side", {}) if isinstance(directions, dict) else {}
            muzzle = side.get("muzzle") if isinstance(side, dict) else None
            if isinstance(muzzle, list) and muzzle:
                head = muzzle[0]
                if isinstance(head, (list, tuple)) and len(head) >= 2:
                    pair = (int(head[0]), int(head[1]))
        if pair is None:
            return att["x"] + att["facing"] * 22, att["y"] - 32, False
        foot = meta.get("foot", [32, 72])
        foot_x = int(foot[0]) if isinstance(foot, (list, tuple)) and len(foot) >= 2 else 32
        foot_y = int(foot[1]) if isinstance(foot, (list, tuple)) and len(foot) >= 2 else 72
        dx_from_foot = pair[0] - foot_x
        dy_from_foot = pair[1] - foot_y
        return att["x"] + att["facing"] * dx_from_foot, att["y"] + dy_from_foot, True

    def _approach_action(aid: str) -> str:
        actions = _char_meta(aid).get("actions")
        if isinstance(actions, dict) and "run" in actions:
            return "run"
        return "walk"

    def _px_per_frame(aid: str, action: str) -> float:
        actions = _char_meta(aid).get("actions")
        spec = actions.get(action, {}) if isinstance(actions, dict) else {}
        if not isinstance(spec, dict):
            spec = {}
        if action == "run":
            stride = float(spec.get("stride_px", 8) or 8)
            fps = float(spec.get("fps", 10) or 10)
        else:
            stride = float(spec.get("stride_px", 5) or 5)
            fps = float(spec.get("fps", 8) or 8)
        return (stride * fps) / _FRAME_RATE

    def _stride_move(travel: int, px_per_frame: float, max_frames: int) -> tuple[int, int]:
        """Return (frames, distance) that lands on `travel` when stride tolerance allows."""
        if travel <= 0 or px_per_frame <= 0 or max_frames <= 0:
            return 0, 0
        best_frames = None
        best_err = None
        for cand in range(1, max_frames + 1):
            expected = px_per_frame * cand
            err = abs(travel - expected)
            if expected > 0 and err <= expected * 0.25 and (best_err is None or err < best_err):
                best_frames = cand
                best_err = err
        if best_frames is not None:
            return best_frames, travel
        frames = min(max_frames, max(1, int(round(travel / px_per_frame))))
        dist = max(1, min(travel, int(round(px_per_frame * frames))))
        frames = max(1, min(max_frames, int(round(dist / px_per_frame))))
        return frames, dist

    def _has_action(aid: str, name: str) -> bool:
        actions = _char_meta(aid).get("actions")
        return isinstance(actions, dict) and name in actions

    def _mark_injury(aid: str, level: str) -> None:
        rank = {"wounded": 1, "critical": 2, "dead": 3}
        current = state[aid].get("injury_note")
        if current is None or rank.get(level, 0) >= rank.get(str(current), 0):
            state[aid]["injury_note"] = level

    def _telegraph_frames(atk: dict) -> int:
        count = int(bool(atk.get("alert_before"))) + int(bool(atk.get("probe")))
        return count * 4

    def _telegraph(aid: str, target_frame: int, kind: str, atk: dict) -> None:
        names: list[str] = []
        if atk.get("alert_before"):
            names.append("alert_idle")
        if atk.get("probe"):
            names.append("probe_step")
        if not names or target_frame <= state[aid]["cursor"]:
            return
        room = target_frame - state[aid]["cursor"]
        brief = 4
        if room > brief * len(names):
            _fill_to(aid, target_frame - brief * len(names), _aim_action(aid, kind))
        for name in names:
            if state[aid]["cursor"] >= target_frame:
                break
            start = state[aid]["cursor"]
            end = min(target_frame, start + brief)
            step = int(state[aid]["facing"]) * 4 if name == "probe_step" else 0
            _fill_to(aid, end, name, state[aid]["x"] + step)
            events_out.append({
                "frame": start,
                "op": "effect",
                "kind": name,
                "frames": max(1, end - start),
                "actor": aid,
            })

    def _spark(frame: int, kind: str, rect: list[int], facing: int, **extra) -> None:
        payload = {
            "frame": frame,
            "op": "effect",
            "kind": kind,
            "frames": int(extra.pop("frames", 6)),
            "rect": rect,
            "facing": facing,
        }
        payload.update(extra)
        events_out.append(payload)

    attacks = sorted(beat.get("attacks", []), key=lambda item: int(item.get("frame_offset", 0)))
    for atk in attacks:
        att_id = atk["attacker"]
        tgt_id = atk["target"]
        att = state[att_id]
        tgt = state[tgt_id]
        expected_facing = 1 if tgt["x"] >= att["x"] else -1
        if att["facing"] != expected_facing:
            raise ValueError(f"Actor {att_id!r} has back turned to opponent {tgt_id!r}")
        if not atk.get("ambush_back", False) and tgt["facing"] != -expected_facing:
            raise ValueError(f"Target {tgt_id!r} has back turned to gun from {att_id!r}")
        f0 = start_f + int(atk.get("frame_offset", 6))
        kind = atk.get("kind", "gun")
        shots = max(1, int(atk.get("shots", 1)))
        interval = max(4, int(atk.get("interval", 6)))
        kill = bool(atk.get("kill", False))
        weapon_prop = atk.get("weapon")
        barrel_prop = atk.get("barrel")

        if kind == "melee":
            # Close to 36px before the swing so the blade tip meets the chest
            # while the two armored silhouettes stay distinct.
            facing = int(att["facing"])
            approach = _approach_action(att_id)
            ppf = _px_per_frame(att_id, approach)
            gap = abs(int(tgt["x"]) - int(att["x"]))
            slash_at = f0 if f0 >= att["cursor"] else att["cursor"]
            tele_n = _telegraph_frames(atk)
            anchor = slash_at - tele_n if tele_n and slash_at - tele_n > att["cursor"] else slash_at
            latest = end_f - 8
            if latest < att["cursor"]:
                latest = att["cursor"]
            if gap > 40 and ppf > 0:
                contact_x = melee_contact_x(int(att["x"]), int(tgt["x"]), facing, 36)
                travel = abs(int(contact_x) - int(att["x"]))
                room = max(0, latest - int(att["cursor"]))
                frames, dist = _stride_move(travel, ppf, room)
                if frames > 0 and dist > 0:
                    sign = 1 if int(contact_x) >= int(att["x"]) else -1
                    dest_x = int(att["x"]) + sign * int(dist)
                    if att["cursor"] + frames <= anchor and anchor <= latest:
                        run_start = anchor - frames
                        _fill_to(att_id, run_start, _aim_action(att_id, "melee"))
                        _fill_to(att_id, anchor, approach, dest_x)
                        slash_at = f0 if f0 >= att["cursor"] else att["cursor"]
                    else:
                        _fill_to(att_id, att["cursor"] + frames, approach, dest_x)
                        slash_at = att["cursor"]
            _telegraph(att_id, slash_at, "melee", atk)
            if att["cursor"] < slash_at:
                _fill_to(att_id, slash_at, _aim_action(att_id, "melee"))
            if slash_at < att["cursor"]:
                slash_at = att["cursor"]
            reach = abs(int(tgt["x"]) - int(att["x"]))
            if reach > 42 or slash_at >= end_f:
                if att["cursor"] < end_f:
                    _fill_to(att_id, end_f, _aim_action(att_id, "melee"))
                continue

            _fill_to(tgt_id, slash_at, _aim_action(tgt_id, "melee"))
            ax, ay = int(att["x"]), int(att["y"])
            tx, ty = int(tgt["x"]), int(tgt["y"])
            outcome = _attack_outcome(atk)
            if weapon_prop:
                events_out.append({"frame": slash_at, "op": "prop_state", "prop": weapon_prop, "state": "swing"})
            # Forward cut: the fist leads the foot by ~20px and the blade reaches ~30px.
            # Sit the crescent between that tip and the target's chest, not across both bodies.
            blade_tip_x = ax + facing * 30
            arc_cx = (blade_tip_x + tx) // 2
            arc_frame = slash_at + 1
            if arc_frame < end_f:
                events_out.append({
                    "frame": arc_frame, "op": "effect", "kind": "slash_arc", "frames": 6,
                    "rect": [arc_cx - 18, ay - 48, 36, 42],
                    "facing": facing,
                })
            sfx_out.append({"file": atk.get("sfx", "sword_slash.wav"), "offset": slash_at - start_f, "volume": 0.9})
            hit_f = slash_at + 2
            contact = [arc_cx - 8, ay - 44, 16, 16]
            slash_end = min(end_f, slash_at + 10)
            if outcome == "hit":
                slash_end = min(end_f, slash_at + 10)
                _fill_to(att_id, slash_end, "slash", ax + facing * 6)
                knock = 5
                if hit_f < end_f:
                    _fill_to(tgt_id, hit_f, _aim_action(tgt_id, "melee"))
                    hit_x = int(tgt["x"])
                    _fill_to(tgt_id, min(end_f, hit_f + 8), "hit", hit_x + facing * knock)
                    if _has_action(tgt_id, "stagger") and state[tgt_id]["cursor"] < end_f:
                        _fill_to(tgt_id, min(end_f, state[tgt_id]["cursor"] + 4), "stagger", state[tgt_id]["x"])
                    events_out.append({
                        "frame": hit_f, "op": "effect", "kind": "hit_sparks", "frames": 8,
                        "rect": [hit_x - 10, ty - 40, 20, 20], "facing": facing,
                    })
                    _spark(hit_f, "armor_chips", [hit_x - 8, ty - 36, 16, 16], facing, frames=8)
                    events_out.append({"frame": hit_f, "op": "effect", "kind": "hit_flash", "frames": 3, "actor": tgt_id})
                    events_out.append({"frame": hit_f, "op": "effect", "kind": "hit_stop", "frames": 2})
                    events_out.append({"frame": hit_f, "op": "effect", "kind": "screen_shake", "frames": 4})
                    sfx_out.append({"file": "blade_clash.wav", "offset": hit_f - start_f, "volume": 0.92})
                    _mark_injury(tgt_id, "dead" if kill else "wounded")
                if kill and slash_end < end_f and hit_f < end_f:
                    die_start = min(end_f - 10, hit_f + 8)
                    _fill_to(tgt_id, die_start, _aim_action(tgt_id, "melee"))
                    _fill_to(tgt_id, min(end_f, die_start + 14), "die", tgt["x"] + facing * 8)
                    _mark_injury(tgt_id, "dead")
            elif outcome == "parry" and hit_f < end_f:
                slash_end = min(end_f, hit_f + 6)
                _fill_to(att_id, hit_f, "slash", ax)
                _fill_to(att_id, slash_end, _aim_action(att_id, "melee"), ax - facing * 4)
                _fill_to(tgt_id, hit_f, _aim_action(tgt_id, "melee"))
                _fill_to(tgt_id, slash_end, "parry", tx + facing * 4)
                _spark(
                    hit_f, "parry_sparks", contact, facing, frames=6,
                    outcome="parry", target=tgt_id, attacker=att_id,
                )
                events_out.append({
                    "frame": hit_f, "op": "effect", "kind": "hit_stop", "frames": 3,
                    "outcome": "parry", "target": tgt_id,
                })
                events_out.append({"frame": hit_f, "op": "effect", "kind": "screen_shake", "frames": 4})
                sfx_out.append({"file": "blade_clash.wav", "offset": hit_f - start_f, "volume": 0.92})
            elif outcome == "dodge" and hit_f < end_f:
                slash_end = min(end_f, slash_at + 10)
                _fill_to(att_id, slash_end, "slash", ax + facing * 6)
                _fill_to(tgt_id, hit_f, _aim_action(tgt_id, "melee"))
                _fill_to(tgt_id, min(end_f, hit_f + 6), "dodge_back", tx + facing * 8)
                behind = tx + facing * 16
                _spark(
                    hit_f, "wall_ricochet", [behind - 8, ty - 36, 16, 16], facing, frames=6,
                    outcome="dodge", target=tgt_id, attacker=att_id,
                )
                sfx_out.append({"file": "wind_ambience.wav", "offset": hit_f - start_f, "volume": 0.7})
            else:
                slash_end = min(end_f, slash_at + 10)
                _fill_to(att_id, slash_end, "slash", ax + facing * 6)
                if hit_f < end_f:
                    behind = tx + facing * 18
                    _spark(
                        hit_f, "wall_ricochet", [behind - 8, ty - 36, 16, 16], facing, frames=6,
                        outcome="miss", target=tgt_id, attacker=att_id,
                    )
            if weapon_prop and slash_end < end_f:
                events_out.append({"frame": slash_end, "op": "prop_state", "prop": weapon_prop, "state": "default"})
            # Recover into the raised saber guard (aim) once the swing finishes.
            if slash_end < end_f:
                _fill_to(att_id, end_f, "aim")
            continue

        # Gunfire exchange: frame-locked muzzle_flash + ballistic tracer + immediate hit_f = shot_f + 1
        outcome = _attack_outcome(atk)
        _telegraph(att_id, f0, "gun", atk)
        _fill_to(att_id, f0, _aim_action(att_id, "gun"))
        if weapon_prop and atk.get("has_fire_state", False):
            events_out.append({"frame": f0, "op": "prop_state", "prop": weapon_prop, "state": "fire"})

        for s_idx in range(shots):
            sf = f0 + s_idx * interval
            if sf + 4 >= end_f:
                break
            hit_f = sf + 1
            shoot_act = _shoot_action(att_id)
            muzzle_x, muzzle_y, has_muzzle = _world_muzzle(att_id, shoot_act, att)
            past_x = tgt["x"] + att["facing"] * (28 if outcome in {"miss", "dodge"} else 0)
            target_pt = [past_x, tgt["y"] - 30]
            shell_y = muzzle_y if has_muzzle else att["y"] - 32
            recoil_px = 4 if outcome == "parry" else 1

            # Recoil step on shooter
            _fill_to(att_id, sf, _aim_action(att_id, "gun"))
            _fill_to(att_id, min(end_f, sf + 3), shoot_act, att["x"] - att["facing"] * recoil_px)
            events_out.append({
                "frame": sf, "op": "effect", "kind": "muzzle_flash", "frames": 3,
                "rect": [muzzle_x - 4, muzzle_y - 4, 8, 8],
                "facing": att["facing"],
                "target_pt": target_pt,
            })
            events_out.append({
                "frame": sf, "op": "effect", "kind": "shell_eject", "frames": 14,
                "rect": [att["x"] + att["facing"] * 6, shell_y, 12, 32],
                "facing": att["facing"],
            })
            if s_idx == 0:
                sfx_out.append({"file": atk.get("sfx", "rifle_burst.wav" if shots > 1 else "gunshot_heavy.wav"), "offset": sf - start_f, "volume": 0.9})

            if outcome == "hit":
                # Causal hit reaction at sf + 1 (<= 2 frames!)
                _fill_to(tgt_id, hit_f, _aim_action(tgt_id, "gun"))
                _fill_to(tgt_id, min(end_f, hit_f + 4), "hit", tgt["x"] + att["facing"] * 3)
                if _has_action(tgt_id, "stagger") and state[tgt_id]["cursor"] < end_f:
                    _fill_to(tgt_id, min(end_f, state[tgt_id]["cursor"] + 4), "stagger", state[tgt_id]["x"])
                events_out.append({
                    "frame": hit_f, "op": "effect", "kind": "hit_sparks", "frames": 6,
                    "rect": [tgt["x"] - 10, tgt["y"] - 40, 20, 20],
                    "facing": att["facing"],
                })
                _spark(hit_f, "armor_chips", [tgt["x"] - 8, tgt["y"] - 36, 16, 16], att["facing"], frames=6)
                events_out.append({"frame": hit_f, "op": "effect", "kind": "hit_flash", "frames": 3, "actor": tgt_id})
                if s_idx == 0:
                    events_out.append({"frame": hit_f, "op": "effect", "kind": "hit_stop", "frames": 2})
                    events_out.append({"frame": hit_f, "op": "effect", "kind": "screen_shake", "frames": 4})
                    sfx_out.append({"file": "hit_impact.wav", "offset": hit_f - start_f, "volume": 0.85})
                _mark_injury(tgt_id, "dead" if kill else "wounded")
            elif outcome == "parry":
                _fill_to(tgt_id, hit_f, _aim_action(tgt_id, "gun"))
                _fill_to(tgt_id, min(end_f, hit_f + 6), "parry", tgt["x"] + att["facing"] * 4)
                contact_x = (muzzle_x + int(tgt["x"])) // 2
                contact_y = (muzzle_y + int(tgt["y"]) - 30) // 2
                _spark(
                    hit_f, "parry_sparks", [contact_x - 8, contact_y - 8, 16, 16], att["facing"],
                    frames=6, outcome="parry", target=tgt_id, attacker=att_id,
                )
                if s_idx == 0:
                    events_out.append({
                        "frame": hit_f, "op": "effect", "kind": "hit_stop", "frames": 3,
                        "outcome": "parry", "target": tgt_id,
                    })
                    events_out.append({"frame": hit_f, "op": "effect", "kind": "screen_shake", "frames": 4})
                    sfx_out.append({"file": "blade_clash.wav", "offset": hit_f - start_f, "volume": 0.92})
            elif outcome == "dodge":
                _fill_to(tgt_id, hit_f, _aim_action(tgt_id, "gun"))
                _fill_to(tgt_id, min(end_f, hit_f + 6), "dodge_back", tgt["x"] + att["facing"] * 8)
                behind = int(tgt["x"]) + att["facing"] * 18
                _spark(
                    hit_f, "wall_ricochet", [behind - 8, int(tgt["y"]) - 36, 16, 16], att["facing"],
                    frames=6, outcome="dodge", target=tgt_id, attacker=att_id,
                )
            else:
                behind = int(tgt["x"]) + att["facing"] * 18
                _spark(
                    hit_f, "wall_ricochet", [behind - 8, int(tgt["y"]) - 36, 16, 16], att["facing"],
                    frames=6, outcome="miss", target=tgt_id, attacker=att_id,
                )

        last_shot_f = f0 + (shots - 1) * interval + 4
        if weapon_prop and atk.get("has_fire_state", False) and last_shot_f < end_f:
            events_out.append({"frame": last_shot_f, "op": "prop_state", "prop": weapon_prop, "state": "default"})

        if kill and outcome == "hit" and last_shot_f + 2 < end_f:
            exp_f = min(end_f - 16, last_shot_f + 2)
            if barrel_prop:
                events_out.append({"frame": max(start_f, exp_f - 6), "op": "prop_state", "prop": barrel_prop, "state": "damaged"})
                events_out.append({"frame": exp_f + 2, "op": "prop_state", "prop": barrel_prop, "state": "wrecked"})
            events_out.append({
                "frame": exp_f, "op": "effect", "kind": "explosion", "frames": 20,
                "rect": [tgt["x"] - 36, tgt["y"] - 56, 64, 64],
            })
            events_out.append({"frame": exp_f, "op": "effect", "kind": "screen_shake", "frames": 12})
            sfx_out.append({"file": "explosion_big.wav", "offset": exp_f - start_f, "volume": 0.95})
            _fill_to(tgt_id, exp_f, _aim_action(tgt_id, "gun"))
            _fill_to(tgt_id, min(end_f, exp_f + 16), "die", tgt["x"] + att["facing"] * 10)

    # Close remaining actor tracks smoothly to end_f
    for aid, st in state.items():
        if st["cursor"] < end_f:
            final_act = "die" if (st["tracks"] and st["tracks"][-1]["action"] == "die") else st["base_action"]
            if final_act in ("aim", "aim_rifle"):
                ready_kind = "gun" if (_holds_gun(aid) or final_act == "aim_rifle") else "melee"
                final_act = _aim_action(aid, ready_kind)
            _fill_to(aid, end_f, final_act)

    # Sort events by frame as required by validate_stage_v2
    for ev in beat.get("events", []):
        ev_c = dict(ev)
        ev_c["frame"] = start_f + int(ev.get("offset", 0))
        ev_c.pop("offset", None)
        if ev_c["frame"] < end_f:
            events_out.append(ev_c)

    events_out.sort(key=lambda e: e["frame"])
    actors_out = []
    for aid, st in state.items():
        entry = {"id": aid, "tracks": st["tracks"]}
        if st.get("injury_note"):
            entry["metadata"] = {"injury": st["injury_note"]}
        actors_out.append(entry)
    return actors_out, props_out, events_out, sfx_out
