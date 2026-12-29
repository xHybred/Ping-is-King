"""Thin ctypes binding for the Windows Filtering Platform management API.

This is the user-mode interface Windows Firewall itself is built on. No driver
is loaded and nothing touches the game process. Filters live in a dynamic
session, so Windows removes them when this process exits, even after a crash.
"""

from __future__ import annotations

import ctypes as ct
import os
import uuid
from ctypes import wintypes as wt
from dataclasses import dataclass

BLOCK = 0x1001
PERMIT = 0x1002

IPPROTO_UDP = 17

_ERROR_FILE_NOT_FOUND = 2
_ERROR_PATH_NOT_FOUND = 3
_RPC_C_AUTHN_WINNT = 10
_SESSION_DYNAMIC = 1

_FWP_UINT8 = 1
_FWP_UINT16 = 2
_FWP_BYTE_BLOB = 12
_FWP_V4_ADDR_MASK = 0x100
_FWP_RANGE_TYPE = 0x102

_MATCH_EQUAL = 0
_MATCH_RANGE = 5

_EVENT_CLASSIFY_DROP = 3
_IP_VERSION_V4 = 0


class _Guid(ct.Structure):
    _fields_ = [
        ("data1", ct.c_uint32),
        ("data2", ct.c_uint16),
        ("data3", ct.c_uint16),
        ("data4", ct.c_ubyte * 8),
    ]

    @classmethod
    def of(cls, text: str) -> "_Guid":
        return cls.from_buffer_copy(uuid.UUID(text).bytes_le)


class _Blob(ct.Structure):
    _fields_ = [("size", ct.c_uint32), ("data", ct.c_void_p)]


class _ValueUnion(ct.Union):
    _fields_ = [
        ("uint8", ct.c_uint8),
        ("uint16", ct.c_uint16),
        ("uint32", ct.c_uint32),
        ("ptr", ct.c_void_p),
    ]


class _Value(ct.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ct.c_uint32), ("u", _ValueUnion)]


class _Range(ct.Structure):
    _fields_ = [("low", _Value), ("high", _Value)]


class _AddrMask(ct.Structure):
    _fields_ = [("addr", ct.c_uint32), ("mask", ct.c_uint32)]


class _Condition(ct.Structure):
    _fields_ = [("field", _Guid), ("match", ct.c_uint32), ("value", _Value)]


class _DisplayData(ct.Structure):
    _fields_ = [("name", wt.LPWSTR), ("description", wt.LPWSTR)]


class _Action(ct.Structure):
    _fields_ = [("type", ct.c_uint32), ("filter_type", _Guid)]


class _ContextUnion(ct.Union):
    _fields_ = [("raw", ct.c_uint64), ("key", _Guid)]


class _Filter(ct.Structure):
    _fields_ = [
        ("key", _Guid),
        ("display", _DisplayData),
        ("flags", ct.c_uint32),
        ("provider", ct.c_void_p),
        ("provider_data", _Blob),
        ("layer", _Guid),
        ("sublayer", _Guid),
        ("weight", _Value),
        ("condition_count", ct.c_uint32),
        ("conditions", ct.POINTER(_Condition)),
        ("action", _Action),
        ("context", _ContextUnion),
        ("reserved", ct.c_void_p),
        ("filter_id", ct.c_uint64),
        ("effective_weight", _Value),
    ]


class _Session(ct.Structure):
    _fields_ = [
        ("key", _Guid),
        ("display", _DisplayData),
        ("flags", ct.c_uint32),
        ("txn_wait_ms", ct.c_uint32),
        ("process_id", wt.DWORD),
        ("sid", ct.c_void_p),
        ("username", wt.LPWSTR),
        ("kernel_mode", wt.BOOL),
    ]


class _Sublayer(ct.Structure):
    _fields_ = [
        ("key", _Guid),
        ("display", _DisplayData),
        ("flags", ct.c_uint32),
        ("provider", ct.c_void_p),
        ("provider_data", _Blob),
        ("weight", ct.c_uint16),
    ]


class _IpAddress(ct.Union):
    _fields_ = [("v4", ct.c_uint32), ("v6", ct.c_ubyte * 16)]


class _EventHeader(ct.Structure):
    _fields_ = [
        ("time", wt.FILETIME),
        ("flags", ct.c_uint32),
        ("ip_version", ct.c_uint32),
        ("protocol", ct.c_uint8),
        ("local", _IpAddress),
        ("remote", _IpAddress),
        ("local_port", ct.c_uint16),
        ("remote_port", ct.c_uint16),
        ("scope_id", ct.c_uint32),
        ("app_id", _Blob),
        ("user_id", ct.c_void_p),
        ("address_family", ct.c_uint32),
        ("package_sid", ct.c_void_p),
    ]


