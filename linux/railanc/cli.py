"""railanc: set up Skullcandy Rail ANC earbuds from the Linux terminal."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    tomllib = None

from . import __version__, btsnoop, memory, pairing, profile, race
from .device import (BUTTON_ACTIONS, BUTTON_GESTURES, BUTTON_SIDES, EQ_BANDS_HZ, EQ_PRESETS, CustomEq, RailAnc,
                     RailError, button_names)
from .transport import BtError, RaceSession, find_rail, is_connected, paired_devices, pick_race_channel, sdp_services

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "railanc"
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "railanc"
CONFIG_FILE = CONFIG_DIR / "config.toml"
PROFILE_FILE = CONFIG_DIR / "profile.toml"


# ------------------------------------------------------------------ small TOML helpers (read: tomllib, write: by hand)

def read_toml(path: Path) -> dict:
    if not path.exists():
        return {}
    if tomllib is None:
        raise SystemExit("Python 3.11 or newer is needed to read the settings files")
    return tomllib.loads(path.read_text())


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, list):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    return json.dumps(str(v))


def write_toml(path: Path, data: dict, header: str = "") -> None:
    lines = [header.rstrip()] if header else []
    top = {k: v for k, v in data.items() if not isinstance(v, dict)}
    for k, v in top.items():
        lines.append(f"{k} = {_toml_value(v)}")
    for section, values in data.items():
        if isinstance(values, dict):
            lines.append(f"\n[{section}]")
            for k, v in values.items():
                lines.append(f"{k} = {_toml_value(v)}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines).strip() + "\n")


# ------------------------------------------------------------------ connection

def resolve_target(args) -> tuple[str, int | None]:
    cfg = read_toml(CONFIG_FILE)
    address = args.address or cfg.get("address") or find_rail()
    if not address:
        raise SystemExit("No paired 'Rail ANC' found. Pair the earbuds in KDE's Bluetooth settings first, "
                         "or pass --address AA:BB:CC:DD:EE:FF.")
    channel = args.channel or (cfg.get("channel") if cfg.get("address", address) == address else None)
    return address.upper(), channel


def discover_channel(address: str) -> int:
    services = sdp_services(address)
    ch = pick_race_channel(services)
    if ch is None:
        listing = "\n".join(f"  ch {s.channel}: {s.name or '(no name)'}  {', '.join(s.class_names())}" for s in services)
        raise SystemExit("The earbuds do not advertise the Airoha RACE serial service.\n"
                         f"Services found:\n{listing}\nRun 'railanc services' and share the output.")
    return ch


def open_session(args) -> tuple[RaceSession, str]:
    address, channel = resolve_target(args)
    if channel is None:
        channel = discover_channel(address)
        save_config(address, channel)
    STATE_DIR.joinpath("logs").mkdir(parents=True, exist_ok=True)
    logf = open(STATE_DIR / "logs" / f"{time.strftime('%Y%m%d-%H%M%S')}-{args.cmd}.log", "w")
    sess = RaceSession(address, channel, log=logf, verbose=args.verbose)
    try:
        sess.open()
    except BtError:
        if args.channel:
            raise
        # the saved channel may be stale: ask the earbuds again
        fresh = discover_channel(address)
        if fresh == channel:
            raise
        save_config(address, fresh)
        sess = RaceSession(address, fresh, log=logf, verbose=args.verbose)
        sess.open()
    return sess, address


def make_rail(sess) -> RailAnc:
    rail = RailAnc(sess)
    cfg = read_toml(CONFIG_FILE)
    if "aware_filter" in cfg and "aware_type" in cfg:
        rail.aware_filter, rail.aware_type = int(cfg["aware_filter"]), int(cfg["aware_type"])
    return rail


def save_config(address: str, channel: int) -> None:
    cfg = read_toml(CONFIG_FILE)
    cfg.update({"address": address, "channel": channel})
    write_toml(CONFIG_FILE, cfg, "# railanc: which earbuds to talk to (written by 'railanc setup')")


# ------------------------------------------------------------------ the pairing diary (why do pairings get lost?)

PAIRING_LOG = STATE_DIR / "pairing.log"


def pairing_salt() -> bytes:
    """Random, stays on this computer; makes the fingerprints meaningless elsewhere."""
    f = STATE_DIR / "fingerprint-salt"
    if not f.exists():
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with os.fdopen(os.open(f, os.O_WRONLY | os.O_CREAT, 0o600), "wb") as out:
            out.write(os.urandom(16))
    return f.read_bytes()


def hide_addresses(text: str, salt: bytes) -> str:
    return re.sub(r"(?i)\b(?:[0-9A-F]{2}:){5}[0-9A-F]{2}\b|(?<=dev_)(?:[0-9A-F]{2}_){5}[0-9A-F]{2}",
                  lambda m: "#" + pairing.fingerprint(salt, m.group(0).upper().replace("_", ":").encode())[:4], text)


def pairing_note(text: str) -> None:
    PAIRING_LOG.parent.mkdir(parents=True, exist_ok=True)
    if PAIRING_LOG.exists() and PAIRING_LOG.stat().st_size > 1_000_000:
        PAIRING_LOG.replace(PAIRING_LOG.with_suffix(".old.log"))
    with open(PAIRING_LOG, "a") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")


def bluez_state(address: str) -> str:
    """What this computer holds: 'Paired yes, Bonded yes, ...', or that the earbuds are gone from its list."""
    try:
        r = subprocess.run(["bluetoothctl", "info", address], capture_output=True, text=True, timeout=10)
    except (FileNotFoundError, subprocess.TimeoutExpired) as e:
        return f"? ({type(e).__name__})"
    got = re.findall(r"^\s*(Paired|Bonded|Trusted|Blocked|Connected): (\w+)", r.stdout, re.M)
    return ", ".join(f"{k} {v}" for k, v in got) or "NOT in this computer's list"


def note_earbud_memory(rail: RailAnc, again: bool = True) -> list[str]:
    """Ask the earbuds what they remember, and write it down. Never makes the command around it fail.
    again=False: don't bother earbuds that have refused before (the Rail ANC does)."""
    refused = STATE_DIR / "pairing-keys-refused"
    if refused.exists() and not again:
        return []
    try:
        memory = pairing.read_memory(rail, pairing_salt())
        lines = memory.lines()
        if memory.connected.keys_note.startswith("refused"):
            refused.touch()
    except (BtError, RailError, OSError) as e:
        lines = [f"could not read the earbuds' pairing memory: {e}"]
    for line in lines:
        pairing_note("  " + line)
    return lines


