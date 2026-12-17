import hashlib
import json
import re
import time
from typing import Dict, Optional, Tuple

import requests

from ..utils.logger import Logger

try:
    from pyncm.apis.login import LoginViaCellphone
    from pyncm import GetCurrentSession
    PYNCM_AVAILABLE = True
except ImportError:
    PYNCM_AVAILABLE = False


def _safe_code(value):
    # Only bounded numeric status codes may enter public Actions logs.
    if type(value) is int and 0 <= value <= 99999:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,5}", value):
        return int(value)
    return None


def _failure_reason(payload=None, http_status=None, exc=None):
    code = None
    messages = []
    candidates = [payload]
    if exc is not None:
        candidates.extend(exc.args)
        response = getattr(exc, "response", None)
        if response is not None:
            http_status = _safe_code(getattr(response, "status_code", None))
            try:
                candidates.append(response.json())
            except (ValueError, TypeError):
                pass
    for candidate in candidates:
        if isinstance(candidate, str):
            # Inspect locally only; never output remote bodies or exception text.
            if len(candidate) <= 16384:
                try:
                    decoded = json.loads(candidate)
                except (ValueError, TypeError):
                    decoded = None
                if isinstance(decoded, dict):
                    candidate = decoded
                else:
                    messages.append(candidate.lower())
        if isinstance(candidate, dict):
            if code is None:
                code = _safe_code(candidate.get("code"))
            for key in ("message", "msg", "error"):
                value = candidate.get(key)
                if isinstance(value, str):
                    messages.append(value[:4096].lower())
    msg = " ".join(messages)
    status = _safe_code(http_status)
    if any(word in msg for word in ("captcha", "verification", "verify", "验证码", "验证", "风控", "risk control", "扫码", "短信")):
        reason = "Interactive verification may be required; sign in using the official app"
    elif any(word in msg for word in ("password", "密码", "账号不存在", "手机号不存在", "invalid credentials")):
        reason = "Login credentials may be invalid; check repository Secrets"
    elif status == 429 or code == 429:
        reason = "Login rate limited; stop repeated login attempts"
    elif isinstance(exc, requests.exceptions.SSLError):
        reason = "TLS connection failed"
    elif isinstance(exc, requests.exceptions.Timeout):
        reason = "Login network timeout"
    elif isinstance(exc, requests.exceptions.ConnectionError):
        reason = "Login network connection failed"
    elif status in (401, 403):
        reason = "Login request denied; check credentials or complete official verification"
    elif status is not None and 500 <= status <= 599:
        reason = "Login server returned an upstream error"
    elif code is not None:
        reason = "Login API rejected the request; check credentials or official verification"
    elif exc is not None:
        # Exception type alone is safe; no raw exception, headers, URLs or cookies.
        reason = "Login library exception (" + type(exc).__name__ + "); inspect library compatibility or complete official verification"
    else:
        reason = "Unexpected login response; check library compatibility"
    if code is not None:
        reason += f"; API code={code}"
    if status is not None:
        reason += f"; HTTP status={status}"
    return reason


class AuthService:
    def __init__(self, logger: Logger):
        self.logger = logger
        self.last_error = ""
        if not PYNCM_AVAILABLE:
            self.logger.error("pyncm library is unavailable")
            raise ImportError("pyncm library is unavailable")

    def _hash_password(self, password: str) -> str:
        return hashlib.md5(password.encode()).hexdigest()

    def _fail(self, reason):
        self.last_error = reason
        self.logger.error(reason)
        return False, None

    def login(self, phone: str, password: str = None, md5_password: str = None) -> Tuple[bool, Optional[Dict[str, str]]]:
        self.last_error = ""
        if not phone or not phone.strip():
            return self._fail("NETEASE_PHONE is missing")
        if password:
            password_hash = self._hash_password(password)
            if md5_password and md5_password.strip().lower() != password_hash:
                self.logger.warning("Password and MD5 Secrets differ; using NETEASE_PASSWORD only")
        elif md5_password:
            password_hash = md5_password.strip().lower()
            if not re.fullmatch(r"[0-9a-f]{32}", password_hash):
                return self._fail("NETEASE_MD5_PASSWORD must be a 32-character hexadecimal MD5 hash")
        else:
            return self._fail("No login password configured")
        self.logger.info("Attempting NetEase login via pyncm")
        for attempt in range(2):
            try:
                result = LoginViaCellphone(phone.strip(), passwordHash=password_hash, ctcode=86)
                break
            except requests.exceptions.ConnectTimeout as exc:
                if attempt == 0:
                    self.logger.warning("Login connection timed out before connection; retrying once")
                    time.sleep(2)
                    continue
                return self._fail(_failure_reason(exc=exc))
            except Exception as exc:
                return self._fail(_failure_reason(exc=exc))
        if not isinstance(result, dict) or _safe_code(result.get("code")) != 200:
            return self._fail(_failure_reason(payload=result))
        try:
            session = GetCurrentSession()
            music_u = session.cookies.get("MUSIC_U")
            csrf = session.cookies.get("__csrf")
        except Exception as exc:
            return self._fail("Login accepted but session Cookie extraction failed (" + type(exc).__name__ + ")")
        if not music_u or not csrf:
            return self._fail("Login accepted but required MUSIC_U or CSRF Cookie is missing")
        self.logger.info("Login succeeded and required Cookies are present")
        return True, {"Cookie_MUSIC_U": music_u, "Cookie___csrf": csrf}
