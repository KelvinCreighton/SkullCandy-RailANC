#!/usr/bin/env python3
"""Write the shared test vectors in spec/vectors/ from this (Python) implementation.

    python3 tools/make_vectors.py           # rewrite spec/vectors/frames.json and the sim-*.txt conversations
    python3 tools/make_vectors.py --check   # exit 1 if they are not what the code produces now (the tests run this)

Run it after changing what railanc sends. The Android tests then fail until the Kotlin code sends the
same bytes. The hw-*.txt conversations are recordings from the real earbuds and are never rewritten.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
SPEC = HERE.parent / "spec"
sys.path[:0] = [str(HERE), str(HERE / "tests")]

from railanc import device, pairing, profile, race  # noqa: E402
from railanc.cli import read_toml  # noqa: E402
from fake_earbuds import RailSim, real_state_bud, recording_session  # noqa: E402

CONV = SPEC / "vectors" / "conversations"


def hx(b: bytes) -> str:
    return race.hexs(b)


def frames() -> dict:
    curves = []
    for gains, master in (([-12] * 5, 0.0), ([0] * 5, 0.0), ([4, 2, 0, 1, 3], 0.0), ([12, -12, 6, -6, 0], 0.0),
                          ([3, 0, -2, 1.5, 4], -3.0), ([12] * 5, 0.0), ([-0.5, 7.25, 0, 0, 11.5], 2.0)):
        c = device.CustomEq([float(g) for g in gains], master)
        peak = c.peak100()
        curves.append({
            "gains": gains, "master": master, "peak100": peak,
            "realtime": hx(c.realtime()), "ui_data": hx(c.ui_data()), "ui_ext": hx(c.ui_ext()),
            "sync_ui_frame": hx(race.Packet(race.PEQ_SYNC_UI, c.ui_data() + race.le32(peak)).bytes()),
        })
    buttons = []
    for side, m in (("left", {"single": "volume_down", "double": "play_pause", "triple": "stay_aware", "hold": "track_back"}),
                    ("right", {"single": "volume_up", "double": "play_pause", "triple": "stay_aware", "hold": "track_forward"}),
                    ("left", dict(device.BUTTON_DEFAULTS)),
                    ("right", {"single": "voice_assistant", "double": "none", "triple": "take_photo", "hold": "spotify"})):
        buttons.append({"side": side, "map": m, "frame": hx(device.buttons_frame(side, m).bytes())})
    noise = [
        {"mode": "off", "frame": hx(race.Packet.of(race.ANC, 0, race.ANC_OFF, 1).bytes())},
        {"mode": "anc", "frame": hx(race.Packet.of(race.ANC, 0, race.ANC_ON, device.ANC_FILTER, device.ANC_TYPE, 1).bytes())},
    ]
    commands = {
        "chip_name": race.nv_read(race.NV_CHIP_NAME),
        "battery": race.Packet.of(race.BATTERY, 0),
        "case_battery": race.Packet(race.CASE_BATTERY),
        "relay_dst": race.Packet(race.RELAY_DST),
        "relayed_battery": race.relay(bytes((5, 0x0B)), race.Packet.of(race.BATTERY, 0)),
        "eq_running_group": race.mmi_get(race.MMI_PEQ),
        "noise_mode": race.mmi_get(race.MMI_ANC),
        "anc_gain": race.Packet.of(race.ANC, 0, race.ANC_GAIN_READ),
        "select_eq_group_2": race.mmi_set_peq_group(2),
        "buttons_get_left": race.Packet.of(race.BUTTONS_GET, 1),
        "save_custom_eq": race.Packet(race.PEQ_SAVE_STATUS, b"\x00" + race.le16(race.PEQ_COEF_BASE + race.PEQ_CUSTOM_OFFSET)),
    }
    levels = [{"mode": m, "db": db, "level": round(device.db_to_level(db, m), 4)}
              for m, dbs in (("anc", (-20.0, -10.0, -3.0, 0.0)), ("aware", (-90.0, -20.0, 0.0, 6.0))) for db in dbs]
    return {
        "_about": "Single frames and payloads as railanc builds them; written by linux/tools/make_vectors.py. "
                  "Hex strings are space-separated bytes.",
        "custom_eq": curves, "buttons": buttons, "noise": noise,
        "commands": {k: hx(p.bytes()) for k, p in commands.items()}, "levels": levels,
    }


def run_steps(rail, steps, tmp: Path) -> None:
    for st in steps:
        do = st["do"]
        if do == "apply":
            profile.apply(rail, read_toml(SPEC / "profiles" / st["profile"]), tmp, say=lambda s: None,
                          force=st.get("force", False), buttons_known=st.get("buttons_known", False))
        elif do == "status":
            rail.status()
        elif do == "pairing":
            pairing.read_memory(rail, b"test")
        elif do == "read_eq":
            rail.read_eq()
        elif do == "preset":
            rail.select_preset(st["name"])
        elif do == "buttons":
            rail.set_buttons(st["side"], st["set"])
        elif do == "noise":
            try:
                rail.set_noise(st["mode"])
            except device.RailError:
                pass
        else:
            raise SystemExit(f"unknown step {do}")


def conversations() -> dict[str, str]:
    index = json.loads((CONV / "index.json").read_text())
    sims: dict[str, RailSim] = {}
    out = {}
    with tempfile.TemporaryDirectory() as tmp:
        for c in index["conversations"]:
            if c["source"] != "simulation":
                continue
            if c.get("start") == "real":
                sim = RailSim(real_state_bud(), real_state_bud())
            elif c.get("start") == "other-forgot":  # the other earbud lost one of the two pairings
                sim = RailSim(real_state_bud(), real_state_bud())
                sim.partner.address = bytes(range(2, 8))
                sim.partner.link_keys = sim.partner.link_keys[:1]
            elif c.get("start") == "right-alone-reset":  # 2026-12-31: one earbud in use, back on factory settings
                sim = RailSim(real_state_bud(), None)
                sim.agent.group, sim.agent.only_side = 1, 2
            elif c.get("start") == "other-flat":  # the 2026-12-29 fault: only the connected earbud has the curve
                sim = RailSim(real_state_bud(), real_state_bud())
                curve = device.CustomEq([-12.0] * 5)
                sim.agent.nv[race.PEQ_UI_DATA] = curve.ui_data()
                sim.agent.nv[race.PEQ_COEF_BASE + race.PEQ_CUSTOM_OFFSET] = curve.realtime()
            else:
                prev = sims[c["continues"]]
                sim = RailSim(prev.agent, prev.partner)  # a new connection: the greeting comes again
            sess = recording_session(sim)
            run_steps(device.RailAnc(sess), c["steps"], Path(tmp))
            sims[c["file"]] = sim
            out[c["file"]] = "\n".join(sess.lines) + "\n"
    return out


def main() -> int:
    check = "--check" in sys.argv
    files = {SPEC / "vectors" / "frames.json": json.dumps(frames(), indent=1) + "\n"}
    files.update({CONV / name: text for name, text in conversations().items()})
    stale = [p for p, text in files.items() if not p.exists() or p.read_text() != text]
    if check:
        for p in stale:
            print(f"out of date: {p.relative_to(SPEC.parent)} (run linux/tools/make_vectors.py)")
        return 1 if stale else 0
    for p in stale:
        p.write_text(files[p])
        print(f"wrote {p.relative_to(SPEC.parent)}")
    if not stale:
        print("spec/vectors already up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
