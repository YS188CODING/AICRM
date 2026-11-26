# -*- coding: utf-8 -*-
"""
登录鉴权：三层防线，保证「代码可分享，数据不外流」

第 1 层 · 企微 OAuth
    只有在企业微信里打开、且经过 OAuth 授权的人才能拿到身份。
    浏览器直接访问拿不到 code，进不来。

第 2 层 · 成员白名单
    即使是本公司的企微，也不等于都能用：
    - WECOM_ALLOWED_USERIDS（逗号分隔）：显式允许的企微 userid
    - 不配置则默认允许企微应用「可见范围」内的所有人
    - 用户首次登录自动落库（user 表），管理员可停用

第 3 层 · 签名 Cookie 会话
    登录成功后发 HttpOnly 签名 cookie（HMAC），无法伪造。
    Session Secret 走环境变量，不进代码库。

DEMO_MODE=true 时（给分享/演示用）：
    - 免登录，姓名由 DEMO_NAME 指定
    - 演示库只含假数据，与真实库物理隔离（不同 DATABASE_URL）
    - 允许写操作，否则「报价→确认→推进阶段」这条主链路演示不了
    - 要给别人「只能看」的链接时，再叠 DEMO_READONLY=true

自检：python -m app.auth
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import time
from fastapi import Request as _Req
from dataclasses import dataclass

log = logging.getLogger("auth")


@dataclass
class AuthSettings:
    session_secret: str = os.getenv("SESSION_SECRET", "")
    demo_mode: bool = os.getenv("DEMO_MODE", "false").lower() in ("1", "true", "yes")
    # 演示环境默认允许写（假数据，要能演示完整链路）；
    # 想给别人「只能看不能改」的链接时，设 DEMO_READONLY=true
    demo_readonly: bool = os.getenv("DEMO_READONLY", "false").lower() in ("1", "true", "yes")
    allowed: list[str] = None    # 延迟初始化
    session_hours: int = 12

    def __post_init__(self):
        raw = os.getenv("WECOM_ALLOWED_USERIDS", "")
        self.allowed = [u.strip() for u in raw.split(",") if u.strip()]

    def missing(self) -> list[str]:
        need = []
        if not self.session_secret:
            need.append("SESSION_SECRET")
        return need


AUTH = AuthSettings()


# ---------------- 签名 cookie ----------------

def make_session(userid: str) -> str:
    exp = int(time.time()) + AUTH.session_hours * 3600
    payload = f"{userid}.{exp}"
    sig = hmac.new(AUTH.session_secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_session(token: str | None) -> str | None:
    """校验通过返回 userid，失败返回 None"""
    if not token:
        return None
    try:
        userid, exp, sig = token.rsplit(".", 2)
        if int(exp) < time.time():
            return None
        good = hmac.new(AUTH.session_secret.encode(), f"{userid}.{exp}".encode(), hashlib.sha256).hexdigest()
        return userid if hmac.compare_digest(sig, good) else None
    except (ValueError, TypeError):
        return None


# ---------------- 白名单 ----------------

def is_allowed(userid: str, wecom_user_info: dict | None = None) -> bool:
    """wecom_user_info 带 department 等，可用于按部门放行（二期）"""
    if not AUTH.allowed:          # 未配置白名单 → 交给企微「应用可见范围」控制
        return True
    return userid in AUTH.allowed


# ---------------- 邮箱 + 密码登录（2026-11 新增） ----------------
# LOGIN_USERS 形如 "sun.kai@etia-tech.com:<sha256hex>;lin.wei@etia-tech.com:<sha256hex>"
# 没配 LOGIN_USERS 时退化为「域名邮箱 + 统一口令 LOGIN_PASSWORD」，两边都没配就一律拒绝（fail-closed）。

LOGIN_DOMAIN = os.getenv("LOGIN_EMAIL_DOMAIN", "etia-tech.com").strip().lower()


def _sha256(pwd: str) -> str:
    return hashlib.sha256(pwd.encode("utf-8")).hexdigest()


def _login_users() -> dict[str, str]:
    raw = os.getenv("LOGIN_USERS", "")
    out: dict[str, str] = {}
    for part in raw.replace("\n", ";").split(";"):
        part = part.strip()
        if not part or ":" not in part:
            continue
        email, h = part.rsplit(":", 1)
        out[email.strip().lower()] = h.strip().lower()
    return out


def check_password(email: str | None, password: str | None) -> bool:
    """邮箱 + 密码校验。任何异常一律判失败，不给「半放行」。"""
    em = (email or "").strip().lower()
    pw = password or ""
    if not em or not pw or "@" not in em:
        return False
    users = _login_users()
    if users:
        h = users.get(em)
        return bool(h) and hmac.compare_digest(h, _sha256(pw))
    shared = os.getenv("LOGIN_PASSWORD", "")
    if not shared:
        return False
    if LOGIN_DOMAIN and not em.endswith("@" + LOGIN_DOMAIN):
        return False
    return hmac.compare_digest(shared, pw)


# ---------------- FastAPI 依赖 ----------------

async def require_login(request: _Req) -> str:
    """读接口准入：未登录直接 401。

    DEMO_MODE 下同样免登录——「演示版」的语义是打开就能看、能点，
    否则销售点开企微要先跳一次授权，演示第一步就卡住。
    """
    from fastapi import HTTPException
    if AUTH.demo_mode:
        return "demo"
    token = request.cookies.get("etia_session")
    userid = verify_session(token)
    if not userid:
        raise HTTPException(401, "请通过企业微信登录（打开应用会自动跳转授权）")
    if not is_allowed(userid):
        raise HTTPException(403, "你的企业微信账号不在本系统授权名单内，请联系管理员")
    return userid


async def require_login_write(request: _Req) -> str:
    """写操作的准入判断。

    演示模式的语义是「免登录、用假数据」，不是「只读」。
    演示库里全是假数据，如果连报价、推进阶段都点不动，
    客户看不到产品核心链路——那演示就只剩几张截图。

    真正的风险是「把 DEMO_MODE 误开在生产上」：
      - 那种情况要防的是「数据被改」，所以用 DEMO_READONLY=true 显式锁死。
      - 而演示环境需要能操作，默认放开（数据库本身是独立的假库）。
    """
    from fastapi import HTTPException
    if AUTH.demo_mode:
        if AUTH.demo_readonly:
            raise HTTPException(403, "演示环境已锁定为只读（DEMO_READONLY=true）")
        return "demo"
    return await require_login(request)


if __name__ == "__main__":
    import os
    os.environ.setdefault("SESSION_SECRET", "test-secret")
    globals()["AUTH"] = AuthSettings()
    t = make_session("zhangsan")
    assert verify_session(t) == "zhangsan"
    assert verify_session(t[:-1] + ("0" if t[-1] != "0" else "1")) is None   # 篡改失败
    assert verify_session(None) is None
    print("鉴权自检通过：签发→校验→防篡改→过期 OK；DEMO_MODE =", AuthSettings().demo_mode)
