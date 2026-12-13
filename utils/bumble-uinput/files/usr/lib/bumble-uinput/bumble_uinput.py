"""bumble-uinput's Bluetooth side, imported by /usr/libexec/bumble-uinput once it runs as the user
bumble, without network: Bumble (the Bluetooth host stack, in Python) on an already-opened adapter,
a keyboard or mouse (HID over GATT) decoded with its report map, written to an already-created
uinput device.
"""
import asyncio
import json
import os
import struct
import sys
import traceback
from dataclasses import dataclass, field

import usb1
from bumble import hci
from bumble.core import UUID, AdvertisingData
from bumble.device import ConnectionParametersPreferences, Device, DeviceConfiguration, Peer
from bumble.drivers import rtk
from bumble.host import Host
from bumble.keys import JsonKeyStore
from bumble.pairing import PairingConfig, PairingDelegate
from bumble.transport.usb import UsbPacketSink, UsbPacketSource, UsbTransport, find_endpoints

SCROLL = 10    # scroll per unit of movement while the middle button is held (120: a wheel notch)
# How long the link may go without a packet before it counts as lost (Bumble's default: 720 ms)
SUPERVISION_TIMEOUT = 6000   # ms
FIRMWARE = "/lib/firmware/rtl_bt"

# Keyboard page usage -> Linux key code, as the kernel's hid-input maps them
HID_KEYS = [
    0, 0, 0, 0, 30, 48, 46, 32, 18, 33, 34, 35, 23, 36, 37, 38,
    50, 49, 24, 25, 16, 19, 31, 20, 22, 47, 17, 45, 21, 44, 2, 3,
    4, 5, 6, 7, 8, 9, 10, 11, 28, 1, 14, 15, 57, 12, 13, 26,
    27, 43, 43, 39, 40, 41, 51, 52, 53, 58, 59, 60, 61, 62, 63, 64,
    65, 66, 67, 68, 87, 88, 99, 70, 119, 110, 102, 104, 111, 107, 109, 106,
    105, 108, 103, 69, 98, 55, 74, 78, 96, 79, 80, 81, 75, 76, 77, 71,
    72, 73, 82, 83, 86, 127, 116, 117, 183, 184, 185, 186, 187, 188, 189, 190,
    191, 192, 193, 194,
]
MODIFIERS = [29, 42, 56, 125, 97, 54, 100, 126]   # usages 0xE0-0xE7: left Ctrl ... right Super
# Consumer page usage -> Linux key code (media, volume, brightness and the like)
CONSUMER = {
    0x30: 116, 0x32: 142, 0x6F: 225, 0x70: 224, 0xB5: 163, 0xB6: 165, 0xB7: 166, 0xB8: 161,
    0xCD: 164, 0xE2: 113, 0xE9: 115, 0xEA: 114, 0x183: 171, 0x18A: 155, 0x192: 140,
    0x221: 217, 0x223: 172, 0x224: 158, 0x225: 159, 0x227: 173,
}
KEYBOARD, BUTTON, CONSUMER_PAGE = 0x07, 0x09, 0x0C
BTN_LEFT, BTN_MIDDLE = 0x110, 0x112   # button n is BTN_LEFT + n - 1
X, Y, WHEEL, PAN = (0x01, 0x30), (0x01, 0x31), (0x01, 0x38), (0x0C, 0x238)
ERROR_ROLLOVER = (KEYBOARD, 0x01)   # "too many keys held": the report says nothing

# linux/input-event-codes.h
EV_SYN, EV_KEY, EV_REL = 0, 1, 2
REL_X, REL_Y, REL_HWHEEL, REL_WHEEL, REL_WHEEL_HI_RES, REL_HWHEEL_HI_RES = 0, 1, 6, 8, 0x0B, 0x0C

HID_SERVICE = UUID.from_16_bits(0x1812)
PROTOCOL_MODE = UUID.from_16_bits(0x2A4E)
REPORT_MAP = UUID.from_16_bits(0x2A4B)
REPORT = UUID.from_16_bits(0x2A4D)
REPORT_REFERENCE = UUID.from_16_bits(0x2908)


def log(message):
    print(f"bumble-uinput: {message}", flush=True)


# ---- The report map and the reports ----

