# Octagon SF8008 RCU 04 remote mapper (Sungate Titan / Define image)

Make the **Octagon SF8008 RCU 04** remote fully usable on the Sungate Titan /
Define image (tested on `10.22.104.61`, Python 3 standard library only).

The HiSilicon IR receiver reports the Octagon remote with its own address
(`0x05FA..`) and scan codes, which the Novaler GUI does not understand. The
mapper:

1. Reads the raw Octagon frames from `/dev/input/event0`.
2. Translates each learned button into the native Novaler command
   (`0x09D1..` frames) understood by the GUI.
3. Provides `WEB:<name>` actions for keys with no IR command (for example
   `OPERATION -> WEB:option` opens the GUI's Operation popup through its local
   web interface).
4. Re-applies the 39-button `EV_KEY` keymap (used by apps such as YouTube and
   Kodi, which read standard Linux key codes instead of native scans).
5. Survives IR device re-registration: starting an app makes the GUI switch the
   DVB source and re-register the IR input device. The mapper detects the
   `ENODEV`, reopens the new device, re-applies the keymap, and keeps running.
6. Translates spare keys F1-F4 to raw command bytes `0x69`-`0x72`.

See [`SF8008_mapper_guide.md`](SF8008_mapper_guide.md) for the full user guide.

For a freshly flashed image, see
[`FRESH_IMAGE_INSTALL.md`](FRESH_IMAGE_INSTALL.md) for the complete PC-to-STB
copy/paste procedure (RCU mapper + WiFi GPIO0 fix, no HTTP server).

## Files

| File | Installed on STB at | Purpose |
| --- | --- | --- |
| `sf8008_remote_mapper.py` | `/etc/sf8008-remote-mapper.py` (and `/home/root/`) | Main mapper and CLI (`list`, `learn`, `set`, `define-action`, `install`, `uninstall`, `run`) |
| `sf8008-remote-map.json` | `/etc/sf8008-remote-map.json` (and `/home/root/`) | Learned 44-button mapping and `native_actions` (`OPERATION -> WEB:option`) |
| `sf8008-keymap.py` | `/etc/sf8008-keymap.py` | Maps the 39 Octagon scans to standard `EV_KEY` codes for apps |
| `sf8008-ir` | `/etc/init.d/sf8008-ir` (+ `/etc/rc3.d/S99sf8008-ir`) | Boot service: waits for GUI, settles 20 s, starts the mapper |
| `sf8008-start.py` | `/etc/sf8008-start.py` | Small exec launcher used by the init service |
| `sf8008-remote-mapper.install.json` | `/etc/sf8008-remote-mapper.install.json` | Install manifest (`version: 2, layout: "service"`) |
| `rc.local.sf8008` | `/etc/rc.local` | Boot hook: runs the keymap binder and powers the RTL8192EU WiFi (GPIO0) |
| `define-multiboot-hotkey` | `/usr/local/define-multiboot/define-multiboot-hotkey` | Optional F1 hotkey daemon for `define-multiboot` (triggered by F1 raw scan `0x05FA4FB0`) |
| `define-multiboot-hotkey.init` | `/etc/init.d/define-multiboot-hotkey` | Init script for the optional hotkey daemon |
| `SF8008_mapper_guide.md` | - | User guide |
| `FRESH_IMAGE_INSTALL.md` | - | Fresh image install from PC to STB via Telnet copy/paste |
| `install_fresh_image_fixes.py` | - | All-in-one installer/checker (local or remote STB by IP): select fixes, check/apply, GUI or CLI |
| `redflag-araclar/DEFINE_MULTIBOOT_LAUNCHER.md` | - | RedFlag Araçlar plugin: Apps-menu launcher for Define MultiBoot (fresh image install) |

`stb-backup/` is an exact path-preserving snapshot of every live file used by
the mapper on the STB (with `SHA256SUMS` and `SYMLINKS.txt`).
`archive/sf8008-start-legacy-bridge.py` is the old pre-service start script
kept for reference.

## Install

### Freshly flashed image (PC to STB copy/paste)

