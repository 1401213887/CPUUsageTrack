"""把使用手册 Markdown 转成自包含 HTML（内嵌 CSS，双击即可看）"""
import base64
import re
import os
import markdown

SRC = r"d:\CPUUsageTrack\使用手册_v2.0.md"
OUT = r"d:\CPUUsageTrack\使用手册_v2.0.html"

with open(SRC, encoding="utf-8") as f:
    md_text = f.read()

# 去掉首个 H1 之前的空行影响，正常渲染
html_body = markdown.markdown(
    md_text,
    extensions=["tables", "fenced_code", "toc", "sane_lists", "nl2br"],
    extension_configs={"toc": {"toc_depth": "2-3"}},
)

CSS = """
:root{
  --bg:#ffffff; --fg:#1f2328; --muted:#59636e; --border:#d8dee4;
  --accent:#0969da; --accent-soft:#ddf4ff;
  --code-bg:#f6f8fa; --table-head:#f6f8fa; --table-zebra:#fbfcfd;
  --warn-bg:#fff8c5; --warn-border:#d4a72c;
  --danger-bg:#ffebe9; --danger-border:#cf222e;
  --ok-bg:#dafbe1; --ok-border:#1a7f37;
}
*{box-sizing:border-box;}
body{
  margin:0; padding:0; background:var(--bg); color:var(--fg);
  font-family:"Segoe UI","Microsoft YaHei","PingFang SC",-apple-system,sans-serif;
  font-size:15px; line-height:1.78;
  -webkit-font-smoothing:antialiased;
}
.wrap{max-width:960px; margin:0 auto; padding:48px 40px 96px;}
h1{
  font-size:30px; font-weight:700; margin:0 0 8px; letter-spacing:-.3px;
  padding-bottom:16px; border-bottom:2px solid var(--border);
}
h2{
  font-size:22px; font-weight:650; margin:52px 0 16px; padding-bottom:9px;
  border-bottom:1px solid var(--border); letter-spacing:-.2px;
}
h3{font-size:17.5px; font-weight:650; margin:32px 0 12px;}
h4{font-size:15.5px; font-weight:650; margin:24px 0 10px; color:var(--muted);}
p{margin:0 0 15px;}
a{color:var(--accent); text-decoration:none;}
a:hover{text-decoration:underline;}
hr{border:none; border-top:1px solid var(--border); margin:40px 0;}
ul,ol{margin:0 0 15px; padding-left:26px;}
li{margin:6px 0;}
li>p{margin:0;}
strong{font-weight:650;}
code{
  background:var(--code-bg); padding:2px 6px; border-radius:4px;
  font-family:"Cascadia Mono","Consolas","SF Mono",monospace;
  font-size:13px; border:1px solid rgba(0,0,0,.04);
  word-break:break-word;
}
pre{
  background:var(--code-bg); border:1px solid var(--border); border-radius:8px;
  padding:16px 18px; overflow-x:auto; margin:0 0 18px; line-height:1.6;
}
pre code{background:none; padding:0; border:none; font-size:13px; white-space:pre;}
table{
  width:100%; border-collapse:collapse; margin:0 0 20px; font-size:14px;
  table-layout:auto;
}
/* 宽表格用外层容器横向滚动，而不是改 table 的 display */
.table-wrap{overflow-x:auto; margin:0 0 20px;}
.table-wrap table{margin:0;}
table thead th{
  background:var(--table-head); font-weight:650; text-align:left;
  padding:9px 13px; border:1px solid var(--border); white-space:nowrap;
}
table tbody td{
  padding:9px 13px; border:1px solid var(--border); vertical-align:top;
}
table tbody tr:nth-child(even){background:var(--table-zebra);}
blockquote{
  margin:0 0 18px; padding:13px 18px;
  background:var(--accent-soft); border-left:4px solid var(--accent);
  border-radius:0 6px 6px 0; color:#0a3069;
}
blockquote p{margin:0;}
blockquote p+p{margin-top:8px;}
blockquote strong{color:#0a3069;}
/* 含 ⚠️ 的引用块用警示色 */
blockquote.warn{background:var(--warn-bg); border-left-color:var(--warn-border); color:#4d3800;}
blockquote.warn strong{color:#4d3800;}
/* 首部元信息 */
.meta{
  display:flex; flex-wrap:wrap; gap:10px; margin:0 0 8px;
  font-size:13px; color:var(--muted);
}
.meta span{
  background:var(--code-bg); border:1px solid var(--border);
  padding:3px 10px; border-radius:20px;
}
/* 目录 */
.toc{
  background:var(--code-bg); border:1px solid var(--border); border-radius:8px;
  padding:16px 20px; margin:24px 0 36px;
}
.toc>p{font-weight:650; margin:0 0 8px; font-size:14px;}
img{
  max-width:100%; height:auto; display:block; margin:14px 0 8px;
  border:1px solid var(--border); border-radius:6px;
  box-shadow:0 1px 3px rgba(0,0,0,.06);
}
p.cap{
  color:var(--muted); font-size:13px; line-height:1.6;
  margin:0 0 22px; padding-left:2px;
}
.toc ul{margin:0; padding-left:18px; columns:2; column-gap:32px;}
.toc li{margin:3px 0; font-size:13.5px; break-inside:avoid;}
@media (max-width:720px){ .toc ul{columns:1;} .wrap{padding:28px 18px 64px;} }
@media print{
  body{font-size:11pt;}
  .wrap{max-width:none; padding:0;}
  h2{page-break-after:avoid;}
  table,pre,blockquote{page-break-inside:avoid;}
  a{color:inherit;}
}
"""