class _Event(ct.Structure):
    _fields_ = [
        ("header", _EventHeader),
        ("type", ct.c_uint32),
        # Every drop detail starts with the 64-bit id of the filter that matched.
        ("filter_id", ct.POINTER(ct.c_uint64)),
    ]


class _EventTemplate(ct.Structure):
    _fields_ = [
        ("start", wt.FILETIME),
        ("end", wt.FILETIME),
        ("condition_count", ct.c_uint32),
        ("conditions", ct.POINTER(_Condition)),
    ]


class _EventSubscription(ct.Structure):
    _fields_ = [
        ("template", ct.POINTER(_EventTemplate)),
        ("flags", ct.c_uint32),
        ("session_key", _Guid),
    ]


_LAYERS = {
    "connect": "c38d57d1-05a7-4c33-904f-7fbceee60e82",
    "accept": "e1cd9fe7-f4b5-4273-96c0-592e487b8650",
}
_APP_ID = "d78e1e87-8644-4ea5-9437-d809ecefc971"
_PROTOCOL = "3971ef2b-623e-4f9a-8cb1-6e79b806b9a7"
_REMOTE_ADDRESS = "b235ae9a-1d64-49b8-a44c-5ff3d9095045"
_REMOTE_PORT = "c35a604d-d22b-4e1a-91b4-68f674ee674b"


@dataclass(frozen=True)
class Rule:
    """One filter, written to the outgoing and the incoming layer.

    ``nets`` holds (network, mask) integers and ``ports`` inclusive ranges;
    entries of the same kind are alternatives, the two kinds must both match.
    """

    action: int
    weight: int
    nets: tuple[tuple[int, int], ...] = ()
    ports: tuple[tuple[int, int], ...] = ()


class WfpError(OSError):
    pass


def available() -> bool:
    return os.name == "nt"


def _load():
    lib = ct.WinDLL("fwpuclnt.dll")
    handle = wt.HANDLE
    ptr = ct.POINTER
    signatures = {
        "FwpmEngineOpen0": [
            wt.LPCWSTR, ct.c_uint32, ct.c_void_p, ptr(_Session), ptr(handle),
        ],
        "FwpmEngineClose0": [handle],
        "FwpmSubLayerAdd0": [handle, ptr(_Sublayer), ct.c_void_p],
        "FwpmTransactionBegin0": [handle, ct.c_uint32],
        "FwpmTransactionCommit0": [handle],
        "FwpmTransactionAbort0": [handle],
        "FwpmFilterAdd0": [handle, ptr(_Filter), ct.c_void_p, ptr(ct.c_uint64)],
        "FwpmFilterDeleteById0": [handle, ct.c_uint64],
        "FwpmGetAppIdFromFileName0": [wt.LPCWSTR, ptr(ptr(_Blob))],
        "FwpmNetEventSubscribe1": [
            handle, ptr(_EventSubscription), ct.c_void_p, ct.c_void_p, ptr(handle),
        ],
        "FwpmNetEventUnsubscribe0": [handle, handle],
    }
    for name, args in signatures.items():
        func = getattr(lib, name)
        func.argtypes = args
        func.restype = ct.c_uint32
    lib.FwpmFreeMemory0.argtypes = [ct.c_void_p]
    lib.FwpmFreeMemory0.restype = None
    return lib


def _check(code: int, action: str) -> None:
    if code:
        raise WfpError(code, f"{action} failed (0x{code:08X})")


