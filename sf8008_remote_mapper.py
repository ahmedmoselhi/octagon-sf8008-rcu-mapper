#!/usr/bin/env python3
"""Interactive SF RCU 04 mapper for the Sungate Titan/Define Novaler GUI.

Run with Python 3 on the STB. See --help and the accompanying guide.
No third-party packages are required.
"""
import argparse
import ast
import errno
import fcntl
import glob
import json
import os
from pathlib import Path
import select
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request

# Commands understood by the Novaler GUI on the tested Sungate image.
# Values are the low command byte of a 0x09d1 NEC frame.
ACTIONS = {
    "POWER": 0x0C, "MUTE": 0x60,
    "0": 0x41, "1": 0x09, "2": 0x05, "3": 0x01, "4": 0x4B,
    "5": 0x47, "6": 0x43, "7": 0x4A, "8": 0x46, "9": 0x42,
    "MENU": 0x59, "EXIT": 0x57, "OK": 0x0A,
    "UP": 0x44, "DOWN": 0x48, "LEFT": 0x4C, "RIGHT": 0x40,
    "INFO": 0x5B, "RECALL": 0x55, "EPG": 0x49,
    "VOL_UP": 0x52, "VOL_DOWN": 0x56, "CH_UP": 0x51, "CH_DOWN": 0x4D,
    "RED": 0x1C, "GREEN": 0x18, "YELLOW": 0x14, "BLUE": 0x10,
    "TXT": 0x5C, "SUBTITLE": 0x65, "TV_RADIO": 0x64, "FAV": 0x12,
    "AUDIO": 0x4F, "RECORD": 0x11, "REWIND": 0x1A,
    "FAST_FORWARD": 0x68, "PLAY_PAUSE": 0x00, "PVR": 0x45,
}
# These actions need a native command learned or supplied for this image.
CUSTOM_ACTIONS = {"OPERATION"}
# Separate keys on the remote share the GUI's one play/pause action.
# A None default means the user must choose a supported action or skip.
BUTTONS = [
    ("TV_POWER", None), ("POWER", "POWER"),
    ("TV_VOL_DOWN", None), ("TV_VOL_UP", None), ("TV_SET", None), ("TV_AV", None),
    *[(str(n), str(n)) for n in range(1, 10)],
    ("PREVIOUS_KEY", None), ("0", "0"), ("NEXT_KEY", None),
    ("MUTE", "MUTE"), ("RESOLUTION", None), ("CONTEXT", "OPERATION"), ("MAGIC", None),
    ("RED", "RED"), ("GREEN", "GREEN"), ("YELLOW", "YELLOW"), ("BLUE", "BLUE"),
    ("MENU", "MENU"), ("EXIT", "EXIT"),
    ("UP", "UP"), ("LEFT", "LEFT"), ("OK", "OK"), ("RIGHT", "RIGHT"), ("DOWN", "DOWN"),
    ("INFO", "INFO"), ("RECALL", "RECALL"),
    ("VOL_UP", "VOL_UP"), ("VOL_DOWN", "VOL_DOWN"),
    ("CH_UP", "CH_UP"), ("CH_DOWN", "CH_DOWN"),
    ("PLAYLIST", None), ("EPG", "EPG"), ("TXT", "TXT"), ("SUBTITLE", "SUBTITLE"),
    ("TV_RADIO", "TV_RADIO"), ("FAV", "FAV"),
    ("REWIND", "REWIND"), ("PLAY", "PLAY_PAUSE"), ("PAUSE", "PLAY_PAUSE"),
    ("FAST_FORWARD", "FAST_FORWARD"), ("AUDIO", "AUDIO"),
    ("STOP", None), ("RECORD", "RECORD"),
    ("F1", None), ("F2", None), ("F3", None), ("F4", None),
]
BUTTON_DEFAULTS = dict(BUTTONS)
DEFAULT_CONFIG = "/etc/sf8008-remote-map.json"
START = Path("/etc/sf8008-start.py")
INSTALLED = Path("/etc/sf8008-remote-mapper.py")
MANIFEST = Path("/etc/sf8008-remote-mapper.install.json")
START_BACKUP = Path("/etc/sf8008-start.py.mapper.bak")
SCRIPT_BACKUP = Path("/etc/sf8008-remote-mapper.py.mapper.bak")
OLD_BRIDGE = "/etc/sf8008-bridge.py"
OLD_EXEC = "os.execv('/usr/bin/python3', ['/usr/bin/python3', '/etc/sf8008-bridge.py'])"
NEW_EXEC = (
    "os.execv('/usr/bin/python3', ['/usr/bin/python3', "
    "'/etc/sf8008-remote-mapper.py', '--config', "
    "'/etc/sf8008-remote-map.json', 'run'])"
)
LOCK = "/tmp/sf8008-bridge.lock"
# The GUI ignores translated frames for about 0.2 s after a raw frame, so
# hold events briefly before feeding them to the router.
TRANSLATE_DELAY = 0.15
# Very hard restriction: ignore duplicate raw scan frames arriving within
# this window; each physical key press is translated exactly once.
SCAN_DEDUP_WINDOW = 0.1
# Define All-In-One profile GUIs ignore raw EV_KEY events and only accept
# native scans.  They also drop frames that arrive within roughly 0.2 s after
# a raw scan, so native mode holds each action until raw scans have been quiet
# for this long.  Keep a safety margin over the measured ~0.2 s window.
NATIVE_QUIET_DELAY = 0.28
NATIVE_RELEASE_DELAY = 0.06
EVENT = struct.Struct("@llHHi")
EV_KEY, EV_MSC, MSC_SCAN = 1, 4, 4
SYNTHETIC_KEY = 467
NATIVE_ADDRESS = 0x09D1

