#!/usr/bin/env python3
"""GPU health of the Windows lab PC, read-only (#100, #102): TDR settings, GPU resets, dumps on C:, bugchecks.

  python tools/gpu_health.py doctor                 tab-separated "STATUS<TAB>name<TAB>message" lines for tools/doctor.sh
                                                    (gpu-tdr, gpu-resets, bugcheck); never FAIL
  python tools/gpu_health.py report [--hours 48] [--json]
                                                    everything it found in the window: TdrDelay/TdrDdiDelay, each GPU
                                                    reset (LiveKernelEvent, TDR), each bugcheck with its parameters,
                                                    dump file, bucket, and the size of C:\\Windows\\LiveKernelReports

What it reads, never writes or deletes (no admin needed):
  registry   HKLM\\SYSTEM\\CurrentControlSet\\Control\\GraphicsDrivers  TdrDelay, TdrDdiDelay (unset = Windows' 2 s / 5 s)
  System     Display 4101 and nvlddmkm 153 (the driver was reset: TDR), Microsoft-Windows-WER-SystemErrorReporting
             1001 (a bugcheck: code, parameters, minidump), Microsoft-Windows-Kernel-Power 41 (an unclean restart)
  Application  Windows Error Reporting 1001: EventName LiveKernelEvent (P1 = code, 141 = a GPU engine timed out and
             was reset) and BlueScreen (Bucket, joined to the bugcheck by its report id)
  files      the size of C:\\Windows\\LiveKernelReports (not readable without admin: said so); bucket names from the
             text output of `cdb -z <dump> -c "!analyze -v; q"` saved in FILM_BUGCHECK_DIR (default
             <main checkout>/out/_crash/*.txt, docs/RUNBOOK.md "Máy BSOD khi chạy model mới")
  cuda_envs.json  next to the GPU lock (tools/cuda_check.py): a bugcheck within 24 h after a new CUDA env was first
             seen names that env
Event 6008's time is the last heartbeat before the crash, not the crash time: the bugcheck times here come from the
WER 1001 events written at the next boot (the crash itself is shortly before the reboot of Kernel-Power 41).

On a host that is not Windows (cloud, WSL) `doctor` prints one INFO gpu-health line and nothing is queried.
Env: FILM_GPU_HEALTH_FIXTURE=<json> replaces the registry, the event logs and the folder size (tests only):
{"windows": true, "now": "<ISO>", "tdr": {"TdrDelay": 60, "TdrDdiDelay": 60} | null, "events": {"System": "<xml>",
"Application": "<xml>"}, "lkr_bytes": N | "denied", "bugcheck_dir": DIR, "cuda_envs": PATH}. FILM_BUGCHECK_DIR.
Exit codes: 0 (also with warnings), 2 bad arguments.
"""
import argparse
import datetime
import importlib.util
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
GD_KEY = r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers"
LKR = r"C:\Windows\LiveKernelReports"
LKR_WARN = 5 * 2**30            # bytes of GPU reset dumps on C: before doctor warns
NS = "{http://schemas.microsoft.com/win/2004/08/events/event}"
TDR_SOURCES = (("Display", 4101), ("nvlddmkm", 153))
BUGCHECK_PROVIDER = "Microsoft-Windows-WER-SystemErrorReporting"
WER = "Windows Error Reporting"
RB_TDR = "docs/RUNBOOK.md: GPU reset / TDR"
RB_BSOD = "docs/RUNBOOK.md: Máy BSOD khi chạy model mới"
BUGCHECK_NAMES = {0x133: "DPC_WATCHDOG_VIOLATION", 0x20001: "HYPERVISOR_ERROR", 0x116: "VIDEO_TDR_FAILURE",
                  0x117: "VIDEO_TDR_TIMEOUT_DETECTED", 0x141: "VIDEO_ENGINE_TIMEOUT_DETECTED",
                  0x119: "VIDEO_SCHEDULER_INTERNAL_ERROR", 0x124: "WHEA_UNCORRECTABLE_ERROR",
                  0x1A: "MEMORY_MANAGEMENT", 0xD1: "DRIVER_IRQL_NOT_LESS_OR_EQUAL", 0x50: "PAGE_FAULT_IN_NONPAGED_AREA"}
