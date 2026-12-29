"""Bounded native text edits; no clipboard use or retained text history."""
MAX_TEXT_UNITS = 64
MAX_ERASE = 32
MAX_KEYS = 5


def validate_edit(text='', erase=0, keys=()):
    if not isinstance(text, str) or type(erase) is not int or not 0 <= erase <= MAX_ERASE:
        raise ValueError('Invalid text edit')
    try:
        raw = text.encode('utf-16-le', errors='strict')
    except UnicodeError:
        raise ValueError('Text contains an invalid Unicode sequence') from None
    if len(raw) // 2 > MAX_TEXT_UNITS or any((ord(c) < 32 or 127 <= ord(c) < 160) and c not in '\r\n\t' for c in text):
        raise ValueError('Text edit exceeds its limit or contains control characters')
    from .windows import SCAN_CODES
    if not isinstance(keys, (list, tuple)) or len(keys) > MAX_KEYS or any(not isinstance(k, str) or k not in SCAN_CODES for k in keys):
        raise ValueError('Invalid text-edit key chord')
    if len(set(keys)) != len(keys) or (keys and (text or erase)) or not (text or erase or keys):
        raise ValueError('Text edits and key chords must be separate nonempty operations')
    return raw, [SCAN_CODES[key] for key in keys]


def key_events(text='', erase=0, keys=()):
    raw, scans = validate_edit(text, erase, keys)
    result = []

    def key(scan, pressed):
        result.append((scan & 255, 8 | (1 if scan > 255 else 0) | (0 if pressed else 2)))

    for _ in range(erase):
        key(0x0E, True); key(0x0E, False)
    units = [int.from_bytes(raw[i:i+2], 'little') for i in range(0, len(raw), 2)]
    index = 0
    while index < len(units):
        unit = units[index]
        if unit in (9, 10, 13):
            scan = 0x0F if unit == 9 else 0x1C
            key(scan, True); key(scan, False)
            if unit == 13 and index + 1 < len(units) and units[index+1] == 10:
                index += 1
        else:
            result.extend(((unit, 4), (unit, 6)))  # KEYEVENTF_UNICODE / KEYUP
        index += 1
    for scan in scans: key(scan, True)
    for scan in reversed(scans): key(scan, False)
    return result