# Service layout used by images that start the GUI from inittab instead of
# the old Sungate startup script.
INIT_DIR = Path("/etc/init.d")
INIT_SCRIPT = INIT_DIR / "sf8008-ir"
INIT_LINK = Path("/etc/rc3.d/S99sf8008-ir")
KEYMAP = Path("/etc/sf8008-keymap.py")
KEYMAP_FMT = "=BBHI32s"
KEYMAP_SENTINEL_SCAN = 0x05FA0000 | (0x02 << 8) | (0x02 ^ 255)
KEYMAP_SENTINEL_KEY = 108
RC_LOCAL = Path("/etc/rc.local")
RC_HOOK = "/usr/bin/python3 /etc/sf8008-keymap.py >> /tmp/sf8008-keymap.log 2>&1"
# The Define All-In-One image selects one of several profile GUIs (bianbiang)
# from /usr/local/profiles/.runtime.  Those profile GUI binaries read native
# 0x09D1xxxx EV_MSC scans and ignore raw EV_KEY keycodes, so they need the
# mapper's translated frames even when the raw EV_KEY arrives.  Older images
# react to the raw EV_KEY path directly, so they must not also receive the
# translated native action.
ALLINONE_MANIFEST = Path("/etc/redflag/allinone-define.json")
ALLINONE_FORMAT = "redflag-allinone-define"
START_TEXT = (
    '#!/usr/bin/python3\n'
    '"""Start the SF8008 remote mapper."""\n'
    'import os\n\n'
    + NEW_EXEC + '\n'
)
INIT_TEXT = r'''#!/bin/sh
### BEGIN INIT INFO
# Provides:          sf8008-ir
# Required-Start:    $local_fs
# Required-Stop:     $local_fs
# Default-Start:     3
# Default-Stop:      0 1 6
# Short-Description: SF8008 remote mapper
### END INIT INFO

DAEMON="/usr/bin/python3 /etc/sf8008-start.py"
LOG="/tmp/sf8008-remote-mapper.log"
PIDFILE="/var/run/sf8008-ir.pid"

start_service()
{
        [ -x /etc/sf8008-start.py ] || return 1
        if [ -f "$PIDFILE" ]; then
                pid="$(cat "$PIDFILE" 2>/dev/null)"
                [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null && return 0
        fi
        (
                # The IR input device is registered again during GUI startup,
                # which invalidates an already open event descriptor. Wait for
                # the GUI to be running, then let the driver settle.
                i=0
                while [ $i -lt 120 ] && ! pidof XI18N_OBJSs >/dev/null 2>&1 && ! pidof bianbiang >/dev/null 2>&1; do
                        sleep 1
                        i=$((i+1))
                done
                sleep 20
                echo "sf8008-ir: starting mapper at uptime $(cut -d' ' -f1 /proc/uptime)s" >> "$LOG"
                exec $DAEMON
        ) >> "$LOG" 2>&1 &
        echo "$!" > "$PIDFILE"
}

stop_service()
{
        if [ -f "$PIDFILE" ]; then
                pid="$(cat "$PIDFILE" 2>/dev/null)"
                [ -n "$pid" ] && kill "$pid" 2>/dev/null
                rm -f "$PIDFILE"
        fi
}

case "$1" in
        start) start_service ;;
        stop) stop_service ;;
        restart) stop_service; start_service ;;
        *) echo "Usage: $0 {start|stop|restart}"; exit 1 ;;
esac

exit $?
'''
KEYMAP_TEXT = r'''#!/usr/bin/python3
import os, glob, fcntl, struct
# NEC frames as delivered by this receiver's hisi_ir driver.
# Only the Octagon address is added; other addresses are untouched.
KEYS = {
    0x14:116, 0x03:103, 0x02:108, 0x0e:105, 0x1a:106,
    0x07:28, 0x13:1, 0x00:139, 0x1c:113,
    0x41:115, 0x42:114, 0xef:402, 0xee:403,
    0x12:11, 0x09:2, 0x1d:3, 0x1f:4, 0x0d:5,
    0x19:6, 0x1b:7, 0x11:8, 0x15:9, 0x17:10,
    0x10:398, 0x16:399, 0x05:400, 0x62:401,
    0x1e:358, 0x01:158, 0x63:365,
    0xea:388, 0x4d:370, 0x5d:377, 0x43:364,
    0x50:207, 0x0a:119, 0x48:167, 0x53:208, 0x54:392,
}
fmt='=BBHI32s'
def apply():
    paths=[]
    for p in glob.glob('/sys/class/input/event*'):
        try:
            name=open(p+'/device/name').read().strip()
            phys=open(p+'/device/phys').read().strip()
            if name=='dreambox advanced remote control' and 'hisiir' in phys:
                paths.append('/dev/input/'+os.path.basename(p))
        except OSError:
            pass
    if len(paths)!=1:
        raise RuntimeError('Expected one HiSilicon IR input, got %r'%paths)
    fd=os.open(paths[0],os.O_RDWR|os.O_NONBLOCK)
    def ctl(op,scan,key=0):
        b=bytearray(struct.pack(fmt,0,4,0,key,struct.pack('=I',scan)))
        fcntl.ioctl(fd,op,b,True)
        return struct.unpack(fmt,b)[3]
    changes=[]
    try:
        for cmd,key in KEYS.items():
            scan=0x05fa0000 | (cmd<<8) | (cmd^255)
            old=ctl(0x80284504,scan)
            if old==key: continue
            ctl(0x40284504,scan,key)
            changes.append((scan,old))
            if ctl(0x80284504,scan)!=key:
                raise RuntimeError('Verification failed for %08x'%scan)
        # Clear any keycode mappings for translated (0x09D1xxxx) scans.
        # The GUI must only see the raw EV_KEY path; translated frames
        # emitted by the mapper must not become extra key presses.
        for cmd in range(256):
            scan=0x09d10000 | (cmd<<8) | (cmd^255)
            ctl(0x40284504,scan,0)
        print('Mapped %d Octagon buttons on %s'%(len(KEYS),paths[0]))
    except Exception:
        for scan,old in reversed(changes):
            ctl(0x40284504,scan,old)
        raise
    finally:
        os.close(fd)
if __name__=='__main__':
    apply()
'''


def normalize(value):
    return value.strip().upper().replace("/", "_").replace("-", "_").replace(" ", "_")


def valid_scan(scan):
    # NEC command and its complement, with a nonzero address.
    return (isinstance(scan, int) and 0 <= scan <= 0xFFFFFFFF
            and scan >> 16 not in (0, NATIVE_ADDRESS)
            and (((scan >> 8) ^ scan) & 255) == 255)


def action_name(text):
    if not isinstance(text, str):
        raise ValueError("Action must be a name, RAW:0xNN or WEB:name.")
    name = normalize(text)
    if name in ACTIONS or name in CUSTOM_ACTIONS:
        return name
    if name.startswith("RAW:"):
        try:
            value = int(name[4:], 0)
        except ValueError:
            raise ValueError("Use RAW:0xNN for a native command byte.") from None
        if 0 <= value <= 255:
            return "RAW:0x%02X" % value
    if name.startswith("WEB:"):
        target = name[4:]
        if target and all(ch.isalnum() or ch == "_" for ch in target):
            return "WEB:" + target.lower()
        raise ValueError("Use WEB:name for a web interface key, such as WEB:option.")
    raise ValueError("Unknown action. Type ? to list supported actions.")


