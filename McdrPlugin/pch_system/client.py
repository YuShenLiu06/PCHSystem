import logging
from dataclasses import dataclass
from typing import Optional, Union

import requests

from .config import PchSystemConfig

_log = logging.getLogger("pch_system")


@dataclass
class LoginResult:
    login_url: str
    expires_in: int
    previous_tokens_revoked: int
    # 需求 4：后端 /auth/token 探前端上报；None=后端未探/旧版，True/False=已探
    frontend_online: Optional[bool] = None


# 联合返回类型：LoginResult 成功 / 哨兵字符串 / None（网络失败）
LoginOutcome = Union[LoginResult, str, None]


def request_login_url(cfg: PchSystemConfig, player_name: str, player_uuid: str) -> LoginOutcome:
    """调后端 POST /auth/token，返回 LoginResult 或哨兵 '__RATE_LIMITED__' / '__REMOVED__' 或 None。"""
    url = f"{cfg.api_url.rstrip('/')}/auth/token"
    payload = {"uuid": player_uuid, "name": player_name}
    headers = {"X-Service-Token": cfg.service_token, "Content-Type": "application/json"}
    last_err: Optional[str] = None
    for attempt in range(cfg.http_retries + 1):
        try:
            resp = requests.post(url, json=payload, headers=headers, timeout=cfg.http_timeout_seconds)
            if resp.status_code == 200:
                data = resp.json()
                return LoginResult(
                    login_url=data["login_url"],
                    expires_in=int(data.get("expires_in", 600)),
                    previous_tokens_revoked=int(data.get("previous_tokens_revoked", 0)),
                    frontend_online=data.get("frontend_online"),
                )
            if resp.status_code == 429:
                _log.warning("login rate limited for %s", player_name)
                return "__RATE_LIMITED__"
            if resp.status_code == 403:
                return "__REMOVED__"
            last_err = f"HTTP {resp.status_code}: {resp.text[:120]}"
        except requests.RequestException as e:
            last_err = repr(e)
    _log.error("request_login_url failed for %s: %s", player_name, last_err)
    return None


def report_server_presence(
    cfg: PchSystemConfig,
    online_players: int,
    *,
    server_running: bool = True,
) -> bool:
    """调后端 POST /v1/map/server-presence 上报在线玩家数（无人时自动暂停后端渲染计时器）。

    非关键路径：单次请求带超时，网络失败静默返回 False，不刷屏。
    """
    if not cfg.api_url or not cfg.service_token:
        return False
    url = f"{cfg.api_url.rstrip('/')}/v1/map/server-presence"
    payload = {
        "online_players": max(0, int(online_players)) if server_running else 0,
        "server_running": bool(server_running),
    }
    headers = {"X-Service-Token": cfg.service_token, "Content-Type": "application/json"}
    try:
        resp = requests.post(
            url, json=payload, headers=headers, timeout=cfg.http_timeout_seconds
        )
        return resp.status_code == 200
    except requests.RequestException as e:
        _log.debug("report_server_presence failed: %r", e)
        return False
