# bumble-uinput

An OpenWrt package feed: a Bluetooth LE keyboard or mouse as a uinput device, on a host kernel
without Bluetooth. Made for [superwrt](https://github.com/yoonsikp/superwrt)'s d0 compositor,
but nothing in it depends on superwrt.

| Package | What |
| --- | --- |
| `utils/bumble-uinput` | the service, and `/etc/init.d/bumble-uinput pair` |
| `lang/python3-bumble` | [Bumble](https://github.com/google/bumble) (the Bluetooth host stack, in Python) without its apps and tools, with pyee and libusb1 |
| `firmware/rtl8723d-bt-firmware` | the patch for a Realtek RTL8723D on its ROM firmware, from linux-firmware |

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
 procd starts it (at boot, and again whenever it exits)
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
 reset, and a Realtek chip on its ROM gets its patch
   |
   +-- no /etc/bumble-uinput/peer --> waits until stopped (see pair, below)
   |
   v paired
 connecting (no time limit), <------------------------------------+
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
 pairing: type the passkey on it ---failed-+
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
Any USB adapter that works without firmware. A Realtek chip on its ROM gets its patch first
(uploaded as Linux's btrtl does it), if the firmware package is installed. Tested: RTL8723DU
(`0bda:d723`).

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
```
Needs a Python with Bumble (`pip install bumble`); the privilege drop is tested only as root with
a user `bumble`.
