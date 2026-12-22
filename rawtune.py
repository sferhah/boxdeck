import os, fcntl, struct, time, sys
sys.path.insert(0, "/tmp")
import sdt_lib

FE_SET_TONE = 0x6f42
FE_SET_VOLTAGE = 0x6f43
FE_DISEQC_SEND_MASTER_CMD = 0x40076f3f
FE_READ_STATUS = 0x80046f45
FE_SET_PROPERTY = 0x40086f52
SEC_TONE_ON, SEC_TONE_OFF = 0, 1
SEC_VOLTAGE_13, SEC_VOLTAGE_18 = 0, 1
FE_HAS_LOCK = 0x10

DTV_TUNE, DTV_CLEAR, DTV_FREQUENCY, DTV_MODULATION = 1, 2, 3, 4
DTV_INVERSION, DTV_SYMBOL_RATE, DTV_INNER_FEC = 6, 8, 9
DTV_DELIVERY_SYSTEM, DTV_PILOT, DTV_ROLLOFF = 17, 34, 35
SYS_DVBS, SYS_DVBS2 = 5, 6
QPSK, PSK_8 = 0, 9

import ctypes
buf_keep = []


def set_props(fd, props):
    n = len(props)
    raw = b"".join(struct.pack("<I12sI48sI", cmd, bytes(12), val, bytes(48), 0) for cmd, val in props)
    arr = ctypes.create_string_buffer(raw, len(raw))
    buf_keep.append(arr)
    hdr = struct.pack("<II", n, ctypes.addressof(arr))
    fcntl.ioctl(fd, FE_SET_PROPERTY, hdr)


def status(fd):
    b = bytearray(4)
    fcntl.ioctl(fd, FE_READ_STATUS, b)
    return struct.unpack("<I", b)[0]


def tune(fd, port, freq_mhz, pol, sr, system, mod):
    high = freq_mhz >= 11700
    ifreq = freq_mhz - (10600 if high else 9750)
    fcntl.ioctl(fd, FE_SET_TONE, SEC_TONE_OFF)
    fcntl.ioctl(fd, FE_SET_VOLTAGE, SEC_VOLTAGE_18 if pol == "H" else SEC_VOLTAGE_13)
    time.sleep(0.05)
    byte = 0xF0 | (port << 2) | (2 if pol == "H" else 0) | (1 if high else 0)
    cmd = struct.pack("6sB", bytes([0xE0, 0x10, 0x38, byte, 0, 0]), 4)
    for _ in range(2):
        fcntl.ioctl(fd, FE_DISEQC_SEND_MASTER_CMD, cmd)
        time.sleep(0.1)
    fcntl.ioctl(fd, FE_SET_TONE, SEC_TONE_ON if high else SEC_TONE_OFF)
    time.sleep(0.05)
    set_props(fd, [(DTV_CLEAR, 0)])
    base = [(DTV_DELIVERY_SYSTEM, system), (DTV_FREQUENCY, ifreq * 1000),
            (DTV_SYMBOL_RATE, sr * 1000), (DTV_INNER_FEC, 9), (DTV_INVERSION, 2),
            (DTV_MODULATION, mod)]
    try:
        set_props(fd, base + [(DTV_PILOT, 2), (DTV_ROLLOFF, 0), (DTV_TUNE, 0)])
    except OSError:
        set_props(fd, base + [(DTV_TUNE, 0)])
    for _ in range(30):
        time.sleep(0.1)
        if status(fd) & FE_HAS_LOCK:
            return True
    return False


TPS = [
    ("Astra 12207V", 12207, "V", 29700, SYS_DVBS2, PSK_8),
    ("Astra 11229V", 11229, "V", 22000, SYS_DVBS2, PSK_8),
    ("Nile 11747H", 11747, "H", 27500, SYS_DVBS, QPSK),
    ("Nile 11996H", 11996, "H", 27500, SYS_DVBS, QPSK),
    ("Nile 12226V", 12226, "V", 27500, SYS_DVBS, QPSK),
    ("Nile 11843H", 11843, "H", 27500, SYS_DVBS, QPSK),
    ("Nile 10971H", 10971, "H", 27500, SYS_DVBS, QPSK),
    ("Nile 12034V", 12034, "V", 27500, SYS_DVBS, QPSK),
]

fd = os.open("/dev/dvb/adapter0/frontend0", os.O_RDWR)
try:
    for port, pname in enumerate("ABCD"):
        for name, f, pol, sr, sysm, mod in TPS:
            locked = tune(fd, port, f, pol, sr, sysm, mod)
            info = sdt_lib.sdt_summary() if locked else ""
            print("port %s  %-13s %s %s" % (pname, name, "LOCK" if locked else "-", info), flush=True)
finally:
    fcntl.ioctl(fd, FE_SET_TONE, SEC_TONE_OFF)
    os.close(fd)