class Field:
    """One input item of a report: COUNT values of SIZE bits from bit OFFSET on."""

    def __init__(self, offset, size, count, usages, first, last, minimum, maximum, flags):
        self.offset, self.size, self.count = offset, size, count
        self.usages, self.first, self.last = usages, first, last   # a list, or a range first..last
        self.minimum, self.maximum = minimum, maximum
        self.constant, self.variable = flags & 1, flags & 2

    def usage(self, index):
        """(page, usage) of value INDEX, or None."""
        if self.usages:
            return self.usages[min(index, len(self.usages) - 1)]   # the last one repeats
        if self.first and self.first[1] + index <= self.last[1]:
            return self.first[0], self.first[1] + index
        return None


def parse_report_map(data):
    """HID report descriptor -> {report ID: [input fields]} (ID 0: the device numbers none)."""
    reports, offsets, stack = {}, {}, []
    page = minimum = maximum = size = count = report_id = 0
    usages, first, last = [], None, None
    i = 0
    while i < len(data):
        prefix = data[i]
        if prefix == 0xFE:   # long item: skipped
            i += 3 + data[i + 1]
            continue
        length = (0, 1, 2, 4)[prefix & 3]
        raw = int.from_bytes(data[i + 1:i + 1 + length], "little")
        value = raw - (1 << 8 * length) if length and raw >> (8 * length - 1) else raw
        kind, tag = prefix >> 2 & 3, prefix >> 4
        i += 1 + length
        if kind == 1:   # global item
            if tag == 0:
                page = raw
            elif tag == 1:
                minimum = value
            elif tag == 2:
                maximum = value if minimum < 0 else raw
            elif tag == 7:
                size = raw
            elif tag == 8:
                report_id = raw
            elif tag == 9:
                count = raw
            elif tag == 10:
                stack.append((page, minimum, maximum, size, count, report_id))
            elif tag == 11 and stack:
                page, minimum, maximum, size, count, report_id = stack.pop()
        elif kind == 2:   # local item: a 4-byte usage carries its own page
            usage = (raw >> 16, raw & 0xFFFF) if length == 4 else (page, raw)
            if tag == 0:
                usages.append(usage)
            elif tag == 1:
                first = usage
            elif tag == 2:
                last = usage
        elif kind == 0:   # main item
            if tag == 8:   # input
                offset = offsets.get(report_id, 0)
                reports.setdefault(report_id, []).append(
                    Field(offset, size, count, usages, first, last, minimum, maximum, raw))
                offsets[report_id] = offset + size * count
            usages, first, last = [], None, None   # local items last until the next main item
    return reports


def decode(fields, data):
    """A report -> (the usages held, {axis: value}), or None if it says nothing."""
    held, axes, bits = set(), {}, int.from_bytes(data, "little")
    for field_ in fields:
        if field_.constant:
            continue
        for n in range(field_.count):
            start = field_.offset + n * field_.size
            if start + field_.size > 8 * len(data):
                break
            value = bits >> start & ((1 << field_.size) - 1)
            if field_.minimum < 0 and value >> (field_.size - 1):
                value -= 1 << field_.size
            if field_.variable:   # one value per usage: an axis, or pressed or not
                usage = field_.usage(n)
                if usage in (X, Y, WHEEL, PAN):
                    axes[usage] = value
                elif value and usage:
                    held.add(usage)
            elif field_.minimum <= value <= field_.maximum:   # an array: the value names what's held
                usage = field_.usage(value - field_.minimum)
                if usage == ERROR_ROLLOVER:
                    return None
                if usage and usage[1]:
                    held.add(usage)
    return held, axes


def key_code(usage):
    page, number = usage
    if page == KEYBOARD:
        if 0xE0 <= number <= 0xE7:
            return MODIFIERS[number - 0xE0]
        return HID_KEYS[number] if number < len(HID_KEYS) else None
    if page == CONSUMER_PAGE:
        return CONSUMER.get(number)
    return None


# ---- uinput ----