def resolve_action(action, native_actions=None):
    action = action_name(action)
    seen = set()
    while action in CUSTOM_ACTIONS:
        if action in seen:
            raise ValueError("Custom actions cannot refer to each other in a loop.")
        seen.add(action)
        target = (native_actions or {}).get(action)
        if not target:
            raise ValueError("Define %s first with 'define-action %s'." % (action, action))
        action = action_name(target)
    return action


def command_byte(action, native_actions=None):
    action = resolve_action(action, native_actions)
    if action.startswith("WEB:"):
        raise ValueError("%s is sent through the web interface, not as an IR command." % action)
    return int(action[4:], 0) if action.startswith("RAW:") else ACTIONS[action]


def send_web_key(name):
    """Ask the local GUI web interface to perform a named key action."""
    try:
        urllib.request.urlopen("http://127.0.0.1/irkey?action=" + name, timeout=2).read()
    except OSError as error:
        print("Web interface action %s failed: %s" % (name, error),
              file=sys.stderr, flush=True)


def atomic_write(path, data, mode=0o600):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_config(path):
    path = Path(path)
    if not path.exists():
        return {}
    with path.open() as f:
        data = json.load(f)
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("Unsupported mapping file format: %s" % path)
    bindings = data.get("bindings")
    if not isinstance(bindings, dict):
        raise ValueError("Invalid bindings in %s" % path)
    result = {}
    seen = set()
    for label, binding in bindings.items():
        if label not in BUTTON_DEFAULTS or not isinstance(binding, dict):
            raise ValueError("Invalid button in mapping: %s" % label)
        scan = binding.get("scan")
        if isinstance(scan, str):
            try:
                scan = int(scan, 0)
            except ValueError:
                raise ValueError("Invalid scan for %s" % label) from None
        if not valid_scan(scan) or scan in seen:
            raise ValueError("Invalid or duplicate scan for %s" % label)
        result[label] = {"scan": scan, "action": action_name(binding.get("action", ""))}
        seen.add(scan)
    return result


def read_native_actions(path):
    path = Path(path)
    if not path.exists():
        return {}
    with path.open() as f:
        data = json.load(f)
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("Unsupported mapping file format: %s" % path)
    definitions = data.get("native_actions", {})
    if not isinstance(definitions, dict):
        raise ValueError("Invalid native_actions in %s." % path)
    result = {}
    for name, target in definitions.items():
        if name not in CUSTOM_ACTIONS:
            raise ValueError("Unknown custom action %s." % name)
        target = action_name(target)
        if target in CUSTOM_ACTIONS:
            raise ValueError("Custom actions must refer to a native action or RAW command.")
        result[name] = target
    return result


def check_native_actions(bindings, native_actions):
    missing = sorted({item["action"] for item in bindings.values()
                      if item["action"] in CUSTOM_ACTIONS
                      and item["action"] not in native_actions})
    if missing:
        raise ValueError("Define %s with 'define-action' before installing or running." %
                         ", ".join(missing))


def save_config(path, bindings, native_actions=None):
    if native_actions is None:
        native_actions = read_native_actions(path)
    data = {"version": 1, "bindings": {
        label: {"scan": "0x%08X" % item["scan"], "action": item["action"]}
        for label, item in bindings.items()
    }}
    if native_actions:
        data["native_actions"] = native_actions
    path = Path(path)
    if path.exists():
        atomic_write(str(path) + ".bak", path.read_bytes())
    atomic_write(path, (json.dumps(data, indent=2) + "\n").encode())


def find_receiver(explicit=None):
    if explicit:
        path = Path(explicit)
        if not path.exists():
            raise RuntimeError("Input device does not exist: %s" % path)
        return str(path)
    devices = []
    for entry in glob.glob("/sys/class/input/event*"):
        try:
            name = Path(entry, "device/name").read_text().strip()
            phys = Path(entry, "device/phys").read_text().strip()
        except OSError:
            continue
        if name == "dreambox advanced remote control" and "hisiir" in phys:
            devices.append("/dev/input/" + os.path.basename(entry))
    if len(devices) != 1:
        raise RuntimeError("Expected one HiSilicon IR receiver, found %r. "
                           "Specify --device /dev/input/eventN." % devices)
    return devices[0]


def read_events(fd):
    data = os.read(fd, EVENT.size * 64)
    if not data:
        raise OSError(errno.ENODEV, "IR receiver closed")
    if len(data) % EVENT.size:
        raise RuntimeError("Incomplete Linux input event")
    return [EVENT.unpack_from(data, offset)
            for offset in range(0, len(data), EVENT.size)]


def print_actions():
    print("Supported actions")
    print("  " + ", ".join(ACTIONS))
    print("  OPERATION (define with 'define-action' before use)")
    print("  RAW:0xNN sets a known native command byte manually.")
    print("  WEB:name sends a key to the local web interface, such as WEB:option.")
    print("  PLAY and PAUSE use PLAY_PAUSE. STOP has no verified native action.")


def learn_native(fd, timeout):
    """Read an original Novaler remote command, excluding our own translations."""
    print("Press the desired button on the original Novaler remote, or type q to cancel.",
          flush=True)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        ready, _, _ = select.select([fd, sys.stdin], [], [], max(0, deadline - time.monotonic()))
        if sys.stdin in ready:
            line = sys.stdin.readline()
            if not line or line.strip().lower() == "q":
                return None
        if fd in ready:
            for _, _, kind, code, value in read_events(fd):
                scan = value & 0xFFFFFFFF
                if (kind == EV_MSC and code == MSC_SCAN and scan >> 16 == NATIVE_ADDRESS
                        and (((scan >> 8) ^ scan) & 255) == 255):
                    byte = (scan >> 8) & 255
                    return next((name for name, cmd in ACTIONS.items() if cmd == byte),
                                "RAW:0x%02X" % byte)
    print("No Novaler signal detected.")
    return None


def choose_action(current=None):
    while True:
        value = input("Action [%s] (? lists actions, s skips, q quits) " %
                      (current or "none")).strip()
        if value == "?":
            print_actions()
        elif value.lower() in ("s", "q"):
            return value.lower(), None
        else:
            try:
                return "ok", action_name(value or current or "")
            except ValueError as e:
                print(e)