Follow [`FRESH_IMAGE_INSTALL.md`](FRESH_IMAGE_INSTALL.md). It copies
`sf8008_remote_mapper.py` and `sf8008-remote-map.json` from the PC by pasting
base64 text into the STB's root Telnet shell, runs `install`, and adds the
RTL8192EU WiFi GPIO0 fix to `/etc/rc.local`. No HTTP/Python server or `wget`
is needed.

### Existing mapper installation

Run on the STB (root shell). `install` detects the layout and sets up the
service, start script, keymap binder and `rc.local` hook automatically:

```sh
python3 /etc/sf8008-remote-mapper.py install
```

The init service waits for the GUI process (`XI18N_OBJSs` or `bianbiang`) and
then 20 s before starting the mapper, so wait about a minute after boot before
using the remote.

Useful commands:

```sh
python3 /etc/sf8008-remote-mapper.py list
python3 /etc/sf8008-remote-mapper.py learn --pause-bridge
python3 /etc/sf8008-remote-mapper.py set F1 REWIND
python3 /etc/sf8008-remote-mapper.py define-action OPERATION WEB:option
python3 /etc/sf8008-remote-mapper.py run --dry-run
python3 /etc/sf8008-remote-mapper.py uninstall
```

## Behavior notes

- Legacy images: the GUI ignores translated frames for ~0.2 s after a raw
  frame, so the mapper holds input events for 0.15 s (`TRANSLATE_DELAY`) in
  GUI mode. Apps read the `EV_KEY` path directly through the kernel keymap, so
  they respond without that delay.
- Define All-In-One images are detected by `/etc/redflag/allinone-define.json`
  (`"format": "redflag-allinone-define"`, `"schema": 1`). Their profile GUIs
  (`Gazal`, `Octagon`, `Spider-Pro`, `Titan`) ignore raw `EV_KEY` events and
  only act on native `0x09D1xxxx` scans. In native mode the mapper waits until
  raw scans have been quiet for 0.28 s (`NATIVE_QUIET_DELAY`; measured
  post-scan ignore window is ~0.2 s), then emits one native press/release pair
  (`NATIVE_RELEASE_DELAY` 0.06 s) per physical press. A missing or invalid
  manifest keeps the legacy behavior.
- Duplicate presses within 150 ms are debounced, and only one native scan is
  emitted per press. In native mode, repeats (`EV_KEY` value 2) are ignored so
  a held key still produces exactly one action.
- Translated frames (scans with address `0x09D1xxxx`) are **not** mapped to
  EV_KEY codes; only the 39 raw Octagon scans are. This prevents the GUI from
  seeing the mapper's emitted frames as extra key presses (each physical
  RCU key acts exactly once).
- Very hard restriction in the mapper: a pending action is never flushed
  (emitted again) if it was already emitted via an EV_KEY. Each physical
  key press translates to exactly one action.
- When a mapped raw scan is followed by its raw EV_KEY (the kernel keymap
  already turned the scan into that keycode), the mapper does not emit the
  action again; only the raw EV_KEY path is used.
- Duplicate raw scan frames (same scan within `SCAN_DEDUP_WINDOW`, 0.1 s)
  are ignored at ingestion; each physical key press is translated once.
- `CONTEXT` is mapped to `OPERATION`, which is defined as `WEB:option` because
  no native IR command opens the Operation popup.
- F1-F4 map to `RAW:0x69`-`RAW:0x72`. Downstream scripts can match the
  translated scenario: F1-F4 physical scans are `0x05FA4FB0`, `0x05FA57A8`,
  `0x05FA08F7`, `0x05FA18E7`; translated `MSC_SCAN` frames are `0x09D16996`,
  `0x09D1708F`, `0x09D1718E`, `0x09D1728D`.
- Logs: `/tmp/sf8008-remote-mapper.log` and `/tmp/sf8008-keymap.log`.

## STB snapshot

The `stb-backup/` tree was captured from the working STB and verified by
checksums against the live files:

- `etc/sf8008-remote-mapper.py`
- `etc/sf8008-remote-map.json`
- `etc/sf8008-remote-mapper.install.json`
- `etc/sf8008-start.py`
- `etc/init.d/sf8008-ir`
- `etc/sf8008-keymap.py`
- `etc/rc.local`
- `home/root/sf8008_remote_mapper.py`
- `home/root/sf8008-remote-map.json`
