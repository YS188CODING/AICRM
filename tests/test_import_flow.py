"""导入落库全场景回归：幂等、增量、阶段不降、编码学习、批次台账。

用法：python3 tests/test_import_flow.py
前置：服务或 app 可 import；使用独立测试库，不碰正式库。
"""
import os
import shutil
import sqlite3
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
os.chdir(BASE)
os.environ["DEMO_MODE"] = "false"
os.environ["DATABASE_URL"] = f"sqlite:///{BASE}/_test_import.db"

# 用一份空库起跑（不污染正式数据）
if Path("_test_import.db").exists():
    try:
        Path("_test_import.db").unlink()
    except PermissionError:
        print("  [WARN] 上次的测试库仍被占用，将直接复用：_test_import.db")

from fastapi.testclient import TestClient  # noqa: E402

from app.auth import make_session  # noqa: E402
from app.main import app  # noqa: E402


def counts():
    d = sqlite3.connect("_test_import.db")
    out = {}
    for t in ["account", "project", "interaction", "import_batch", "sku_observation"]:
        try:
            out[t] = d.execute(f"select count(*) from {t}").fetchone()[0]
        except Exception:
            out[t] = 0
    d.close()
    return out


def upload(c, path, dry=False):
    with open(path, "rb") as f:
        r = c.post(f"/api/import?dry_run={'true' if dry else 'false'}",
                   files=[("files", (Path(path).name, f,
                                     "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))])
    return r.json()


def main():
    # TestClient 不会触发 startup 事件，手动建表 + 补列（等价于服务首次启动）
    from app.main import _autoload_catalog, _init_db
    _init_db()

    c = TestClient(app)
    c.cookies.set("etia_session", make_session("hanxunbiao"))
    ok = True

    def check(label, cond, detail=""):
        nonlocal ok
        mark = "PASS" if cond else "FAIL"
        if not cond:
            ok = False
        print(f"  [{mark}] {label} {detail}")

    print("① 预览不入库")
    before = counts()
    d = upload(c, "data/sample/演示-跟进反馈表A.xlsx", dry=True)
    after = counts()
    check("预览不改变库", before == after, f"{before} -> {after}")
    check("预览给出变更预估", d["changes"]["projects_new"] > 0, str(d["changes"]))

    print("\n② 首次入库")
    d = upload(c, "data/sample/演示-跟进反馈表A.xlsx")
    c1 = counts()
    check("项目数等于预估", c1["project"] == d["changes"]["projects_new"],
          f"{c1['project']} vs {d['changes']['projects_new']}")
    check("写入了批次台账", c1["import_batch"] == 1)
    check("记录了编码观察", c1["sku_observation"] > 0, f"{c1['sku_observation']} 个")
    p1 = c1["project"]

    print("\n③ 同一文件重复上传（幂等）")
    d = upload(c, "data/sample/演示-跟进反馈表A.xlsx")
    c2 = counts()
    check("项目数不变", c2["project"] == p1, f"{c2['project']} vs {p1}")
    check("全部走匹配", d["changes"]["accounts_new"] == 0 and d["changes"]["projects_new"] == 0)
    check("提示重复上传", "此前已导入过" in d["summary"], d["summary"])

    print("\n④ 增量文件（老客户新项目 + 新客户）")
    d = upload(c, "/tmp/增量周报v2.xlsx")
    c3 = counts()
    ch = d["changes"]
    check("新客户 +1", ch["accounts_new"] == 1, str(ch))
    check("老客户复用不新建", ch["accounts_matched"] >= 1, str(ch))
    check("项目 +3", ch["projects_new"] == 3, f"{ch['projects_new']}")
    check("跟进 +3", ch["interactions_new"] == 3, f"{ch['interactions_new']}")

    print("\n⑤ 阶段只升不降（旧表写低阶段）")
    d = upload(c, "/tmp/旧表回退测试.xlsx")
    c4 = counts()
    check("不新增项目（识别为同一项目）", c4["project"] == c3["project"],
          f"{c3['project']} -> {c4['project']}")
    check("报了阶段冲突", len(d.get("stage_conflicts") or []) >= 1, str(d.get("stage_conflicts")))
    db = sqlite3.connect("_test_import.db")
    stage = db.execute("select stage from project where application_point='增量测试-第二条'").fetchall()
    db.close()
    check("库里阶段仍为 90（未被降级）", all(s[0] == "90" for s in stage), str(stage))

    print("\n⑥ 未知编码待补清单")
    r = c.get("/api/import/unknown-skus")
    u = r.json()
    check("有未知编码", u["total"] > 0, f"{u['total']} 个")
    if u["items"]:
        top = u["items"][0]
        check("带模糊建议字段", "suggest" in top, str(top))

    print("\n⑦ 批次台账")
    r = c.get("/api/import/batches")
    b = r.json()["items"]
    check("有台账记录", len(b) >= 4, f"{len(b)} 批")
    check("台账含增量字段", "projects_new" in b[0], str(list(b[0].keys())[:6]))

    print("\n结果：" + ("全部通过" if ok else "存在失败项"))
    try:
        Path("_test_import.db").unlink(missing_ok=True)
    except PermissionError:
        print("  [WARN] 测试库仍被占用，未删除：_test_import.db（Windows 上属正常）")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
