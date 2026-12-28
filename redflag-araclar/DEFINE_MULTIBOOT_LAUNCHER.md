# Define MultiBoot launcher (RedFlag Araçlar / Apps menu)

This adds a **Define MultiBoot** launcher entry to Define OS using the RedFlag
Araçlar plugin system (the built-in extension point behind the Apps-menu
“RedFlag Araçlar / Araçlar” tile).

When clicked, it launches Define MultiBoot through the signed guard:

```sh
/usr/local/define-multiboot/define-multiboot-guard --hotkey
```

This preserves Define MultiBoot ownership/signature verification and does **not**
modify any protected/signed Define MultiBoot file.

## Where it appears

**Apps menu → RedFlag Araçlar → Define MultiBoot**

`RedFlag Araçlar` is the existing Apps-grid tile (`app_id 61696`). The plugin is
shown inside that menu as a normal app tile.

## Why this method

- `bianbiang` app dispatch is fixed/built-in (hardcoded app-id handlers). The
  only config-extensible hook is `0xf100` (`RedFlag Araçlar`), which opens the
  local `rfekl` daemon/menu.
- `rfekl` is the official plugin mechanism (`/usr/local/redflag/araclar`,
  plugins in `/data/redflag/araclar/plugins/`).
- This does **not** patch `bianbiang`, does **not** change profile packages, and
  does **not** touch protected files.

Protected files intentionally left untouched (signed/manifested):

- `/usr/local/define-multiboot/define-multiboot`
- `/usr/local/define-multiboot/define-multiboot.sig`
- `/usr/local/define-multiboot/define-multiboot-guard`
- `/usr/local/define-multiboot/define-multiboot-hotkey`
- `/usr/local/define-multiboot/define-multiboot-audit`
- `/usr/local/define-multiboot/redflag-protected.manifest`
- `/usr/local/define-multiboot/rfv2-*`
- `/usr/local/define-allinone/allinone-switch`

The existing hotkey daemon (`define-multiboot-hotkey`) keeps working as before.

## Files

Plugin directory: `redflag-araclar/define-multiboot/`

```text
define-multiboot/
├── plugin.json   # rfekl manifest (format=redflag-eklenti, schema=1)
├── run.sh        # exec /usr/local/define-multiboot/define-multiboot-guard --hotkey
├── icon.png      # menu icon
└── en.json       # optional English description translation
```

`plugin.json`:

```json
{
  "format": "redflag-eklenti",
  "schema": 1,
  "id": "define-multiboot",
  "name": "Define MultiBoot",
  "version": "1.0.0",
  "author": "RedFlag",
  "description": "Define MultiBoot'u açar (imaj seçimi / çoklu önyükleme).",
  "type": "app",
  "run": "run.sh",
  "icon": "icon.png",
  "min_core": "0.3.0",
  "platforms": ["define"]
}
```

`run.sh`:

```sh
#!/bin/sh
exec /usr/local/define-multiboot/define-multiboot-guard --hotkey
```

## Prerequisites (fresh Define image)

1. Define MultiBoot installed and working on the image.
2. Signed guard present and executable:
   - `/usr/local/define-multiboot/define-multiboot-guard`
   - `/usr/local/define-multiboot/define-multiboot` + `.sig`
3. RedFlag Araçlar (`rfekl`) present (standard on Define Spider/Titan images):
   - `/usr/local/redflag/araclar/rfekl/`
   - service: `/etc/init.d/redflag-araclar`
4. Writable persistent data area: `/data/redflag/araclar/plugins/`

Quick check (telnet/ssh as root):

```sh
ls -l /usr/local/define-multiboot/define-multiboot-guard
ls -l /usr/local/redflag/araclar/rfekl/menu.py
ls -ld /data
```

## Install on a fresh image

### Option A — copy the plugin directory (recommended)

From your PC (replace `STB_IP`):