def selected_buttons(values):
    if not values:
        return [label for label, _ in BUTTONS]
    labels = [normalize(part) for value in values for part in value.split(",") if part.strip()]
    if not labels:
        raise ValueError("Specify at least one button.")
    for label in labels:
        if label not in BUTTON_DEFAULTS:
            raise ValueError("Unknown button %s. Use 'list' to see names." % label)
    if len(set(labels)) != len(labels):
        raise ValueError("A button was specified more than once.")
    return labels


def import_existing(config, source):
    """Import the previous bridge's literal command table without executing it."""
    tree = ast.parse(Path(source).read_text(), filename=str(source))
    table = None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "COMMANDS" for t in node.targets):
            table = ast.literal_eval(node.value)
            break
    if not isinstance(table, dict):
        raise ValueError("No literal COMMANDS table found in %s." % source)
    bindings = read_config(config)
    used = {item["scan"] for item in bindings.values()}
    native_names = {cmd: name for name, cmd in ACTIONS.items()}
    count = 0
    for octagon, native in table.items():
        if not (isinstance(octagon, int) and 0 <= octagon <= 255
                and isinstance(native, int) and 0 <= native <= 255):
            continue
        action = native_names.get(native)
        if action == "PLAY_PAUSE":
            label = {0x50: "PLAY", 0x0A: "PAUSE"}.get(octagon)
        else:
            label = action
        scan = (0x05FA << 16) | (octagon << 8) | (octagon ^ 255)
        if label not in BUTTON_DEFAULTS or label in bindings or scan in used:
            continue
        bindings[label] = {"scan": scan, "action": action}
        used.add(scan)
        count += 1
    if count:
        save_config(config, bindings)
    print("Imported %d bindings. Existing bindings were kept." % count)


def learn(args):
    config = Path(args.config)
    bindings = read_config(config)
    labels = selected_buttons(args.buttons)
    device = find_receiver(args.device)
    fd = os.open(device, os.O_RDONLY | os.O_NONBLOCK)
    print("Reading %s. Point the remote at the STB." % device)
    print("Press each requested remote button, or type s then Enter to skip.")
    print("Type a to choose an action, n to learn it from the Novaler remote,")
    print("? for actions, or q to save and quit. Finish each typed command with Enter.")
    print("Skipping removes that button's old binding if it has one.")
    try:
        for index, label in enumerate(labels, 1):
            target = args.action or bindings.get(label, {}).get("action", BUTTON_DEFAULTS[label])
            print("\n[%d/%d] %s  ->  %s" % (index, len(labels), label, target or "choose action"),
                  flush=True)
            deadline = time.monotonic() + args.timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    print("No signal. Left %s unchanged." % label)
                    break
                ready, _, _ = select.select([fd, sys.stdin], [], [], remaining)
                if sys.stdin in ready:
                    text = sys.stdin.readline()
                    if text == "":
                        print("Input closed. Saved.")
                        return
                    choice = text.strip().lower()
                    if choice == "q":
                        print("Saved.")
                        return
                    if choice == "s":
                        bindings.pop(label, None)
                        save_config(config, bindings)
                        print("Skipped.")
                        break
                    if choice == "?":
                        print_actions()
                    elif choice == "n":
                        if not args.pause_bridge and bridge_processes():
                            print("Use --pause-bridge when learning from the Novaler remote.")
                            continue
                        new_target = learn_native(fd, args.timeout)
                        if new_target:
                            target = new_target
                            print("Now targeting %s. Press %s." % (target, label), flush=True)
                        deadline = time.monotonic() + args.timeout
                    elif choice == "a":
                        status, new_target = choose_action(target)
                        if status == "q":
                            return
                        if status == "s":
                            bindings.pop(label, None)
                            save_config(config, bindings)
                            print("Skipped.")
                            break
                        target = new_target
                        print("Now targeting %s. Press %s." % (target, label), flush=True)
                        deadline = time.monotonic() + args.timeout
                    continue
                if fd not in ready:
                    continue
                found = None
                for _, _, kind, code, value in read_events(fd):
                    scan = value & 0xFFFFFFFF
                    if kind == EV_MSC and code == MSC_SCAN and valid_scan(scan):
                        if args.address is None or scan >> 16 == args.address:
                            found = scan
                            break
                if found is None:
                    continue
                duplicate = next((name for name, b in bindings.items()
                                  if b["scan"] == found and name != label), None)
                if duplicate:
                    print("That signal is already assigned to %s. Press another key or type s." %
                          duplicate, flush=True)
                    continue
                if target is None:
                    print("Detected 0x%08X. Choose what this button should do." % found)
                    status, target = choose_action()
                    if status == "q":
                        return
                    if status == "s":
                        bindings.pop(label, None)
                        save_config(config, bindings)
                        print("Skipped.")
                        break
                bindings[label] = {"scan": found, "action": target}
                save_config(config, bindings)
                print("Saved %s = 0x%08X -> %s" % (label, found, target))
                break
    finally:
        os.close(fd)
    print("\nMapping saved to %s" % config)


def make_event(kind, code, value):
    return EVENT.pack(0, 0, kind, code, value)


class Router:
    """Translate learned scans, using EV_KEY when available and a tap otherwise."""
    def __init__(self, mapping, emit):
        self.mapping = mapping
        self.emit = emit
        self.pending = None
        self.pending_at = 0.0
        self.active = {}

    def flush(self, now, force=False):
        if self.pending is not None and (force or now - self.pending_at >= 0.04):
            action = self.pending
            # Very hard restriction: if this action was already emitted via
            # an EV_KEY (i.e. it is active), do not emit it again for the
            # same key press. Each physical key press must translate to
            # exactly one action.
            if action in set(self.active.values()):
                self.pending = None
                return
            self.pending = None
            self.emit(action, 1)
            self.emit(action, 0)

    def feed(self, kind, code, value, now):
        if kind == EV_MSC and code == MSC_SCAN:
            self.flush(now, force=True)
            self.pending = self.mapping.get(value & 0xFFFFFFFF)
            self.pending_at = now
        elif kind == EV_KEY and code != SYNTHETIC_KEY:
            if value == 1 and self.pending is not None:
                action = self.pending
                # The raw EV_KEY (delivered via the kernel keymap for a
                # mapped scan) already produces this action; the mapper
                # must not emit it again. Only track the pairing.
                self.active.pop(code, None)
                self.active[code] = action
            elif value == 2 and code in self.active:
                pass
            elif value == 0 and code in self.active:
                self.active.pop(code, None)
            self.pending = None

    def reset(self):
        self.pending = None
        self.active.clear()

    def close(self):
        self.pending = None
        for action in self.active.values():
            self.emit(action, 0)
        self.active.clear()


