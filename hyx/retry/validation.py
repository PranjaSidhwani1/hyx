"""Config-driven checks for ``retry()`` inputs.

Edit ``retry_validation.json`` (or the file in ``HYX_RETRY_VALIDATION_CONFIG``).
A null config value skips that check. A null input uses the config default when
one is set. If that default is also null, the field is left unset and is not checked.
"""

import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from hyx.retry.typing import AttemptsT, BackoffsT

_CONFIG_NAME = "retry_validation.json"
_LIBRARY_ATTEMPTS = 3
_LIBRARY_BACKOFF = 0.5


def load_retry_validation_config() -> dict[str, Any]:
    path = _config_path()
    try:
        with path.open(encoding="utf-8") as handle:
            payload = json.load(handle)
    except FileNotFoundError as exc:
        raise ValueError(f"retry validation config not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"retry validation config is not valid JSON: {path}") from exc

    if not isinstance(payload, dict):
        raise ValueError("retry validation config must be a JSON object")

    section = payload.get("retry_validation", payload)
    if not isinstance(section, dict):
        raise ValueError("retry_validation must be a JSON object")

    return section


def validate_retry_inputs(
    *,
    attempts: AttemptsT,
    backoff: BackoffsT | None,
    timeout: float | None,
    on_error: str | None,
    call_type: str | None,
    max_concurrent: int | None,
    initial: float | None,
    base: float | None,
) -> dict[str, Any]:
    config = load_retry_validation_config()
    resolved_attempts = _validate_attempts(attempts, config)
    resolved_backoff = _validate_backoff(backoff, config)
    resolved_initial, resolved_base, computed_delay = _validate_exponential(
        initial,
        base,
        resolved_attempts,
        config,
    )

    return {
        "attempts": resolved_attempts,
        "backoff": resolved_backoff,
        "timeout": _validate_timeout(timeout, config),
        "on_error": _validate_choice(on_error, config, "on_error"),
        "call_type": _validate_choice(call_type, config, "call_type"),
        "max_concurrent": _validate_max_concurrent(max_concurrent, config),
        "initial": resolved_initial,
        "base": resolved_base,
        "computed_delay": computed_delay,
    }


def _config_path() -> Path:
    override = os.environ.get("HYX_RETRY_VALIDATION_CONFIG")
    if override:
        return Path(override)
    return Path(__file__).with_name(_CONFIG_NAME)


def _block(config: Mapping[str, Any], key: str) -> Mapping[str, Any] | None:
    block = config.get(key)
    if block is None:
        return None
    if not isinstance(block, Mapping):
        raise ValueError(f"retry validation config '{key}' must be an object or null")
    return block


def _validate_attempts(attempts: AttemptsT, config: Mapping[str, Any]) -> AttemptsT:
    block = _block(config, "attempts")
    if block is None:
        return _LIBRARY_ATTEMPTS if attempts is None else attempts

    resolved = block.get("default") if attempts is None else attempts

    cap = block.get("max")
    if cap is None or resolved is None:
        return resolved

    if isinstance(resolved, bool) or not isinstance(resolved, int):
        raise ValueError(f"attempts must be an integer ('{resolved}' given)")
    if resolved >= cap:
        raise ValueError(f"attempts must be < {cap} ('{resolved}' given)")
    return resolved


def _validate_backoff(backoff: BackoffsT | None, config: Mapping[str, Any]) -> BackoffsT:
    block = _block(config, "backoff")
    if block is None:
        return _LIBRARY_BACKOFF if backoff is None else backoff

    resolved = block.get("default") if backoff is None else backoff
    minimum = block.get("min")
    if resolved is None:
        if minimum is None:
            return _LIBRARY_BACKOFF
        raise ValueError("backoff is required when backoff.min is set and backoff.default is null")

    if minimum is None:
        return resolved

    _ensure_backoff_above(resolved, minimum)
    return resolved


def _ensure_backoff_above(backoff: BackoffsT, minimum: Any) -> None:
    if _is_number(backoff):
        if backoff <= minimum:
            raise ValueError(f"backoff must be > {minimum} ('{backoff}' given)")
        return

    if isinstance(backoff, Sequence) and not isinstance(backoff, (str, bytes)):
        for delay in backoff:
            if not _is_number(delay) or delay <= minimum:
                raise ValueError(f"backoff delays must be > {minimum} ('{delay}' given)")
        return


def _validate_timeout(timeout: float | None, config: Mapping[str, Any]) -> float | None:
    block = _block(config, "timeout")
    if block is None:
        return timeout

    resolved = block.get("default") if timeout is None else timeout
    if resolved is None:
        return None

    if not _is_number(resolved):
        raise ValueError(f"timeout must be a number of seconds ('{resolved}' given)")

    lower = block.get("min")
    upper = block.get("max_seconds")
    if lower is not None and resolved <= lower:
        raise ValueError(f"timeout must be > {lower} seconds ('{resolved}' given)")
    if upper is not None and resolved > upper:
        raise ValueError(f"timeout must be <= {upper} seconds ('{resolved}' given)")
    return resolved


def _validate_choice(value: str | None, config: Mapping[str, Any], key: str) -> str | None:
    block = _block(config, key)
    if block is None:
        return value

    resolved = block.get("default") if value is None else value
    allowed = block.get("allowed")
    if allowed is None or resolved is None:
        return resolved

    if not isinstance(resolved, str):
        raise ValueError(f"{key} must be a string ('{resolved}' given)")

    match = _match_allowed(resolved, allowed)
    if match is None:
        raise ValueError(f"{key} must be one of {list(allowed)} ('{resolved}' given)")
    return match


def _validate_max_concurrent(value: int | None, config: Mapping[str, Any]) -> int | None:
    block = _block(config, "max_concurrent")
    if block is None:
        return value

    resolved = block.get("default") if value is None else value
    if resolved is None:
        return None

    lower = block.get("min")
    upper = block.get("max")
    if lower is None and upper is None:
        return resolved

    if isinstance(resolved, bool) or not isinstance(resolved, int):
        raise ValueError(f"max_concurrent must be an integer ('{resolved}' given)")
    if lower is not None and resolved < lower:
        raise ValueError(f"max_concurrent must be >= {lower} ('{resolved}' given)")
    if upper is not None and resolved > upper:
        raise ValueError(f"max_concurrent must be <= {upper} ('{resolved}' given)")
    return resolved


def _validate_exponential(
    initial: float | None,
    base: float | None,
    attempts: AttemptsT,
    config: Mapping[str, Any],
) -> tuple[float | None, float | None, float | None]:
    block = _block(config, "exponential")
    if block is None:
        return initial, base, None

    resolved_initial = block.get("initial_default") if initial is None else initial
    resolved_base = block.get("base_default") if base is None else base
    _check_initial(resolved_initial, block.get("initial_min"), block.get("initial_max"))
    computed = _check_computed_delay(resolved_initial, resolved_base, attempts, block.get("x"))
    return resolved_initial, resolved_base, computed


def _check_initial(initial: Any, low: Any, high: Any) -> None:
    if initial is None or (low is None and high is None):
        return
    if not _is_number(initial):
        raise ValueError(f"initial must be a number ('{initial}' given)")
    if low is not None and initial <= low:
        raise ValueError(f"initial must be > {low} ('{initial}' given)")
    if high is not None and initial >= high:
        raise ValueError(f"initial must be < {high} ('{initial}' given)")


def _check_computed_delay(initial: Any, base: Any, attempts: AttemptsT, ceiling: Any) -> float | None:
    if ceiling is None:
        return None
    if initial is None or base is None or attempts is None:
        raise ValueError("initial, base, and attempts are required when exponential.x is set")
    if not _is_number(base):
        raise ValueError(f"base must be a number ('{base}' given)")

    delay = initial * (base**attempts)
    if isinstance(delay, complex) or not _is_number(delay) or not (0 < delay < ceiling):
        raise ValueError(f"t = initial * base ** attempts must be > 0 and < {ceiling} ('{delay}' given)")
    return float(delay)


def _match_allowed(value: str, allowed: Any) -> str | None:
    if not isinstance(allowed, list):
        raise ValueError("allowed values in the retry validation config must be a list or null")

    folded = value.strip().casefold()
    for item in allowed:
        if isinstance(item, str) and item.strip().casefold() == folded:
            return item
    return None


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)