def cmd_pairing(args) -> int:
    """Everything known about the pairing right now, plus the diary, in one file to share."""
    address, _ = resolve_target(args)
    salt = pairing_salt()
    state = bluez_state(address)
    pairing_note(f"railanc pairing: this computer has: {state}")
    out = [f"railanc {__version__} pairing report, {time.strftime('%Y-%m-%d %H:%M:%S')}", f"This computer: {state}"]
    if is_connected(address):
        try:
            sess, _ = open_session(args)
            with sess:
                out += note_earbud_memory(make_rail(sess))
        except (BtError, SystemExit) as e:
            out.append(f"could not ask the earbuds: {hide_addresses(str(e), salt)}")
    else:
        out.append("The earbuds aren't connected, so they could not be asked.")
    print("\n".join(out))
    out += ["", "== diary", PAIRING_LOG.read_text()[-60_000:], "== Bluetooth service, last 14 days"]
    try:
        r = subprocess.run(["journalctl", "-u", "bluetooth", "--since", "14 days ago", "--no-pager", "-o", "short-iso"],
                           capture_output=True, text=True, timeout=30)
        k = subprocess.run(["journalctl", "-k", "--since", "14 days ago", "--no-pager", "-o", "short-iso", "-g", "bluetooth"],
                           capture_output=True, text=True, timeout=30)
        out += r.stdout.splitlines()[-600:] + ["== kernel, Bluetooth lines"] + k.stdout.splitlines()[-200:]
    except (FileNotFoundError, subprocess.TimeoutExpired) as e:
        out.append(f"could not read the system log: {type(e).__name__}")
    f = STATE_DIR / "pairing-report.txt"
    f.write_text(hide_addresses("\n".join(out), salt) + "\n")
    print(f"\nFull report: {f}")
    return 0


def own_addresses() -> list[bytes]:
    """This computer's Bluetooth addresses."""
    try:
        r = subprocess.run(["bluetoothctl", "list"], capture_output=True, text=True, timeout=10)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return []
    return [bytes.fromhex(a.replace(":", "")) for a in re.findall(r"^Controller ((?:[0-9A-F]{2}:){5}[0-9A-F]{2})", r.stdout, re.M)]