class NativeRouter:
    """Schedule native actions for profile GUIs that ignore raw EV_KEY events.

    These GUIs only act on native 0x09D1 scans and drop scans arriving within
    about 0.2 s after a raw scan.  Queue one action per physical press and emit
    its native press/release pair only after the raw scan stream is quiet.
    """
    def __init__(self, mapping, emit,
                 quiet_delay=NATIVE_QUIET_DELAY,
                 release_delay=NATIVE_RELEASE_DELAY):
        self.mapping = mapping
        self.emit = emit
        self.quiet_delay = quiet_delay
        self.release_delay = release_delay
        self.pending = None
        self.active = {}
        self.queued = []
        self.last_scan_at = 0.0
        self.has_scan = False
        self.releasing = None
        self.release_at = 0.0
        self.released_action = None
        self.released_at = 0.0

    def note_raw_scan(self, now):
        """Record every raw scan, including duplicate frames dropped upstream."""
        self.last_scan_at = now
        self.has_scan = True

    def feed(self, kind, code, value, now):
        if kind == EV_MSC and code == MSC_SCAN:
            self.note_raw_scan(now)
            action = self.mapping.get(value & 0xFFFFFFFF)
            # Some receivers report the release scan just after the release
            # EV_KEY.  Do not treat that trailing scan as a new scan-only press.
            if (action is not None
                    and action == self.released_action
                    and now - self.released_at < 0.08):
                return
            if action is not None and action not in self.active.values():
                self.pending = action
        elif kind == EV_KEY and code != SYNTHETIC_KEY:
            if value == 1 and self.pending is not None:
                self.active[code] = self.pending
                self.queued.append(self.pending)
                self.pending = None
            elif value == 0 and code in self.active:
                self.released_action = self.active.pop(code)
                self.released_at = now

    def flush(self, now):
        if self.releasing is not None and now >= self.release_at:
            action = self.releasing
            self.releasing = None
            self.emit(action, 0)
        if not self.has_scan:
            return
        if self.pending is not None and now - self.last_scan_at >= self.quiet_delay:
            # A scan without a paired EV_KEY (for example F1-F4 or CONTEXT).
            self.queued.append(self.pending)
            self.pending = None
        if (self.releasing is None and self.queued
                and now - self.last_scan_at >= self.quiet_delay):
            action = self.queued.pop(0)
            self.emit(action, 1)
            self.releasing = action
            self.release_at = now + self.release_delay

    def reset(self):
        self.pending = None
        self.active.clear()
        self.queued.clear()
        self.releasing = None
        self.released_action = None
        self.released_at = 0.0

    def close(self):
        if self.releasing is not None:
            self.emit(self.releasing, 0)
        self.reset()


def keymap_ok(fd):
    buf = bytearray(struct.pack(KEYMAP_FMT, 0, 4, 0, 0,
                                struct.pack("=I", KEYMAP_SENTINEL_SCAN)))
    try:
        fcntl.ioctl(fd, 0x80284504, buf, True)
    except OSError:
        return False
    return struct.unpack(KEYMAP_FMT, buf)[3] == KEYMAP_SENTINEL_KEY


def native_frames_required(manifest_path=ALLINONE_MANIFEST):
    """Detect Define All-In-One profile GUIs that ignore raw EV_KEY events."""
    try:
        with Path(manifest_path).open() as handle:
            manifest = json.load(handle)
    except (OSError, ValueError):
        return False
    return (isinstance(manifest, dict)
            and manifest.get("format") == ALLINONE_FORMAT
            and manifest.get("schema") == 1)


def run_bridge(args):
    bindings = read_config(args.config)
    if not bindings:
        raise RuntimeError("No learned buttons. Run 'learn' first.")
    native_actions = read_native_actions(args.config)
    check_native_actions(bindings, native_actions)
    mapping = {item["scan"]: item["action"] for item in bindings.values()}
    native_required = native_frames_required()
    lock = reader = writer = keymap_fd = None
    device = device_id = None
    router = None
    running = [True]
    try:
        if not args.dry_run:
            lock = open(LOCK, "a+")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("An SF8008 bridge is already running. "
                                   "Use 'install' to switch, or 'run --dry-run'.") from None
        print("SF8008 mapper: input mode %s" %
              ("native (All-In-One profile)" if native_required else "legacy EV_KEY"),
              flush=True)

        def apply_keymap():
            if args.dry_run or not KEYMAP.exists():
                return
            try:
                subprocess.run([sys.executable, str(KEYMAP)], check=False,
                               timeout=15)
            except (OSError, subprocess.SubprocessError) as exc:
                print("SF8008 mapper: keymap restore failed: %s" % exc,
                      flush=True)

        def close_device():
            nonlocal reader, writer, keymap_fd
            for fd in (keymap_fd, writer, reader):
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
            reader = writer = keymap_fd = None

        def attach():
            nonlocal reader, writer, keymap_fd, device, device_id
            path = find_receiver(args.device)
            reader = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            try:
                if not args.dry_run:
                    writer = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
                    try:
                        keymap_fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
                    except OSError:
                        keymap_fd = None
            except OSError:
                os.close(reader)
                reader = None
                raise
            device = path
            st = os.stat(path)
            device_id = (st.st_dev, st.st_ino, st.st_rdev)
            apply_keymap()
            print("SF8008 mapper %s on %s" %
                  ("dry-run" if args.dry_run else "running", path), flush=True)

        def device_changed():
            try:
                st = os.stat(device)
            except OSError:
                return True
            return (st.st_dev, st.st_ino, st.st_rdev) != device_id

        last = [None, 0.0]

        def emit(action, value):
            if args.verbose or args.dry_run:
                print("%s value=%d" % (action, value), flush=True)
            target = resolve_action(action, native_actions)
            if target.startswith("WEB:"):
                if writer is not None and value == 1:
                    send_web_key(target[4:])
                return
            if writer is not None:
                now = time.monotonic()
                if value == 1 and action == last[0] and now - last[1] < 0.15:
                    return
                if value == 1:
                    last[0], last[1] = action, now
                if value == 0:
                    payload = (make_event(EV_KEY, SYNTHETIC_KEY, 0)
                               + make_event(0, 0, 0))
                else:
                    cmd = command_byte(target)
                    scan = (NATIVE_ADDRESS << 16) | (cmd << 8) | (cmd ^ 255)
                    payload = (make_event(EV_MSC, MSC_SCAN, scan)
                               + make_event(EV_KEY, SYNTHETIC_KEY, value)
                               + make_event(0, 0, 0))
                if os.write(writer, payload) != len(payload):
                    raise RuntimeError("Incomplete IR output event")

        def stop(signum, frame):
            running[0] = False

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        if native_required:
            router = NativeRouter(mapping, emit)
        else:
            router = Router(mapping, emit)
        queued = []
        last_scan_time = {}
        next_device_check = next_keymap_check = 0.0
        while running[0]:
            now = time.monotonic()
            if reader is None:
                try:
                    attach()
                    router.reset()
                    queued.clear()
                    next_device_check = now + 1.0
                    next_keymap_check = now + 3.0
                except (OSError, RuntimeError) as exc:
                    if args.verbose:
                        print("SF8008 mapper: waiting for IR receiver (%s)" % exc,
                              flush=True)
                    time.sleep(0.5)
                    continue
            try:
                if now >= next_device_check:
                    next_device_check = now + 1.0
                    if device_changed():
                        raise OSError(errno.ENODEV, "IR receiver re-registered")
                if keymap_fd is not None and now >= next_keymap_check:
                    next_keymap_check = now + 3.0
                    if not keymap_ok(keymap_fd):
                        print("SF8008 mapper: EV_KEY keymap missing, restoring",
                              flush=True)
                        apply_keymap()
                if select.select([reader], [], [], 0.02)[0]:
                    try:
                        events = read_events(reader)
                    except BlockingIOError:
                        events = []
                    for event in events:
                        (_, _, kind, code, value) = event
                        if native_required:
                            t = time.monotonic()
                            if kind == EV_MSC and code == MSC_SCAN:
                                scan = value & 0xFFFFFFFF
                                # Even duplicate/release scans reset the
                                # profile GUI's post-scan ignore window.
                                router.note_raw_scan(t)
                                if scan in last_scan_time and t - last_scan_time[scan] < SCAN_DEDUP_WINDOW:
                                    continue
                                last_scan_time[scan] = t
                            router.feed(kind, code, value, t)
                        else:
                            if kind == EV_MSC and code == MSC_SCAN:
                                scan = value & 0xFFFFFFFF
                                t = time.monotonic()
                                if scan in last_scan_time and t - last_scan_time[scan] < SCAN_DEDUP_WINDOW:
                                    continue
                                last_scan_time[scan] = t
                            queued.append((now, event))
                if native_required:
                    router.flush(time.monotonic())
                else:
                    while queued and now - queued[0][0] >= TRANSLATE_DELAY:
                        _, (_, _, kind, code, value) = queued.pop(0)
                        router.feed(kind, code, value, now)
                    router.flush(now)
            except OSError as exc:
                if exc.errno not in (errno.ENODEV, errno.ENOENT,
                                     errno.EINVAL, errno.EBADF):
                    raise
                print("SF8008 mapper: IR receiver lost (%s), reattaching" % exc,
                      flush=True)
                close_device()
                router.reset()
                queued.clear()
    finally:
        if router is not None:
            try:
                router.close()
            except OSError:
                router.reset()
        close_device()
        if lock is not None:
            lock.close()


