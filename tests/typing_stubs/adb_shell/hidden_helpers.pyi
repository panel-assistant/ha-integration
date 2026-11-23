class _AdbTransactionInfo:
    local_id: int
    remote_id: int | None
    def __init__(
        self,
        local_id: int,
        remote_id: int | None,
        transport_timeout_s: float | None = ...,
        read_timeout_s: float = ...,
        timeout_s: float | None = ...,
    ) -> None: ...
