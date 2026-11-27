import logging
import os
import sys

import requests

from src.utils.auth import AuthService
from src.utils.github import GitHubService
from src.utils.logger import Logger
from src.utils.notification import NotificationService


class NotificationConfig:
    def get(self, key, default=None):
        return os.getenv(key.upper()) or default


def valid_cookie(music_u, csrf):
    if not music_u or not csrf:
        return False
    response = requests.get(
        "https://music.163.com/api/nuser/account/get",
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124.0.0.0 Safari/537.36",
            "Referer": "https://music.163.com/",
        },
        cookies={"MUSIC_U": music_u, "__csrf": csrf},
        timeout=20,
    )
    response.raise_for_status()
    data = response.json()
    return data.get("code") == 200 and bool(data.get("account"))


def main():
    logger = Logger(logging.INFO)
    notifier = NotificationService(NotificationConfig(), logger)
    try:
        phone = os.getenv("NETEASE_PHONE")
        password = os.getenv("NETEASE_PASSWORD")
        md5_password = os.getenv("NETEASE_MD5_PASSWORD")
        missing = []
        if not phone:
            missing.append("NETEASE_PHONE")
        if not (password or md5_password):
            missing.append("NETEASE_PASSWORD or NETEASE_MD5_PASSWORD")
        if not os.getenv("GH_TOKEN"):
            missing.append("GH_TOKEN")
        if not os.getenv("GH_REPO"):
            missing.append("GH_REPO")
        if missing:
            raise RuntimeError("Missing configuration: " + ", ".join(missing))

        github = GitHubService(logger)
        if not github.get_public_key():
            raise RuntimeError("GitHub Secrets public key unavailable; check GH_TOKEN permissions")

        success, cookies = AuthService(logger).login(
            phone=phone,
            password=password if not md5_password else None,
            md5_password=md5_password,
        )
        if not success or not cookies:
            raise RuntimeError("NetEase login failed; check credentials or interactive verification")

        music_u = cookies.get("Cookie_MUSIC_U")
        csrf = cookies.get("Cookie___csrf")
        if not valid_cookie(music_u, csrf):
            raise RuntimeError("New Cookie failed account validation; existing Secrets preserved")

        if os.getenv("GITHUB_ACTIONS") == "true":
            print("::add-mask::" + music_u, flush=True)
            print("::add-mask::" + csrf, flush=True)

        # Two independent API writes: do not report success unless both succeed.
        if not github.update_cookies({"MUSIC_U": music_u, "CSRF": csrf}):
            raise RuntimeError("GitHub Secrets update incomplete; verify both Secrets")

        logger.info("Cookie refresh successful; both GitHub Secrets updated")
        notifier.send_notification("网易云音乐 Cookie 更新成功", "新 Cookie 已通过验证，MUSIC_U 和 CSRF 已更新。")
        return 0
    except Exception as exc:
        message = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        logger.error("Cookie refresh failed: " + message)
        notifier.send_notification("网易云音乐 Cookie 更新失败", message)
        return 1


if __name__ == "__main__":
    sys.exit(main())