class Session:
    """An open filtering session. Not thread safe; one worker owns it."""

    def __init__(self) -> None:
        self._lib = _load()
        self._handle = wt.HANDLE()
        self._events = wt.HANDLE()
        self._callback = None
        self._sublayer = _Guid.of(str(uuid.uuid4()))
        session = _Session()
        session.display.name = "COD Ping King"
        session.flags = _SESSION_DYNAMIC
        session.txn_wait_ms = 5000
        _check(
            self._lib.FwpmEngineOpen0(
                None, _RPC_C_AUTHN_WINNT, None, ct.byref(session), ct.byref(self._handle)
            ),
            "opening the filtering platform",
        )
        try:
            sublayer = _Sublayer()
            sublayer.key = self._sublayer
            sublayer.display.name = "COD Ping King"
            sublayer.weight = 0xFFFF
            _check(
                self._lib.FwpmSubLayerAdd0(self._handle, ct.byref(sublayer), None),
                "adding the filter layer",
            )
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        if self._events:
            self._lib.FwpmNetEventUnsubscribe0(self._handle, self._events)
            self._events = wt.HANDLE()
        if self._handle:
            self._lib.FwpmEngineClose0(self._handle)
            self._handle = wt.HANDLE()

    def app_id(self, exe: str) -> bytes | None:
        """The id Windows matches a program by, or None when it is not there."""
        blob = ct.POINTER(_Blob)()
        code = self._lib.FwpmGetAppIdFromFileName0(exe, ct.byref(blob))
        if code in (_ERROR_FILE_NOT_FOUND, _ERROR_PATH_NOT_FOUND):
            return None
        _check(code, f"reading {os.path.basename(exe)}")
        try:
            return ct.string_at(blob.contents.data, blob.contents.size)
        finally:
            self._lib.FwpmFreeMemory0(ct.byref(blob))

    def replace(
        self, remove: list[int], apps: tuple[bytes, ...], rules: list[Rule]
    ) -> list[list[int]]:
        """Swap filters in one step and return the new ids, grouped per rule."""
        lib = self._lib
        _check(lib.FwpmTransactionBegin0(self._handle, 0), "starting a filter change")
        try:
            for filter_id in remove:
                _check(
                    lib.FwpmFilterDeleteById0(self._handle, filter_id),
                    "removing a filter",
                )
            added = [
                [self._add(layer, apps, rule) for layer in _LAYERS.values()]
                for rule in rules
            ]
            _check(lib.FwpmTransactionCommit0(self._handle), "applying the filters")
        except Exception:
            lib.FwpmTransactionAbort0(self._handle)
            raise
        return added

    def _add(self, layer: str, apps: tuple[bytes, ...], rule: Rule) -> int:
        keep: list = []  # referenced memory has to outlive the call
        conditions: list[_Condition] = []

        def condition(field: str, kind: int, match: int = _MATCH_EQUAL, **value):
            item = _Condition()
            item.field = _Guid.of(field)
            item.match = match
            item.value.type = kind
            for name, content in value.items():
                setattr(item.value, name, content)
            conditions.append(item)

        for app in apps:
            data = ct.create_string_buffer(app, len(app))
            blob = _Blob(len(app), ct.cast(data, ct.c_void_p))
            keep += [data, blob]
            condition(_APP_ID, _FWP_BYTE_BLOB, ptr=ct.addressof(blob))
        condition(_PROTOCOL, _FWP_UINT8, uint8=IPPROTO_UDP)
        if rule.nets:
            nets = (_AddrMask * len(rule.nets))(*(_AddrMask(a, m) for a, m in rule.nets))
            keep.append(nets)
            base, step = ct.addressof(nets), ct.sizeof(_AddrMask)
            for index in range(len(rule.nets)):
                condition(_REMOTE_ADDRESS, _FWP_V4_ADDR_MASK, ptr=base + index * step)
        for low, high in rule.ports:
            span = _Range()
            span.low.type = span.high.type = _FWP_UINT16
            span.low.uint16, span.high.uint16 = low, high
            keep.append(span)
            condition(
                _REMOTE_PORT, _FWP_RANGE_TYPE, _MATCH_RANGE, ptr=ct.addressof(span)
            )

        array = (_Condition * len(conditions))(*conditions)
        item = _Filter()
        item.display.name = "COD Ping King"
        item.layer = _Guid.of(layer)
        item.sublayer = self._sublayer
        item.weight.type = _FWP_UINT8
        item.weight.uint8 = rule.weight
        item.condition_count = len(conditions)
        item.conditions = array
        item.action.type = rule.action
        filter_id = ct.c_uint64()
        _check(
            self._lib.FwpmFilterAdd0(
                self._handle, ct.byref(item), None, ct.byref(filter_id)
            ),
            "adding a filter",
        )
        return filter_id.value

    def subscribe(self, on_drop) -> None:
        """Call ``on_drop(filter_id, address, port)`` for every dropped packet.

        Windows reports drops of all programs here; the caller keeps the ones
        whose filter id it owns.
        """

        @ct.WINFUNCTYPE(None, ct.c_void_p, ct.POINTER(_Event))
        def callback(_context, event) -> None:
            try:
                info = event.contents
                header = info.header
                if (
                    info.type == _EVENT_CLASSIFY_DROP
                    and header.ip_version == _IP_VERSION_V4
                    and info.filter_id
                ):
                    on_drop(info.filter_id[0], header.remote.v4, header.remote_port)
            except Exception:
                pass  # an exception must not cross back into Windows

        template = _EventTemplate()
        subscription = _EventSubscription(template=ct.pointer(template))
        handle = wt.HANDLE()
        _check(
            self._lib.FwpmNetEventSubscribe1(
                self._handle,
                ct.byref(subscription),
                ct.cast(callback, ct.c_void_p),
                None,
                ct.byref(handle),
            ),
            "subscribing to dropped packets",
        )
        self._callback = callback
        self._events = handle
