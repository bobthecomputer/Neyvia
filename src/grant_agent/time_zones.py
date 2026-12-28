"""Named time zones ("Europe/Paris") on every computer.

Python reads their rules from the system. Windows keeps none where Python looks, and Neyvia does not ship them, so there
every name was unknown: Claude's plan limits lost their reset times, and with them the whole reading. Windows 10 and 11
do have the same rules in their own ICU library, which is asked here when Python finds nothing.
"""
from __future__ import annotations

import ctypes
import functools
import os
from datetime import datetime, timedelta, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_ZONE_OFFSET, _DST_OFFSET = 15, 16  # UCAL_ZONE_OFFSET, UCAL_DST_OFFSET
_REPEATED_HOUR = 3  # UCAL_REPEATED_WALL_TIME: 1 is the first of the two, 0 the last


def zone(name: str) -> tzinfo:
    """The time zone of that name. ZoneInfoNotFoundError when this computer does not know it, ValueError when it is no
    name at all, as ZoneInfo itself says it."""
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        icu = _icu()
        if icu is None:
            raise
        try:
            return SystemZone(name, icu)
        except (OSError, AttributeError):
            raise ZoneInfoNotFoundError(f"No time zone found with key {name}") from None


@functools.lru_cache(maxsize=1)
def _icu():
    if os.name != "nt":
        return None
    try:
        return ctypes.CDLL("icu.dll", winmode=0x800)  # Windows' own folder only; there since Windows 10 1903
    except OSError:
        return None


def _utf16(text: str):
    return ctypes.create_string_buffer(text.encode("utf-16-le") + b"\0\0")


class SystemZone(tzinfo):
    """One zone of ICU, the library Windows itself uses."""

    def __init__(self, name: str, icu) -> None:
        self.key, self._icu = name, icu
        icu.ucal_open.restype = ctypes.c_void_p
        icu.ucal_open.argtypes = [ctypes.c_void_p, ctypes.c_int32, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p]
        icu.ucal_close.restype, icu.ucal_close.argtypes = None, [ctypes.c_void_p]
        icu.ucal_clear.restype, icu.ucal_clear.argtypes = None, [ctypes.c_void_p]
        icu.ucal_setAttribute.restype, icu.ucal_setAttribute.argtypes = None, [ctypes.c_void_p, ctypes.c_int, ctypes.c_int32]
        icu.ucal_setMillis.restype, icu.ucal_setMillis.argtypes = None, [ctypes.c_void_p, ctypes.c_double, ctypes.c_void_p]
        icu.ucal_setDateTime.restype = None
        icu.ucal_setDateTime.argtypes = [ctypes.c_void_p, *[ctypes.c_int32] * 6, ctypes.c_void_p]
        icu.ucal_get.restype, icu.ucal_get.argtypes = ctypes.c_int32, [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        icu.ucal_getCanonicalTimeZoneID.restype = ctypes.c_int32
        icu.ucal_getCanonicalTimeZoneID.argtypes = [ctypes.c_void_p, ctypes.c_int32, ctypes.c_void_p, ctypes.c_int32,
                                                    ctypes.c_void_p, ctypes.c_void_p]
        # ICU reads an unknown name as Greenwich time, and "GMT+3" as a zone of its own: only a listed name counts.
        error, listed, found = ctypes.c_int(0), ctypes.c_int8(0), ctypes.create_string_buffer(256)
        icu.ucal_getCanonicalTimeZoneID(_utf16(name), -1, found, 128, ctypes.byref(listed), ctypes.byref(error))
        if error.value > 0 or not listed.value:
            raise OSError(f"unknown time zone {name}")

    def _offsets(self, place) -> tuple[timedelta, timedelta]:
        """(from UTC in all, the summer-time part of it) at the moment ``place`` puts into a calendar of this zone."""
        error = ctypes.c_int(0)
        calendar = self._icu.ucal_open(_utf16(self.key), -1, b"en", 0, ctypes.byref(error))
        if error.value > 0 or not calendar:
            raise OSError(f"time zone {self.key} could not be read")
        try:
            self._icu.ucal_clear(calendar)
            place(calendar, ctypes.byref(error))
            raw, summer = (self._icu.ucal_get(calendar, field, ctypes.byref(error)) for field in (_ZONE_OFFSET, _DST_OFFSET))
            if error.value > 0:
                raise OSError(f"time zone {self.key} could not be read")
        finally:
            self._icu.ucal_close(calendar)
        return timedelta(milliseconds=raw + summer), timedelta(milliseconds=summer)

    def _at(self, moment: datetime) -> tuple[timedelta, timedelta]:
        def place(calendar, error):
            self._icu.ucal_setAttribute(calendar, _REPEATED_HOUR, 0 if moment.fold else 1)
            self._icu.ucal_setDateTime(calendar, moment.year, moment.month - 1, moment.day,
                                       moment.hour, moment.minute, moment.second, error)
        return self._offsets(place)

    def fromutc(self, moment: datetime) -> datetime:
        since = (moment.replace(tzinfo=None) - datetime(1970, 1, 1)) / timedelta(milliseconds=1)
        offset = self._offsets(lambda calendar, error: self._icu.ucal_setMillis(calendar, since, error))[0]
        local = (moment + offset).replace(fold=0)
        return local if self._at(local)[0] == offset else local.replace(fold=1)

    def utcoffset(self, moment: datetime | None) -> timedelta | None:
        return None if moment is None else self._at(moment)[0]

    def dst(self, moment: datetime | None) -> timedelta | None:
        return None if moment is None else self._at(moment)[1]

    def tzname(self, moment: datetime | None) -> str:
        return self.key

    def __repr__(self) -> str:
        return f"SystemZone({self.key!r})"