def cmd_memory(args) -> int:
    """Read the earbuds' whole memory, keep it, and report what changed since last time. Only reads."""
    folder = STATE_DIR / "memory"
    index = memory.Index(folder / "entries.json") if args.rescan else memory.Index.load(folder / "entries.json")
    sess, _ = open_session(args)
    with sess:
        rail = make_rail(sess)
        both = rail.read_partner() is not None
        if not both:
            print("Only one earbud is in use. Take both out for a full picture; going on with this one.")
        sess._note("memory snapshot: its frames are not written down, they may hold pairing secrets")
        sess.quiet = True
        if not index.complete:
            print("Looking for all memory entries. The first time takes about half an hour, maybe an hour. Keep the earbuds\n"
                  "out of the case and connected. Ctrl+C stops it; the same command goes on from there.", flush=True)
            began, first = time.monotonic(), index.next

            def progress(key: int, found: int) -> None:
                left = (time.monotonic() - began) / (key - first) * (memory.LAST_KEY + 1 - key)
                print(f"\r  {key * 100 // (memory.LAST_KEY + 1):3}%, {found} entries found, about {left / 60:.0f} min left   ",
                      end="", flush=True)

            try:
                memory.search(rail, index, progress)
            finally:
                print()
        print(f"Reading {len(index.keys)} entries of {'both earbuds' if both else 'this earbud'}...", flush=True)
        snap = memory.take(rail, index.keys, time.strftime("%Y-%m-%d %H:%M:%S"), args.label)
    memory.write_private(folder / f"snapshot-{time.strftime('%Y%m%d-%H%M%S')}.json", snap)
    snaps = [json.loads(f.read_text()) for f in sorted(folder.glob("snapshot-*.json"))[-2:]]
    lines = [f"railanc {__version__} memory report"] + memory.report(snaps, pairing_salt(), own_addresses())
    f = STATE_DIR / "memory-report.txt"
    f.write_text(hide_addresses("\n".join(lines), pairing_salt()) + "\n")
    print("\n".join(x for x in lines[1:] if x.startswith(("snapshot", "connected earbud:", "other earbud:", "=="))))
    print(f"\nReport to share: {f}\nThe full snapshots in {folder} may hold pairing keys: don't share those.")
    return 0


# ------------------------------------------------------------------ commands

def cmd_setup(args) -> int:
    print("Looking for paired Bluetooth devices...")
    devs = paired_devices()
    for a, n in devs:
        print(f"  {a}  {n}")
    address = args.address or find_rail()
    if not address:
        print("\nNo 'Rail ANC' among them. Pair the earbuds in KDE System Settings > Bluetooth first.")
        return 1
    print(f"\nUsing {address}. Asking the earbuds which services they offer...")
    services = sdp_services(address)
    print_services(services)
    ch = pick_race_channel(services)
    if ch is None:
        print("\nThe Airoha RACE control channel was NOT found. Please share this output.")
        return 1
    save_config(address, ch)
    print(f"\nFound the control channel (RFCOMM {ch}). Saved to {CONFIG_FILE}.")
    print("Next: run 'railanc status' to read the earbuds' current settings (read-only).")
    return 0


def print_services(services) -> None:
    for s in services:
        mark = "  <-- RACE control (Skullcandy app's)" if s.is_skullcandy_race else ("  <-- RACE control (Airoha generic)" if s.is_race else "")
        ch = f"RFCOMM {s.channel:>2}" if s.channel else "  (other)"
        print(f"  {ch}  {s.name or '(no name)':<24} {', '.join(s.class_names())}{mark}")


def cmd_services(args) -> int:
    address, _ = resolve_target(args)
    print(f"Services of {address}:")
    print_services(sdp_services(address))
    return 0


def fmt_eq(eq: dict) -> str:
    mode = eq.get("mode", "?")
    if mode == "custom" and eq.get("gains"):
        parts = [f"{_hz(h)}:{g:+g}" for h, g in zip(EQ_BANDS_HZ, eq["gains"])]
        return f"custom  ({'  '.join(parts)} dB)"
    return mode


def _hz(h: int) -> str:
    return f"{h // 1000}k" if h >= 1000 else str(h)


