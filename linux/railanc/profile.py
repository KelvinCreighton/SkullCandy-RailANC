"""Profiles: the settings a person wants on their earbuds, and how they are put back.

A profile is a small TOML file (see spec/profiles/). The Android app reads the same format and
applies it in the same order (android/core/src/main/kotlin/.../Profile.kt), so both send the same
frames; spec/vectors/conversations/sim-apply-*.txt holds the expected conversations.

Order of an apply:
  1. EQ: both earbuds are checked, because each keeps its own copy. Nothing is sent if both hold this
     curve and it is running; it is re-selected if both hold it; else the EQ memory is backed up, the
     curve is written to both and checked again. force always writes. A preset is simply selected.
  2. Noise mode, if the profile names one (strength is never sent: not verified on hardware).
  3. Buttons: one whole-map write per earbud side named in the profile.
A failed button write, or an other earbud whose EQ can't be checked, is reported and the rest is still
tried; an EQ write failure stops the apply.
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


def _apply_custom(rail: RailAnc, curve: CustomEq, backup_dir: Path | None, say: Callable[[str], None], force: bool) -> bool:
    current = rail.read_eq()
    here = rail.holds_custom(curve)
    ok = True
    other: bool | None = None  # None: only one earbud in use, or it could not be read
    checked = "only one earbud in use"
    try:
        other = rail.other_holds_custom(curve)
        if other is not None:
            checked = "both earbuds checked"
    except RailError as e:
        ok = False
        checked = "other earbud not checked"
        say(f"Equalizer: checking the other earbud failed: {e}")
    if here and other is not False and not force:
        if current.get("mode") == "custom":
            say(f"Equalizer: custom curve already in place ({checked})")
            return ok
        if rail.select_stored_custom(curve.gains):
            say(f"Equalizer: custom curve re-selected ({checked})")
            return ok
    if here and other is False:
        say("Equalizer: the other earbud has a different curve")
    if backup_dir is not None:
        backup = rail.backup_eq(backup_dir)
        say(f"Equalizer: writing custom curve to both earbuds (backup: {backup.name})")
    else:
        say("Equalizer: writing custom curve to both earbuds")
    if here:
        rail.rewrite_custom_eq(curve)
    else:
        rail.write_custom_eq(curve)
    if not rail.holds_custom(curve) or rail.other_holds_custom(curve) is not True:
        say("Equalizer: failed: the earbuds don't both hold the curve after writing it")
        return False
    say("Equalizer: checked, both earbuds hold the curve")
    return True


def apply(rail: RailAnc, prof: dict, backup_dir: Path | None = None, say: Callable[[str], None] = print,
          force: bool = False) -> bool:
    """Send a profile to the earbuds. Returns True when everything was accepted. force writes a custom EQ
    even when both earbuds already report it."""
    problems = check(prof)
    if problems:
        raise RailError("the profile has problems: " + "; ".join(problems))
    ok = True
    eq = prof.get("eq", {})
    if eq.get("mode") == "custom":
        curve = CustomEq([float(g) for g in eq["gains"]], float(eq.get("master", 0.0)))
        ok = _apply_custom(rail, curve, backup_dir, say, force)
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
