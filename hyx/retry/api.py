import functools
from collections.abc import Callable, Sequence
from typing import Any, cast

from hyx.events import EventManager, create_manager, get_default_name
from hyx.ratelimit.buckets import TokenBucket
from hyx.retry.events import _RETRY_LISTENERS, RetryListener
from hyx.retry.manager import RetryManager
from hyx.retry.typing import AttemptsT, BackoffsT, BucketRetryT
from hyx.retry.validation import validate_retry_inputs
from hyx.typing import ExceptionsT, FuncT


def retry(
    *,
    on: ExceptionsT = Exception,
    attempts: AttemptsT = None,
    backoff: BackoffsT | None = None,
    timeout: float | None = None,
    on_error: str | None = None,
    call_type: str | None = None,
    max_concurrent: int | None = None,
    initial: float | None = None,
    base: float | None = None,
    name: str | None = None,
    listeners: Sequence[RetryListener] | None = None,
    event_manager: "EventManager | None" = None,
) -> Callable[[Callable], Callable]:
    """
    `@retry()` decorator retries the function `on` exceptions for the given number of `attempts`.
        Delays after each retry is defined by `backoff` strategy.

    Inputs are checked against ``hyx/retry/retry_validation.json``. A null value in that
    file skips the matching check. A null argument uses the config default when one is set.

    **Parameters:**

    * **on** - Exception or tuple of Exceptions we need to retry on.
    * **attempts** - How many times do we need to retry. ``None`` uses the config default.
        If that default is also null, attempts stay unlimited and the cap is not applied.
    * **backoff** - Backoff Strategy that defines delays on each retry.
        Takes ``float`` numbers (delay in secs), ``list[float]`` (delays on each retry attempt),
        or ``Iterator[float]``. ``None`` uses the config default.
    * **timeout** - Max wait in seconds. ``None`` uses the config default.
    * **on_error** - ``Yes`` or ``No``. ``None`` uses the config default.
    * **call_type** - ``Rest api``, ``grpc``, or ``graphql``. ``None`` uses the config default.
    * **max_concurrent** - Maximum concurrent calls. ``None`` uses the config default.
    * **initial** - Initial delay used by ``t = initial * base ** attempts``. Must sit between the
        configured exclusive bounds when those bounds are set.
    * **base** - Base used by ``t = initial * base ** attempts``.
    * **name** *(None | str)* - A component name or ID (will be passed to listeners and mention in metrics)
    * **listeners** *(None | Sequence[TimeoutListener])* - List of listeners of this concreate component state
    """

    resolved = validate_retry_inputs(
        attempts=attempts,
        backoff=backoff,
        timeout=timeout,
        on_error=on_error,
        call_type=call_type,
        max_concurrent=max_concurrent,
        initial=initial,
        base=base,
    )

    def _decorator(func: FuncT) -> FuncT:
        manager = create_manager(
            RetryManager,
            listeners,
            _RETRY_LISTENERS,
            event_manager=event_manager,
            name=name or get_default_name(func),
            exceptions=on,
            attempts=resolved["attempts"],
            backoff=resolved["backoff"],
        )

        @functools.wraps(func)
        async def _wrapper(*args: Any, **kwargs: Any) -> Any:
            return await manager(cast(FuncT, functools.partial(func, *args, **kwargs)))

        _wrapper._original = func  # type: ignore[attr-defined]
        _wrapper._manager = manager  # type: ignore[attr-defined]
        _wrapper._retry_config = resolved  # type: ignore[attr-defined]

        return cast(FuncT, _wrapper)

    return _decorator


def bucket_retry(
    *,
    on: ExceptionsT = Exception,
    attempts: AttemptsT = 3,
    backoff: BackoffsT = 0.5,
    name: str | None = None,
    per_time_secs: BucketRetryT = 1,
    bucket_size: BucketRetryT = 3,
    listeners: Sequence[RetryListener] | None = None,
    event_manager: "EventManager | None" = None,
) -> Callable[[Callable], Callable]:
    """
    `@bucket_retry()` decorator retries until we have tokens in the bucket and at most that number of times per request.
    """

    def _decorator(func: FuncT) -> FuncT:
        limiter = TokenBucket(attempts, per_time_secs, bucket_size) if attempts and per_time_secs else None
        manager = create_manager(
            RetryManager,
            listeners,
            _RETRY_LISTENERS,
            event_manager=event_manager,
            name=name or get_default_name(func),
            exceptions=on,
            attempts=attempts,
            backoff=backoff,
            limiter=limiter,
        )

        @functools.wraps(func)
        async def _wrapper(*args: Any, **kwargs: Any) -> Any:
            return await manager(cast(FuncT, functools.partial(func, *args, **kwargs)))

        _wrapper._original = func  # type: ignore[attr-defined]
        _wrapper._manager = manager  # type: ignore[attr-defined]

        return cast(FuncT, _wrapper)

    return _decorator