_fixture = None


def fixture():
    """The FILM_GPU_HEALTH_FIXTURE dict, or None (read once)."""
    global _fixture
    path = (os.environ.get("FILM_GPU_HEALTH_FIXTURE") or "").strip()
    if not path:
        return None
    if _fixture is None or _fixture[0] != path:
        with open(path, encoding="utf-8") as f:
            _fixture = (path, json.load(f))
    return _fixture[1]


def is_windows():
    fx = fixture()
    return bool(fx.get("windows", True)) if fx is not None else os.name == "nt"


def now_ts():
    fx = fixture()
    if fx and fx.get("now"):
        return iso_ts(fx["now"])
    return datetime.datetime.now(datetime.timezone.utc).timestamp()


def iso_ts(text):
    """'2026-11-27T12:07:08.8751209Z' -> epoch seconds (7-digit fractions allowed), None when unreadable."""
    s = str(text or "").strip().replace("Z", "+00:00")
    s = re.sub(r"(\.\d{6})\d+", r"\1", s)
    try:
        d = datetime.datetime.fromisoformat(s)
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=datetime.timezone.utc)
    return d.timestamp()


def local(ts):
    """Epoch seconds -> 'YYYY-MM-DD HH:MM' in this machine's local time."""
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts is not None else "?"


# --- readers (fixture or the real host, read-only) ---------------------------------------------------------------------
def tdr_values():
    """{"TdrDelay": s|None, "TdrDdiDelay": s|None}, or None when the key cannot be read."""
    fx = fixture()
    if fx is not None:
        t = fx.get("tdr", {})
        return None if t is None else {"TdrDelay": t.get("TdrDelay"), "TdrDdiDelay": t.get("TdrDdiDelay")}
    try:
        import winreg
    except ImportError:
        return None
    out = {}
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, GD_KEY, 0, winreg.KEY_READ) as k:
            for name in ("TdrDelay", "TdrDdiDelay"):
                try:
                    out[name] = int(winreg.QueryValueEx(k, name)[0])
                except (OSError, ValueError, TypeError):
                    out[name] = None
    except OSError:
        return None
    return out