def cmd_status(args) -> int:
    sess, address = open_session(args)
    with sess:
        rail = make_rail(sess)
        st = rail.status()
    print(f"Earbuds     : {address}  (chip {st.chip}, family {st.family})")
    b = st.battery
    print("Battery     : " + ", ".join(f"{k.replace('_', ' ')} {v}%" for k, v in b.items()) if b else "Battery     : (no answer)")
    noise = {"anc": "Noise cancelling", "aware": "Stay-Aware", "off": "Off", None: "(no answer)"}[st.anc_mode]
    if st.level is not None:
        noise += f", strength about {st.level}% ({st.level_db:+.2f} dB, unverified)"
    print(f"Noise mode  : {noise}   [raw {st.anc_raw}]")
    print(f"Equalizer   : {fmt_eq(st.eq)}   [group {st.eq.get('group')} of {st.eq.get('groups')}]")
    for side, entries in st.buttons.items():
        if entries:
            names = button_names(entries)
            print(f"Buttons {side:<5}: " + ", ".join(f"{g}={a}" for g, a in names.items()))
    return 0


def cmd_eq(args) -> int:
    if args.mode == "custom":
        if len(args.gains) != len(EQ_BANDS_HZ):
            raise SystemExit(f"give {len(EQ_BANDS_HZ)} gains in dB, for {', '.join(_hz(h) for h in EQ_BANDS_HZ)} Hz, e.g.: railanc eq custom 4 2 0 1 3")
        curve = CustomEq([float(g) for g in args.gains], args.master)
        if args.dry_run:
            return dry_run(curve)
        if not args.yes and not confirm_custom():
            return 1
    elif args.gains:
        raise SystemExit("gains only go with 'custom'")
    sess, _ = open_session(args)
    with sess:
        rail = make_rail(sess)
        if args.mode == "custom":
            backup = rail.backup_eq(STATE_DIR / "backups")
            print(f"Backed up the earbuds' current EQ memory to {backup}")
            print("Computing the filter and writing it to both earbuds...")
            rail.write_custom_eq(curve)
        else:
            rail.select_preset(args.mode)
        eq = rail.read_eq()
    print(f"Equalizer is now: {fmt_eq(eq)}")
    return 0


def confirm_custom() -> bool:
    marker = STATE_DIR / "custom-eq-confirmed"
    if marker.exists():
        return True
    print("A custom EQ is stored in the earbuds' memory, as the Skullcandy app does it. This sequence\n"
          "comes from studying the app's code and has not been tested on real earbuds before.\n"
          "A backup is taken first, and 'railanc restore <backup>' puts it back.\n"
          "If anything sounds wrong, picking a preset in the phone app also resets the EQ.")
    ans = input("Continue? [y/N] ").strip().lower()
    if ans == "y":
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("confirmed\n")
        return True
    return False


def dry_run(curve: CustomEq) -> int:
    print("Dry run: nothing is sent. These are the payloads a custom EQ write would store:\n")
    rt = curve.realtime()
    print(f"bands      : {[(b.hz, b.gain_db, b.width) for b in curve.bands()]}")
    print(f"peak       : {curve.peak100() / 100:.2f} dB")
    print(f"ui data    : {race.hexs(curve.ui_data())}")
    print(f"ui ext     : {race.hexs(curve.ui_ext())}")
    print(f"coeffs     : {len(rt)} bytes\n             {race.hexs(rt)}")
    live = race.Packet(race.PEQ_REALTIME, b"\x00" + rt)
    print(f"\nlive frame : {live.describe()}")
    return 0


def cmd_noise(args) -> int:
    sess, _ = open_session(args)
    with sess:
        rail = make_rail(sess)
        if args.mode:
            rail.set_noise(args.mode)
            time.sleep(0.5)
        mode, _ = rail.anc_state()
        if args.level is not None:
            if not args.experimental:
                raise SystemExit("Setting the strength is not verified on real earbuds yet. To try it anyway add "
                                 "--experimental (worst case: the strength is wrong until you move the slider in the app).")
            if mode not in ("anc", "aware"):
                raise SystemExit("turn on 'anc' or 'aware' before setting a strength")
            rail.set_level(args.level, mode)
        mode, raw = rail.anc_state()
        db = rail.anc_gain_db() if mode in ("anc", "aware") else None
    text = {"anc": "Noise cancelling", "aware": "Stay-Aware", "off": "Off", None: "(no answer)"}[mode]
    if db is not None:
        from .device import db_to_level
        text += f", strength {round(db_to_level(db, mode))}%"
    print(f"Noise mode is now: {text}")
    return 0


