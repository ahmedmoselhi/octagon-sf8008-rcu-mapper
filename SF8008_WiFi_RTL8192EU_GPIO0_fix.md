# SF8008 / Sungate Titan internal WiFi fix (RTL8192EU, GPIO0 power enable)

Applies to: Define 7.0 / DefinePack / Sungate images on the Octagon SF8008
family and Sungate Titan rebrands (HiSilicon Hi3798MV200, kernel 4.4.176).

## Summary

The internal WiFi module is a **Realtek RTL8192EU USB** device
(`0bda:818b`), wired to the **EHCI root port 2** (`1-2`) of the SoC.

Its **WL power enable is SoC GPIO0**. If GPIO0 is not driven high, the
module never pulls up the USB bus, so it never appears in `lsusb` and no
driver can bind. This is why loading `8192eu.ko`, firmware, or SDIO drivers
has no effect on such an image.

The fix: drive GPIO0 high at boot, then let the normal `8192eu` USB driver
load.

## Symptoms

- `lsusb` does **not** list `0bda:818b`.
- No `wlan0` in `ip link` / `ifconfig -a`.
- WiFi menu in the GUI shows no interface.
- The internal 4-port USB hub and the EHCI root port 2 show no connected
  device.
- Loading `8192eu` succeeds but does nothing:
  `usbcore: registered new interface driver rtl8192eu`
  with no `usb 1-2: new high-speed USB device`.
- SDIO drivers (`rtl8822bs`, `uwe5621`, `mt7668`) are irrelevant here -
  this module is USB.

## How to confirm it is the GPIO power pin

Use a working image on the same box (e.g. another Define slot) for
comparison.

1. On the working image:
   ```sh
   lsusb                      # 0bda:818b RTL8192EU on 1-2
   lsmod | grep 8192eu
   ip link show wlan0
   cat /sys/kernel/debug/gpio
   ```
2. Dump GPIO bank state on both images (PL061 banks start at `f8b20000`):
   ```sh
   # data register (offset 0x3fc), direction register (offset 0x400)
   devmem 0xf8b203fc
   devmem 0xf8b20400
   ```
   On the working image GPIO0 was `out hi` (`data = 0x...1`,
   `dir = 0x...1`). On the broken image it was `out lo`.
3. Prove it by toggling GPIO0 on the working image (reversible):
   ```sh
   devmem 0xf8b203fc 32 0x00000006   # GPIO0 low  -> USB disconnect
   devmem 0xf8b203fc 32 0x00000007   # GPIO0 high -> re-enumeration
   ```
   Expected kernel log:
   ```
   usb 1-2: USB disconnect, device number 3
   usb 1-2: new high-speed USB device number 4 using ehci-platform
   Bus 001 Device 004: ID 0bda:818b Realtek RTL8192EU ...
   ```
   `wlan0` is recreated automatically.

Note: `0x00000007` also keeps the other GPIO0-bank bits as they were on
this board. Prefer reading the current value and OR-ing bit 0:
`v=$(devmem 0xf8b203fc); devmem 0xf8b203fc 32 $((v | 1))`.

## Permanent fix

To apply this directly on the currently running fresh image by copy/paste over
Telnet (together with the RCU mapper and `rc.local` insertion), follow
[`FRESH_IMAGE_INSTALL.md`](FRESH_IMAGE_INSTALL.md).

To edit `rc.local` in a target rootfs from another running slot, proceed here.

1. Find the target rootfs partition, e.g.:
   ```sh
   cat /proc/cmdline | tr ' ' '\n' | grep root=
   # root=/dev/sdc57
   ```
2. Mount it (from another running image):
   ```sh
   mkdir -p /mnt/target
   mount /dev/sdc57 /mnt/target
   cp -a /mnt/target/etc/rc.local /mnt/target/etc/rc.local.bak
   ```
3. Add this block to `/mnt/target/etc/rc.local` **before** the GUI starts,
   keeping any existing lines (e.g. the RCU mapper) intact:
   ```sh
   # Power on the internal RTL8192EU WiFi module (WL power enable = GPIO0)
   if [ -d /sys/class/gpio ]; then
       echo 0 > /sys/class/gpio/export 2>/dev/null || true
       echo out > /sys/class/gpio/gpio0/direction 2>/dev/null || true
       echo 1 > /sys/class/gpio/gpio0/value 2>/dev/null || true
   fi
   modprobe 8192eu 2>/dev/null || true
   ```
   Keep `|| true` if rc.local starts with `#!/bin/sh -e`.
4. Keep the file executable, sync, unmount:
   ```sh
   chmod 755 /mnt/target/etc/rc.local
   sync
   umount /mnt/target
   ```
5. Reboot into the target image.

### Fallback if GPIO0 is already claimed by a driver

If `export` fails with `Device or resource busy`, use the register directly
(PL061 data register `0xf8b203fc`, bit 0):
```sh
v=$(devmem 0xf8b203fc)
devmem 0xf8b203fc 32 $((v | 1))
```
Better: find the driver that owns the pin and configure it there instead.

## Verification after reboot

```sh
devmem 0xf8b203fc                 # bit0 = 1
cat /sys/class/gpio/gpio0/value   # 1
cat /sys/class/gpio/gpio0/direction # out
lsusb | grep 818b                # 0bda:818b
lsmod | grep 8192eu
ip link show wlan0
ifconfig wlan0 up
iwlist wlan0 scan | grep -E 'ESSID|Signal level' | head
```

Also confirm unrelated services survived, e.g. the RCU mapper:
```sh
tail -5 /tmp/sf8008-remote-mapper.log
```

## Rollback

```sh
mount /dev/sdc57 /mnt/target
cp -a /mnt/target/etc/rc.local.bak /mnt/target/etc/rc.local
sync
umount /mnt/target
```

## Notes for similar images

- The GPIO number is board-specific. Do not blindly use GPIO0:
  compare a working image and a broken image on the same board, looking for
  a pin that is high in the working one, then toggle it while watching
  `lsusb`.
- `f8b20NNN` bank layout: `+0x3fc` = data, `+0x400` = direction.
  Bank 0 = GPIO 0-7. A GPIO `N` lives in bank `N/8`, bit `N%8`.
- The RTL8192EU driver and firmware are standard:
  `/lib/modules/4.4.176/kernel/drivers/net/wireless/8192eu.ko`
  and `/lib/firmware/rtlwifi/rtl8192eu_nic.bin`.
- The RTL8822CU (dual-band + BT) variant is also USB. The same method
  applies; only the power GPIO and driver (`88x2cu`) differ.
- Do not disturb the SDIO host (`mmc2`) or the RCU mapper when applying
  this fix.
