import os, fcntl, struct, select, sys

DMX_SET_FILTER = 0x403c6f2b
DMX_STOP = 0x6f2a
DMX_CHECK_CRC, DMX_IMMEDIATE_START = 1, 4


def read_section(pid, table_id, timeout=4):
    fd = os.open("/dev/dvb/adapter0/demux0", os.O_RDWR | os.O_NONBLOCK)
    try:
        filt = bytes([table_id] + [0] * 15)
        mask = bytes([0xFF] + [0] * 15)
        mode = bytes(16)
        params = struct.pack("=H16s16s16s2xII", pid, filt, mask, mode, timeout * 1000,
                             DMX_CHECK_CRC | DMX_IMMEDIATE_START)
        fcntl.ioctl(fd, DMX_SET_FILTER, params)
        r, _, _ = select.select([fd], [], [], timeout)
        if not r:
            return None
        return os.read(fd, 4096)
    except OSError as e:
        return "err %s" % e
    finally:
        os.close(fd)


def names(sec):
    out = []
    i = 11
    end = len(sec) - 4
    while i + 5 <= end and len(out) < 4:
        loop_len = ((sec[i + 3] & 0x0F) << 8) | sec[i + 4]
        j = i + 5
        while j < i + 5 + loop_len:
            tag, ln = sec[j], sec[j + 1]
            if tag == 0x48:
                d = sec[j + 2:j + 2 + ln]
                pl = d[1]
                sl = d[2 + pl]
                n = d[3 + pl:3 + pl + sl]
                out.append(bytes(c for c in n if c >= 0x20).decode("latin-1"))
            j += 2 + ln
        i += 5 + loop_len
    return out


def sdt_summary():
    sec = read_section(0x11, 0x42)
    if sec is None:
        return "SDT: no data"
    if isinstance(sec, str):
        return "SDT: " + sec
    tsid = (sec[3] << 8) | sec[4]
    onid = (sec[8] << 8) | sec[9]
    return "tsid=%04x onid=%04x %s" % (tsid, onid, names(sec)[:3])