class Uinput:
    """Events to the uinput device (created by the launcher): keys go at once, pointer events
    at frame(). Wheels in high-resolution units (120: a notch), the classic wheel events derived."""

    def __init__(self, fd):
        self.fd, self.pending, self.rest = fd, [], [0, 0]

    def write(self, events):
        events = events + [(EV_SYN, 0, 0)]   # SYN_REPORT
        os.write(self.fd, b"".join(struct.pack("llHHi", 0, 0, *event) for event in events))

    def key(self, code, pressed):
        self.write([(EV_KEY, code, 1 if pressed else 0)])

    def button(self, button, pressed):
        self.pending.append((EV_KEY, button, 1 if pressed else 0))

    def motion(self, dx, dy):
        self.pending += [(EV_REL, REL_X, dx), (EV_REL, REL_Y, dy)]

    def scroll(self, vertical, horizontal):
        for axis, value, high, classic in ((0, vertical, REL_WHEEL_HI_RES, REL_WHEEL),
                                            (1, horizontal, REL_HWHEEL_HI_RES, REL_HWHEEL)):
            if value:
                self.pending.append((EV_REL, high, value))
                self.rest[axis] += value
                notches = int(self.rest[axis] / 120)
                if notches:
                    self.pending.append((EV_REL, classic, notches))
                    self.rest[axis] -= notches * 120

    def frame(self):
        if self.pending:
            self.write(self.pending)
            self.pending = []


class Session:
    """The device's reports in, key presses and pointer events out."""

    def __init__(self, out):
        self.out, self.reports, self.held = out, {}, {}
        self.keys, self.buttons, self.wheel, self.scrolled = set(), set(), False, False

    def use(self, reports):
        """The device's report map, parsed: {report ID: fields}."""
        self.reports, self.held = reports, {}
        self.wheel = any(field_.usage(n) == WHEEL for fields in reports.values()
                         for field_ in fields if field_.variable for n in range(field_.count))

    def report(self, report_id, data):
        decoded = decode(self.reports.get(report_id, []), data)
        if decoded is None:
            return
        held, axes = decoded
        self.held[report_id] = held   # each report keeps its own keys (letters, media, buttons)
        everything = set().union(*self.held.values())
        self.press({code for usage in everything if (code := key_code(usage))})
        buttons = {BTN_LEFT + number - 1 for page, number in everything if page == BUTTON and 1 <= number <= 8}
        if axes or buttons != self.buttons:
            self.point(buttons, axes)

    def press(self, keys):
        # Modifiers go down before the other keys and come up after them (Shift+h in one report)
        for code in sorted(self.keys - keys, key=lambda code: code in MODIFIERS):
            self.out.key(code, False)
        for code in sorted(keys - self.keys, key=lambda code: code not in MODIFIERS):
            self.out.key(code, True)
        self.keys = keys

    def point(self, buttons, axes):
        dx, dy = axes.get(X, 0), axes.get(Y, 0)
        wheel, pan = axes.get(WHEEL, 0), axes.get(PAN, 0)
        middle = BTN_MIDDLE in buttons
        if middle and (dx or dy) and not self.wheel:   # middle + movement: scroll, like a ThinkPad
            self.out.scroll(-dy * SCROLL, dx * SCROLL)
            self.scrolled = True
        elif dx or dy:
            self.out.motion(dx, dy)
        if wheel or pan:
            self.out.scroll(wheel * 120, pan * 120)
            self.scrolled = self.scrolled or middle
        # The middle button clicks on release, unless it scrolled (as the kernel's hid-lenovo does)
        for button in sorted(buttons ^ self.buttons):
            if button != BTN_MIDDLE:
                self.out.button(button, button in buttons)
            elif not middle:
                if not self.scrolled:
                    self.out.button(BTN_MIDDLE, True)
                    self.out.button(BTN_MIDDLE, False)
                self.scrolled = False
        self.out.frame()
        self.buttons = buttons

    def release(self):
        """Nothing stays held across a disconnect."""
        self.press(set())
        for button in sorted(self.buttons - {BTN_MIDDLE}):
            self.out.button(button, False)
        self.out.frame()
        self.held, self.buttons, self.scrolled = {}, set(), False


# ---- The adapter ----

def transport(fd):
    """Bumble's USB transport on the adapter's opened raw USB file FD (no device search)."""
    context = usb1.USBContext(with_device_discovery=False)
    context.open()
    handle = context.wrapSysDevice(fd)
    device = handle.getDevice()
    endpoints = find_endpoints(device, False)
    if endpoints is None:
        sys.exit("bumble-uinput: the adapter has no Bluetooth interface")
    _, acl, sco, interrupt_in, bulk_in, isochronous_in, bulk_out, isochronous_out = endpoints
    metadata = {"vendor_id": device.getVendorID(), "product_id": device.getProductID()}
    source = UsbPacketSource(handle, metadata, interrupt_in, bulk_in, isochronous_in)
    sink = UsbPacketSink(handle, bulk_out, isochronous_out, acl.getNumber())
    return UsbTransport(context, handle, acl, sco, source, sink)


