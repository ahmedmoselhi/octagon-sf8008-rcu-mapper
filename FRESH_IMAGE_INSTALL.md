# SF8008 fresh image install: RCU mapper + WiFi fix

Install both fixes on a freshly flashed Define / DefinePack image without any
HTTP server, Python server or `wget` on the STB. Files are copied from the PC
by pasting their base64 text into the STB's root Telnet shell, then the
install commands are run in Telnet.

Tested on Octagon SF8008 `10.22.104.61` (root/root) with DefinePack,
kernel 4.4.176.

## 1. Prepare files on the PC

From the repository directory on the PC:

```sh
base64 sf8008_remote_mapper.py | fold -w 76 > /tmp/sf8008_remote_mapper.b64
base64 sf8008-remote-map.json | fold -w 76 > /tmp/sf8008-remote-map.b64
sha256sum sf8008_remote_mapper.py sf8008-remote-map.json
```

Keep the `sha256sum` output; it is used to verify the copy. Open each `.b64`
file in a text editor, select all and copy it.

## 2. Paste the files into the STB Telnet shell

Connect to the STB by Telnet as `root` (password `root`).

Paste the **contents of `/tmp/sf8008_remote_mapper.b64`** between the `EOF`
markers. The decode uses Python 3, which is already installed because the
mapper itself requires it.

```sh
python3 -c 'import base64,sys; open("/tmp/sf8008_remote_mapper.py","wb").write(base64.b64decode(sys.stdin.read()))' <<'EOF'
<PASTE /tmp/sf8008_remote_mapper.b64 HERE>
EOF
```

Then paste the **contents of `/tmp/sf8008-remote-map.b64`**:

```sh
python3 -c 'import base64,sys; open("/etc/sf8008-remote-map.json","wb").write(base64.b64decode(sys.stdin.read()))' <<'EOF'
<PASTE /tmp/sf8008-remote-map.b64 HERE>
EOF
```

Verify the copied files against the PC `sha256sum` output:

```sh
sha256sum /tmp/sf8008_remote_mapper.py /etc/sf8008-remote-map.json
```

If a hash differs, repeat that paste step.

## 3. Install the RCU mapper service

```sh
chmod 755 /tmp/sf8008_remote_mapper.py
python3 /tmp/sf8008_remote_mapper.py install
```

`install` writes and starts:

- `/etc/sf8008-remote-mapper.py` (mapper)
- `/etc/sf8008-remote-map.json` (learned remote mapping, already pasted)
- `/etc/sf8008-start.py` (launcher)
- `/etc/init.d/sf8008-ir` + `/etc/rc3.d/S99sf8008-ir` (boot service)
- `/etc/sf8008-keymap.py` (39-button app keymap)
- `/etc/rc.local` keymap hook
- `/etc/sf8008-remote-mapper.install.json` (manifest)

The init service waits for the GUI process (`XI18N_OBJSs` or `bianbiang`)
and then 20 seconds for the IR driver before starting the mapper.

## 4. Add the WiFi GPIO0 fix and apply both fixes now

Back up `rc.local`, then insert the RTL8192EU power-on block before `exit 0`:

```sh
cp -a /etc/rc.local /etc/rc.local.bak.$(date +%Y%m%d%H%M%S)

python3 - <<'PY'
from pathlib import Path
p = Path('/etc/rc.local')
t = p.read_text()
block = (
    '# Power on the internal RTL8192EU WiFi module (WL power enable = GPIO0)\n'
    'if [ -d /sys/class/gpio ]; then\n'
    '    echo 0 > /sys/class/gpio/export 2>/dev/null || true\n'
    '    echo out > /sys/class/gpio/gpio0/direction 2>/dev/null || true\n'
    '    echo 1 > /sys/class/gpio/gpio0/value 2>/dev/null || true\n'
    'fi\n'
    'modprobe 8192eu 2>/dev/null || true\n'
)
if 'RTL8192EU WiFi' not in t:
    i = t.rfind('\nexit 0\n')
    if i >= 0:
        t = t[:i] + '\n' + block + t[i:]
    else:
        t = t.rstrip('\n') + '\n' + block
    p.write_text(t)
PY

chmod 755 /etc/rc.local
sh -n /etc/rc.local
/etc/rc.local
```

Running `/etc/rc.local` applies the keymap and WiFi fix immediately. It is
also executed automatically at every boot by `/etc/rc3.d/S99rc.local`.

## 5. Verify

Wait about 25 seconds for the mapper service to finish its startup delay:

```sh
sleep 25
ps -ef | grep -E 'sf8008-remote-mapper|bianbiang' | grep -v grep
cat /tmp/sf8008-remote-mapper.log
cat /tmp/sf8008-keymap.log
```

Expected mapper log:

```text
sf8008-ir: starting mapper at uptime ...s
Mapped 39 Octagon buttons on /dev/input/event0
SF8008 mapper running on /dev/input/event0
```

Check WiFi hardware:

```sh
lsusb | grep 0bda          # 0bda:818b RTL8192EU
ip link show wlan0
devmem 0xf8b203fc          # bit 0 = 1 (example: 0x00000007)
cat /sys/class/gpio/gpio0/value
```

Expected: `0bda:818b` is listed, `wlan0` exists, GPIO0 value is `1`.
WiFi network credentials (SSID/password) still need to be configured in the
image; this fix only powers and loads the hardware.

## 6. Reboot behavior

After a reboot, both fixes start automatically:

- `/etc/rc3.d/S99rc.local` runs `/etc/rc.local`:
  keymap binder + GPIO0 high + `modprobe 8192eu`
- `/etc/rc3.d/S99sf8008-ir` starts the mapper after the GUI has started and
  the 20-second settle delay has passed

Give the box about one minute after reboot before using the remote.

## Rollback

Remove the mapper service (learned map is kept):

```sh
python3 /etc/sf8008-remote-mapper.py uninstall
```

Remove only the WiFi boot block by restoring the `rc.local` backup made in
step 4 (the backup includes the mapper keymap hook):

```sh
cp -a /etc/rc.local.bak.<timestamp> /etc/rc.local
chmod 755 /etc/rc.local
```

See [`SF8008_mapper_guide.md`](SF8008_mapper_guide.md) and
[`SF8008_WiFi_RTL8192EU_GPIO0_fix.md`](SF8008_WiFi_RTL8192EU_GPIO0_fix.md)
for details and troubleshooting.
