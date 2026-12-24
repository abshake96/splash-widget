"""Read-only HTTP clients and provider adapters.

No adapter starts, stops, or configures a server.  All requests are bounded,
redirects are refused, and credentials are never included in URLs or logs.
"""

from __future__ import annotations

import http.cookiejar
import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Optional

from .client import parse_status
from .providers import (
    MAX_TELEMETRY_BYTES,
    ProviderConfig,
    ProviderSnapshot,
    join_endpoint,
    parse_count as _count,
    parse_number as _num,
    remote_plain_http,
    strata_telemetry_url,
)
from .rates import RateTracker


class FetchError(Exception):
    """A HTTP/JSON failure with a safe, machine-readable category."""

    def __init__(self, kind: str, status: Optional[int] = None) -> None:
        super().__init__(kind)
        self.kind = kind
        self.status = status


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request_json(
    url: str,
    *,
    method: str = "GET",
    headers: Optional[dict] = None,
    payload: Optional[dict] = None,
    timeout: float = 2.0,
    cookie_jar: Optional[http.cookiejar.CookieJar] = None,
    max_bytes: int = MAX_TELEMETRY_BYTES,
) -> dict:
    """GET/POST a bounded JSON object without following redirects.

    The caller owns ``cookie_jar`` when an oMLX admin session is needed.  A
    fresh opener per request still shares that jar, which is the important
    part of the oMLX login/retry flow.
    """
    request_headers = {
        "Accept": "application/json",
        "User-Agent": "splash-widget/0.2",
    }
    if headers:
        request_headers.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(
        url, data=data, headers=request_headers, method=method
    )
    handlers = [_NoRedirect(), urllib.request.ProxyHandler({})]
    if cookie_jar is not None:
        handlers.append(urllib.request.HTTPCookieProcessor(cookie_jar))
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(req, timeout=timeout) as response:
            status = response.getcode()
            if status != 200:
                raise FetchError("http_error", status)
            body = response.read(max_bytes + 1)
            if len(body) > max_bytes:
                raise FetchError("response_too_large", status)
            try:
                decoded = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise FetchError("invalid_json", status) from exc
            if not isinstance(decoded, dict):
                raise FetchError("invalid_response", status)
            return decoded
    except FetchError:
        raise
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise FetchError("auth_required", exc.code) from exc
        raise FetchError("http_error", exc.code) from exc
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise FetchError("unreachable", None) from exc


def auth_headers(config: ProviderConfig) -> dict:
    if not config.api_key:
        return {}
    if config.auth_style == "x-api-key":
        return {"x-api-key": config.api_key}
    return {"Authorization": "Bearer " + config.api_key}


def _insecure_failure(config: ProviderConfig) -> Optional[ProviderSnapshot]:
    # Never send a credential over an explicitly remote plain-HTTP connection.
    if remote_plain_http(config.url) and config.api_key:
        return ProviderSnapshot.failure(
            config.provider, "insecure_transport"
        )
    return None


def _failure(config: ProviderConfig, exc: FetchError) -> ProviderSnapshot:
    return ProviderSnapshot.failure(
        config.provider,
        exc.kind,
        auth=exc.kind == "auth_required",
    )


@dataclass
class OMLXStatus:
    active_requests: Optional[int] = None
    waiting_requests: Optional[int] = None
    status_ok: bool = True


@dataclass
class OMLXActivity:
    prefill_live: Optional[float] = None
    decode_live: Optional[float] = None
    total_active_requests: Optional[int] = None
    total_waiting_requests: Optional[int] = None


def parse_omlx_status(data: dict) -> OMLXStatus:
    state = data.get("status")
    status_ok = True
    if state is not None:
        status_ok = str(state).lower() in ("ok", "ready", "online")
    return OMLXStatus(
        active_requests=_count(data.get("active_requests")),
        waiting_requests=_count(data.get("waiting_requests")),
        status_ok=status_ok,
    )