# The download command with the piece's real length (Bumble's always carries 252 bytes)
@hci.HCI_SyncCommand.sync_command(rtk.HCI_RTK_Download_ReturnParameters)
@dataclass
class HCI_RTK_Download_Command(hci.HCI_SyncCommand[rtk.HCI_RTK_Download_ReturnParameters]):
    index: int = field(metadata=hci.metadata(1))
    payload: bytes = field(metadata=hci.metadata("*"))


def pieces(payload):
    """[(index, data)] as Linux's btrtl.c rtl_download_firmware makes them: length / 252 + 1
    pieces, numbered 0 to 0x7f and then from 1 again, the last one marked with 0x80. (Bumble's
    own uploader numbers from 0 again and pads the last piece: an RTL8723D doesn't take that.)"""
    count = len(payload) // 252 + 1
    result = []
    for n in range(count):
        index = n if n < 0x80 else (n - 0x80) % 0x7F + 1
        if n == count - 1:
            index |= 0x80
        result.append((index, payload[n * 252:(n + 1) * 252]))
    return result


async def patch_realtek(host, folder=FIRMWARE):
    """A Realtek chip still on its ROM firmware: its patch from FOLDER, if there."""
    before = await host.send_sync_command(hci.HCI_Read_Local_Version_Information_Command())
    info = rtk.Driver.find_driver_info(before.hci_version, before.hci_subversion, before.lmp_subversion)
    if info is None:   # not Realtek, or already patched
        return
    path = os.path.join(folder, info.fw_name)
    if not os.path.exists(path):
        log(f"Realtek chip on its ROM firmware: no {path}, running on the ROM")
        return
    rom_version = 0
    if info.has_rom_version:
        response = await host.send_sync_command_raw(rtk.HCI_RTK_Read_ROM_Version_Command())
        rom_version = response.return_parameters.version
    patch = next((data for chip_id, data, _ in rtk.Firmware(open(path, "rb").read()).patches
                  if chip_id == rom_version + 1), None)
    if patch is None:
        log(f"{info.fw_name} has no patch for ROM version {rom_version}, running on the ROM")
        return
    config_path = os.path.join(folder, info.config_name) if info.config_name else None
    config = open(config_path, "rb").read() if config_path and os.path.exists(config_path) else b""
    for n, (index, data) in enumerate(pieces(patch + config)):
        response = await host.send_sync_command_raw(HCI_RTK_Download_Command(index=index, payload=data))
        if response.return_parameters.status != hci.HCI_SUCCESS:
            raise RuntimeError(f"firmware piece {n} refused")
    after = await host.send_sync_command(hci.HCI_Read_Local_Version_Information_Command())
    log(f"Realtek firmware {info.fw_name} loaded (version {after.hci_subversion:04X}{after.lmp_subversion:04X})")


# ---- Bluetooth ----

class Passkey(PairingDelegate):
    """Pairing: we show the passkey, the keyboard types it."""

    def __init__(self):
        super().__init__(io_capability=PairingDelegate.DISPLAY_OUTPUT_ONLY)

    async def display_number(self, number, digits):
        log(f"type {number:0{digits}d} on the keyboard, then Enter")


def reported(handler):
    """HANDLER for one report, its errors printed: inside Bumble, they would end the link unseen."""
    def handle(report):
        try:
            handler(report)
        except Exception:
            traceback.print_exc()
    return handle


def setup(device, keys_json):
    device.keystore = JsonKeyStore.from_device(device, filename=keys_json)
    # The identity given to the keyboard is the address we connect from, not the adapter's
    # public one: a bonded keyboard reconnects only to the identity it stored
    device.pairing_config_factory = lambda connection: PairingConfig(
        sc=True, mitm=True, bonding=True, delegate=Passkey(),
        identity_address_type=PairingConfig.AddressType.RANDOM)


def without_twin_replies(host):
    """The patched RTL8723D firmware answers LE "enable encryption" (0x2019) twice: first tagged as
    a vendor command (0xFC19), then properly. Bumble takes the first as the answer and then has
    nowhere for the second. The vendor-tagged twin is dropped here; if no proper answer follows in
    half a second, it's given on after all (as Bumble would have)."""
    original = host.on_command_processed

    def on_command_processed(event):
        pending = host.pending_command
        twin = pending and 0xFC00 | (pending.op_code & 0x3FF)   # the same command number, as a vendor one
        if pending is not None and twin != pending.op_code and event.command_opcode == twin:
            def late():
                if host.pending_command is pending:
                    original(event)
            asyncio.get_running_loop().call_later(0.5, late)
            return None
        return original(event)
    host.on_command_processed = on_command_processed


