# bumble-uinput

An OpenWrt package feed: a Bluetooth LE keyboard or mouse as a uinput device, on a host kernel
without Bluetooth. Made for [superwrt](https://github.com/yoonsikp/superwrt)'s d0 compositor,
but nothing in it depends on superwrt.

| Package | What |
| --- | --- |
| `utils/bumble-uinput` | the service, and `/etc/init.d/bumble-uinput pair` |
| `lang/python3-bumble` | [Bumble](https://github.com/google/bumble) (the Bluetooth host stack, in Python) without its apps and tools, with pyee and libusb1 |
| `firmware/rtl-bt-firmware` | Realtek's USB Bluetooth patches and configs (`rtl_bt/`), from linux-firmware, with its links |
| `firmware/ibt-firmware-links` | the other names linux-firmware gives Intel's Bluetooth firmware (OpenWrt's `ibt-firmware` has only the files) |

## Use
In the OpenWrt tree's `feeds.conf`:
```
src-git bumble https://github.com/yoonsikp/bumble-uinput.git
```
then `./scripts/feeds update bumble && ./scripts/feeds install -a -p bumble`, and select
`bumble-uinput` (and the firmware package your adapter needs).

On the device, pair once: put the keyboard in pairing mode, pick it from the list (its number,
then Enter) and type the passkey shown on it:
```
/etc/init.d/bumble-uinput pair
```
From then on the service starts at boot and the keyboard is the uinput device `bumble-uinput`.
One device at a time. `logread -e bumble-uinput` shows what it does.

On superwrt, d0 takes it with `all_inputs` set to `1` (then any USB, Bluetooth or virtual input
device can type into d0), and only once d0 restarts after the service has started:
```
uci set d0.0.all_inputs=1
uci commit d0
/etc/init.d/d0 restart
```

## States
The service (`/etc/init.d/bumble-uinput start`, and at boot before d0):
```
 /etc/init.d/bumble-uinput start (at boot, before d0)
   |
   +-- no /etc/bumble-uinput/peer --> the adapter gets its firmware (as below), once: confined,
   |                                  no uinput device, nothing listens, the process ends
   |                                  (logged: "not paired"; see pair, below). No adapter
   |                                  at that moment: nothing
   v paired
 procd starts it (and again whenever it exits)
   |
   v
 uinput device created, its name in /var/run/bumble-uinput/device
   |                      (the init script waits up to 5 s for it, then d0 can start)
   v
 waiting for a USB Bluetooth adapter
   | found
   v
 confined: adapter file with dropped rights, no network, user bumble
   |
   v
 firmware: Qualcomm over USB, Intel in its bootloader, reset, Realtek on its ROM
   |
   v
 connecting (no time limit; listens 15 ms in every 60), <---------+
 already listening with the stored layout, if any                 |
   |                         |                                    |
   | keys stored             | no keys                            |
   v                         v                                    |
 encrypting --refused--> pairing   (refused: it forgot the keys,  |
   |                         |                                    |
   | encrypted               | paired   e.g. paired elsewhere)    |
   v                         v                                    |
 reading: HID service, report map, input reports (layout stored)  |
   |                                                              |
   v                                                              |
 serving: reports to the uinput device                            |
   |                                                              |
   | disconnected                                                 |
   v                                                              |
 wait 1 s --------------------------------------------------------+
   ^
   | (also when connecting, encrypting, pairing or reading fails)
```

`/etc/init.d/bumble-uinput pair`:
```
 service stopped (its device file removed)
   |
   v
 adapter opened, confined, firmware (as above, no uinput device)
   |
   v
 scanning (60 s): keyboards and mice in pairing mode listed as found
   |                                       |
   | its number typed                      | 60 s, nothing chosen
   | (without a terminal: the first found) |
   v                                       |
 pairing: type the passkey on it ---failed-+   (a hang-up: "disconnected during pairing")
   |                                       |
   | paired                                |
   v                                       |
 address in /etc/bumble-uinput/peer,       |
 keys in keys.json                         |
   |                                       |
   v                                       v
 service started again <-------------------+
```

## How it's confined
The launcher runs as root, briefly: it creates the uinput device, opens the USB Bluetooth
adapter's raw USB file and drops its rights on it (`USBDEVFS_DROP_PRIVILEGES`: only its Bluetooth
interfaces may be claimed; no kernel driver detached, no reset while another driver, e.g. the
chip's Wi-Fi, holds an interface). Then it leaves the network (an empty network namespace),
becomes the user `bumble` and sets no_new_privs; only after that is Bumble imported, with just
those two files. Pairing keys are in `/etc/bumble-uinput` (kept across sysupgrade).

The adapter's firmware sees the link keys and every key press: LE encryption runs in the
controller, as with any Bluetooth stack.

## Adapters
Any USB Bluetooth adapter. The ones that need firmware get it from `/lib/firmware`, loaded as
Linux loads it (`drivers/bluetooth`); a chip already running its firmware is left as it is:

| Chips | Firmware package | Loaded |
| --- | --- | --- |
| Realtek (RTL8723A/B/D, 8821A/C, 8761A/B/C, 8822B/C, 8852A/B/BT/C, 8851B, 8922A) | `rtl-bt-firmware` | on its ROM, after the reset: the patch for its ROM version (both file formats), and its config (btrtl.c) |
| Intel AX201, AX200, 9560, 9260, 8265 | `ibt-firmware-links` (pulls in `ibt-firmware`) | in its bootloader: its `.sfi` (e.g. `ibt-19-32-4.sfi` on many AX201s), booted, then its `.ddc` (btintel.c) |
| Intel AX210, AX211, BE200 | the same | Bumble's Intel driver |
| Qualcomm ROME (QCNFA222 and other QCA9377/QCA6174), WCN6855, WCN785x | `ar3k-firmware` | over USB before anything else: rampatch, then NVM (btusb.c) |
| CSR8510 and others | none | |

Not done: Intel's ROM-patched 7260/3160, Realtek's UART chips (none are USB).

Tested: RTL8723DU (`0bda:d723`). The rest is tested against stand-ins (`tests/firmware-test`).

The first adapter found is used. To use another one (e.g. a dongle, not a laptop's own), give
its id as `lsusb` shows it:
```
uci set bumble-uinput.main.adapter=0bda:d723
uci commit bumble-uinput
/etc/init.d/bumble-uinput restart
```
(In root's `/etc/config`, not `/etc/bumble-uinput`: that's the confined user's.)

## Tests
```
utils/bumble-uinput/tests/bumble-uinput-test
utils/bumble-uinput/tests/firmware-test [linux-firmware folder]
```
Need a Python with Bumble (`pip install bumble`). The privilege drop is tested only as root with
a user `bumble`; the firmware loaders also against the real files, given an unpacked
linux-firmware release.
