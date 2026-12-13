"""Profiles: the settings a person wants on their earbuds, and how they are put back.

A profile is a small TOML file (see spec/profiles/). The Android app reads the same format and
applies it in the same order (android/core/src/main/kotlin/.../Profile.kt), so both send the same
frames; spec/vectors/conversations/sim-apply-*.txt holds the expected conversations.

Order of an apply:
  1. EQ: nothing if the earbuds already run this curve; else re-select the stored curve if it is
     still there; else back up the EQ memory and write the curve. A preset is simply selected.
  2. Noise mode, if the profile names one (strength is never sent: not verified on hardware).
  3. Buttons: one whole-map write per earbud side named in the profile.
A failed button write is reported and the other side is still tried; an EQ failure stops the apply.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from .device import BUTTON_ACTIONS, BUTTON_GESTURES, BUTTON_SIDES, EQ_PRESETS, CustomEq, RailAnc, RailError


def check(prof: dict) -> list[str]:
    """Problems with a profile, in plain words; empty when it is fine."""
    problems = []
    eq = prof.get("eq", {})
    mode = eq.get("mode")
    if mode is not None and mode != "custom" and mode not in EQ_PRESETS:
        problems.append(f"eq.mode must be custom, {', '.join(EQ_PRESETS)} (not {mode!r})")
    if mode == "custom":
        try:
            CustomEq([float(g) for g in eq.get("gains", [])], float(eq.get("master", 0.0)))
        except (RailError, TypeError, ValueError) as e:
            problems.append(f"eq.gains: {e}")
    noise = prof.get("noise", {}).get("mode")
    if noise is not None and noise not in ("anc", "aware", "off"):
        problems.append(f"noise.mode must be anc, aware or off (not {noise!r})")
    for key, action in prof.get("buttons", {}).items():
        side, _, gesture = key.partition("_")
        if side not in BUTTON_SIDES or gesture not in BUTTON_GESTURES:
            problems.append(f"buttons.{key}: use left_/right_ + single, double, triple or hold")
        elif action not in BUTTON_ACTIONS:
            problems.append(f"buttons.{key}: unknown action {action!r}")
    return problems


def buttons_by_side(prof: dict) -> dict[str, dict[str, str]]:
    """{'left': {'single': 'volume_down', ...}, 'right': {...}}, sides in the order left, right."""
    out: dict[str, dict[str, str]] = {}
    for side in BUTTON_SIDES:
        for key, action in prof.get("buttons", {}).items():
            s, _, gesture = key.partition("_")
            if s == side:
                out.setdefault(side, {})[gesture] = action
    return out


def same_gains(a, b) -> bool:
    return bool(a) and len(a) == len(b) and all(abs(x - y) < 0.05 for x, y in zip(a, b))


def apply(rail: RailAnc, prof: dict, backup_dir: Path | None = None, say: Callable[[str], None] = print) -> bool:
    """Send a profile to the earbuds. Returns True when everything was accepted."""
    problems = check(prof)
    if problems:
        raise RailError("the profile has problems: " + "; ".join(problems))
    ok = True
    eq = prof.get("eq", {})
    if eq.get("mode") == "custom":
        curve = CustomEq([float(g) for g in eq["gains"]], float(eq.get("master", 0.0)))
        current = rail.read_eq()
        if current.get("mode") == "custom" and same_gains(current.get("gains"), curve.gains):
            say("Equalizer: custom curve already in place")
        elif rail.select_stored_custom(curve.gains):
            say("Equalizer: custom curve re-selected (it was still stored)")
        else:
            if backup_dir is not None:
                backup = rail.backup_eq(backup_dir)
                say(f"Equalizer: writing custom curve (backup: {backup.name})")
            else:
                say("Equalizer: writing custom curve")
            rail.write_custom_eq(curve)
    elif eq.get("mode") in EQ_PRESETS:
        say(f"Equalizer: {eq['mode']}")
        rail.select_preset(eq["mode"])
    noise = prof.get("noise", {})
    if noise.get("mode"):
        say(f"Noise mode: {noise['mode']}")
        rail.set_noise(noise["mode"])
        rail.s.drain(0.5)
    for side, changes in buttons_by_side(prof).items():
        try:
            full = rail.set_buttons(side, changes)
            say(f"Buttons {side}: " + ", ".join(f"{g}={a}" for g, a in full.items()))
        except RailError as e:
            ok = False
            say(f"Buttons {side}: failed: {e}")
    return ok