def listen(gatt_client, inputs, callbacks, session):
    """A listener on each input report handle in INPUTS ({handle: report ID}): the same callback
    object for a handle every time (the subscription later adds it again: a set, no duplicate)."""
    for handle, report_id in inputs.items():
        if handle not in callbacks:
            callbacks[handle] = reported(lambda data, report_id=report_id: session.report(report_id, data))
        gatt_client.notification_subscribers.setdefault(handle, set()).add(callbacks[handle])


def load_layout(path, address):
    """The report map and input reports stored for ADDRESS, or None."""
    try:
        with open(path) as f:
            layout = json.load(f)
    except (OSError, ValueError):
        return None
    if layout.get("address") != address:
        return None
    return bytes.fromhex(layout["report_map"]), {int(handle): report_id for handle, report_id in layout["inputs"].items()}


async def serve(device, address, session, layout_path=None):
    """Connect to the device at ADDRESS and pass its reports on, until it disconnects. With the
    layout stored at LAYOUT_PATH (from the last connection), its reports are taken from the start:
    a bonded keyboard sends them as soon as the link is encrypted (the key that woke it too)."""
    parameters = {hci.Phy.LE_1M: ConnectionParametersPreferences(supervision_timeout=SUPERVISION_TIMEOUT)}
    connection = await device.connect(address, connection_parameters_preferences=parameters, timeout=None)
    gatt_client, callbacks = Peer(connection).gatt_client, {}
    stored = load_layout(layout_path, address) if layout_path else None
    if stored:
        session.use(parse_report_map(stored[0]))
        listen(gatt_client, stored[1], callbacks, session)
    if await device.keystore.get(str(connection.peer_address)):
        try:
            await connection.encrypt()
        except Exception as error:   # it forgot us, e.g. paired elsewhere: pair again
            log(f"stored keys refused ({error}), pairing again")
            await connection.pair()
    else:
        await connection.pair()
    services = await gatt_client.discover_service(HID_SERVICE)
    if not services:
        raise RuntimeError(f"{address} has no HID service")
    hid = services[0]
    await hid.discover_characteristics()
    if mode := hid.get_characteristics_by_uuid(PROTOCOL_MODE):
        await mode[0].write_value(b"\x01")   # report protocol, the default (undoes an earlier boot mode)
    report_map = hid.get_characteristics_by_uuid(REPORT_MAP)
    if not report_map:
        raise RuntimeError(f"{address} has no report map")
    report_map_value = await report_map[0].read_value()
    inputs = {}
    for report in hid.get_characteristics_by_uuid(REPORT):
        await report.discover_descriptors()
        reference = report.get_descriptor(REPORT_REFERENCE)
        if reference is None:
            continue
        report_id, kind = (await reference.read_value())[:2]
        if kind == 1:   # an input report
            inputs[report.handle] = report_id
    if not inputs:
        raise RuntimeError(f"{address} has no input reports")
    if stored != (report_map_value, inputs):   # new, or changed (e.g. its firmware): as it is now
        for handle, callback in callbacks.items():
            gatt_client.notification_subscribers.get(handle, set()).discard(callback)
        callbacks.clear()
        session.use(parse_report_map(report_map_value))
        if layout_path:
            with open(layout_path, "w") as f:
                json.dump({"address": address, "report_map": report_map_value.hex(),
                           "inputs": {str(handle): report_id for handle, report_id in inputs.items()}}, f)
    listen(gatt_client, inputs, callbacks, session)
    for report in hid.get_characteristics_by_uuid(REPORT):
        if report.handle in inputs:   # turns notifications on (they may be on already, from the bond)
            await gatt_client.subscribe(report, callbacks[report.handle])
    log(f"{address} connected")
    reason = []
    connection.on(connection.EVENT_DISCONNECTION, reason.append)
    await connection.sustain()
    if reason:
        log(f"{address} disconnected: {hci.HCI_Constant.error_name(reason[0])}")


async def bridge(device, address, session, layout_path=None):
    """serve(), again after every disconnect or failed attempt."""
    while True:
        try:
            await serve(device, address, session, layout_path)
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise   # we're being stopped
            log("the device hung up during the attempt")   # Bumble cancels pairing or encryption
        except Exception as error:   # a failed connection or pairing: wait for the next one
            log(str(error))
        session.release()
        await asyncio.sleep(1)