def process_args(pid):
    try:
        data = Path("/proc", str(pid), "cmdline").read_bytes()
        return [os.fsdecode(part) for part in data.split(b"\0") if part]
    except OSError:
        return []


def bridge_processes():
    """Find only the two bridge programs used by this installation."""
    result = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        argv = process_args(entry.name)
        if len(argv) < 2:
            continue
        old = argv[1] == OLD_BRIDGE
        new = argv[1] == str(INSTALLED) and "run" in argv[2:]
        if old or new:
            result.append((int(entry.name), argv))
    return result


def stop_bridges(services):
    for pid, argv in services:
        if process_args(pid) == argv:
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        if all(process_args(pid) != argv for pid, argv in services):
            return
        time.sleep(0.1)
    raise RuntimeError("An existing bridge did not stop. No forced termination was attempted.")


def start_service(argv):
    with open("/tmp/sf8008-remote-mapper.log", "ab", buffering=0) as log:
        child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log,
                                 stderr=log, start_new_session=True)
    time.sleep(1)
    if child.poll() is not None:
        raise RuntimeError("Bridge failed to start. See /tmp/sf8008-remote-mapper.log")
    return child


def restore_services(services):
    for _, argv in services:
        start_service(argv)


def with_paused_bridges(enabled, callback):
    services = bridge_processes() if enabled else []
    if services:
        print("Stopping the Octagon bridge during learning.", flush=True)
    try:
        if services:
            stop_bridges(services)
        return callback()
    finally:
        if services:
            # Do not start a duplicate if stopping failed.
            if not bridge_processes():
                print("Restarting the Octagon bridge.", flush=True)
                restore_services(services)


def define_action(args):
    name = normalize(args.name)
    if name not in CUSTOM_ACTIONS:
        raise ValueError("Choose OPERATION.")
    if args.learn == (args.target is not None):
        raise ValueError("Supply either a target or --learn.")
    if args.learn:
        def capture():
            device = find_receiver(args.device)
            fd = os.open(device, os.O_RDONLY | os.O_NONBLOCK)
            try:
                return learn_native(fd, args.timeout)
            finally:
                os.close(fd)
        if not args.pause_bridge and bridge_processes():
            raise ValueError("Use --pause-bridge when learning a Novaler command.")
        target = with_paused_bridges(args.pause_bridge, capture)
        if target is None:
            print("No action defined.")
            return
    else:
        target = action_name(args.target)
    if target in CUSTOM_ACTIONS:
        raise ValueError("Choose a native action, RAW:0xNN or WEB:name.")
    bindings = read_config(args.config)
    definitions = read_native_actions(args.config)
    definitions[name] = target
    save_config(args.config, bindings, definitions)
    print("%s -> %s. Reinstall to reload the running bridge." % (name, target))


def require_root():
    if os.geteuid() != 0:
        raise RuntimeError("Run this command as root on the STB.")


def snapshot(paths):
    return {p: (p.read_bytes(), stat.S_IMODE(p.stat().st_mode)) if p.exists() else None
            for p in paths}


def restore_snapshot(saved):
    for path, entry in saved.items():
        if entry is None:
            if path.exists():
                path.unlink()
        else:
            atomic_write(path, entry[0], entry[1])


def read_manifest():
    if not MANIFEST.exists():
        return None
    try:
        data = json.loads(MANIFEST.read_text())
    except ValueError:
        raise RuntimeError("Invalid installation manifest.") from None
    if not isinstance(data, dict):
        raise RuntimeError("Invalid installation manifest.")
    return data