def cmd_buttons(args) -> int:
    changes = {}
    for item in args.settings:
        if "=" not in item:
            raise SystemExit(f"write gesture=action, e.g. single=volume_down (got {item!r})")
        g, a = item.split("=", 1)
        if g not in BUTTON_GESTURES or a not in BUTTON_ACTIONS:
            raise SystemExit(f"gestures: {', '.join(BUTTON_GESTURES)}; actions: {', '.join(BUTTON_ACTIONS)}")
        changes[g] = a
    sess, _ = open_session(args)
    with sess:
        full = make_rail(sess).set_buttons(args.side, changes)
    print(f"{args.side} buttons written: " + ", ".join(f"{g}={a}" for g, a in full.items()))
    print("(The earbuds don't report their button map back, so try the taps to confirm.)")
    return 0


def cmd_learn_aware(args) -> int:
    """Read Stay-Aware's filter and type from the earbuds while they are in Stay-Aware, then check that
    switching to it with those values works."""
    print("Triple-tap an earbud until the voice prompt says Stay-Aware is on.")
    if sys.stdin.isatty():
        input("Press Enter when Stay-Aware is on...")
    sess, _ = open_session(args)
    with sess:
        rail = make_rail(sess)
        raw = rail.anc_raw()
        print(f"Noise mode data from the earbuds: {race.hexs(raw) if raw else '(no answer)'}")
        if not raw or len(raw) < 2 or raw[0] in (0, 1, 2, 3, 4):
            raise SystemExit("The earbuds don't report Stay-Aware right now (filter "
                             f"{raw[0] if raw else '?'}). Triple-tap to Stay-Aware and run this again.")
        filt, typ = raw[0], raw[1]
        print(f"Stay-Aware uses filter {filt}, type {typ}. Checking: switching off, then back to Stay-Aware...")
        rail.set_noise("off")
        time.sleep(1.0)
        rail.aware_filter, rail.aware_type = filt, typ
        rail.set_noise("aware")
        time.sleep(1.0)
        back = rail.anc_raw()
        print(f"Noise mode data now: {race.hexs(back) if back else '(no answer)'}")
    if back and back[0] == filt:
        cfg = read_toml(CONFIG_FILE)
        cfg.update({"aware_filter": filt, "aware_type": typ})
        write_toml(CONFIG_FILE, cfg, "# railanc: which earbuds to talk to (written by 'railanc setup')")
        print(f"It works. Saved to {CONFIG_FILE}; 'railanc noise aware' now uses these values.")
        return 0
    print("The earbuds accepted the command but did not report Stay-Aware afterwards.")
    return 1


def cmd_snapshot(args) -> int:
    """Read what the earbuds hold now (e.g. right after setting them up in the phone app) and save it as the profile."""
    sess, _ = open_session(args)
    with sess:
        st = make_rail(sess).status()
    prof: dict = {"eq": {}, "noise": {}, "buttons": {}}
    mode = st.eq.get("mode")
    if mode == "custom" and st.eq.get("gains"):
        prof["eq"] = {"mode": "custom", "gains": [round(g, 2) for g in st.eq["gains"]], "master": 0.0}
    elif mode in EQ_PRESETS:
        prof["eq"] = {"mode": mode}
    else:
        del prof["eq"]
    if st.anc_mode:
        prof["noise"]["mode"] = st.anc_mode
        if st.level is not None:
            prof["noise"]["level"] = st.level
    else:
        del prof["noise"]
    for side, entries in st.buttons.items():
        for g, a in button_names(entries).items():
            if a in BUTTON_ACTIONS and g in BUTTON_GESTURES:
                prof["buttons"][f"{side}_{g}"] = a
    if not prof["buttons"]:
        del prof["buttons"]
    out = Path(args.profile)
    write_toml(out, prof, "# railanc profile: your preferred Rail ANC settings ('railanc apply' sends them)\n"
                          f"# captured from the earbuds on {time.strftime('%Y-%m-%d %H:%M')}")
    print(out.read_text())
    print(f"Saved to {out}. Run 'railanc apply' any time to put these settings back.")
    return 0