html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>CPU Usage Track 使用手册 v2.0</title>
<style>{CSS}</style>
</head>
<body>
<div class="wrap">
{html_body}
</div>
</body>
</html>
"""

# 把以 ⚠️ 开头的引用块标成警示样式
html = re.sub(r"<blockquote>\s*<p>⚠️", '<blockquote class="warn"><p>⚠️', html)
# 表格包一层可滚动容器，避免宽表撑破布局
html = html.replace("<table>", '<div class="table-wrap"><table>')
html = html.replace("</table>", "</table></div>")
# nl2br 会给表格里的 <br> 之外也加 <br>，这里清理表格内多余换行造成的空行
html = html.replace("<p></p>", "")

# 紧跟图片的 *斜体说明* 转成图注样式
# markdown 会把图片包成 <p><img></p>，所以图注紧跟在 </p> 之后
html = re.sub(r'(<p><img[^>]*></p>)\s*<p><em>(.*?)</em></p>',
              r'\1<p class="cap">\2</p>', html, flags=re.S)


def inline_images(text: str) -> str:
    """把 <img src="docs/images/x.png"> 换成 base64，保证 HTML 单文件可用"""
    def repl(m):
        src = m.group(1)
        if src.startswith("data:"):
            return m.group(0)
        full = os.path.join(os.path.dirname(SRC), src.replace("/", os.sep))
        if not os.path.isfile(full):
            print(f"  [warn] 图片缺失: {src}")
            return m.group(0)
        with open(full, "rb") as fp:
            b64 = base64.b64encode(fp.read()).decode("ascii")
        mime = "image/png" if full.lower().endswith(".png") else "image/jpeg"
        return m.group(0).replace(src, f"data:{mime};base64,{b64}")

    return re.sub(r'<img[^>]+src="([^"]+)"', repl, text)


html = inline_images(html)

with open(OUT, "w", encoding="utf-8") as f:
    f.write(html)

size = os.path.getsize(OUT)
h2 = len(re.findall(r"<h2[ >]", html))
h3 = len(re.findall(r"<h3[ >]", html))
tables = len(re.findall(r"<table>", html))
print(f"生成: {OUT}")
print(f"大小: {size/1024:.1f} KB")
print(f"章节: {h2} 个 h2, {h3} 个 h3, {tables} 个表格")