def parse_omlx_activity(data: dict) -> OMLXActivity:
    active_models = data.get("active_models")
    if isinstance(active_models, dict):
        models = active_models.get("models")
        total_active = _count(active_models.get("total_active_requests"))
        total_waiting = _count(active_models.get("total_waiting_requests"))
    elif isinstance(active_models, list):
        models = active_models
        total_active = _count(data.get("total_active_requests"))
        total_waiting = _count(data.get("total_waiting_requests"))
    else:
        # Tolerate a top-level models array as well as the documented shape.
        models = data.get("models")
        total_active = _count(data.get("total_active_requests"))
        total_waiting = _count(data.get("total_waiting_requests"))
    if not isinstance(models, list):
        return OMLXActivity(
            total_active_requests=total_active,
            total_waiting_requests=total_waiting,
        )

    prefill_rows = 0
    prefill_values = 0
    decode_rows = 0
    decode_values = 0
    prefill_total = 0.0
    decode_total = 0.0
    for model in models:
        if not isinstance(model, dict):
            continue
        prefilling = model.get("prefilling")
        generating = model.get("generating")
        if isinstance(prefilling, list):
            for row in prefilling:
                if not isinstance(row, dict):
                    continue
                prefill_rows += 1
                speed = _num(row.get("speed"))
                if speed is not None:
                    prefill_values += 1
                    prefill_total += max(0.0, speed)
        if isinstance(generating, list):
            for row in generating:
                if not isinstance(row, dict):
                    continue
                decode_rows += 1
                rate = _num(row.get("tokens_per_second"))
                if rate is not None:
                    decode_values += 1
                    decode_total += max(0.0, rate)

    prefill = 0.0 if prefill_rows == 0 else (
        prefill_total if prefill_values else None
    )
    decode = 0.0 if decode_rows == 0 else (
        decode_total if decode_values else None
    )
    return OMLXActivity(
        prefill_live=prefill,
        decode_live=decode,
        total_active_requests=total_active,
        total_waiting_requests=total_waiting,
    )


class SplashAdapter:
    def __init__(self) -> None:
        self.tracker = RateTracker()

    def reset(self) -> None:
        self.tracker.reset()

    def fetch(self, config: ProviderConfig) -> ProviderSnapshot:
        insecure = _insecure_failure(config)
        if insecure is not None:
            return insecure
        try:
            data = request_json(
                join_endpoint(config.url, "/status"),
                headers=auth_headers(config),
                timeout=config.timeout,
            )
        except FetchError as exc:
            return _failure(config, exc)
        status = parse_status(data)
        rates = self.tracker.update(status)
        busy = None
        if status.active_request_count is not None:
            busy = status.active_request_count > 0
        return ProviderSnapshot(
            provider="splash",
            online=True,
            busy=busy,
            prefill_live=rates.prefill_live,
            decode_live=rates.decode_live,
        )


class OMLXAdapter:
    def __init__(self) -> None:
        self._cookies = http.cookiejar.CookieJar()

    def reset(self) -> None:
        self._cookies.clear()

    def fetch(self, config: ProviderConfig) -> ProviderSnapshot:
        insecure = _insecure_failure(config)
        if insecure is not None:
            return insecure
        try:
            status_data = request_json(
                join_endpoint(config.url, "/api/status"),
                headers=auth_headers(config),
                timeout=config.timeout,
                cookie_jar=self._cookies,
            )
        except FetchError as exc:
            return _failure(config, exc)
        status = parse_omlx_status(status_data)

        activity_data = None
        activity_error = None
        try:
            activity_data = request_json(
                join_endpoint(config.url, "/admin/api/activity"),
                headers=auth_headers(config),
                timeout=config.timeout,
                cookie_jar=self._cookies,
            )
        except FetchError as exc:
            activity_error = exc
            if exc.kind == "auth_required" and config.api_key:
                try:
                    request_json(
                        join_endpoint(config.url, "/admin/api/login"),
                        method="POST",
                        payload={"api_key": config.api_key},
                        timeout=config.timeout,
                        cookie_jar=self._cookies,
                    )
                    activity_data = request_json(
                        join_endpoint(config.url, "/admin/api/activity"),
                        headers=auth_headers(config),
                        timeout=config.timeout,
                        cookie_jar=self._cookies,
                    )
                    activity_error = None
                except FetchError as login_exc:
                    activity_error = login_exc

        activity = parse_omlx_activity(activity_data or {})
        active = status.active_requests
        waiting = status.waiting_requests
        if active is None:
            active = activity.total_active_requests
        if waiting is None:
            waiting = activity.total_waiting_requests
        busy = None
        if active is not None or waiting is not None:
            busy = (active or 0) > 0 or (waiting or 0) > 0

        auth_required = bool(
            activity_error is not None and activity_error.kind == "auth_required"
        )
        error = None
        if activity_error is not None:
            error = activity_error.kind
        return ProviderSnapshot(
            provider="omlx",
            online=status.status_ok,
            busy=busy,
            auth_required=auth_required,
            prefill_live=activity.prefill_live,
            decode_live=activity.decode_live,
            error=error,
        )