def service_backup(path):
    return Path(str(path) + ".mapper.bak")


def install_service(args, manifest):
    """Install mapper, start script, init service and keymap binder."""
    source = Path(__file__).read_bytes()
    compile(source, str(INSTALLED), "exec")
    if manifest is None:
        manifest = {"version": 2, "layout": "service", "files": {},
                    "rc_local_hook": False}
        for path in (INSTALLED, START, INIT_SCRIPT, KEYMAP):
            existed = path.exists()
            manifest["files"][str(path)] = {"existed": existed}
            if existed:
                atomic_write(str(service_backup(path)), path.read_bytes(),
                             stat.S_IMODE(path.stat().st_mode))
        manifest["files"][str(INIT_LINK)] = {
            "existed": INIT_LINK.exists() or INIT_LINK.is_symlink()}
        rc_text = RC_LOCAL.read_text() if RC_LOCAL.exists() else ""
        manifest["rc_local_hook"] = RC_HOOK not in rc_text
    atomic_write(INSTALLED, source, 0o755)
    atomic_write(START, START_TEXT.encode(), 0o755)
    atomic_write(INIT_SCRIPT, INIT_TEXT.encode(), 0o755)
    atomic_write(KEYMAP, KEYMAP_TEXT.encode(), 0o755)
    if not (INIT_LINK.exists() or INIT_LINK.is_symlink()):
        os.symlink("../init.d/sf8008-ir", str(INIT_LINK))
    if manifest.get("rc_local_hook") and RC_LOCAL.exists():
        text = RC_LOCAL.read_text()
        if RC_HOOK not in text:
            if "\nexit 0\n" in text:
                text = text.replace("\nexit 0\n", "\n" + RC_HOOK + "\nexit 0\n", 1)
            else:
                text = text.rstrip("\n") + "\n" + RC_HOOK + "\n"
            atomic_write(str(RC_LOCAL), text.encode(),
                         stat.S_IMODE(RC_LOCAL.stat().st_mode))
    atomic_write(MANIFEST, (json.dumps(manifest) + "\n").encode())
    services = bridge_processes()
    if services:
        stop_bridges(services)
    subprocess.run([str(INIT_SCRIPT), "start"], check=False)
    subprocess.run(["/usr/bin/python3", str(KEYMAP)], check=False,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print("Installed mapper, start script and init service %s." % INIT_SCRIPT)
    print("The keymap binder runs from %s." % RC_LOCAL)


def uninstall_service(manifest):
    if INIT_SCRIPT.exists():
        subprocess.run([str(INIT_SCRIPT), "stop"], check=False)
    services = bridge_processes()
    if services:
        stop_bridges(services)
    files = manifest.get("files")
    if not isinstance(files, dict):
        raise RuntimeError("Invalid installation manifest.")
    for name, entry in files.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("existed"), bool):
            raise RuntimeError("Invalid installation manifest.")
        path = Path(name)
        if entry["existed"]:
            backup = service_backup(path)
            if backup.exists():
                atomic_write(name, backup.read_bytes(),
                             stat.S_IMODE(backup.stat().st_mode))
                backup.unlink()
        elif path.is_symlink() or path.exists():
            path.unlink()
    if manifest.get("rc_local_hook") and RC_LOCAL.exists():
        text = RC_LOCAL.read_text()
        text = text.replace(RC_HOOK + "\n", "", 1).replace(RC_HOOK, "", 1)
        atomic_write(str(RC_LOCAL), text.encode(),
                     stat.S_IMODE(RC_LOCAL.stat().st_mode))
    MANIFEST.unlink()
    print("Mapper service removed. Your mapping was kept in " + DEFAULT_CONFIG)


def install(args):
    require_root()
    if args.device:
        raise RuntimeError("Install uses automatic IR receiver detection.")
    if Path(args.config).resolve() != Path(DEFAULT_CONFIG).resolve():
        raise RuntimeError("For installation, learn into the default config: " + DEFAULT_CONFIG)
    bindings = read_config(args.config)
    if not bindings:
        raise RuntimeError("Learn at least one button before installing.")
    check_native_actions(bindings, read_native_actions(args.config))
    manifest = read_manifest()
    if manifest is not None and manifest.get("layout") == "service":
        install_service(args, manifest)
        return
    if not START.exists():
        if manifest is not None:
            raise RuntimeError("A mapper manifest exists but %s is missing." % START)
        if not INIT_DIR.is_dir():
            raise RuntimeError("Expected existing Sungate startup script %s." % START)
        install_service(args, None)
        return
    start_text = START.read_text()
    if OLD_EXEC in start_text and NEW_EXEC not in start_text:
        first = True
        if MANIFEST.exists() or START_BACKUP.exists() or SCRIPT_BACKUP.exists():
            raise RuntimeError("Existing mapper backups found. Inspect them before installing.")
        new_start = start_text.replace(OLD_EXEC, NEW_EXEC, 1)
    elif NEW_EXEC in start_text and MANIFEST.exists() and START_BACKUP.exists():
        first = False
        new_start = start_text
    else:
        raise RuntimeError("Startup script does not match the supported existing bridge setup.")
    source = Path(__file__).read_bytes()
    compile(source, str(INSTALLED), "exec")
    paths = (START, INSTALLED, MANIFEST, START_BACKUP, SCRIPT_BACKUP)
    saved = snapshot(paths)
    services = bridge_processes()
    new_child = None
    try:
        if first:
            atomic_write(START_BACKUP, saved[START][0], saved[START][1])
            script_existed = saved[INSTALLED] is not None
            if script_existed:
                atomic_write(SCRIPT_BACKUP, saved[INSTALLED][0], saved[INSTALLED][1])
            manifest = {"version": 1, "script_existed": script_existed}
            atomic_write(MANIFEST, (json.dumps(manifest) + "\n").encode())
        atomic_write(INSTALLED, source, 0o755)
        atomic_write(START, new_start.encode(), saved[START][1])
        stop_bridges(services)
        new_child = start_service(["/usr/bin/python3", str(INSTALLED),
                                   "--config", DEFAULT_CONFIG, "run"])
    except Exception:
        if new_child is not None and new_child.poll() is None:
            new_child.terminate()
            new_child.wait(timeout=5)
        restore_snapshot(saved)
        if services and not bridge_processes():
            restore_services(services)
        raise
    print("Installed and started mapper, PID %d." % new_child.pid)
    print("It will start after reboot. Restore the previous bridge with 'uninstall'.")


