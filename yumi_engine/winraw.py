"""YUMI Py engine - Windows raw disk I/O (handles, IOCTLs, volume lock/dismount).

Split out of yumi_gui.py (1.1.16) so the build compiles several
smaller modules in parallel. Code is unchanged; yumi_gui re-exports every
name, so yumi_gui.<name> still works.
"""
from .core import (  # noqa: F401
    IS_WINDOWS,
    Optional,
    struct,
)


# ── Win32 raw device I/O (ctypes) ───────────────────────────────────────────────
#
# Python's built-in open() goes through the C runtime's buffered file layer,
# which assumes a normal, sized, seekable file. Raw block devices don't fit
# that model on Windows: CreateFile succeeds, but subsequent CRT-level
# read/write calls can fail with a spurious "Bad file descriptor" once the
# CRT's internal bookkeeping gets confused by a device that has no
# conventional file size. Talking to CreateFile/ReadFile/WriteFile directly -
# what Win32 Disk Imager, Rufus, and dd-for-Windows all actually do under the
# hood - avoids that layer entirely, so every \\.\PhysicalDriveN / \\.\<letter>:
# path in this app goes through _Win32RawHandle instead of open().
if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    _kernel32.CreateFileW.restype = wintypes.HANDLE
    _kernel32.ReadFile.argtypes = [
        wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID,
    ]
    _kernel32.ReadFile.restype = wintypes.BOOL
    _kernel32.WriteFile.argtypes = [
        wintypes.HANDLE, wintypes.LPCVOID, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID,
    ]
    _kernel32.WriteFile.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.DeviceIoControl.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
        wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
        wintypes.LPVOID,
    ]
    _kernel32.DeviceIoControl.restype = wintypes.BOOL
    _kernel32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
    _kernel32.FlushFileBuffers.restype = wintypes.BOOL
    _INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
else:
    _kernel32 = None
    _INVALID_HANDLE_VALUE = None

_GENERIC_READ          = 0x80000000
_GENERIC_WRITE         = 0x40000000
_FILE_SHARE_READ       = 0x00000001
_FILE_SHARE_WRITE      = 0x00000002
_OPEN_EXISTING         = 3
_FILE_ATTRIBUTE_NORMAL = 0x80
_IOCTL_DISK_GET_LENGTH_INFO   = 0x0007405C
_IOCTL_STORAGE_QUERY_PROPERTY = 0x002D1400


class _Win32RawHandle:
    """Thin wrapper around a Win32 file HANDLE (CreateFileW/ReadFile/
    WriteFile/DeviceIoControl/CloseHandle) for \\\\.\\PhysicalDriveN and
    \\\\.\\<letter>: paths. See the module note above for why this exists
    instead of Python's open()."""

    def __init__(self, path: str, writable: bool = False):
        access = _GENERIC_READ | (_GENERIC_WRITE if writable else 0)
        handle = _kernel32.CreateFileW(
            path, access, _FILE_SHARE_READ | _FILE_SHARE_WRITE, None,
            _OPEN_EXISTING, _FILE_ATTRIBUTE_NORMAL, None,
        )
        if not handle or handle == _INVALID_HANDLE_VALUE:
            err = ctypes.get_last_error()
            raise OSError(err, f"CreateFile failed for {path}: "
                                f"{ctypes.FormatError(err)}")
        self._handle = handle

    def read(self, n: int) -> bytes:
        buf = ctypes.create_string_buffer(n)
        got = wintypes.DWORD(0)
        if not _kernel32.ReadFile(self._handle, buf, n, ctypes.byref(got), None):
            err = ctypes.get_last_error()
            raise OSError(err, f"ReadFile failed: {ctypes.FormatError(err)}")
        return buf.raw[:got.value]

    def write(self, data: bytes) -> int:
        # A ctypes array-from-buffer, NOT create_string_buffer(data, ...) or
        # c_char_p - raw disk data routinely contains long runs of NUL
        # bytes, and both of those treat the buffer as a NUL-terminated C
        # string, silently truncating the write at the first zero byte.
        buf = (ctypes.c_char * len(data)).from_buffer_copy(data)
        written = wintypes.DWORD(0)
        if not _kernel32.WriteFile(self._handle, buf, len(data),
                                   ctypes.byref(written), None):
            err = ctypes.get_last_error()
            raise OSError(err, f"WriteFile failed: {ctypes.FormatError(err)}")
        return written.value

    def ioctl(self, code: int) -> bool:
        got = wintypes.DWORD(0)
        return bool(_kernel32.DeviceIoControl(
            self._handle, code, None, 0, None, 0, ctypes.byref(got), None))

    def ioctl_buffered(self, code: int, in_bytes: bytes, out_size: int) -> bytes:
        """DeviceIoControl with an input buffer and/or an output buffer,
        returning whatever was actually written to the output buffer.
        Raises OSError on failure (including "buffer too small" - callers
        needing a variable-length response should pass a generous out_size
        and treat a short/failed read as "identity unavailable", not retry
        with a bigger buffer, since none of this app's uses need that)."""
        in_buf = (ctypes.c_char * len(in_bytes)).from_buffer_copy(in_bytes) if in_bytes else None
        got = wintypes.DWORD(0)
        out_buf = ctypes.create_string_buffer(out_size) if out_size else None
        if not _kernel32.DeviceIoControl(
                self._handle, code, in_buf, len(in_bytes) if in_bytes else 0,
                out_buf, out_size, ctypes.byref(got), None):
            err = ctypes.get_last_error()
            raise OSError(err, f"DeviceIoControl(0x{code:X}) failed: {ctypes.FormatError(err)}")
        return out_buf.raw[:got.value] if out_buf is not None else b""

    def seek(self, pos: int) -> None:
        """Absolute seek (SetFilePointerEx). Raw devices need sector-aligned positions."""
        if not getattr(_kernel32.SetFilePointerEx, "_yumi_typed", False):
            _kernel32.SetFilePointerEx.argtypes = [wintypes.HANDLE, ctypes.c_longlong,
                                                   ctypes.POINTER(ctypes.c_longlong), wintypes.DWORD]
            _kernel32.SetFilePointerEx.restype = wintypes.BOOL
            _kernel32.SetFilePointerEx._yumi_typed = True
        if not _kernel32.SetFilePointerEx(self._handle, int(pos), None, 0):
            err = ctypes.get_last_error()
            raise OSError(err, f"SetFilePointerEx failed: {ctypes.FormatError(err)}")

    def flush(self):
        _kernel32.FlushFileBuffers(self._handle)

    def close(self):
        if getattr(self, "_handle", None):
            _kernel32.CloseHandle(self._handle)
            self._handle = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def _handle_query_length(h: "_Win32RawHandle") -> Optional[int]:
    """Exact byte length of the disk behind an open handle, read through
    that same handle (IOCTL_DISK_GET_LENGTH_INFO) - see
    _open_and_verify_raw_disk_handle for why this matters more than it
    might look like it should. Returns None if the IOCTL fails."""
    try:
        out = h.ioctl_buffered(_IOCTL_DISK_GET_LENGTH_INFO, b"", 8)
        if len(out) < 8:
            return None
        return struct.unpack("<q", out[:8])[0]
    except OSError:
        return None