def cmd_apply(args) -> int:
    prof = read_toml(Path(args.profile))
    if not prof:
        raise SystemExit(f"No profile at {args.profile}. Set the earbuds up in the phone app, connect them "
                         "to the laptop, and run 'railanc snapshot' (or copy spec/profiles/example.toml).")
    problems = profile.check(prof)
    if problems:
        raise SystemExit("The profile has problems:\n  " + "\n  ".join(problems))
    sess, _ = open_session(args)
    with sess:
        rail = make_rail(sess)
        report, buttons = profile.Report(), json.dumps(profile.buttons_by_side(prof), sort_keys=True)
        known = STATE_DIR / "buttons-on-both"  # the map last sent with both earbuds in use
        ok = profile.apply(rail, prof, STATE_DIR / "backups", force=getattr(args, "force", False), report=report,
                           buttons_known=known.exists() and known.read_text() == buttons)
        if report.alone or not ok:
            known.unlink(missing_ok=True)
        else:
            known.write_text(buttons)
        for bud in report.reset:
            pairing_note(f"THE {bud.upper()} EARBUD HAD GONE BACK TO FACTORY SETTINGS (put right: {'yes' if ok else 'no'}). "
                         "It has probably forgotten its pairings too")
        if report.alone:
            pairing_note(f"  one earbud in use: {report.side or 'which one is unknown'}")
        note_earbud_memory(rail, again=False)
    args.alone = report.alone
    if report.reset:
        print("An earbud had been reset, so it has probably forgotten its pairings too. To avoid repeated pairing requests, "
              "take both earbuds out and keep them connected for about 10 seconds.")
    print("Some settings were not applied (see above)." if not ok else "Done (one earbud in use)." if report.alone else "Done.")
    return 0 if ok else 1