def _strata_phase_activity(work: dict) -> tuple[Optional[bool], Optional[bool], bool]:
    """Infer phase activity from request/slot state and request progress.

    Strata 0.2.41's legacy normalizer can copy a stale prefill mean while a
    request is generating.  Request rows also carry first_token/generated
    progress, which distinguishes decode from a stale ``reading`` state.
    """
    prefill_states = {"reading", "read", "prefill", "prefilling", "prompt"}
    decode_states = {
        "decoding", "decode", "generating", "answer", "answering", "writing",
    }
    inactive_states = {
        "idle", "empty", "free", "queued", "waiting", "waiting_resources",
        "waiting_prefix", "waiting_mask", "completed", "cancelled", "failed",
        "timeout", "error",
    }
    categories = []
    unknown = False
    for collection_name in ("requests", "slots"):
        rows = work.get(collection_name)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                unknown = True
                continue
            state = str(row.get("state", row.get("phase", ""))).lower().strip()
            generated = _num(row.get("generated"))
            first_token = row.get("first_engine_token_s")
            if state in inactive_states:
                categories.append("inactive")
            elif collection_name == "requests" and (
                state in decode_states
                or first_token is not None
                or (generated is not None and generated > 0)
            ):
                categories.append("decode")
            elif state in decode_states:
                categories.append("decode")
            elif state in prefill_states:
                categories.append("prefill")
            else:
                unknown = True
    if not categories:
        return None, None, False
    has_prefill = "prefill" in categories
    has_decode = "decode" in categories
    if not has_prefill and not has_decode:
        if unknown:
            return None, None, False
        return False, False, False
    prefill = True if has_prefill else (None if unknown else False)
    decode = True if has_decode else (None if unknown else False)
    return prefill, decode, has_prefill or has_decode


def strata_snapshot(data: dict) -> ProviderSnapshot:
    if data.get("schema_version") != 1:
        raise ValueError("unsupported telemetry schema")
    rates = data.get("rates")
    if not isinstance(rates, dict):
        rates = {}
    # v1 uses rates.prefill_tok_s.  Some engine/raw responses expose the
    # reported mean under prefill_tok_s_mean; accept that alias, but do not
    # fall back to an unrelated top-level value that may be stale.
    prefill = _num(rates.get("prefill_tok_s"))
    if prefill is None:
        prefill = _num(rates.get("prefill_tok_s_mean"))
    decode = _num(rates.get("answer_tok_s"))

    work = data.get("work")
    if not isinstance(work, dict):
        work = {}
    active = _num(work.get("active"))
    slots = work.get("slots")
    prefill_active, decode_active, phase_busy = _strata_phase_activity(work)
    slot_busy = True if phase_busy else None
    if isinstance(slots, list) and slots:
        known_states = []
        for slot in slots:
            if not isinstance(slot, dict):
                continue
            state = str(slot.get("state", "")).lower()
            known_states.append(state)
        if slot_busy is None and known_states and all(
            state in ("idle", "empty", "free") for state in known_states
        ):
            slot_busy = False
    if active is not None:
        busy = active > 0 or slot_busy is True
    elif slot_busy is not None:
        busy = slot_busy
    elif isinstance(slots, list) and not slots and _count(work.get("occupied_slots")) == 0:
        busy = False
    else:
        busy = None

    # Known idle/phase transitions are real zeros.  Unknown phase information
    # leaves the engine-reported value untouched instead of guessing.
    if busy is False:
        prefill = 0.0
        decode = 0.0
    if prefill_active is False:
        prefill = 0.0
    if decode_active is False:
        decode = 0.0

    instance = data.get("instance")
    if not isinstance(instance, dict):
        instance = {}
    instance_id = instance.get("id")
    if instance_id is not None:
        instance_id = str(instance_id)
    return ProviderSnapshot(
        provider="strata",
        online=True,
        busy=busy,
        prefill_live=prefill,
        decode_live=decode,
        instance_id=instance_id,
    )


class StrataAdapter:
    def reset(self) -> None:
        # Strata uses reported rates; per-provider display history is reset by
        # the app's ProviderTracker when connection settings change.
        pass

    def fetch(self, config: ProviderConfig) -> ProviderSnapshot:
        insecure = _insecure_failure(config)
        if insecure is not None:
            return insecure
        url = strata_telemetry_url(config.url)
        try:
            data = request_json(
                url,
                headers=auth_headers(config),
                timeout=config.timeout,
            )
        except FetchError as exc:
            # The upstream client accepts either Bearer or x-api-key.  Try the
            # alternate header once after a 401, but never retry insecure HTTP.
            if exc.kind == "auth_required" and config.api_key and config.auth_style == "bearer":
                try:
                    data = request_json(
                        url,
                        headers={"x-api-key": config.api_key},
                        timeout=config.timeout,
                    )
                except FetchError as alternate_exc:
                    return _failure(config, alternate_exc)
            else:
                return _failure(config, exc)
        try:
            return strata_snapshot(data)
        except ValueError:
            return ProviderSnapshot.failure(config.provider, "unsupported_schema")
