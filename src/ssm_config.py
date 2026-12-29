"""Load runtime configuration from AWS SSM Parameter Store.

Parameters live under /stock-bot/ prefix and can be changed at any time
via the AWS Console — no redeployment needed.  Local CLI usage (where SSM
is unavailable) gracefully returns an empty dict so config.json defaults apply.
In Lambda, a failed read raises instead: a bot must never trade on defaults.
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger("stock-trader")

# Module-level cache — persists across warm Lambda invocations,
# cleared on cold starts. Reduces KMS decrypt calls for SecureString params.
_ssm_cache: dict[str, str] = {}
_cache_loaded: bool = False


def _csv_list(value: str) -> list[str]:
    """Parse a comma-separated SSM String into a list, e.g. "macd, zscore"."""
    return [item.strip() for item in value.split(",") if item.strip()]


def _flag(value: str) -> bool:
    """Parse an SSM String flag: "true", "yes", "on" or "1" turn it on."""
    return value.strip().lower() in ("true", "yes", "on", "1")


# Mapping: SSM param name (after prefix strip) → (config section, field, type)
_PARAM_MAP = {
    "trading_mode": ("app", "trading_mode", str),
    "alpaca_api_key": ("env", "ALPACA_API_KEY", str),
    "alpaca_secret_key": ("env", "ALPACA_SECRET_KEY", str),
    "notification_email": ("env", "NOTIFICATION_EMAIL", str),
    "max_positions": ("risk", "max_open_positions", int),
    "trailing_stop_pct": ("risk", "trailing_stop_pct", float),
    "max_concentration": ("risk", "max_concentration_pct", float),
    "max_daily_loss": ("risk", "daily_loss_limit_pct", float),
    "min_confidence": ("risk", "min_confidence", float),
    "allow_pyramiding": ("risk", "allow_pyramiding", _flag),
    # Optional crowd mood rule (src/mood.py)
    "min_mood": ("risk", "min_mood", float),
    "assetfeed_api_key": ("env", "ASSETFEED_API_KEY", str),
    # Only the local runner (run_scheduler) reads this. In Lambda, MonitorStops
    # runs on an EventBridge rule whose rate is the MonitorIntervalMinutes
    # stack parameter, set at deploy time, so this has no effect there.
    "monitor_interval": ("scheduler", "monitor_interval_min", int),
    "notify_frequency": ("app", "notify_frequency", str),
    # Per-stack strategy selection, e.g. "rsi_macd,ema_crossover" — lets the
    # experimental stack run a different set than the baked-in config.json.
    "strategies": ("scheduler", "strategies", _csv_list),
}


def get_ssm_prefix() -> str:
    """Return the SSM parameter prefix for this stack."""
    return os.getenv("SSM_PREFIX", "/stock-bot/")


def _in_lambda() -> bool:
    """True inside AWS Lambda, which sets AWS_LAMBDA_FUNCTION_NAME."""
    return bool(os.getenv("AWS_LAMBDA_FUNCTION_NAME"))


def load_ssm_params(prefix: str | None = None) -> dict:
    """Fetch all parameters under *prefix* from SSM Parameter Store.

    Returns a dict keyed by the short name (prefix stripped), e.g.
    ``{"max_positions": "12", "trailing_stop_pct": "0.05", ...}``.

    Results are cached at module level so warm Lambda invocations skip
    the SSM (and KMS decrypt) round-trip. The kill switch is NOT affected
    — it reads SSM directly via ``_check_kill_switch()`` in lambda_handlers.

    Outside Lambda, returns ``{}`` when SSM is unreachable (local dev,
    missing creds, etc.). In Lambda, a failed read logs an error and raises,
    so the run fails instead of trading on config.json defaults; once
    Lambda's retries are spent, the failed run emails the alerts topic.
    """
    global _ssm_cache, _cache_loaded

    if prefix is None:
        prefix = get_ssm_prefix()

    if _cache_loaded:
        # Warm container: refresh the non-secret params so a config change
        # (strategies, risk limits) reaches a running bot on the next
        # invocation instead of waiting for a cold start.
        _refresh_plain_params(prefix)
        return _ssm_cache

    try:
        import boto3
    except ImportError:
        return {}

    try:
        ssm = boto3.client("ssm")
        params: dict[str, str] = {}
        paginator = ssm.get_paginator("get_parameters_by_path")

        for page in paginator.paginate(
            Path=prefix,
            Recursive=True,
            WithDecryption=True,
        ):
            for p in page.get("Parameters", []):
                # Strip prefix: "/stock-bot/max_positions" → "max_positions"
                short_name = p["Name"].removeprefix(prefix)
                params[short_name] = p["Value"]

        if params:
            logger.info("Loaded %d params from SSM (%s)", len(params), prefix)
            _ssm_cache = params
            _cache_loaded = True

        return params

    except Exception as e:
        if _in_lambda():
            logger.error("Could not read settings from SSM (%s): %s", prefix, e)
            raise
        logger.debug("SSM unavailable, using defaults: %s", e)
        return {}


def _refresh_plain_params(prefix: str) -> None:
    """Re-read String/StringList params into the cache.

    Skips SecureStrings, so the Alpaca credentials keep the values decrypted
    at cold start and a warm container pays no KMS decrypt per invocation
    (the reason the cache exists). Everything else — strategies, risk
    limits — is re-read every time, which is what makes
    "change a parameter, no redeploy" actually true for a warm Lambda.

    Never raises: a config refresh must never break a trading run. A failed
    refresh logs a warning and keeps the values from the last good read.
    """
    try:
        import boto3

        ssm = boto3.client("ssm")
        paginator = ssm.get_paginator("get_parameters_by_path")
        fresh: dict[str, str] = {}
        for page in paginator.paginate(
            Path=prefix,
            Recursive=True,
            WithDecryption=False,
        ):
            for p in page.get("Parameters", []):
                if p.get("Type") == "SecureString":
                    continue
                fresh[p["Name"].removeprefix(prefix)] = p["Value"]
        if fresh:
            _ssm_cache.update(fresh)
    except Exception as e:
        logger.warning("Live SSM refresh failed, keeping cached values: %s", e)


def clear_ssm_cache() -> None:
    """Clear the module-level SSM cache, forcing a fresh fetch on next call."""
    global _ssm_cache, _cache_loaded
    _ssm_cache = {}
    _cache_loaded = False


def apply_ssm_params(config, ssm_params: dict) -> None:
    """Apply SSM parameters to an AppConfig instance.

    Priority chain (highest → lowest):
      SSM Parameter Store → environment variables → config.json → dataclass defaults

    Credential params (alpaca keys) are injected into os.environ so the
    existing ``_get_credentials()`` in ``client.py`` picks them up.
    """
    for short_name, value in ssm_params.items():
        mapping = _PARAM_MAP.get(short_name)
        if mapping is None:
            logger.debug("Unknown SSM param: %s", short_name)
            continue

        section, field, cast = mapping

        if section == "env":
            # Inject into environment — existing code reads from os.getenv()
            os.environ.setdefault(field, value)
        elif section == "app":
            setattr(config, field, cast(value))
        elif section == "risk":
            setattr(config.risk, field, cast(value))
        elif section == "scheduler":
            setattr(config.scheduler, field, cast(value))