async def started(fd, state):
    """The adapter on FD, its firmware patched, as a powered Bumble device with its key store."""
    usb = transport(fd)
    host = Host(usb.source, usb.sink)
    without_twin_replies(host)
    await host.reset(driver_factory=None)   # Bumble's own Realtek uploader stays out
    try:
        await patch_realtek(host)
    except Exception as error:   # on the ROM it works too, if less well: better than stopping
        log(f"firmware not loaded ({error}), running on the ROM")
    device = Device(config=DeviceConfiguration.from_file(os.path.join(state, "device.json")), host=host)
    await device.power_on()
    setup(device, os.path.join(state, "keys.json"))
    return usb, device


async def serve_paired(device, out, state):
    """The paired device's keys and pointer to OUT, for good."""
    peer = os.path.join(state, "peer")
    if not os.path.exists(peer):
        log("nothing paired yet: /etc/init.d/bumble-uinput pair")
        await asyncio.Event().wait()
    await bridge(device, open(peer).read().strip(), Session(out), os.path.join(state, "layout.json"))


async def find_and_pair(device, state, seconds=60, choices=sys.stdin, interactive=None):
    """List the keyboards and mice in pairing mode (advertising the HID service) as they're found,
    pair with the one whose number is typed (the first one found, without a terminal), and remember
    it as the device to serve."""
    loop = asyncio.get_running_loop()
    found, chosen = [], loop.create_future()   # found: [address, name]
    interactive = choices.isatty() if interactive is None else interactive

    def advertisement(ad):
        uuids = (ad.data.get(AdvertisingData.COMPLETE_LIST_OF_16_BIT_SERVICE_CLASS_UUIDS) or []) + \
                (ad.data.get(AdvertisingData.INCOMPLETE_LIST_OF_16_BIT_SERVICE_CLASS_UUIDS) or [])
        name = ad.data.get(AdvertisingData.COMPLETE_LOCAL_NAME) or ad.data.get(AdvertisingData.SHORTENED_LOCAL_NAME)
        known = next((entry for entry in found if entry[0] == ad.address), None)
        if known:
            if name and known[1] == "?":   # its name came in a later packet (the scan response)
                known[1] = name
                print(f"{found.index(known) + 1}. is {name}", flush=True)
        elif HID_SERVICE in uuids and ad.is_connectable:
            found.append([ad.address, name or "?"])
            print(f"{len(found)}. {name or '?'} ({ad.address})", flush=True)
            if not interactive and not chosen.done():
                chosen.set_result(0)

    def typed():
        line = choices.readline().strip()
        if line.isdigit() and 1 <= int(line) <= len(found):
            if not chosen.done():
                chosen.set_result(int(line) - 1)
        elif line or not found:
            log(f"type a number from the list (1 to {len(found)}), then Enter" if found else
                "nothing found yet: put it in pairing mode")

    device.on(device.EVENT_ADVERTISEMENT, advertisement)
    if interactive:
        loop.add_reader(choices, typed)
        log(f"looking for keyboards and mice in pairing mode ({seconds} s): type the number of yours, then Enter")
    else:
        log(f"looking for a keyboard or mouse in pairing mode ({seconds} s)")
    await device.start_scanning()
    try:
        index = await asyncio.wait_for(chosen, seconds)
    except asyncio.TimeoutError:
        sys.exit("bumble-uinput: " + ("nothing chosen" if found else "none found; is it in pairing mode?"))
    finally:
        if interactive:
            loop.remove_reader(choices)
    await device.stop_scanning()
    address, name = found[index]
    log(f"pairing with {name} ({address})")
    connection = await device.connect(address)
    await connection.pair()
    with open(os.path.join(state, "peer"), "w") as f:
        f.write(f"{address}\n")
    log(f"paired with {name}; it's the one served from now on")
    await connection.disconnect()


# The transport is never closed: usb1 fails closing a device opened from a file (wrapSysDevice), and
# there's no need: the kernel releases its interfaces with the process's files (the launcher exits).
async def run(fd, uinput_fd, state):
    """The service, on the adapter's file FD and the uinput device's UINPUT_FD."""
    _, device = await started(fd, state)
    await serve_paired(device, Uinput(uinput_fd), state)


async def pair(fd, state):
    _, device = await started(fd, state)
    await find_and_pair(device, state)
