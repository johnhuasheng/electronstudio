"""由 docs/使用说明书.md 生成单文件目录结构的 HTML（图片仍引用 docs/img）。需要 markdown 包。"""
from pathlib import Path

import markdown

D = Path(__file__).resolve().parents[1] / "docs"
CSS = """
:root{--bg:#fff;--fg:#1f2630;--muted:#5d6875;--line:#dde2e8;--soft:#f4f6f8;--accent:#1f6fd6}
@media(prefers-color-scheme:dark){:root{--bg:#1b1e23;--fg:#d9dee5;--muted:#97a1ad;--line:#363c45;--soft:#24282f;--accent:#5b9ff5}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.75 "Microsoft YaHei UI","Microsoft YaHei","PingFang SC","Noto Sans CJK SC",sans-serif}
nav{position:fixed;inset:0 auto 0 0;width:270px;overflow:auto;padding:24px 18px;border-right:1px solid var(--line);background:var(--soft);font-size:14px;line-height:1.5}
nav ul{list-style:none;margin:0;padding:0}nav ul ul{padding-left:16px}nav>div>ul>li>a{display:none}nav>div>ul>li>ul{padding-left:0}
nav a{display:block;padding:4px 8px;color:var(--fg);text-decoration:none;border-radius:4px}nav a:hover{color:var(--accent)}
main{max-width:880px;margin-left:270px;padding:40px 48px 96px}
h1{font-size:30px;line-height:1.3;margin:0 0 8px}h2{font-size:23px;margin:56px 0 12px;padding-top:20px;border-top:1px solid var(--line)}h3{font-size:18px;margin:30px 0 8px}
img{display:block;max-width:100%;height:auto;border:1px solid var(--line);border-radius:6px;margin:16px 0}
table{border-collapse:collapse;margin:14px 0;display:block;overflow-x:auto}th,td{border:1px solid var(--line);padding:6px 14px;text-align:left}th{background:var(--soft);font-weight:600}
code{font-family:Consolas,"Cascadia Mono","DejaVu Sans Mono",monospace;font-size:.92em;background:var(--soft);padding:1px 5px;border-radius:3px;overflow-wrap:anywhere}
@media(max-width:900px){nav{position:static;width:auto;border-right:0;border-bottom:1px solid var(--line)}main{margin:0;padding:24px 18px}}
@media print{nav{display:none}main{margin:0;max-width:none}h2{break-after:avoid}img,table{break-inside:avoid}}
"""


def main() -> None:
    md = markdown.Markdown(extensions=["tables", "toc", "sane_lists"], extension_configs={"toc": {"toc_depth": "1-3"}})
    body = md.convert((D / "使用说明书.md").read_text("utf-8"))
    html = (f'<!DOCTYPE html>\n<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>ElectronStudio 使用说明书</title><style>{CSS}</style></head>\n<body><nav>{md.toc}</nav><main>{body}</main></body></html>\n")
    (D / "使用说明书.html").write_text(html, "utf-8")


if __name__ == "__main__":
    main()