def uninstall(args):
    require_root()
    manifest = read_manifest()
    if manifest is None:
        raise RuntimeError("No mapper installation backup found.")
    if manifest.get("layout") == "service":
        uninstall_service(manifest)
        return
    if not START_BACKUP.exists():
        raise RuntimeError("No mapper installation backup found.")
    if manifest.get("version") != 1 or not isinstance(manifest.get("script_existed"), bool):
        raise RuntimeError("Invalid installation manifest.")
    if manifest["script_existed"] and not SCRIPT_BACKUP.exists():
        raise RuntimeError("The previous script backup is missing.")
    if not Path(OLD_BRIDGE).exists():
        raise RuntimeError("The previous bridge script is missing.")
    if NEW_EXEC not in START.read_text():
        raise RuntimeError("Startup script changed since installation. Restore it manually from %s." %
                           START_BACKUP)
    saved = snapshot((START, INSTALLED, MANIFEST, START_BACKUP, SCRIPT_BACKUP))
    services = bridge_processes()
    old_child = None
    try:
        stop_bridges(services)
        backup = saved[START_BACKUP]
        atomic_write(START, backup[0], backup[1])
        if manifest["script_existed"]:
            backup = saved[SCRIPT_BACKUP]
            atomic_write(INSTALLED, backup[0], backup[1])
        elif INSTALLED.exists():
            INSTALLED.unlink()
        if services:
            old_child = start_service(["/usr/bin/python3", OLD_BRIDGE])
        for path in (MANIFEST, START_BACKUP, SCRIPT_BACKUP):
            if path.exists():
                path.unlink()
    except Exception:
        if old_child is not None and old_child.poll() is None:
            old_child.terminate()
            old_child.wait(timeout=5)
        restore_snapshot(saved)
        if services and not bridge_processes():
            restore_services(services)
        raise
    print("Previous bridge restored. Your learned mapping was kept in " + DEFAULT_CONFIG)


def parse_address(text):
    try:
        value = int(text, 0)
    except ValueError:
        raise argparse.ArgumentTypeError("Use an address such as 0x05fa.") from None
    if not 1 <= value <= 0xFFFF or value == NATIVE_ADDRESS:
        raise argparse.ArgumentTypeError("Address must be 1..0xffff and cannot be 0x09d1.")
    return value


def main():
    parser = argparse.ArgumentParser(
        description="Learn and remap SF RCU 04 buttons for the Sungate/Novaler GUI.")
    parser.add_argument("--config", default=DEFAULT_CONFIG, help="mapping JSON (default: %(default)s)")
    parser.add_argument("--device", help="IR event device, if automatic detection is unsuitable")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("list", help="show button names, defaults and saved bindings")
    commands.add_parser("actions", help="show supported target actions")
    importer = commands.add_parser("seed", help="import the previous bridge's mappings without changing it")
    importer.add_argument("--from-file", default=OLD_BRIDGE,
                          help="previous bridge script (default: %(default)s)")
    learner = commands.add_parser("learn", help="learn buttons interactively")
    learner.add_argument("--buttons", nargs="+", help="learn only these names, separated by spaces or commas")
    learner.add_argument("--action", type=action_name,
                         help="target action for a single button, e.g. --buttons F1 --action REWIND")
    learner.add_argument("--timeout", type=float, default=30,
                         help="seconds per button before leaving it unchanged (default: 30)")
    learner.add_argument("--address", type=parse_address,
                         help="accept only this NEC address, for example 0x05fa")
    learner.add_argument("--pause-bridge", action="store_true",
                         help="stop the existing Octagon bridge while learning and restart it afterwards")
    runner = commands.add_parser("run", help="run the saved mapping")
    runner.add_argument("--dry-run", action="store_true", help="show translations without sending events")
    runner.add_argument("--verbose", action="store_true", help="print translated actions")
    definer = commands.add_parser("define-action", help="define OPERATION for this GUI")
    definer.add_argument("name", help="OPERATION")
    definer.add_argument("target", nargs="?", help="native action, RAW:0xNN or WEB:name")
    definer.add_argument("--learn", action="store_true", help="capture a Novaler remote command")
    definer.add_argument("--pause-bridge", action="store_true", help="pause the bridge during capture")
    definer.add_argument("--timeout", type=float, default=30, help="capture timeout in seconds")
    setter = commands.add_parser("set", help="change the action of an already learned button")
    setter.add_argument("button")
    setter.add_argument("action", type=action_name)
    skipper = commands.add_parser("skip", help="remove saved bindings for missing buttons")
    skipper.add_argument("buttons", nargs="+")
    commands.add_parser("install", help="install the mapper and its boot hooks")
    commands.add_parser("uninstall", help="remove the mapper installation")
    args = parser.parse_args()
    if args.command is None:
        parser.print_help()
        return 0
    try:
        if args.command == "list":
            bindings = read_config(args.config)
            for label, default in BUTTONS:
                binding = bindings.get(label)
                detail = ("%08X -> %s" % (binding["scan"], binding["action"])) if binding else "unmapped"
                print("%-15s default %-12s %s" % (label, default or "-", detail))
        elif args.command == "actions":
            print_actions()
            for name, target in read_native_actions(args.config).items():
                print("  %s -> %s" % (name, target))
        elif args.command == "seed":
            import_existing(args.config, args.from_file)
        elif args.command == "learn":
            if args.timeout <= 0:
                raise ValueError("--timeout must be positive.")
            if args.action and len(selected_buttons(args.buttons)) != 1:
                raise ValueError("--action requires exactly one --buttons entry.")
            with_paused_bridges(args.pause_bridge, lambda: learn(args))
        elif args.command == "run":
            run_bridge(args)
        elif args.command == "define-action":
            if args.timeout <= 0:
                raise ValueError("--timeout must be positive.")
            define_action(args)
        elif args.command == "set":
            labels = selected_buttons([args.button])
            if len(labels) != 1:
                raise ValueError("Set one button at a time.")
            label = labels[0]
            bindings = read_config(args.config)
            if label not in bindings:
                raise ValueError("Learn %s before changing its action." % label)
            bindings[label]["action"] = args.action
            save_config(args.config, bindings)
            print("%s -> %s. Reinstall to reload the running bridge." % (label, args.action))
        elif args.command == "skip":
            labels = selected_buttons(args.buttons)
            bindings = read_config(args.config)
            for label in labels:
                bindings.pop(label, None)
            save_config(args.config, bindings)
            print("Removed selected bindings. Reinstall to reload the running bridge.")
        elif args.command == "install":
            install(args)
        elif args.command == "uninstall":
            uninstall(args)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print("Error: %s" % error, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
