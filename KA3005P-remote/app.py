#!/usr/bin/env python3
"""Web interface for controlling a Korad KA3005P power supply.

The device uses serial commands without a line ending. This entrypoint
starts a small FastAPI server for local network control and monitoring.
"""
#
# Copyright (C) 2026  Fabsgb (https://github.com/Fabsgb, https://codeberg.org/Fabsgb)
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
from __future__ import annotations

from argparse import ArgumentParser
from collections import deque
from contextlib import asynccontextmanager
import ipaddress
import json
import math
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import serial
import uvicorn
from colorama import init
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict
from serial.tools import list_ports

from fabs_lib import log
from fabs_lib_common import log_event


HW_V = 30.0
HW_I = 5.0
CFG: dict = {}
SETTINGS_PATH = Path(__file__).with_name("config.json")
SAVED_SETTINGS: dict = {}
SETTINGS_LOCK = threading.Lock()
ACTIVE_SLOT = "default"
SLOTS: dict = {"default": {"name": "Default", "settings": {}}}
HARDWARE_SETTINGS = {"voltage", "current", "ovp_value", "ocp_value", "ovp", "ocp", "beep"}
CONFIG_MISSING = object()
# The serial syntax has no query for the OVP/OCP values, so remember the last value set here.
PROT: dict = {"ovp": None, "ocp": None}
# The sampler thread polls the supply (fast link); browsers only read this cache (slower link).
HIST: deque = deque()  # (unix time, volts, amps), pruned to --history-seconds
DATA: dict = {"state": None, "error": "Connecting to the power supply...", "actual_ms": None}
DATA_LOCK = threading.Lock()
STOP = threading.Event()