def query_events(log, xpath, n=200):
    """Raw XML of the newest n events of `log` matching the XPath (wevtutil qe, read-only), '' when not available.
    With a fixture: the fixture's whole XML for that log (the parsers filter by provider and id themselves)."""
    fx = fixture()
    if fx is not None:
        return (fx.get("events") or {}).get(log, "")
    if os.name != "nt":
        return ""
    try:
        r = subprocess.run(["wevtutil", "qe", log, "/q:" + xpath, "/f:xml", f"/c:{int(n)}", "/rd:true"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout if r.returncode == 0 else ""


def parse_events(xml):
    """wevtutil XML (concatenated <Event> elements) -> [{"provider", "id", "time" (epoch s), "data": {Name: text},
    "values": [text of unnamed Data]}]."""
    out = []
    if not xml or "<Event" not in xml or "<!DOCTYPE" in xml or "<!ENTITY" in xml:     # event XML never has these
        return out
    try:
        root = ET.fromstring(f"<Events>{xml}</Events>")
    except ET.ParseError:
        return out
    for ev in root:
        if not ev.tag.endswith("Event"):
            continue
        sysn = ev.find(f"{NS}System")
        if sysn is None:
            continue
        prov = sysn.find(f"{NS}Provider")
        eid = sysn.find(f"{NS}EventID")
        tc = sysn.find(f"{NS}TimeCreated")
        data, values = {}, []
        ed = ev.find(f"{NS}EventData")
        for d in (list(ed) if ed is not None else []):
            if not d.tag.endswith("Data"):
                continue
            if d.get("Name"):
                data[d.get("Name")] = (d.text or "").strip()
            else:
                values.append((d.text or "").strip())
        try:
            num = int((eid.text or "").strip()) if eid is not None else None
        except ValueError:
            num = None
        out.append({"provider": prov.get("Name") if prov is not None else None, "id": num,
                    "time": iso_ts(tc.get("SystemTime")) if tc is not None else None, "data": data, "values": values})
    return out


def _since(events, since):
    return [e for e in events if e.get("time") is not None and e["time"] >= since]


def tdr_events(since):
    """Driver resets from the System log since `since`: [{"kind": "tdr", "source", "code", "time"}]."""
    xp = "*[System[(Provider[@Name='Display'] and EventID=4101) or (Provider[@Name='nvlddmkm'] and EventID=153)]]"
    out = []
    for e in _since(parse_events(query_events("System", xp)), since):
        if (e["provider"], e["id"]) in TDR_SOURCES:
            out.append({"kind": "tdr", "source": e["provider"], "code": e["id"], "time": e["time"]})
    return out


DUMP_TIME = re.compile(r"-(\d{8})-(\d{4})\.dmp$", re.I)


def dump_time(path):
    """WATCHDOG-20261130-0404.dmp -> epoch seconds of that local time (when the reset happened), else None."""
    m = DUMP_TIME.search(str(path or ""))
    if not m:
        return None
    try:
        return datetime.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M").timestamp()
    except ValueError:
        return None


def live_kernel_events(since):
    """GPU resets reported as LiveKernelEvents (Application, WER 1001) since `since`: [{"kind": "reset", "code": "141",
    "time", "reported", "dump"}]. WER reports the same dump again and again while it sits in its queue (hours or months
    later), so events are counted once per dump, at the time in the dump's name (the reset itself)."""
    xp = (f"*[System[Provider[@Name='{WER}'] and EventID=1001] and "
          "EventData[Data[@Name='EventName']='LiveKernelEvent']]")
    out, seen = [], set()
    for e in parse_events(query_events("Application", xp, 500)):
        if e["provider"] != WER or e["id"] != 1001 or e["data"].get("EventName") != "LiveKernelEvent":
            continue
        files = [l.strip().replace("\\\\?\\", "") for l in e["data"].get("AttachedFiles", "").splitlines() if l.strip()]
        dump = next((f for f in files if f.lower().endswith(".dmp")), None)
        key = (dump or "").lower() or (e["time"], e["data"].get("P1"))
        if key in seen:
            continue
        seen.add(key)
        t = dump_time(dump) or e["time"]
        if t is not None and t >= since:
            out.append({"kind": "reset", "code": e["data"].get("P1") or "?", "time": t, "reported": e["time"],
                        "dump": dump})
    return out


RESET_GAP = 120.0               # seconds: a driver event and a LiveKernelEvent this close are one reset


def count_resets(events):
    """How many resets: events (LiveKernelEvent dumps, driver TDR events) closer than RESET_GAP count once."""
    n, last = 0, None
    for t in sorted(e["time"] for e in events if e.get("time") is not None):
        if last is None or t - last > RESET_GAP:
            n += 1
        last = t
    return n


def _bluescreen_buckets():
    xp = f"*[System[Provider[@Name='{WER}'] and EventID=1001] and EventData[Data[@Name='EventName']='BlueScreen']]"
    out = {}
    for e in parse_events(query_events("Application", xp)):
        if e["provider"] == WER and e["id"] == 1001 and e["data"].get("EventName") == "BlueScreen":
            rid = e["data"].get("ReportId")
            if rid and e["data"].get("Bucket"):
                out[rid.lower()] = e["data"]["Bucket"]
    return out


def bugcheck_dir():
    fx = fixture()
    if fx is not None and fx.get("bugcheck_dir"):
        return fx["bugcheck_dir"]
    env = (os.environ.get("FILM_BUGCHECK_DIR") or "").strip()
    if env:
        return env
    gr = _load("gpu_run")
    return os.path.join(gr.main_checkout() if gr else REPO, "out", "_crash")


def cdb_buckets(folder=None):
    """{dump file base name (lower case): {"bucket", "module", "code"}} from saved `cdb -z ... !analyze -v` texts."""
    folder = folder or bugcheck_dir()
    out = {}
    try:
        names = sorted(n for n in os.listdir(folder) if n.lower().endswith(".txt"))
    except OSError:
        return out
    for n in names:
        try:
            with open(os.path.join(folder, n), encoding="utf-8", errors="replace") as f:
                text = f.read(4 << 20)
        except OSError:
            continue
        rec = parse_cdb(text)
        if not rec.get("bucket"):
            continue
        stem = os.path.splitext(n)[0].lower()                    # 112726-14578-01.dmp.txt or 112726-14578-01.txt
        keys = {stem[:-4] if stem.endswith(".dmp") else stem}
        if rec.get("dump"):
            keys.add(os.path.splitext(os.path.basename(rec["dump"].replace("\\", "/")))[0].lower())
        for k in keys:
            out[k] = rec
    return out


def parse_cdb(text):
    """The useful fields of `!analyze -v` output: bucket (FAILURE_BUCKET_ID), module, code, the dump file."""
    def field(name):
        m = re.search(rf"^{name}:\s*(.+?)\s*$", text, re.M)
        return m.group(1) if m else None
    dump = re.search(r"Loading Dump File \[([^\]]+)\]", text)
    return {"bucket": field("FAILURE_BUCKET_ID"), "module": field("MODULE_NAME") or field("IMAGE_NAME"),
            "code": field("BUGCHECK_CODE"), "dump": dump.group(1) if dump else None}


def bugchecks(since):
    """Bugchecks (System, WER-SystemErrorReporting 1001) since `since`: [{"kind": "bugcheck", "code": "0x133",
    "name", "params", "time", "dump", "report", "bucket", "module"}], newest first."""
    xp = f"*[System[Provider[@Name='{BUGCHECK_PROVIDER}'] and EventID=1001]]"
    blue, cdb = _bluescreen_buckets(), cdb_buckets()
    out = []
    for e in _since(parse_events(query_events("System", xp)), since):
        if e["provider"] != BUGCHECK_PROVIDER or e["id"] != 1001:
            continue
        p1 = e["data"].get("param1") or (e["values"][0] if e["values"] else "")
        m = re.match(r"\s*(0x[0-9a-fA-F]+)\s*\(([^)]*)\)", p1)
        code = int(m.group(1), 16) if m else None
        params = [x.strip() for x in m.group(2).split(",")] if m else []
        dump = e["data"].get("param2") or (e["values"][1] if len(e["values"]) > 1 else None)
        report = (e["data"].get("param3") or (e["values"][2] if len(e["values"]) > 2 else "") or "").lower()
        stem = os.path.splitext(os.path.basename((dump or "").replace("\\", "/")))[0].lower()
        c = cdb.get(stem) or {}
        out.append({"kind": "bugcheck", "code": f"0x{code:X}" if code is not None else p1[:20],
                    "name": BUGCHECK_NAMES.get(code, ""), "params": params, "time": e["time"], "dump": dump,
                    "report": report or None, "bucket": c.get("bucket") or blue.get(report), "module": c.get("module"),
                    "bucket_from": "cdb" if c.get("bucket") else ("WER" if blue.get(report) else None)})
    out.sort(key=lambda b: -(b["time"] or 0))
    return out


def lkr_size():
    """(bytes, None) of C:\\Windows\\LiveKernelReports, or (None, why)."""
    fx = fixture()
    if fx is not None:
        v = fx.get("lkr_bytes")
        if v == "denied":
            return None, "not readable without admin"
        return (int(v), None) if v is not None else (None, "not found")
    if os.name != "nt":
        return None, "not Windows"
    if not os.path.isdir(LKR):
        return None, "not found"
    total, denied = 0, False

    def onerror(e):
        nonlocal denied
        denied = denied or isinstance(e, PermissionError)
    for root, _dirs, files in os.walk(LKR, onerror=onerror):
        for n in files:
            try:
                total += os.path.getsize(os.path.join(root, n))
            except PermissionError:
                denied = True
            except OSError:
                pass
    if denied and not total:
        return None, "not readable without admin"
    return total, ("partly readable without admin" if denied else None)


def _load(name):
    path = os.path.join(HERE, name + ".py")
    if not os.path.isfile(path):
        return None
    try:
        sp = importlib.util.spec_from_file_location("film_gpu_health_" + name, path)
        mod = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(mod)
        return mod
    except Exception:                       # noqa: BLE001  (diagnostics only)
        return None


def cuda_envs():
    """{fingerprint: {"python", "first_seen", ...}} from cuda_envs.json next to the GPU lock (tools/cuda_check.py)."""
    fx = fixture()
    if fx is not None:
        path = fx.get("cuda_envs")
    else:
        gr = _load("gpu_run")
        path = os.path.join(os.path.dirname(gr.lock_path()), "cuda_envs.json") if gr else None
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def new_env_before(ts, window=86400):
    """The CUDA env first seen within `window` seconds before ts: (python, first_seen) or None."""
    best = None
    for rec in cuda_envs().values():
        if not isinstance(rec, dict):
            continue
        t = iso_ts(rec.get("first_seen"))
        if t is not None and 0 <= ts - t <= window and (best is None or t > best[1]):
            best = (rec.get("python") or "?", t)
    return best


def events_since(since):
    """GPU resets, TDRs and bugchecks since `since` (epoch s), oldest first; [] off Windows. Used by comfy.py to explain
    a lost server ("server-down (GPU reset 141 at 10:49)")."""
    if not is_windows():
        return []
    evs = live_kernel_events(since) + tdr_events(since) + bugchecks(since)
    return sorted(({**e, "time": datetime.datetime.fromtimestamp(e["time"]).isoformat(timespec="seconds")}
                   for e in evs if e.get("time") is not None), key=lambda e: e["time"])


# --- doctor / report -------------------------------------------------------------------------------------------------
def doctor_lines():
    """[(status, name, message)] for tools/doctor.sh: OK | WARN | INFO (never FAIL)."""
    if not is_windows():
        return [("INFO", "gpu-health", "not a Windows host (TdrDelay, GPU resets and bugchecks are read on the lab PC)")]
    now, lines = now_ts(), []
    t = tdr_values()
    if t is None:
        lines.append(("INFO", "gpu-tdr", "GraphicsDrivers key not readable"))
    elif t.get("TdrDelay") is None:
        lines.append(("WARN", "gpu-tdr", f"TdrDelay unset (Windows default 2 s): long H3 steps reset the driver ({RB_TDR})"))
    else:
        ddi = t.get("TdrDdiDelay")
        msg = f"TdrDelay {t['TdrDelay']} s, TdrDdiDelay {ddi if ddi is not None else 'unset (5)'} s"
        if t["TdrDelay"] >= 30:
            msg += " (lower to 10-20 s while testing a new CUDA model)"
        lines.append(("OK", "gpu-tdr", msg))
    day = now - 86400
    resets, tdrs = live_kernel_events(day), tdr_events(day)
    size, why = lkr_size()
    gb = f"LiveKernelReports {size / 2**30:.1f} GB" if size is not None else f"LiveKernelReports {why}"
    n = count_resets(resets + tdrs)
    if n:
        codes = {}
        for r in resets:
            codes[f"LiveKernelEvent {r['code']}"] = codes.get(f"LiveKernelEvent {r['code']}", 0) + 1
        for r in tdrs:
            codes[f"{r['source']} {r['code']}"] = codes.get(f"{r['source']} {r['code']}", 0) + 1
        last = max(e["time"] for e in resets + tdrs)
        what = ", ".join(f"{k} x{v}" for k, v in sorted(codes.items()))
        lines.append(("WARN", "gpu-resets", f"{n} GPU reset(s) in 24 h ({what}; last {local(last)}), {gb} ({RB_TDR})"))
    elif size is not None and size > LKR_WARN:
        lines.append(("WARN", "gpu-resets", f"no GPU reset in 24 h, but {gb} of dumps on C: ({RB_TDR})"))
    else:
        lines.append(("OK", "gpu-resets", f"no GPU reset in 24 h, {gb}"))
    bcs = bugchecks(now - 2 * 86400)
    if bcs:
        parts = []
        for b in bcs[:3]:
            s = f"{b['code']}{' ' + b['name'] if b['name'] else ''} at {local(b['time'])}"
            if b.get("bucket"):
                s += f" (bucket {b['bucket']})"
            env = new_env_before(b["time"]) if b["time"] else None
            if env:
                s += f" after new env {env[0]} first seen {local(env[1])}"
            parts.append(s)
        lines.append(("WARN", "bugcheck", f"{len(bcs)} in 48 h: " + "; ".join(parts) + f" ({RB_BSOD})"))
    else:
        lines.append(("OK", "bugcheck", "no bugcheck in 48 h"))
    return lines


def report(hours=48.0):
    """Everything in the window as a dict (the --json form)."""
    if not is_windows():
        return {"windows": False}
    now = now_ts()
    since = now - hours * 3600
    size, why = lkr_size()
    return {"windows": True, "hours": hours, "tdr": tdr_values(), "resets": live_kernel_events(since),
            "tdr_events": tdr_events(since), "bugchecks": bugchecks(since), "live_kernel_reports_bytes": size,
            "live_kernel_reports_note": why, "bugcheck_dir": bugcheck_dir()}


def print_report(rep):
    if not rep.get("windows"):
        print("gpu-health: n/a (not a Windows host)")
        return
    t = rep["tdr"]
    print(f"TDR: {('TdrDelay ' + str(t.get('TdrDelay')) + ' s, TdrDdiDelay ' + str(t.get('TdrDdiDelay')) + ' s') if t else 'key not readable'}"
          " (unset = Windows' 2 s / 5 s)")
    size, why = rep["live_kernel_reports_bytes"], rep["live_kernel_reports_note"]
    print(f"LiveKernelReports: {f'{size / 2**30:.2f} GB' if size is not None else why}")
    print(f"GPU resets in {rep['hours']:g} h: {count_resets(rep['resets'] + rep['tdr_events'])} "
          f"({len(rep['resets'])} LiveKernelEvent dumps, {len(rep['tdr_events'])} driver events)")
    for e in sorted(rep["resets"] + rep["tdr_events"], key=lambda e: e["time"]):
        src = f"LiveKernelEvent {e['code']}" if e["kind"] == "reset" else f"{e['source']} {e['code']} (TDR)"
        print(f"  {local(e['time'])}  {src}" + (f"  {e['dump']}" if e.get("dump") else ""))
    print(f"bugchecks in {rep['hours']:g} h: {len(rep['bugchecks'])}")
    for b in rep["bugchecks"]:
        print(f"  {local(b['time'])}  {b['code']} {b['name']} ({', '.join(b['params'])})")
        print(f"      dump {b['dump'] or '?'} · bucket {b['bucket'] or '- (save cdb !analyze -v text in ' + rep['bugcheck_dir'] + ')'}"
              + (f" [{b['bucket_from']}]" if b.get("bucket_from") else ""))
        env = new_env_before(b["time"]) if b["time"] else None
        if env:
            print(f"      after new CUDA env {env[0]} first seen {local(env[1])}")
    print("note: Event 6008 is the last heartbeat before a crash, not its time; the bugcheck time is the WER 1001 "
          f"event at the next boot ({RB_BSOD})")


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):        # a Windows console (cp1252) must not crash on the Vietnamese name
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(prog="gpu_health.py", description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sp = p.add_subparsers(dest="cmd", required=True)
    sp.add_parser("doctor", help="tab-separated status lines for tools/doctor.sh")
    q = sp.add_parser("report", help="the full report of the window")
    q.add_argument("--hours", type=float, default=48.0, help="window in hours (default 48)")
    q.add_argument("--json", action="store_true", help="machine-readable")
    a = p.parse_args(argv)
    if a.cmd == "doctor":
        try:
            lines = doctor_lines()
        except Exception as e:              # noqa: BLE001  (doctor never fails on a diagnostics bug)
            lines = [("INFO", "gpu-health", f"could not read ({type(e).__name__}: {e})")]
        for st, name, msg in lines:
            print(f"{st}\t{name}\t{msg}")
        return 0
    rep = report(a.hours)
    if a.json:
        print(json.dumps(rep, ensure_ascii=False, indent=1))
    else:
        print_report(rep)
    return 0


if __name__ == "__main__":
    sys.exit(main())
