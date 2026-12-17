"""Firmware for the USB Bluetooth adapters that need it, from /lib/firmware, loaded as Linux loads
it (drivers/bluetooth: btusb.c for Qualcomm, btintel.c for Intel, btrtl.c for Realtek):

  - Qualcomm (ROME, e.g. QCNFA222; WCN6855, WCN785x): over USB, before Bumble opens the adapter
  - Intel: in its bootloader, before the HCI reset (the bootloader refuses that)
  - Realtek: after the reset, a chip still on its ROM firmware

A chip already running its firmware is left as it is, and so is one not known here (a CSR8510,
for one, has none to load).
"""
import asyncio
import contextlib
import os
import struct
import time

from bumble import hci
from bumble.drivers import intel
from bumble.transport.usb import EventPacketSplitter

FIRMWARE = "/lib/firmware"


def log(message):
    print(f"bumble-uinput: {message}", flush=True)


def read(name):
    """A firmware file's bytes, or None if it isn't there."""
    try:
        with open(os.path.join(FIRMWARE, name), "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


async def command(host, opcode, parameters=b""):
    """A (vendor) command's return parameters as bytes, its status first."""
    event = await host.send_sync_command_raw(hci.HCI_Command(op_code=opcode, parameters=parameters))
    return bytes(event.parameters[3:])


# ---- Qualcomm: btusb.c btusb_setup_qca ----

# btusb.c's BTUSB_QCA_ROME and BTUSB_QCA_WCN6855 devices
QCA_USB = {
    (0x0CF3, 0x535B), (0x0CF3, 0xE007), (0x0CF3, 0xE009), (0x0CF3, 0xE010), (0x0CF3, 0xE300),
    (0x0CF3, 0xE301), (0x0CF3, 0xE360), (0x0CF3, 0xE500), (0x0489, 0xE092), (0x0489, 0xE09F),
    (0x0489, 0xE0A2), (0x04CA, 0x3011), (0x04CA, 0x3015), (0x04CA, 0x3016), (0x04CA, 0x301A),
    (0x04CA, 0x3021), (0x13D3, 0x3491), (0x13D3, 0x3496), (0x13D3, 0x3501),
    (0x0CF3, 0xE600), (0x0489, 0xE0CC), (0x0489, 0xE0D6), (0x0489, 0xE0E3), (0x10AB, 0x9309),
    (0x10AB, 0x9409), (0x0489, 0xE0D0), (0x10AB, 0x9108), (0x10AB, 0x9109), (0x10AB, 0x9208),
    (0x10AB, 0x9209), (0x10AB, 0x9308), (0x10AB, 0x9408), (0x10AB, 0x9508), (0x10AB, 0x9509),
    (0x10AB, 0x9608), (0x10AB, 0x9609), (0x10AB, 0x9F09), (0x04CA, 0x3022), (0x0489, 0xE0C7),
    (0x0489, 0xE0C9), (0x0489, 0xE0CA), (0x0489, 0xE0CB), (0x0489, 0xE0CE), (0x0489, 0xE0DE),
    (0x0489, 0xE0DF), (0x0489, 0xE0E1), (0x0489, 0xE0EA), (0x0489, 0xE0EC), (0x04CA, 0x3023),
    (0x04CA, 0x3024), (0x04CA, 0x3A22), (0x04CA, 0x3A24), (0x04CA, 0x3A26), (0x04CA, 0x3A27),
    (0x0CF3, 0xE700), (0x0489, 0xE0FC), (0x0489, 0xE0F3), (0x0489, 0xE100), (0x0489, 0xE103),
    (0x0489, 0xE10A), (0x0489, 0xE10D), (0x0489, 0xE11B), (0x0489, 0xE11C), (0x0489, 0xE11F),
    (0x0489, 0xE141), (0x0489, 0xE14A), (0x0489, 0xE14B), (0x0489, 0xE14D), (0x13D3, 0x3623),
    (0x13D3, 0x3624), (0x2C7C, 0x0130), (0x2C7C, 0x0131), (0x2C7C, 0x0132),
}
# ROM version -> (header length of the rampatch, of the NVM file; where the rampatch's version is)
QCA_ROMS = {
    0x00000100: (20, 4, 8), 0x00000101: (20, 4, 8),                              # ROME 1.0, 1.1
    0x00000200: (28, 4, 16), 0x00000201: (28, 4, 16),                            # ROME 2.0, 2.1
    0x00000300: (28, 4, 16), 0x00000302: (28, 4, 16),                            # ROME 3.0, 3.2
    0x00130100: (40, 4, 16), 0x00130200: (40, 4, 16), 0x00130201: (40, 4, 16),   # WCN6855
    0x00190200: (40, 4, 16),                                                     # WCN785x
}
QCA_DFU_DOWNLOAD, QCA_CHECK_STATUS, QCA_GET_TARGET_VERSION = 0x01, 0x05, 0x09   # vendor requests
QCA_SYSCFG_UPDATED, QCA_PATCH_UPDATED = 0x40, 0x80
QCA_GF_RAMS = (0x400C1200, 0x400C1211)   # WCN6855 2.0 and 2.1 "GF": NVM files named _gf
VENDOR_IN, VENDOR_OUT = 0xC0, 0x40       # vendor control requests to the device


def qca_version(handle):
    """(ROM version, patch version, RAM version, chip id, platform id, flag)"""
    data = handle.controlRead(VENDOR_IN, QCA_GET_TARGET_VERSION, 0, 0, 20, 5000)
    if len(data) != 20:
        raise RuntimeError("Qualcomm: short version")
    return struct.unpack_from("<IIIBBH", data)


def qca_nvm_name(rom, patch, ram, chip, platform, flag):
    board = (chip << 8) + platform if flag >> 8 == 0x80 else 0   # multi-NVM: one file per board
    board = 0 if board == 0xFFFF else board
    return (f"qca/nvm_usb_{rom:08x}" + ("_gf" if ram in QCA_GF_RAMS else "")
            + (f"_{board:04x}" if board else "") + ".bin")


def qca_download(handle, data, header):
    """The HEADER first bytes in a control request, the rest in 4 KB bulk writes to endpoint 2."""
    handle.controlWrite(VENDOR_OUT, QCA_DFU_DOWNLOAD, 0, 0, data[:header], 5000)
    time.sleep(0.02)   # endpoint 2 switching from ACL to download (btusb.c)
    for at in range(header, len(data), 4096):
        piece = data[at:at + 4096]
        if handle.bulkWrite(0x02, piece, 3000) != len(piece):
            raise RuntimeError(f"Qualcomm: short write at {at} of {len(data)}")


def load_qca(handle):
    """A Qualcomm chip's rampatch and NVM (board settings), each unless it says it has it. Over
    USB: vendor control requests, and bulk writes to endpoint 2 (of its Bluetooth interface 0)."""
    rom, patch, *_ = qca_version(handle)
    if rom not in QCA_ROMS:
        if rom & ~0xFFFF:   # btusb.c: a newer chip that needs none
            return
        raise RuntimeError(f"Qualcomm ROM version {rom:#x} not supported")
    rampatch_header, nvm_header, version_at = QCA_ROMS[rom]
    status = handle.controlRead(VENDOR_IN, QCA_CHECK_STATUS, 0, 0, 1, 5000)[0]
    if status & QCA_PATCH_UPDATED and status & QCA_SYSCFG_UPDATED:
        log(f"Qualcomm ROM {rom:#x}: running its firmware")
        return
    handle.claimInterface(0)
    if not status & QCA_PATCH_UPDATED:
        name = f"qca/rampatch_usb_{rom:08x}.bin"
        data = read(name)
        if data is None:
            log(f"Qualcomm ROM {rom:#x}: no {FIRMWARE}/{name}, running on the ROM")
            return
        high, low, file_patch = struct.unpack_from("<HHH", data, version_at)
        file_rom = high << 16 | low if rom & ~0xFFFF else low
        if file_rom != rom or file_patch < patch:   # btusb.c: the same version again is allowed
            raise RuntimeError(f"{name} is for ROM {file_rom:#x} build {file_patch:#x}, "
                               f"not ROM {rom:#x} build {patch:#x}")
        qca_download(handle, data, rampatch_header)
        log(f"Qualcomm firmware {name} loaded")
    version = qca_version(handle)
    if not status & QCA_SYSCFG_UPDATED:
        name = qca_nvm_name(*version)
        data = read(name)
        if data is None:
            log(f"Qualcomm ROM {rom:#x}: no {FIRMWARE}/{name}, running without it")
            return
        qca_download(handle, data, nvm_header)
        if rom >= 0x00130201:
            time.sleep(0.1)   # WCN6855 2.1 and later reset to apply it
        log(f"Qualcomm settings {name} loaded")


# ---- Intel: btintel.c btintel_setup_combined ----

# btusb.c's BTUSB_INTEL_* devices
INTEL_USB = {(0x8087, p) for p in (0x0025, 0x0026, 0x0029, 0x0032, 0x0033, 0x0035, 0x0036, 0x0037,
                                   0x0038, 0x0039, 0x0040, 0x07DC, 0x0A2A, 0x0A2B, 0x0A5A, 0x0AA7,
                                   0x0AAA)}
# The older bootloader's: variants SfP and WsP (firmware named by device revision), JfP, ThP,
# HrP (AX201), CcP (AX200); its images are signed with RSA only
LEGACY = (0x0B, 0x0C, 0x11, 0x12, 0x13, 0x14)
LEGACY_RSA = intel.BootParams(0, 128, 128, 256, 388, 256, 644)
os.environ.setdefault(intel.INTEL_FIRMWARE_DIR_ENV, os.path.join(FIRMWARE, "intel"))   # Bumble's own lookup


async def load_intel(host, source):
    """An Intel chip in its bootloader: its firmware (.sfi) and settings (.ddc). The newer chips
    (AX210 and later) by Bumble's driver, the older ones as btintel.c does it. SOURCE is the
    USB transport's packet source."""
    host.ready = True   # commands before the reset
    reply = await command(host, 0xFC05, b"\xFF")   # read version, in the newer form if it can
    if reply[0]:
        raise RuntimeError(f"Intel read version: status {reply[0]:#x}")
    if len(reply) == 10 and reply[1] == 0x37:   # the older form: hardware platform 0x37 first
        return await load_intel_legacy(host, reply, source)
    at, variant = 1, None
    while at + 2 <= len(reply):   # type, length, value
        kind, length = reply[at], reply[at + 1]
        if kind == intel.ValueType.HARDWARE_INFO and length == 4:   # CNVi BT: variant in bits 16-21
            variant = struct.unpack_from("<I", reply, at + 2)[0] >> 16 & 0x3F
        at += 2 + length
    if variant in LEGACY:   # an older bootloader that answers in the newer form: btintel.c asks again
        reply = await command(host, 0xFC05)
        if len(reply) != 10 or reply[0]:
            raise RuntimeError("Intel read version (older form) failed")
        return await load_intel_legacy(host, reply, source)
    await intel.Driver(host).load_firmware()


async def load_intel_legacy(host, version, source):
    _, _, variant, revision, mode, fw_revision, *_ = version
    if mode == 0x23:
        log(f"Intel variant {variant:#x}: running its firmware")
        return
    if variant not in LEGACY:   # e.g. the 7260 and 3160, ROM-patched (.bseq): not done here
        log(f"Intel variant {variant:#x}: not supported, running on the ROM")
        return
    params = await command(host, 0xFC0D)   # read the secure boot parameters
    if len(params) != 23 or params[0]:
        raise RuntimeError("Intel read boot parameters failed")
    if params[21]:
        raise RuntimeError(f"Intel: unsupported firmware loading method {params[21]}")
    if variant in (0x0B, 0x0C):
        base = f"intel/ibt-{variant}-{struct.unpack_from('<H', params, 4)[0]}"
    else:
        base = f"intel/ibt-{variant}-{revision}-{fw_revision}"
    image = read(base + ".sfi")
    if image is None:
        log(f"Intel variant {variant:#x}: no {FIRMWARE}/{base}.sfi; it can't work without it")
        return
    if len(image) < LEGACY_RSA.write_offset:
        raise RuntimeError(f"{base}.sfi is too short")
    driver = intel.Driver(host)
    with over_bulk(host, source):
        await secure_load(driver, image, LEGACY_RSA)
    ddc = read(base + ".ddc")
    if ddc:
        await driver.load_device_config(ddc)
    log(f"Intel firmware {base}.sfi loaded" + (", with its .ddc" if ddc else ""))


@contextlib.contextmanager
def over_bulk(host, source):
    """The bootloader's USB endpoints, as btusb.c uses them: secure sends go out on the bulk
    endpoint (where Bumble's USB sink sends ACL data), and what comes in on it is events."""
    acl_splitter = source.splitters[hci.HCI_ACL_DATA_PACKET]
    source.splitters[hci.HCI_ACL_DATA_PACKET] = EventPacketSplitter(
        lambda packet: source.queue_packet(hci.HCI_EVENT_PACKET, packet))

    def send(packet):
        data = bytes(packet)
        if isinstance(packet, hci.HCI_Command) and packet.op_code == intel.HCI_INTEL_SECURE_SEND_COMMAND:
            data = bytes([hci.HCI_ACL_DATA_PACKET]) + data[1:]
        host.hci_sink.on_packet(data)

    host.send_hci_packet = send
    try:
        yield
    finally:
        del host.send_hci_packet   # Bumble's own again
        source.splitters[hci.HCI_ACL_DATA_PACKET] = acl_splitter


async def secure_load(driver, image, layout):
    """IMAGE sent to the bootloader in secure send commands (as Bumble's driver does it, which
    btintel.c also does): its CSS header, public key and signature, then its commands, in pieces
    that end on a 4-byte boundary. Then booted, at the address in its "write boot params" command."""
    host = driver.host
    loaded, booted = asyncio.Event(), asyncio.Event()

    def vendor_event(event):
        if event.parameters[0] == 0x06:
            loaded.set()
        elif event.parameters[0] == 0x02:
            booted.set()

    host.on("vendor_event", vendor_event)
    saved = host.on_packet
    host.on_packet = driver.on_packet   # Bumble's driver paces the secure sends by their answers
    try:
        await driver.send_firmware_data(0x00, image[layout.css_header_offset:][:layout.css_header_size])
        await driver.send_firmware_data(0x03, image[layout.pki_offset:][:layout.pki_size])
        await driver.send_firmware_data(0x02, image[layout.sig_offset:][:layout.sig_size])
        boot_address, at, size = 0, layout.write_offset, 0
        while at + size + 3 <= len(image):
            opcode, length = struct.unpack_from("<HB", image, at + size)
            if opcode == intel.HCI_INTEL_WRITE_BOOT_PARAMS_COMMAND:
                boot_address = struct.unpack_from("<I", image, at + size + 3)[0]
            size += 3 + length
            if size % 4 == 0:
                await driver.send_firmware_data(0x01, image[at:at + size])
                at, size = at + size, 0
        await asyncio.wait_for(loaded.wait(), 5)
        host.on_packet = saved
        host.send_hci_packet(intel.HCI_Intel_Reset_Command(
            reset_type=0x00, patch_enable=0x01, ddc_reload=0x00, boot_option=0x01, boot_address=boot_address))
        await asyncio.wait_for(booted.wait(), 5)
    finally:
        host.on_packet = saved
        host.remove_listener("vendor_event", vendor_event)


# ---- Realtek: btrtl.c ----

REALTEK = 0x005D   # company identifier
# btrtl.c's ic_id_table, the USB chips: (LMP subversion, HCI revision, HCI version) ->
# (firmware, config, config needed, has a ROM version)
RTL_CHIPS = {
    (0x1200, 0x0B, 0x06): ("rtl8723a_fw", None, False, False),
    (0x8723, 0x0B, 0x06): ("rtl8723b_fw", "rtl8723b_config", False, True),
    (0x8723, 0x0D, 0x08): ("rtl8723d_fw", "rtl8723d_config", True, True),
    (0x8821, 0x0A, 0x06): ("rtl8821a_fw", "rtl8821a_config", False, True),
    (0x8821, 0x0C, 0x08): ("rtl8821c_fw", "rtl8821c_config", False, True),
    (0x8761, 0x0A, 0x06): ("rtl8761a_fw", "rtl8761a_config", False, True),
    (0x8761, 0x0B, 0x0A): ("rtl8761bu_fw", "rtl8761bu_config", False, True),
    (0x8761, 0x0E, 0x00): ("rtl8761cu_fw", "rtl8761cu_config", False, True),
    (0x8822, 0x0C, 0x0A): ("rtl8822cu_fw", "rtl8822cu_config", False, True),
    (0x8822, 0x0B, 0x07): ("rtl8822b_fw", "rtl8822b_config", True, True),
    (0x8852, 0x0A, 0x0B): ("rtl8852au_fw", "rtl8852au_config", False, True),
    (0x8852, 0x0B, 0x0B): ("rtl8852bu_fw", "rtl8852bu_config", False, True),
    (0x8852, 0x0C, 0x0C): ("rtl8852cu_fw", "rtl8852cu_config", False, True),
    (0x8851, 0x0B, 0x0C): ("rtl8851bu_fw", "rtl8851bu_config", False, True),
    (0x8922, 0x0A, 0x0C): ("rtl8922au_fw", "rtl8922au_config", False, True),
    (0x8852, 0x87, 0x0C): ("rtl8852btu_fw", "rtl8852btu_config", False, True),
}
# The project id a firmware file names -> the LMP subversion of the chips it's for
RTL_PROJECTS = {0: 0x1200, 1: 0x8723, 2: 0x8821, 3: 0x8761, 7: 0x8703, 8: 0x8822, 9: 0x8723,
                10: 0x8821, 13: 0x8822, 14: 0x8761, 18: 0x8852, 20: 0x8852, 25: 0x8852, 36: 0x8851,
                44: 0x8922, 47: 0x8852, 51: 0x8761}
EPATCH, EPATCH_V2 = b"Realtech", b"RTBTCore"
EXTENSION = bytes([0x51, 0x04, 0xFD, 0x77])   # ends the file


def rtl_project(data):
    """The project id in the file's extension section: instructions (data, length, opcode) read
    backwards from before its last 4 bytes; opcode 0 of length 1 holds it, 0xFF ends them."""
    if data[:8] not in (EPATCH, EPATCH_V2) or len(data) < 14 + 7 or data[-4:] != EXTENSION:
        raise RuntimeError("not a Realtek patch file")
    at = len(data) - 4
    while at >= 14 + 3:
        opcode, length, value = data[at - 1], data[at - 2], data[at - 3]
        at -= 3
        if opcode == 0xFF:
            break
        if length == 0:
            raise RuntimeError("Realtek patch file: an instruction of length 0")
        if opcode == 0 and length == 1:
            return value
        at -= length
    raise RuntimeError("Realtek patch file: no project id")


def rtl_patch_v1(data, rom_version):
    """The "Realtech" file's patch for chip id ROM_VERSION + 1, with the file's version last."""
    version, count = struct.unpack_from("<IH", data, 8)
    if len(data) < 14 + 7 + 8 * count:
        raise RuntimeError("Realtek patch file too short")
    chips = struct.unpack_from(f"<{count}H", data, 14)
    lengths = struct.unpack_from(f"<{count}H", data, 14 + 2 * count)
    offsets = struct.unpack_from(f"<{count}I", data, 14 + 4 * count)
    for chip, length, offset in zip(chips, lengths, offsets):
        if chip == rom_version + 1:
            if offset == 0:
                return None
            if length < 4 or offset > len(data) or length > len(data) - offset:
                raise RuntimeError("Realtek patch file: a patch out of bounds")
            return data[offset:offset + length - 4] + struct.pack("<I", version)
    return None


def rtl_patch_v2(data, rom_version, key_id):
    """The "RTBTCore" file's patch: of its sections (snippets, dummy headers, and security headers
    if the chip has a key), the subsections for chip id ROM_VERSION + 1 (security headers: also
    for its key), joined by priority (a later one before an earlier one of the same)."""
    end = len(data) - 7   # without the extension section
    (count,) = struct.unpack_from("<I", data, 16)
    at, found = 20, []
    for _ in range(count):
        if at + 8 > end:
            break
        opcode, length = struct.unpack_from("<II", data, at)
        if at + 8 + length > end:
            break
        section = data[at + 8:at + 8 + length]
        at += 8 + length
        if opcode not in (1, 2, 3) or (opcode == 3 and not key_id):
            continue
        if len(section) < 4:
            raise RuntimeError("Realtek patch file: a section too short")
        (number,) = struct.unpack_from("<H", section, 0)
        p = 4
        for _ in range(number):
            if p + 8 > len(section):
                break
            eco, priority, key, _, size = struct.unpack_from("<BBBBI", section, p)
            if p + 8 + size > len(section):
                break
            if eco == rom_version + 1 and (opcode != 3 or key == key_id):
                found.append((priority, -len(found), section[p + 8:p + 8 + size]))
            p += 8 + size
    return b"".join(part for _, _, part in sorted(found)) or None


def pieces(payload):
    """[(index, data)] as btrtl.c rtl_download_firmware makes them: length / 252 + 1 pieces,
    numbered 0 to 0x7f and then from 1 again, the last one marked with 0x80. (Bumble's own
    uploader numbers from 0 again and pads the last piece: an RTL8723D doesn't take that.)"""
    count = len(payload) // 252 + 1
    result = []
    for n in range(count):
        index = n if n < 0x80 else (n - 0x80) % 0x7F + 1
        if n == count - 1:
            index |= 0x80
        result.append((index, payload[n * 252:(n + 1) * 252]))
    return result


async def load_realtek(host):
    """A Realtek chip still on its ROM firmware: its patch (and config) from rtl_bt/. Once
    patched, it reports another LMP subversion, so it's left as it is."""
    version = await host.send_sync_command(hci.HCI_Read_Local_Version_Information_Command())
    if version.company_identifier != REALTEK:
        return
    lmp, revision = version.lmp_subversion, version.hci_subversion
    chip = RTL_CHIPS.get((lmp, revision, version.hci_version))
    if chip is None:
        log(f"Realtek {lmp:04x} revision {revision:#x}: running its firmware")
        return
    name, config_name, config_needed, has_rom_version = chip
    rom_version = 0
    if has_rom_version:
        reply = await command(host, 0xFC6D)   # read ROM version
        if len(reply) != 2 or reply[0]:
            raise RuntimeError("Realtek read ROM version failed")
        rom_version = reply[1]
    reply = await command(host, 0xFC61, bytes([0x10, 0xA4, 0xAD, 0x00, 0xB0]))   # its key id
    if len(reply) != 3 or reply[0]:
        raise RuntimeError("Realtek read key id failed")
    key_id = reply[1]
    data = read(f"rtl_bt/{name}_v2.bin") if (lmp, revision) == (0x8852, 0x0C) else None
    data = data if data is not None else read(f"rtl_bt/{name}.bin")
    if data is None:
        log(f"Realtek {name}: no {FIRMWARE}/rtl_bt/{name}.bin, running on the ROM")
        return
    config = b""
    if config_name and not key_id:   # (a chip with a key takes none)
        config = read(f"rtl_bt/{config_name}.bin") or b""
        if config_needed and not config:
            raise RuntimeError(f"{FIRMWARE}/rtl_bt/{config_name}.bin is needed")
    if lmp == 0x1200:   # the 8723A: the whole file
        if data[:8] == EPATCH:
            raise RuntimeError(f"{name}.bin: unexpected patch header")
        patch = data
    else:
        project = rtl_project(data)
        if RTL_PROJECTS.get(project) != lmp:
            raise RuntimeError(f"{name}.bin is for project {project}, not this chip ({lmp:04x})")
        patch = rtl_patch_v1(data, rom_version) if data[:8] == EPATCH else rtl_patch_v2(data, rom_version, key_id)
    if patch is None:
        log(f"Realtek {name}: no patch for ROM version {rom_version}, running on the ROM")
        return
    for n, (index, part) in enumerate(pieces(patch + config)):
        reply = await command(host, 0xFC20, bytes([index]) + part)   # download
        if not reply or reply[0]:
            raise RuntimeError(f"Realtek: firmware piece {n} refused")
    after = await host.send_sync_command(hci.HCI_Read_Local_Version_Information_Command())
    log(f"Realtek firmware {name}.bin loaded (version {after.hci_subversion:04X}{after.lmp_subversion:04X})")