def validate_settings(settings: object, source: Path, vmax: float, imax: float) -> dict:
    if not isinstance(settings, dict):
        raise ValueError(f"Settings in {source} must be a JSON object")

    allowed = HARDWARE_SETTINGS | {"sample_ms"}
    unknown = settings.keys() - allowed
    if unknown:
        raise ValueError(f"Unknown settings in {source}: {', '.join(sorted(unknown))}")
    for key, hi, unit, decimals in (
        ("voltage", vmax, "V", 2),
        ("current", imax, "A", 3),
        ("ovp_value", HW_V, "V", 2),
        ("ocp_value", HW_I, "A", 3),
    ):
        if key in settings:
            value = settings[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{key} in {source} must be a number")
            value = round(value, decimals)
            if not math.isfinite(value) or not 0 <= value <= hi:
                raise ValueError(f"{key} in {source} must be between 0 and {hi:g} {unit}")
            settings[key] = value
    for key in ("ovp", "ocp", "beep"):
        if key in settings and not isinstance(settings[key], bool):
            raise ValueError(f"{key} in {source} must be true or false")
    if "sample_ms" in settings:
        value = settings["sample_ms"]
        if isinstance(value, bool) or not isinstance(value, int) or not 100 <= value <= 5000:
            raise ValueError(f"sample_ms in {source} must be an integer between 100 and 5000")
    return settings


def read_config(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return CONFIG_MISSING
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError(f"Cannot read settings file {path}: {e}") from e


def load_settings(path: Path, vmax: float, imax: float) -> dict:
    """Load and validate a legacy single-slot settings file."""
    data = read_config(path)
    if data is CONFIG_MISSING:
        return {}
    return validate_settings(data, path, vmax, imax)


def load_slots(path: Path, vmax: float, imax: float) -> tuple[str, dict]:
    """Load named profiles, migrating the original flat settings format."""
    data = read_config(path)
    if data is CONFIG_MISSING:
        return "default", {"default": {"name": "Default", "settings": {}}}
    if not isinstance(data, dict) or not {"active_slot", "slots"}.issubset(data):
        settings = validate_settings(data, path, vmax, imax)
        return "default", {"default": {"name": "Default", "settings": settings}}
    if set(data) != {"active_slot", "slots"}:
        raise ValueError(f"Unknown fields in settings file {path}")

    active = data["active_slot"]
    slots = data["slots"]
    if not isinstance(slots, dict) or not slots:
        raise ValueError(f"slots in {path} must be a non-empty object")
    if not isinstance(active, str) or active not in slots:
        raise ValueError(f"active_slot in {path} must refer to a saved slot")

    validated = {}
    names = set()
    for slot_id, slot in slots.items():
        if not isinstance(slot_id, str) or not slot_id or not isinstance(slot, dict):
            raise ValueError(f"Invalid slot entry in {path}")
        if set(slot) != {"name", "settings"}:
            raise ValueError(f"Invalid slot fields in {path}")
        name, settings = slot.get("name"), slot.get("settings")
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 40:
            raise ValueError(f"Slot names in {path} must be 1 to 40 characters")
        if name.strip().casefold() in names:
            raise ValueError(f"Slot names in {path} must be unique")
        names.add(name.strip().casefold())
        validated[slot_id] = {
            "name": name.strip(),
            "settings": validate_settings(settings, path, vmax, imax),
        }
    return active, validated


def write_slots(active: str, slots: dict) -> None:
    temporary = SETTINGS_PATH.with_name(SETTINGS_PATH.name + ".tmp")
    document = {"active_slot": active, "slots": slots}
    try:
        temporary.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
        temporary.replace(SETTINGS_PATH)
    except OSError as e:
        raise HTTPException(500, f"Could not save settings to {SETTINGS_PATH}: {e}") from e


def save_settings(**updates) -> None:
    """Persist successful settings changes atomically, reporting file errors to the client."""
    global SAVED_SETTINGS, SLOTS
    with SETTINGS_LOCK:
        updated = {**SAVED_SETTINGS, **updates}
        updated_slots = dict(SLOTS)
        updated_slots[ACTIVE_SLOT] = {
            **SLOTS[ACTIVE_SLOT],
            "settings": updated,
        }
        write_slots(ACTIVE_SLOT, updated_slots)
        SAVED_SETTINGS = updated
        SLOTS = updated_slots


def save_slots(active: str, slots: dict) -> None:
    global ACTIVE_SLOT, SAVED_SETTINGS, SLOTS
    with SETTINGS_LOCK:
        write_slots(active, slots)
        ACTIVE_SLOT = active
        SLOTS = slots
        SAVED_SETTINGS = dict(slots[active]["settings"])


def apply_settings(p: PSU, settings: dict, turn_off: bool = False) -> None:
    """Apply a saved profile to the supply, leaving its output disabled."""
    has_hardware_settings = bool(HARDWARE_SETTINGS.intersection(settings))
    if not has_hardware_settings and not turn_off:
        return

    p.io("OUT0")
    for key, command, fmt in (
        ("voltage", "VSET1:", ".2f"),
        ("current", "ISET1:", ".3f"),
        ("ovp_value", "OVP1:", ".2f"),
        ("ocp_value", "OCP1:", ".3f"),
    ):
        if key in settings:
            p.io(f"{command}{settings[key]:{fmt}}")
    for key in ("ovp", "ocp", "beep"):
        if key in settings:
            p.io(f"{key.upper()}{int(settings[key])}")
    if has_hardware_settings:
        PROT.update(ovp=settings.get("ovp_value"), ocp=settings.get("ocp_value"))


def restore_settings(p: PSU) -> None:
    """Reapply the active profile once at startup, leaving the output disabled."""
    with SETTINGS_LOCK:
        settings = dict(SAVED_SETTINGS)
    if not CFG["read_only"]:
        apply_settings(p, settings)


class Bad(Exception):
    """Unexpected response from the power supply."""


class PSU:
    """Serial connection; the device expects commands without a line ending."""

    def __init__(self, dev: str, baud: int, gap: float):
        self.gap, self.last, self.lock = gap, 0.0, threading.Lock()
        self.ser = serial.Serial(dev, baud, timeout=0.5, write_timeout=1)
        self.idn = self.io("*IDN?", 64).decode("ascii", "replace").strip("\x00\r\n ")

    def io(self, cmd: str, n: int = 0) -> bytes:
        with self.lock:
            wait = self.last + self.gap - time.monotonic()
            if wait > 0:
                time.sleep(wait)  # Some firmware misses commands without a short pause.
            self.ser.reset_input_buffer()
            self.ser.write(cmd.encode("ascii"))
            data = self.ser.read(n) if n else b""
            self.last = time.monotonic()
            return data


_psu = None
_psu_lock = threading.Lock()


def find_port() -> str | None:
    ports = list_ports.comports()
    for p in ports:
        if (p.vid, p.pid) == (0x0416, 0x5011):
            return p.device
    return ports[0].device if len(ports) == 1 else None


def psu() -> PSU:
    global _psu
    with _psu_lock:
        if _psu is None:
            dev = CFG["serial"] or find_port()
            if not dev:
                raise HTTPException(503, "Power supply not found (check USB or specify --serial)")
            try:
                _psu = PSU(dev, CFG["baud"], CFG["gap"])
            except (serial.SerialException, OSError) as e:
                raise HTTPException(503, f"Serial port unavailable: {e}")
        return _psu


def drop(p: PSU | None = None):
    """Close the connection; with p given, only if it is still the current one."""
    global _psu
    with _psu_lock:
        if _psu is None or (p is not None and _psu is not p):
            return
        try:
            _psu.ser.close()
        except Exception:
            pass
        _psu = None


def run(fn):
    p = psu()
    try:
        return fn(p)
    except (serial.SerialException, OSError) as e:
        drop(p)
        raise HTTPException(503, f"Connection lost: {e}")
    except Bad as e:
        raise HTTPException(502, str(e))


def num(b: bytes) -> float:
    try:
        return float(b.decode("ascii").strip("\x00\r\n "))
    except ValueError:
        raise Bad(f"Unexpected response: {b!r}")


def state(p: PSU) -> dict:
    vset, iset = num(p.io("VSET1?", 5)), num(p.io("ISET1?", 5))
    vout, iout = num(p.io("VOUT1?", 5)), num(p.io("IOUT1?", 5))
    raw = p.io("STATUS?", 1)
    if len(raw) != 1:
        raise Bad("No status response")
    s = raw[0]  # Status bits: 0 CV/CC, 4 Beep, 5 OCP, 6 Output, 7 OVP
    result = {
        "idn": p.idn, "vset": vset, "iset": iset, "vout": vout, "iout": iout,
        "power": round(vout * iout, 3), "output": bool(s & 64),
        "mode": "CV" if s & 1 else "CC",
        "ocp": bool(s & 32), "ovp": bool(s & 128), "beep": bool(s & 16), "raw": s,
        "ovp_value": PROT["ovp"], "ocp_value": PROT["ocp"],
        "limits": {"vmax": CFG["vmax"], "imax": CFG["imax"], "hw_v": HW_V, "hw_i": HW_I},
        "read_only": CFG["read_only"],
        "sample_ms": CFG["sample_ms"], "history_s": CFG["history_s"],
    }
    with DATA_LOCK:
        DATA["state"], DATA["error"] = dict(result), None
    record(vout, iout)
    return result


def is_ip(h: str) -> bool:
    try:
        ipaddress.ip_address(h)
        return True
    except ValueError:
        return False


def record(v: float, i: float) -> None:
    """Append one sample to the history and track the real sampling interval."""
    now = round(time.time(), 3)
    with DATA_LOCK:
        if HIST:
            dt = min((now - HIST[-1][0]) * 1000, 5000)
            old = DATA["actual_ms"]
            DATA["actual_ms"] = dt if old is None else 0.8 * old + 0.2 * dt
        HIST.append((now, v, i))
        cutoff = now - CFG["history_s"]
        while HIST and HIST[0][0] < cutoff:
            HIST.popleft()


def fast_sample(p: PSU) -> None:
    """Read only voltage and current (2 commands) and update the cached state."""
    v, i = num(p.io("VOUT1?", 5)), num(p.io("IOUT1?", 5))
    with DATA_LOCK:
        st = DATA["state"]
        if st is not None:
            DATA["state"] = {**st, "vout": v, "iout": i, "power": round(v * i, 3)}
        DATA["error"] = None
    record(v, i)


def sampler() -> None:
    """Background loop: fast V/I samples, full status refresh every --status-ms."""
    last_full = 0.0
    ok = None
    restored = False
    while not STOP.is_set():
        t0 = time.monotonic()
        p = None
        try:
            p = psu()
            if not restored:
                restore_settings(p)
                restored = True
            if t0 - last_full >= CFG["status_s"]:
                state(p)
                last_full = t0
            else:
                fast_sample(p)
            if ok is not True:
                log_event("Power supply sampling active", level="INFO")
            ok = True
        except Exception as e:  # HTTPException from psu(), serial errors, Bad
            msg = e.detail if isinstance(e, HTTPException) else str(e)
            if isinstance(e, (serial.SerialException, OSError)):
                drop(p)
            with DATA_LOCK:
                DATA["error"] = msg
            if ok is not False:
                log_event(f"Sampler: {msg}", level="WARNING")
            ok, last_full = False, 0.0
            STOP.wait(1.0)
            continue
        STOP.wait(max(0.0, CFG["sample_ms"] / 1000 - (time.monotonic() - t0)))


@asynccontextmanager
async def lifespan(_app):
    worker = threading.Thread(target=sampler, name="sampler", daemon=True)
    worker.start()
    yield
    STOP.set()
    worker.join(timeout=2)


app = FastAPI(
    title="KA3005P Remote",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


@app.middleware("http")
async def guard(request: Request, call_next):
    def deny(msg):
        return JSONResponse({"detail": msg}, status_code=403)

    if not CFG["allow_any"]:
        try:
            ip = ipaddress.ip_address(request.client.host)
        except (ValueError, AttributeError):
            return deny("Access denied")
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not any(ip in n for n in CFG["nets"]):
            return deny("IP address not allowed")
        # DNS-rebinding protection: allow IP literals, localhost, or --allow-host
        host = urlsplit("//" + request.headers.get("host", "")).hostname or ""
        if not (is_ip(host) or host == "localhost" or host in CFG["hosts"]):
            return deny("Host header not allowed")
    # Require JSON for POST requests so cross-site forms cannot use simple requests.
    if request.method == "POST" and not request.headers.get("content-type", "").startswith("application/json"):
        return deny("JSON required")
    return await call_next(request)


def writable():
    if CFG["read_only"]:
        raise HTTPException(403, "Read-only mode is active (--read-only)")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SetBody(Strict):
    voltage: float | None = None
    current: float | None = None


class OutBody(Strict):
    on: bool


class FlagBody(Strict):
    ovp: bool | None = None
    ocp: bool | None = None
    beep: bool | None = None


class ProtBody(Strict):
    ovp_value: float | None = None
    ocp_value: float | None = None


def checked(name: str, v: float, hi: float, unit: str, nd: int) -> float:
    v = round(v, nd) if math.isfinite(v) else v
    if not math.isfinite(v) or not 0 <= v <= hi:
        raise HTTPException(422, f"{name}: allowed range is 0 to {hi:g} {unit}")
    return v


@app.get("/")
def index():
    return FileResponse(Path(__file__).with_name("index.html"))


@app.get("/api/state")
def get_state():
    with DATA_LOCK:
        st, err = DATA["state"], DATA["error"]
    if st is None or err:
        raise HTTPException(503, err or "No data yet")
    return {**st, "sample_ms": CFG["sample_ms"], "history_s": CFG["history_s"]}


@app.get("/api/history")
def get_history(since: float = 0.0):
    """Samples newer than `since` (unix time of the last sample the browser already has)."""
    out = []
    with DATA_LOCK:
        for t, v, i in reversed(HIST):
            if t <= since:
                break
            out.append([t, v, i])
        actual = DATA["actual_ms"]
    out.reverse()
    return {"points": out, "sample_ms": CFG["sample_ms"], "actual_ms": actual,
            "history_s": CFG["history_s"]}


class SettingsBody(Strict):
    sample_ms: int | None = None


class SlotBody(Strict):
    action: str
    slot_id: str | None = None
    name: str | None = None


def slots_response() -> dict:
    with SETTINGS_LOCK:
        return {
            "active_slot": ACTIVE_SLOT,
            "slots": [
                {"id": slot_id, "name": slot["name"]}
                for slot_id, slot in SLOTS.items()
            ],
        }


def checked_slot_name(name: str | None) -> str:
    if name is None or not name.strip() or len(name.strip()) > 40:
        raise HTTPException(422, "Slot names must be 1 to 40 characters")
    return name.strip()


@app.get("/api/slots")
def get_slots():
    return slots_response()


@app.post("/api/slots")
def manage_slots(b: SlotBody):
    if b.action not in {"create", "rename", "switch", "save", "delete"}:
        raise HTTPException(422, "action must be create, rename, switch, save, or delete")

    if b.action == "save":
        with DATA_LOCK:
            current = DATA["state"]
            error = DATA["error"]
        if current is None or error:
            raise HTTPException(503, "No supply settings are available to save")
        updates = {
            "voltage": current["vset"],
            "current": current["iset"],
            "ovp": current["ovp"],
            "ocp": current["ocp"],
            "beep": current["beep"],
            "sample_ms": CFG["sample_ms"],
        }
        if PROT["ovp"] is not None:
            updates["ovp_value"] = PROT["ovp"]
        if PROT["ocp"] is not None:
            updates["ocp_value"] = PROT["ocp"]
        save_settings(**updates)
        return slots_response()

    with SETTINGS_LOCK:
        slots = {
            slot_id: {**slot, "settings": dict(slot["settings"])}
            for slot_id, slot in SLOTS.items()
        }
        active = ACTIVE_SLOT

    if b.action == "create":
        name = checked_slot_name(b.name)
        if any(slot["name"].casefold() == name.casefold() for slot in slots.values()):
            raise HTTPException(409, "A slot with that name already exists")
        slot_id = uuid.uuid4().hex
        slots[slot_id] = {"name": name, "settings": dict(SAVED_SETTINGS)}
        save_slots(slot_id, slots)
        return slots_response()

    if b.slot_id is None or b.slot_id not in slots:
        raise HTTPException(404, "Save slot not found")

    if b.action == "rename":
        name = checked_slot_name(b.name)
        if any(
            slot_id != b.slot_id and slot["name"].casefold() == name.casefold()
            for slot_id, slot in slots.items()
        ):
            raise HTTPException(409, "A slot with that name already exists")
        slots[b.slot_id]["name"] = name
        save_slots(active, slots)
        return slots_response()

    if b.action == "delete":
        if len(slots) == 1:
            raise HTTPException(409, "At least one save slot must remain")
        del slots[b.slot_id]
        if b.slot_id != active:
            save_slots(active, slots)
            return slots_response()

        writable()
        fallback = next(iter(slots))
        settings = dict(slots[fallback]["settings"])

        def apply_fallback(p):
            apply_settings(p, settings, turn_off=True)
            return state(p)

        result = run(apply_fallback)
        sample_ms = settings.get("sample_ms", 250)
        save_slots(fallback, slots)
        CFG["sample_ms"] = sample_ms
        result["sample_ms"] = sample_ms
        return {**slots_response(), "state": result}

    writable()
    if b.slot_id == active:
        return slots_response()
    settings = dict(slots[b.slot_id]["settings"])

    def apply(p):
        apply_settings(p, settings, turn_off=True)
        return state(p)

    result = run(apply)
    sample_ms = settings.get("sample_ms", 250)
    slots[b.slot_id]["settings"] = settings
    save_slots(b.slot_id, slots)
    CFG["sample_ms"] = sample_ms
    result["sample_ms"] = sample_ms
    return {**slots_response(), "state": result}


@app.post("/api/settings")
def set_settings(b: SettingsBody):
    # Only changes how often the Pi polls the supply; nothing is written to the supply.
    if b.sample_ms is None:
        raise HTTPException(422, "Nothing to set")
    if not 100 <= b.sample_ms <= 5000:
        raise HTTPException(422, "sample_ms: allowed range is 100 to 5000")
    save_settings(sample_ms=b.sample_ms)
    CFG["sample_ms"] = b.sample_ms
    return {"sample_ms": CFG["sample_ms"]}


@app.post("/api/set", dependencies=[Depends(writable)])
def set_values(b: SetBody):
    cmds = []
    if b.voltage is not None:
        cmds.append(f"VSET1:{checked('Voltage', b.voltage, CFG['vmax'], 'V', 2):05.2f}")
    if b.current is not None:
        cmds.append(f"ISET1:{checked('Current', b.current, CFG['imax'], 'A', 3):.3f}")
    if not cmds:
        raise HTTPException(422, "No valid value provided")

    def go(p):
        for c in cmds:
            p.io(c)
        return state(p)

    result = run(go)
    updates = {}
    if b.voltage is not None:
        updates["voltage"] = checked("Voltage", b.voltage, CFG["vmax"], "V", 2)
    if b.current is not None:
        updates["current"] = checked("Current", b.current, CFG["imax"], "A", 3)
    save_settings(**updates)
    return result


@app.post("/api/output", dependencies=[Depends(writable)])
def set_output(b: OutBody):
    def go(p):
        p.io("OUT1" if b.on else "OUT0")
        return state(p)

    return run(go)


@app.post("/api/flags", dependencies=[Depends(writable)])
def set_flags(b: FlagBody):
    cmds = [f"{k.upper()}{int(v)}" for k, v in b.model_dump().items() if v is not None]
    if not cmds:
        raise HTTPException(422, "Nothing to set")

    def go(p):
        for c in cmds:
            p.io(c)
        return state(p)

    result = run(go)
    save_settings(**{key: value for key, value in b.model_dump().items() if value is not None})
    return result


@app.post("/api/protection", dependencies=[Depends(writable)])
def set_protection(b: ProtBody):
    # Manual: OVP1:1.23 (2 decimals), OCP1:1.234 (3 decimals). Limited to the hardware range.
    cmds = []
    if b.ovp_value is not None:
        v = checked("OVP voltage", b.ovp_value, HW_V, "V", 2)
        cmds.append((f"OVP1:{v:.2f}", "ovp", v))
    if b.ocp_value is not None:
        i = checked("OCP current", b.ocp_value, HW_I, "A", 3)
        cmds.append((f"OCP1:{i:.3f}", "ocp", i))
    if not cmds:
        raise HTTPException(422, "No valid value provided")

    def go(p):
        for cmd, key, val in cmds:
            p.io(cmd)
            PROT[key] = val
        return state(p)

    result = run(go)
    save_settings(**{key: value for _, key, value in cmds})
    return result


def main():
    global ACTIVE_SLOT, SAVED_SETTINGS, SETTINGS_PATH, SLOTS
    init(autoreset=True)
    a = ArgumentParser(
        description="Web control for a Korad KA3005P bench power supply.",
    )
    a.add_argument("--serial", help="Serial port (default: automatic; for example /dev/ttyACM0 or COM3)")
    a.add_argument("--baud", type=int, default=9600)
    a.add_argument("--gap", type=float, default=0.06, help="Pause between commands in seconds")
    a.add_argument("--bind", default="0.0.0.0", help="Address on which the web server listens")
    a.add_argument("--http-port", type=int, default=8000)
    a.add_argument("--allow", default="192.168.178.0/24,127.0.0.1,::1",
                   help="Allowed client networks, comma-separated (host bits are ignored)")
    a.add_argument("--allow-any", action="store_true", help="Disable the IP restriction completely")
    a.add_argument("--allow-host", action="append", default=[], help="Additional hostname for the Host header")
    a.add_argument("--max-voltage", type=float, default=HW_V, help="Software-Limit in V (max. 30)")
    a.add_argument("--max-current", type=float, default=HW_I, help="Software-Limit in A (max. 5)")
    a.add_argument("--read-only", action="store_true", help="Display status only; disable writes")
    a.add_argument("--config", type=Path, default=Path(__file__).with_name("config.json"),
                   help="Settings file (default: config.json beside this script)")
    a.add_argument("--sample-ms", type=int,
                   help="Pi to supply polling interval in ms (100-5000); the serial link limits the real rate")
    a.add_argument("--status-ms", type=int, default=1000,
                   help="Interval for reading setpoints and status in ms (250-10000)")
    a.add_argument("--history-seconds", type=int, default=300,
                   help="History kept on the Pi in seconds (15-3600)")
    o = a.parse_args()

    if not 0 < o.max_voltage <= HW_V or not 0 < o.max_current <= HW_I:
        a.error(f"--max-voltage must be in (0, {HW_V:g}] and --max-current in (0, {HW_I:g}]")
    if not 250 <= o.status_ms <= 10000:
        a.error("--status-ms must be between 250 and 10000")
    if not 15 <= o.history_seconds <= 3600:
        a.error("--history-seconds must be between 15 and 3600")
    try:
        nets = [ipaddress.ip_network(x.strip(), strict=False) for x in o.allow.split(",") if x.strip()]
    except ValueError as e:
        a.error(f"--allow: {e}")

    try:
        active_slot, slots = load_slots(o.config, o.max_voltage, o.max_current)
    except ValueError as e:
        a.error(str(e))
    settings = slots[active_slot]["settings"]
    sample_ms = o.sample_ms if o.sample_ms is not None else settings.get("sample_ms", 250)
    if not 100 <= sample_ms <= 5000:
        a.error("--sample-ms must be between 100 and 5000")

    SETTINGS_PATH = o.config
    ACTIVE_SLOT, SLOTS = active_slot, slots
    SAVED_SETTINGS = dict(settings)
    PROT.update(ovp=settings.get("ovp_value"), ocp=settings.get("ocp_value"))
    CFG.update(serial=o.serial, baud=o.baud, gap=o.gap, allow_any=o.allow_any, nets=nets,
               hosts=set(o.allow_host), vmax=o.max_voltage, imax=o.max_current, read_only=o.read_only,
               sample_ms=sample_ms, status_s=o.status_ms / 1000, history_s=o.history_seconds)
    if o.allow_any:
        log_event(
            "WARNING: --allow-any allows every reachable network client to control the supply.",
            level="WARNING",
        )
    else:
        log_event(
            f"Allowed networks: {', '.join(map(str, nets))}",
            level="INFO",
        )
    uvicorn.run(app, host=o.bind, port=o.http_port, proxy_headers=False, log_level="info")


if __name__ == "__main__":
    main()
