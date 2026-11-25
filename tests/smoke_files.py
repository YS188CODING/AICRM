# -*- coding: utf-8 -*-
"""对象存储自测：key 规则 + 本地落盘回读 + 上传接口。

跑法（先起服务）：
    python tests/smoke_files.py http://127.0.0.1:8013
没有 COS 密钥时会走本地盘，正好覆盖 demo/开发路径；配了密钥就在 COS 上跑同一套断言。
"""
from __future__ import annotations

import io
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import storage            # noqa: E402

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8013"


def main() -> None:
    ok, fail = 0, []

    def check(name, cond, extra=""):
        nonlocal ok
        if cond:
            ok += 1
        else:
            fail.append(f"{name} {extra}")

    when = datetime(2026, 11, 25, 9, 30, tzinfo=timezone.utc)
    k = storage.visit_photo_key("C-26-0003", when, 1, "image/jpeg")
    check("照片 key 年月客户分段", k == "visit/2026/11/C-26-0003/20261125_0930_1.jpg", k)
    check("语音 key 无序号", storage.voice_key("C-26-0003", when).endswith("/20261125_0930.m4a"),
          storage.voice_key("C-26-0003", when))
    check("报告 key 带名", "质量报告" in storage.report_key("C-26-0003", "质量报告", when))
    check("导入 key 带批次", storage.import_key(12, "ETIA-选品库.xlsx", when).startswith("import/2026/11/B12/"),
          storage.import_key(12, "ETIA-选品库.xlsx", when))
    check("脏客户名被洗掉", "/" not in storage.visit_photo_key("C/26/0003", when).split("/")[-2],
          storage.visit_photo_key("C/26/0003", when))

    # 落盘 + 回读
    data = b"\xff\xd8\xff\xe0fakejpeg"
    put = storage.put(k, data, "image/jpeg")
    check("写入有 backend", put["backend"] in ("cos", "local"), str(put))
    if put["backend"] == "local":
        check("本地文件真写盘", Path(put["path"]).exists(), put["path"])
        check("本地能给出 url", storage.presign(k) == f"/api/files/{k}", str(storage.presign(k)))

    # HTTP 上传接口
    c = httpx.Client(base_url=BASE, timeout=30)
    r = c.post("/api/files/upload",
               params={"kind": "visit_photo", "account_code": "C-26-0003", "seq": 2},
               files={"file": ("door.jpg", io.BytesIO(data), "image/jpeg")})
    d = r.json() if r.status_code < 500 else {}
    check("上传 200", r.status_code == 200, r.text[:200])
    check("返回 key 与 url", d.get("key", "").startswith("visit/") and d.get("url"), str(d)[:160])
    check("key 存进库别存 url", "key" in d and "url" in d)
    if d.get("backend") == "local" and d.get("key"):
        g = c.get(f"/api/files/{d['key']}")
        check("本地读取 200", g.status_code == 200, str(g.status_code))
    r2 = c.post("/api/files/upload", params={"kind": "bogus"}, files={"file": ("x.jpg", io.BytesIO(data), "image/jpeg")})
    check("非法 kind 被拒", r2.status_code == 400, r2.text[:120])

    print(f"PASS {ok} / {ok + len(fail)}")
    for f in fail:
        print("  FAIL:", f)
    sys.exit(0 if not fail else 1)


if __name__ == "__main__":
    main()
