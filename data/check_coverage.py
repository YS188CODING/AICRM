"""产品编码覆盖率分析：CRM 里出现的编码，官网目录能查到多少。

用法：
    python3 data/check_coverage.py                      # 读默认演示库
    python3 data/check_coverage.py --db real.db         # 读指定库
    python3 data/check_coverage.py a.xlsx b.xlsx       # 直接从跟进表算（推荐，最接近真实）

为什么支持直接从 xlsx 算：演示库的 products 是从小池子里抽的，只有十几种编码，
拿它算覆盖率会得出"34%"这种假数字。真实覆盖率必须基于真实跟进表。
"""
import collections
import pathlib
import sqlite3
import sys

sys.path.insert(0, ".")
from data.catalog_etia import LABEL, UV

CAT = {r[0].upper() for r in LABEL + UV}


def from_db(path: str) -> collections.Counter:
    c = sqlite3.connect(path)
    cnt = collections.Counter()
    for (p,) in c.execute("select products from project").fetchall():
        if not p:
            continue
        for x in str(p).replace("，", ",").split(","):
            x = x.strip().upper()
            if x:
                cnt[x] += 1
    return cnt


def from_xlsx(paths: list[str]) -> collections.Counter:
    from app.importer.parser import parse_file
    cnt = collections.Counter()
    for f in paths:
        for proj in parse_file(pathlib.Path(f)):
            prods = getattr(proj, "products", None) or []
            if isinstance(prods, str):
                prods = prods.replace("，", ",").split(",")
            for x in prods:
                x = str(x).strip().upper()
                if x:
                    cnt[x] += 1
    return cnt


def main() -> None:
    args = sys.argv[1:]
    if args and args[0] == "--db":
        db = args[1] if len(args) > 1 else "etia_crm.db"
        cnt, src = from_db(db), f"数据库 {db}"
    elif args:
        cnt, src = from_xlsx(args), "、".join(pathlib.Path(a).name for a in args)
    else:
        cnt, src = from_db("etia_crm.db"), "数据库 etia_crm.db"

    if not cnt:
        print(f"数据源（{src}）里没有任何产品编码，无法分析。")
        return

    total = sum(cnt.values())
    missing = sorted(((k, v) for k, v in cnt.items() if k not in CAT), key=lambda t: -t[1])
    covered = total - sum(v for _, v in missing)

    print(f"数据源：{src}")
    print(f"CRM 出现编码 {len(cnt)} 种、{total} 次；官网精确覆盖 {len(cnt) - len(missing)} 种")
    print(f"按出现次数覆盖：{covered}/{total} = {100 * covered / total:.1f}%")

    # 第二层：简称/变体（销售常写 L90 而不是 HP-L90，写 E-8531 而不是 E-8531G）
    near, really = [], []
    for k, v in missing:
        hits = [s for s in sorted(CAT) if k in s or s in k]
        (near if hits else really).append((k, v, hits[0] if hits else ""))

    if near:
        print(f"\n① 能靠子串匹配兜住（简称/变体）{len(near)} 种、{sum(v for _, v, _ in near)} 个项目：")
        for k, v, h in near[:12]:
            print(f"  {k:14s} → {h:16s} ({v} 个项目)")

    if really:
        print(f"\n② 官网目录确实没有 {len(really)} 种、{sum(v for _, v in really)} 个项目，")
        print("   需销售/产品经理确认：停产？区域专供？还是竞品编码误填？")
        for k, v, _ in really[:20]:
            print(f"  {k:14s} {v:>3} 个项目")

    eff = covered + sum(v for _, v, _ in near)
    print(f"\n模糊兜底后实际可查：{eff}/{total} = {100 * eff / total:.1f}% 的项目产品编码")
    if len(cnt) < 30:
        print("\n提示：编码种类偏少，很可能读的是演示库。真实覆盖率请传跟进表路径。")


if __name__ == "__main__":
    main()
