# -*- coding: utf-8 -*-
"""从清华镜像下载纯 Python wheel 并解压到 data/pylibs（沙箱下 pip 临时目录受限的替代方案）。"""
import io
import pathlib
import re
import sys
import urllib.request
import zipfile

BASE = "https://pypi.tuna.tsinghua.edu.cn/simple/"
DEST = pathlib.Path(__file__).resolve().parent.parent / "data" / "pylibs"
DEST.mkdir(parents=True, exist_ok=True)

def _ver_key(url: str):
    m = re.search(r"-(\d+(?:\.\d+)+)-", url)
    return tuple(int(x) for x in m.group(1).split(".")) if m else (0,)


for spec in sys.argv[1:] or ["pymysql", "sqlglot"]:
    pkg, _, plat = spec.partition("@")
    html = urllib.request.urlopen(BASE + pkg + "/", timeout=30).read().decode()
    if plat:
        links = re.findall(r'href="([^"]+\.whl[^"]*)"', html)
        links = [l for l in links if plat in l and ("abi3" in l or "cp312" in l or "py3-none" in l)]
    else:
        links = re.findall(r'href="([^"]+py3-none-any\.whl[^"]*)"', html)
    if not links:
        print("no wheel found for", spec)
        continue
    url = max(links, key=_ver_key).split("#")[0]
    if url.startswith("../../"):
        url = "https://pypi.tuna.tsinghua.edu.cn/" + url[6:]
    elif not url.startswith("http"):
        url = BASE + pkg + "/" + url
    print("downloading", pkg, "...", url[:90])
    data = urllib.request.urlopen(url, timeout=120).read()
    zipfile.ZipFile(io.BytesIO(data)).extractall(DEST)
    print("  ok", len(data), "bytes")

sys.path.insert(0, str(DEST))
import pymysql  # noqa: E402
import sqlglot  # noqa: E402
print("pymysql", pymysql.__version__, "| sqlglot", sqlglot.__version__)
