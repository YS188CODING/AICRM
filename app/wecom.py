# -*- coding: utf-8 -*-
"""
企业微信（WeCom）自建应用集成 —— 本工具在企微内以 H5 自建应用方式运行。

三个用途：
1. OAuth 静默授权：企微内打开 H5 → 跳转授权 → 用 code 换 userid → 映射系统 User
2. access_token 缓存（7200s 有效期，集中管理避免各模块重复请求）
3. JS-SDK 签名：语音输入（wx.startRecord → wx.translateVoice）、拍照、定位（拜访签到）

配置全部走环境变量（.env / docker-compose），不进代码库：
    WECOM_CORP_ID    企业 ID（我的企业 → 企业信息）
    WECOM_AGENT_ID   自建应用 AgentId
    WECOM_SECRET     自建应用 Secret
    WECOM_BASE_URL   对外可访问的 H5 首页，如 https://crm.etia.cn
自检：python -m app.wecom   （无配置时输出当前缺失项）
"""
from __future__ import annotations

import os
import time
import logging
import urllib.parse
from dataclasses import dataclass

import requests

log = logging.getLogger("wecom")
API = "https://qyapi.weixin.qq.com/cgi-bin"


@dataclass
class WeComConfig:
    corp_id: str = os.getenv("WECOM_CORP_ID", "")
    agent_id: str = os.getenv("WECOM_AGENT_ID", "")
    secret: str = os.getenv("WECOM_SECRET", "")
    base_url: str = os.getenv("WECOM_BASE_URL", "http://localhost:8000")

    def missing(self) -> list[str]:
        need = {"corp_id": self.corp_id, "agent_id": self.agent_id,
                "secret": self.secret, "base_url": self.base_url}
        return [k for k, v in need.items() if not v]


class WeComClient:
    """access_token 进程内缓存。多实例部署时换 Redis（core/config.py 预留）"""

    def __init__(self, cfg: WeComConfig | None = None):
        self.cfg = cfg or WeComConfig()
        self._token: str | None = None
        self._token_expires: float = 0

    # ---------- token ----------
    def _get_token(self) -> str:
        if self.cfg.missing():
            raise RuntimeError(f"企微配置缺失：{self.cfg.missing()}，请检查环境变量")
        if self._token and time.time() < self._token_expires - 300:
            return self._token
        r = requests.get(f"{API}/gettoken", params={
            "corpid": self.cfg.corp_id, "corpsecret": self.cfg.secret}, timeout=10)
        data = r.json()
        if data.get("errcode"):
            raise RuntimeError(f"获取 access_token 失败：{data}")
        self._token = data["access_token"]
        self._token_expires = time.time() + data.get("expires_in", 7200)
        return self._token

    # ---------- OAuth ----------
    def oauth_url(self, redirect_path: str = "/wecom/done", scope: str = "snsapi_base") -> str:
        """企微内打开的授权跳转地址。snsapi_base 静默授权（免用户确认），拿 userid 足够"""
        redirect = urllib.parse.quote(f"{self.cfg.base_url}{redirect_path}", safe="")
        return (f"https://open.weixin.qq.com/connect/oauth2/authorize"
                f"?appid={self.cfg.corp_id}&redirect_uri={redirect}"
                f"&response_type=code&scope={scope}"
                f"&agentid={self.cfg.agent_id}#wechat_redirect")

    def code_to_userid(self, code: str) -> dict:
        """授权回调 code → userid（自建应用接口）。返回 userid/name 等基础信息"""
        r = requests.get(f"{API}/auth/getuserinfo", params={
            "access_token": self._get_token(), "code": code}, timeout=10)
        data = r.json()
        if data.get("errcode"):
            raise RuntimeError(f"code 换 userid 失败：{data}")
        return {"userid": data.get("userid"), "name": data.get("name")}

    def user_detail(self, userid: str) -> dict:
        r = requests.get(f"{API}/user/get", params={
            "access_token": self._get_token(), "userid": userid}, timeout=10)
        data = r.json()
        if data.get("errcode"):
            raise RuntimeError(f"读取成员失败：{data}")
        return data

    # ---------- JS-SDK ----------
    def jsapi_ticket(self) -> str:
        r = requests.get(f"{API}/get_jsapi_ticket", params={
            "access_token": self._get_token()}, timeout=10)
        data = r.json()
        if data.get("errcode"):
            raise RuntimeError(f"获取 jsapi_ticket 失败：{data}")
        return data["ticket"]

    def jsapi_config(self, url: str, nonce: str, timestamp: int) -> dict:
        """前端 wx.config 所需签名。url 必须与当前页面 URL 完全一致（不含 # 后内容）"""
        import hashlib
        ticket = self.jsapi_ticket()
        raw = f"jsapi_ticket={ticket}&noncestr={nonce}&timestamp={timestamp}&url={url}"
        return {
            "appId": self.cfg.corp_id,
            "timestamp": timestamp,
            "nonceStr": nonce,
            "signature": hashlib.sha1(raw.encode()).hexdigest(),
            "jsApiList": ["startRecord", "stopRecord", "translateVoice",
                          "getLocation", "scanQRCode"],
        }

    # ---------- 消息通知 ----------
    def send_text(self, userid: str, content: str) -> dict:
        """给销售推拜访提醒/待办。生产环境建议改 markdown 卡片"""
        r = requests.post(f"{API}/message/send?access_token={self._get_token()}", json={
            "touser": userid, "msgtype": "text",
            "agentid": int(self.cfg.agent_id),
            "text": {"content": content}}, timeout=10)
        return r.json()


wecom = WeComClient()


if __name__ == "__main__":
    cfg = wecom.cfg
    miss = cfg.missing()
    if miss:
        print("企微配置缺失项：", miss)
        print("授权链接模板（配好后可用）：")
        print("  " + WeComClient(WeComConfig(
            corp_id="<CORP_ID>", agent_id="<AGENTID>",
            base_url="<https://your-domain>")).oauth_url())
    else:
        print("配置齐全，授权入口：", wecom.oauth_url())