# Common STORAGE_BUS_TYPE values (winioctl.h) worth naming for the
# non-USB warning; anything else just shows as "Bus type N" rather than
# guessing at an unfamiliar one.
_STORAGE_BUS_TYPE_NAMES = {
    1: "SCSI", 2: "ATAPI", 3: "ATA", 6: "1394", 7: "USB", 8: "RAID",
    9: "iSCSI", 10: "SAS", 11: "SATA", 12: "SD", 13: "MMC", 17: "NVMe",
}


def _handle_query_identity(h: "_Win32RawHandle") -> Optional[dict]:
    """Model/serial/bus-type of the disk behind an open handle, via
    IOCTL_STORAGE_QUERY_PROPERTY (STORAGE_DEVICE_DESCRIPTOR) - the
    handle-based counterpart to _windows_disk_identity_by_index's WMI
    query. Returns None if the IOCTL isn't supported by this device's
    driver or the response can't be parsed; callers should fall back to
    the WMI-based check in that case rather than treat this as a pass.
    """
    try:
        # STORAGE_PROPERTY_QUERY{ PropertyId=StorageDeviceProperty(0),
        # QueryType=PropertyStandardQuery(0) } - the two DWORDs are all a
        # standard query needs; the struct's trailing AdditionalParameters
        # byte isn't required for this query type.
        query = struct.pack("<II", 0, 0)
        out = h.ioctl_buffered(_IOCTL_STORAGE_QUERY_PROPERTY, query, 4096)
        if len(out) < 36:
            return None
        (_version, _size, _dtype, _dtype_mod, _removable, _cmdq,
         vendor_off, product_off, _rev_off, serial_off,
         bus_type, _raw_len) = struct.unpack("<IIBBBBIIIIII", out[:36])

        def _cstr_at(offset):
            if not offset or offset >= len(out):
                return ""
            end = out.find(b"\x00", offset)
            if end == -1:
                end = len(out)
            return out[offset:end].decode("ascii", "replace").strip()

        model = f"{_cstr_at(vendor_off)} {_cstr_at(product_off)}".strip()
        return {
            "model":     model,
            "serial":    _cstr_at(serial_off),
            "interface": _STORAGE_BUS_TYPE_NAMES.get(bus_type, f"Bus type {bus_type}"),
            "bus_code":  bus_type,
            "removable": bool(_removable),
        }
    except (OSError, struct.error):
        return None


# Everything defined here, for yumi_gui's star import (names a failed
# optional import never bound are left out).
__all__ = [_n for _n in (
    '_INVALID_HANDLE_VALUE',
    '_kernel32',
    'ctypes',
    'wintypes',
    '_GENERIC_READ',
    '_GENERIC_WRITE',
    '_FILE_SHARE_READ',
    '_FILE_SHARE_WRITE',
    '_OPEN_EXISTING',
    '_FILE_ATTRIBUTE_NORMAL',
    '_IOCTL_DISK_GET_LENGTH_INFO',
    '_IOCTL_STORAGE_QUERY_PROPERTY',
    '_Win32RawHandle',
    '_handle_query_length',
    '_STORAGE_BUS_TYPE_NAMES',
    '_handle_query_identity',
) if _n in globals()]