```sh
STB_IP=10.22.104.187

# create plugin dir on STB
ftp -inv "$STB_IP" <<'FTP'
user root root
mkdir /data/redflag/araclar
mkdir /data/redflag/araclar/plugins
mkdir /data/redflag/araclar/plugins/define-multiboot
cd /data/redflag/araclar/plugins/define-multiboot
binary
put redflag-araclar/define-multiboot/plugin.json plugin.json
put redflag-araclar/define-multiboot/run.sh run.sh
put redflag-araclar/define-multiboot/icon.png icon.png
put redflag-araclar/define-multiboot/en.json en.json
bye
FTP

# permissions
{ echo "root"; sleep 1; echo "root"; sleep 1;
  echo "chmod 755 /data/redflag/araclar/plugins/define-multiboot/run.sh";
  echo "chmod 644 /data/redflag/araclar/plugins/define-multiboot/plugin.json /data/redflag/araclar/plugins/define-multiboot/icon.png /data/redflag/araclar/plugins/define-multiboot/en.json";
  echo "ls -la /data/redflag/araclar/plugins/define-multiboot/";
  echo "exit"; sleep 1; } | nc -w 5 "$STB_IP" 23
```

Or with telnet only (manual): copy the three files to
`/data/redflag/araclar/plugins/define-multiboot/` and set modes as above.

### Option B — install the ZIP with `rfekl-cli`

Package:

```sh
cd redflag-araclar
python3 -m zipfile -c /tmp/define-multiboot.rfekl.zip define-multiboot
```

Copy ZIP to the STB (USB or FTP), then:

```sh
/usr/local/redflag/araclar/rfekl-cli kur /path/to/define-multiboot.rfekl.zip
```

The ZIP must contain a single top folder named `define-multiboot/` with
`plugin.json` inside it.

## Verify

1. On STB, confirm plugin is visible to rfekl:

```sh
cd /usr/local/redflag/araclar && /usr/bin/python3 - <<'PY'
import os,sys
sys.path.insert(0, os.getcwd())
from rfekl import core
for p in core.list_plugins(True):
    if p.id == 'define-multiboot':
        print(p.id, p.name, p.type, p.supported(), p._cmd('run'))
PY
```

Expected: `define-multiboot Define MultiBoot app True ['/bin/sh', '/data/redflag/araclar/plugins/define-multiboot/run.sh']`

2. On TV/UI: open **Apps → RedFlag Araçlar**. The **Define MultiBoot** tile
   should appear. Click it.
3. Define MultiBoot should open (launched via the signed guard). Exit DMB to
   return to the RedFlag Araçlar menu.
4. Confirm existing hotkey still works (long-press MENU, per normal DMB hotkey
   behavior).

## Logs / troubleshooting

- RedFlag Araçlar log: `/data/redflag/araclar/logs/araclar.log`
- DMB hotkey log: `/tmp/define-multiboot-hotkey.log`
- DMB security/guard log: `/tmp/define-multiboot-security.log`
- DMB app log: `/data/define-multiboot-last.log`

If the tile does not appear:

- Check directory name matches id: `/data/redflag/araclar/plugins/define-multiboot/plugin.json` -> `"id": "define-multiboot"`.
- Check `run.sh` is executable.
- Check rfekl service is running: `ps | grep rfekl` / `netstat -ln | grep 8098`.
- Check log: `tail -n 80 /data/redflag/araclar/logs/araclar.log`.

If DMB does not start:

- Test guard manually: `/usr/local/define-multiboot/define-multiboot-guard --verify-only; echo $?` (expect `0`).
- Test launch command manually: `/usr/local/define-multiboot/define-multiboot-guard --hotkey`.
- Do **not** edit signed DMB files; restore from a known-good image if signature verification fails.

## Uninstall

```sh
rm -rf /data/redflag/araclar/plugins/define-multiboot
```

Or from menu: open RedFlag Araçlar, select Define MultiBoot, press RED (remove)
— `rfekl` will refuse to remove built-ins but will remove user-installed plugins.
(If RED remove is used, it also runs the plugin uninstall hook if present; this
plugin has none.)

## Notes

- The plugin runs as an `app` (foreground). `rfekl` stops/freezes `bianbiang`
  while the menu is open and releases remote grab before launching the app, then
  resumes after the app exits. This matches normal `rfekl` app-plugin behavior.
- No DMB signature/ownership check is bypassed: the plugin calls the signed
  guard, not `define-multiboot` directly.
- The plugin lives in `/data` (persistent), so it is independent of Define
  profile packages under `/usr/local/profiles/packages/*` and survives normal
  profile switches.
