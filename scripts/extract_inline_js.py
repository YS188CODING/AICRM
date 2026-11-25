# -*- coding: utf-8 -*-
"""把 opportunity.html 里的内联脚本抽出来，检查语法（配合 node --check）。"""
import os
import re
import pathlib

p = pathlib.Path(__file__).resolve().parent / "opportunity.html"
text = p.read_text(encoding="utf-8")
blocks = re.findall(r"<script>(.*?)</script>", text, re.S)
out = pathlib.Path(os.environ["TEMP"]) / "js_check.js"
out.write_text(blocks[-1], encoding="utf-8")
print("blocks:", len(blocks), "->", out)
