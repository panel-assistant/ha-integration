import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from typing import Literal, overload

from .adb_message import AdbMessage
from .auth.sign_pythonrsa import PythonRSASigner
from .hidden_helpers import _AdbTransactionInfo
from .transport.tcp_transport_async import TcpTransportAsync

class _AdbIOManagerAsync:
    async def send(self, msg: AdbMessage, adb_info: _AdbTransactionInfo) -> None: ...
    async def read(
        self,
        expected_cmds: list[bytes],
        adb_info: _AdbTransactionInfo,
        allow_zeros: bool = ...,
    ) -> tuple[bytes, int, int, bytes]: ...

class AdbDeviceAsync:
    _maxdata: int
    # The stream layer one raw stream needs (adb-shell has no public call that
    # writes to a stream it opened).
    _io_manager: _AdbIOManagerAsync
    _local_id: int
    _local_id_lock: asyncio.Lock

    def __init__(
        self,
        transport: TcpTransportAsync,
        default_transport_timeout_s: float | None = ...,
        banner: str | None = ...,
    ) -> None: ...
    async def connect(
        self,
        rsa_keys: Sequence[PythonRSASigner] | None = ...,
        transport_timeout_s: float | None = ...,
        auth_timeout_s: float = ...,
        read_timeout_s: float = ...,
        auth_callback: Callable[[AdbDeviceAsync], None] | None = ...,
    ) -> bool: ...
    @overload
    def streaming_shell(
        self,
        command: str,
        transport_timeout_s: float | None = ...,
        read_timeout_s: float = ...,
        decode: Literal[True] = ...,
    ) -> AsyncIterator[str]: ...
    @overload
    def streaming_shell(
        self,
        command: str,
        transport_timeout_s: float | None = ...,
        read_timeout_s: float = ...,
        decode: Literal[False] = ...,
    ) -> AsyncIterator[bytes]: ...
    async def push(
        self,
        local_path: str,
        device_path: str,
        st_mode: int = ...,
        mtime: int = ...,
        progress_callback: Callable[[str, int, int], Awaitable[object]] | None = ...,
        transport_timeout_s: float | None = ...,
        read_timeout_s: float = ...,
    ) -> None: ...
    async def close(self) -> None: ...