def _connect_events(address: str, interval: float):
    """Yield once each time the earbuds connect. Listens to BlueZ's D-Bus signals through 'gdbus monitor'
    (part of glib2, always on Fedora); falls back to checking every few seconds if gdbus is missing."""
    def diary(line: str) -> None:
        for prop in ("Connected", "Paired", "Bonded", "Trusted"):
            m = re.search(rf"'{prop}': <(true|false)>", line)
            if m and dev in line:
                pairing_note(f"{prop} -> {m.group(1)}")
        if re.search(rf"{dev}'?, \[.*'org\.bluez\.Device1'", line) and "InterfacesRemoved" in line:
            pairing_note("THE EARBUDS WERE REMOVED FROM THIS COMPUTER'S LIST")
        elif "InterfacesAdded" in line and re.search(rf"{dev}'?, \{{'org\.freedesktop", line):
            pairing_note("the earbuds were added to this computer's list")

    dev = "dev_" + address.replace(":", "_")
    if is_connected(address):
        yield "already connected"
    while True:
        try:
            proc = subprocess.Popen(["gdbus", "monitor", "--system", "--dest", "org.bluez"],
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
        except FileNotFoundError:
            print("gdbus not found; checking the connection every few seconds instead", flush=True)
            was = is_connected(address)
            while True:
                time.sleep(interval)
                now = is_connected(address)
                if now != was:
                    yield "connected" if now else "disconnected"
                was = now
        for line in proc.stdout:
            diary(line)
            if dev in line and "'Connected': <false>" in line:
                yield "disconnected"
            if dev in line and "'Connected': <true>" in line:
                yield "connected"
        proc.wait()
        print("lost the Bluetooth event stream (Bluetooth restarted?); reconnecting in 5 s", flush=True)
        time.sleep(5)


# After an apply with one earbud in use: when (seconds) to look whether the second one is there too. The first time
# railanc keeps listening for a while, because the earbuds announce a join, but only on an open control channel; it
# isn't held longer than that, because nothing else can use it meanwhile.
SECOND_EARBUD_AFTER = (2, 60, 300, 900)
LISTEN_FOR = 30
JOIN_SETTLE = 5  # an earbud still refused its buttons 2 s after joining (2026-12-31)


def second_earbud_joined(args, listen: float, stop) -> bool:
    sess, _ = open_session(args)
    with sess:
        rail = make_rail(sess)
        return rail.read_partner() is not None or (listen > 0 and rail.partner_joins(listen, stop))


def cmd_watch(args) -> int:
    """Apply the profile every time the earbuds connect (run by the systemd user service)."""
    address, _ = resolve_target(args)
    if not Path(args.profile).exists():
        raise SystemExit(f"No profile at {args.profile}")
    print(f"railanc {__version__}: watching {address}; your profile is applied each time the earbuds connect.", flush=True)
    talking = threading.Lock()  # one conversation with the earbuds at a time
    gone = threading.Event()  # set when this connection ends, which stops its look-outs

    def look_out(gone: threading.Event) -> None:
        start = time.monotonic()
        for n, at in enumerate(SECOND_EARBUD_AFTER):
            if gone.wait(max(0.0, start + at - time.monotonic())):
                return
            try:
                with talking:
                    if gone.is_set() or not is_connected(address):
                        return
                    if second_earbud_joined(args, LISTEN_FOR if n == 0 else 0, gone.is_set):
                        pairing_note("the second earbud joined")
                        print(f"{time.strftime('%H:%M:%S')} the second earbud joined; applying", flush=True)
                        if gone.wait(JOIN_SETTLE):
                            return
                        if cmd_apply(args) == 0 and not args.alone:
                            return
            except (BtError, RailError, SystemExit, OSError) as e:
                print(f"  looking for the second earbud: {e}", flush=True)

    last = 0.0
    for why in _connect_events(address, args.interval):
        if why == "disconnected":
            gone.set()
            last = 0.0  # the next connect is a new one, however soon it comes
            continue
        if last and time.monotonic() - last < 20:  # one apply per connection, even if BlueZ repeats the signal
            continue
        gone.set()
        gone = threading.Event()
        pairing_note(f"earbuds {why}: this computer has: {bluez_state(address)}")
        print(f"{time.strftime('%H:%M:%S')} earbuds {why}; applying in {args.delay:g} s", flush=True)
        time.sleep(args.delay)  # let the audio link settle first
        args.alone = False
        for attempt in range(1, 4):
            if not is_connected(address):
                print("  earbuds disconnected again; skipping", flush=True)
                break
            try:
                with talking:
                    done = cmd_apply(args) == 0
                if done:
                    if args.alone:
                        threading.Thread(target=look_out, args=(gone,), daemon=True).start()
                    break
                print(f"  attempt {attempt} failed", flush=True)
            except (BtError, RailError, SystemExit, OSError) as e:
                print(f"  attempt {attempt} failed: {e}", flush=True)
            if attempt < 3:
                time.sleep(5)
        last = time.monotonic()
        sys.stdout.flush()
    return 0


def cmd_restore(args) -> int:
    backup = json.loads(Path(args.backup).read_text())
    sess, _ = open_session(args)
    with sess:
        rail = make_rail(sess)
        rail.restore_eq(backup)
        eq = rail.read_eq()
    print(f"Restored. Equalizer is now: {fmt_eq(eq)}")
    return 0


def cmd_raw(args) -> int:
    pkt = race.Packet.parse_hex(" ".join(args.frame))
    sess, _ = open_session(args)
    with sess:
        print(f"-> {pkt.describe()}")
        if pkt.type == race.TYPE_COMMAND:
            r = sess.request(pkt, timeout=args.timeout)
            print(f"<- {r.describe() if r else '(no response)'}")
        else:
            sess.send(pkt)
        for p in sess.drain(args.wait):
            print(f"<- {p.describe()}")
    return 0


def cmd_decode(args) -> int:
    frames = btsnoop.extract(args.file)
    if not frames:
        print("No RACE frames found in this capture.")
        return 1
    t0 = frames[0].time_us
    chans = sorted({f.channel for f in frames})
    print(f"{len(frames)} RACE frames on {', '.join(chans)}\n")
    for f in frames:
        arrow = "phone -> buds" if f.sent else "buds -> phone"
        print(f"{(f.time_us - t0) / 1e6:9.3f}s  {arrow}  {f.packet.describe()}")
    return 0


# ------------------------------------------------------------------ entry point

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="railanc", description="Control Skullcandy Rail ANC earbuds from Linux.")
    p.add_argument("--version", action="version", version=f"railanc {__version__}")
    p.add_argument("-a", "--address", help="earbuds' Bluetooth address (default: the paired 'Rail ANC')")
    p.add_argument("-c", "--channel", type=int, help="RFCOMM channel (default: found automatically)")
    p.add_argument("-v", "--verbose", action="store_true", help="print every frame sent and received")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("setup", help="find the earbuds and their control channel (run this first)").set_defaults(fn=cmd_setup)
    sub.add_parser("services", help="list the Bluetooth services the earbuds advertise").set_defaults(fn=cmd_services)
    sub.add_parser("status", help="show battery, noise mode, EQ and buttons (read-only)").set_defaults(fn=cmd_status)

    e = sub.add_parser("eq", help="pick an EQ preset or set a custom 5-band EQ")
    e.add_argument("mode", choices=[*EQ_PRESETS, "custom"])
    e.add_argument("gains", nargs="*", help="custom: 5 gains in dB (-12..12) for 60, 250, 1k, 4k, 12k Hz")
    e.add_argument("--master", type=float, default=0.0, help="custom: master gain in dB (default 0)")
    e.add_argument("--dry-run", action="store_true", help="custom: show what would be written, send nothing")
    e.add_argument("-y", "--yes", action="store_true", help="custom: do not ask for confirmation")
    e.set_defaults(fn=cmd_eq)

    n = sub.add_parser("noise", help="noise cancelling / Stay-Aware / off, and its strength")
    n.add_argument("mode", nargs="?", choices=["anc", "aware", "off"])
    n.add_argument("-l", "--level", type=int, help="strength 0-100 (like the app's slider; needs --experimental)")
    n.add_argument("--experimental", action="store_true", help="allow the not-yet-verified strength write")
    n.set_defaults(fn=cmd_noise)

    b = sub.add_parser("buttons", help="set what the touch gestures do on one earbud")
    b.add_argument("side", choices=list(BUTTON_SIDES))
    b.add_argument("settings", nargs="+", metavar="gesture=action",
                   help=f"gestures: {', '.join(BUTTON_GESTURES)}; actions: {', '.join(BUTTON_ACTIONS)}")
    b.set_defaults(fn=cmd_buttons)

    sub.add_parser("learn-aware", help="teach railanc how these earbuds switch to Stay-Aware").set_defaults(fn=cmd_learn_aware)

    s = sub.add_parser("snapshot", help="save the earbuds' current settings as your profile")
    s.add_argument("--profile", default=str(PROFILE_FILE))
    s.set_defaults(fn=cmd_snapshot)

    a = sub.add_parser("apply", help="send your saved profile to the earbuds")
    a.add_argument("--profile", default=str(PROFILE_FILE))
    a.add_argument("--force", action="store_true",
                   help="rewrite a custom EQ on both earbuds even if it looks right (use it if one earbud sounds different)")
    a.set_defaults(fn=cmd_apply)

    w = sub.add_parser("watch", help="apply the profile automatically whenever the earbuds connect")
    w.add_argument("--profile", default=str(PROFILE_FILE))
    w.add_argument("--interval", type=float, default=5.0, help="seconds between connection checks")
    w.add_argument("--delay", type=float, default=5.0, help="seconds to wait after connecting before applying")
    w.set_defaults(fn=cmd_watch)

    sub.add_parser("pairing", help="find out why the earbuds need pairing again: what each side remembers, and a report to share"
                   ).set_defaults(fn=cmd_pairing)

    m = sub.add_parser("memory", help="save everything in the earbuds' memory and report what changed since last time (only reads)")
    m.add_argument("--label", default="", help="a note to remember this one by, such as 'after a reset'")
    m.add_argument("--rescan", action="store_true", help="search for all entries again")
    m.set_defaults(fn=cmd_memory)

    r = sub.add_parser("restore", help="put back an EQ backup taken before a custom EQ write")
    r.add_argument("backup")
    r.set_defaults(fn=cmd_restore)

    x = sub.add_parser("raw", help="(expert) send one RACE frame in hex and print the answers")
    x.add_argument("frame", nargs="+")
    x.add_argument("--timeout", type=float, default=3.0)
    x.add_argument("--wait", type=float, default=1.0, help="seconds to keep listening for more answers")
    x.set_defaults(fn=cmd_raw)

    d = sub.add_parser("decode", help="list the RACE frames in an Android btsnoop_hci.log")
    d.add_argument("file")
    d.set_defaults(fn=cmd_decode)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args) or 0
    except (BtError, RailError) as e:
        print(f"error: {e}", file=sys.stderr)
        logs = STATE_DIR / "logs"
        if logs.exists():
            print(f"(a log of the conversation is in {logs})", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
