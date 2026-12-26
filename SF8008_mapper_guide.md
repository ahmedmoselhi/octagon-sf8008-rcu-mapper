# SF RCU 04 mapper for Sungate Titan

The Python script runs on the STB and uses only the Python 3 standard library. It learns the IR signal for each physical button and translates it to an action understood by the Sungate/Novaler interface. The original Novaler remote remains usable.

## Fresh image installation

On a freshly flashed image, install the mapper files from the PC by copying and
pasting their base64 text into the STB's root Telnet shell, then run the
install commands. See [`FRESH_IMAGE_INSTALL.md`](FRESH_IMAGE_INSTALL.md) for
the full step-by-step procedure, including the RTL8192EU WiFi GPIO0 fix. No
HTTP server or `wget` is used.

## Quick start

The script was also placed on the STB at `/tmp/sf8008_remote_mapper.py`. Run these commands in the STB's root Telnet shell.

```sh
python3 /tmp/sf8008_remote_mapper.py seed
python3 /tmp/sf8008_remote_mapper.py list
```

`seed` copies the existing bridge's mappings into `/etc/sf8008-remote-map.json` without changing the running bridge. Check the list and relearn any incorrect buttons.

To go through every button, run

```sh
python3 /tmp/sf8008_remote_mapper.py learn --pause-bridge
```

Press the indicated button on the Octagon remote. Type `s` and Enter to skip a missing or damaged key. Type `a` and Enter to choose a different action, `?` for the action list, or `q` to save and quit. Type `n` to learn an action from the original Novaler remote. The bridge is stopped during learning and restarted afterwards. A 30-second timeout leaves that button unchanged. Use `--timeout 60` for more time.

TV-control and SET buttons may not send a signal the STB can receive. Skip those if no signal is detected. The script recognizes NEC frames and cannot learn a broken key that sends no signal.

## Rewind on a working key

If Rewind is broken, skip `REWIND` and assign its action to a working key. For example, to use F1

```sh
python3 /tmp/sf8008_remote_mapper.py learn --pause-bridge --buttons F1 --action REWIND
```

Press F1 when prompted. This replaces F1's previous binding if it had one. You can learn just a few keys with `--buttons MENU,UP,DOWN`.

For a button already learned, change its action without pressing it again

```sh
python3 /tmp/sf8008_remote_mapper.py set F1 REWIND
python3 /tmp/sf8008_remote_mapper.py skip REWIND
```

## Operation and spare keys

The physical `CONTEXT` key is the GUI's Operation action. `OPERATION` is a
custom action: define its behavior first. This GUI has no IR command for
Operation, but its web interface can perform it, so the tested definition is

```sh
python3 /tmp/sf8008_remote_mapper.py define-action OPERATION WEB:option
```

`WEB:name` asks the GUI's local web interface to perform a key action; it is
not sent as an IR command. A captured or known native byte still works with
`define-action OPERATION RAW:0xNN`.

The physical `HELP` key has no GUI action, so it is not mapped. F1-F4 are
spare keys: they can be assigned any supported action, or left unmapped.

## Activate and restore

Learning edits the JSON file. To activate the mapper and start it automatically at boot, run

```sh
python3 /tmp/sf8008_remote_mapper.py install
```

On images that still have the old Sungate `/etc/sf8008-start.py` bridge setup,
`install` keeps using it and backs up the startup script and any existing
mapper script. On a newly installed image without that setup, `install`
creates everything it needs:

- `/etc/sf8008-remote-mapper.py` (the mapper)
- `/etc/sf8008-start.py` (starts the mapper)
- `/etc/init.d/sf8008-ir` with an `/etc/rc3.d/S99sf8008-ir` link
- `/etc/sf8008-keymap.py` (the Octagon keymap binder) and an `/etc/rc.local` hook

After later changes, run `install` again to reload the mapper. The installed copy is available after a reboot

```sh
python3 /etc/sf8008-remote-mapper.py list
python3 /etc/sf8008-remote-mapper.py install
```

To remove the mapper installation (your learned mapping is kept)

```sh
python3 /etc/sf8008-remote-mapper.py uninstall
```

The learned JSON is kept. The log is `/tmp/sf8008-remote-mapper.log`. The temporary copy in `/tmp` may disappear on reboot.

The init service waits for the GUI to start and lets the IR driver settle for 20 seconds before launching the mapper. After a reboot, give the box about a minute before using the remote.

## Apps (YouTube, Kodi)

Starting an app makes the GUI re-register the IR input device. When that happens the mapper reopens the new device and re-applies the Octagon EV_KEY keymap (`/etc/sf8008-keymap.py`) automatically. The log shows `IR receiver lost ... reattaching` followed by `Mapped 39 Octagon buttons`. A key pressed during the brief re-registration window can be missed; press it again. You can check the current keymap from the STB by running `/etc/sf8008-keymap.py` (it is safe to run again).

## Available actions and limits

```sh
python3 /tmp/sf8008_remote_mapper.py actions
```

Use the installed path after reboot. Play and Pause both use the interface's Play/Pause toggle. The tested Novaler profile has no verified separate Stop action. You can assign the physical Stop key to another supported action, or try learning a native command from a Novaler remote that actually performs Stop on your STB. A learned raw command only works if the interface recognizes it. F1–F4 are spare keys and can be assigned any supported action. The physical Context key is bound to the OPERATION action. Help has no GUI action, so it is not mapped.

To inspect translations without sending them to the interface

```sh
python3 /etc/sf8008-remote-mapper.py run --dry-run
```

Press Ctrl+C to exit. An already-running bridge can still react during a dry run.
