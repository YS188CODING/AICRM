# -*- coding: utf-8 -*-
"""权限上下文：把「谁能看什么、谁能改什么」集中成一处。

三个角色：
- SALES        只看自己名下客户/项目；排行榜里他人只显示指数
- SALES_MANAGER 看本团队全量；排行榜可见全团队金额
- ADMIN / BOSS  看全公司（含跨国家团队），排行榜全量可见

排行榜是敏感数据：一旦暴露精确金额，销售就会开始藏单。这一层不写在路由里，
而是统一从这里取，避免每个接口各写一套判断。
"""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import Request

from app.auth import AUTH, require_login


@dataclass
class AuthzContext:
    userid: str = "demo"
    name: str | None = None
    team: str | None = None
    role: str = "ADMIN"
    scope: str | None = None          # 数据权限：ALL / UV / LABEL

    @property
    def is_manager(self) -> bool:
        return self.role in ("SALES_MANAGER", "ADMIN", "BOSS")

    @property
    def is_admin(self) -> bool:
        return self.role in ("ADMIN", "BOSS")

    def can_see_amount(self, key: str, dim: str) -> bool:
        """dim=sales 时 key 是销售名；team/country 维度按角色放行。"""
        if self.is_manager:
            return True
        if dim == "sales":
            return key == self.name
        return False

    def can_see_project(self, owner_name: str | None, team: str | None) -> bool:
        if self.is_admin:
            return True
        if self.is_manager:
            return team == self.team
        return owner_name == self.name


async def current_actor(request: Request) -> AuthzContext:
    """从签名会话取身份。演示模式返回一个管理员上下文，方便本地看全部效果。"""
    if AUTH.demo_mode:
        return AuthzContext(userid="demo", name=DEMO_NAME, team="华东组", role="ADMIN")

    userid = await require_login(request)
    # 邮箱登录（userid 里带 @）：当前演示库没有真实组织架构，登录者一律按 ADMIN 放开看全公司
    # 真实权限（按团队/销售收紧）等 ERP 组织同步、用户表建档后再接管
    if "@" in userid:
        # 邮箱登录：按 user 表的邮箱反查角色/团队/权限；查不到只给最小权限（SALES）
        try:
            from sqlmodel import Session, select
            from app.domain.models import User
            from app.main import engine
            with Session(engine) as s:
                u = s.exec(select(User).where(User.email == userid.lower())).first()
                if u:
                    return AuthzContext(userid=userid, name=u.name, team=u.team,
                                        role=u.role or "SALES", scope=u.scope)
        except Exception:                               # noqa: BLE001
            pass
        return AuthzContext(userid=userid, name=userid.split("@")[0], team=None, role="SALES")
    # 真实环境：userid → 本地用户表 → 角色。userid 与 User.name 的映射在建档时写入
    try:
        from sqlmodel import Session, select
        from app.domain.models import User
        from app.main import engine
        with Session(engine) as s:
            u = s.exec(select(User).where(User.wecom_userid == userid)).first()
            if u:
                return AuthzContext(userid=userid, name=u.name, team=u.team,
                                    role=u.role or "SALES", scope=u.scope)
    except Exception:                                  # noqa: BLE001
        pass
    return AuthzContext(userid=userid, name=userid, team=None, role="SALES")


# 演示模式下的身份名，和演示库里的销售名保持一致，否则「我的排名」会算不出来
DEMO_NAME = "演示用户"
