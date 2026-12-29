"""开发用：不起服务，直接在浏览器里检查看板的 Markdown 渲染（app.js 里的 md / stripMd）。

用法：python scripts/md_check.py    （需要 playwright）
任何一条不一致或渲染出不安全的标签，退出码为 1。
"""
import os
import sys

from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JS = os.path.join(ROOT, "app", "static", "app.js")

# (输入, 期望的渲染结果)
CASES = [
    ("# 标题\n正文", "<h3>标题</h3><p>正文</p>"),
    ("行一\n行二\n\n行三", "<p>行一<br>行二</p><p>行三</p>"),                 # 纯文本：单换行也换行
    ("1. 甲\n2. 乙\n- 丙", "<ol><li>甲</li><li>乙</li></ol><ul><li>丙</li></ul>"),
    ("| a | b |\n|---|---|\n| 1 | 2 |", '<div class="tbl"><table><thead><tr><th>a</th><th>b</th></tr></thead><tbody><tr><td>1</td><td>2</td></tr></tbody></table></div>'),
    ("**粗** `码` https://a.b/c。", '<p><b>粗</b> <code>码</code> <a href="https://a.b/c" target="_blank" rel="noopener noreferrer">https://a.b/c</a>。</p>'),
    ("- [ ] 待办\n- [x] 完成", "<ul><li>☐ 待办</li><li>☑ 完成</li></ul>"),
    ("  - 首行就缩进\n- 第二项", "<ul><li>首行就缩进</li><li>第二项</li></ul>"),      # 整段都缩进时按第一项的缩进算基准
    ("```\n<script>x</script>\n```", "<pre><code>&lt;script&gt;x&lt;/script&gt;</code></pre>"),
    ("2026. 年份 1.5 倍 #1 问题 a*b", "<p>2026. 年份 1.5 倍 #1 问题 a*b</p>"),  # 不该被当成列表 / 标题
    ("| 不是表 |\n普通一行", "<p>| 不是表 |<br>普通一行</p>"),                # 没有分隔行就不是表格
    ("- 父项\n  - 子项\n    - 孙项\n- 叔项", "<ul><li>父项<ul><li>子项<ul><li>孙项</li></ul></li></ul></li><li>叔项</li></ul>"),  # 嵌套列表按缩进分层
    ("1. 甲\n   1) 子甲\n2. 乙", "<ol><li>甲<ol><li>子甲</li></ol></li><li>乙</li></ol>"),
    ("- 甲\n  - 乙\n  1. 丙\n- 丁", "<ul><li>甲<ul><li>乙</li></ul><ol><li>丙</li></ol></li><li>丁</li></ul>"),  # 子层级里换了类型：另起一个子列表
    ("> 引用一句话\n\n正文", "<blockquote><p>引用一句话</p></blockquote><p>正文</p>"),
    ("> 第一行\n> 第二行\n> - 项", "<blockquote><p>第一行<br>第二行</p><ul><li>项</li></ul></blockquote>"),
    ("> <script>x</script>", "<blockquote><p>&lt;script&gt;x&lt;/script&gt;</p></blockquote>"),  # 引用里也带不进 HTML，且不重复转义
    ("-> 箭头", "<p>-&gt; 箭头</p>"),                                                            # 不该被当成引用
]
# 这些输入渲染后不能出现可执行或不安全的标签
UNSAFE = ["<img src=x onerror=alert(1)>", "[点我](javascript:alert(1))", "**<b>x</b>**",
          '[a"](https://e.com/"onmouseover="alert(1))', "`<script>`", "| <script> |\n|---|---|\n| x |"]
PREVIEW = ("### 目标\n\n点柱后 1 秒内看到当日明细。\n\n### 要做的\n\n1. 打开面板\n\n> 引用行", "目标：点柱后 1 秒内看到当日明细。\n要做的：打开面板\n引用行")

failed = 0
with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page()
    page.route("http://ld.local/**", lambda route: route.fulfill(status=200, content_type="text/html", body="<!doctype html><title>check</title>"))
    page.goto("http://ld.local/")
    page.add_script_tag(path=JS)
    for src, want in CASES:
        got = page.evaluate("s => md(s)", src)
        if got != want:
            failed += 1
            print("不一致:", repr(src), "\n  得到:", got, "\n  期望:", want)
    for src in UNSAFE:
        got = page.evaluate("s => md(s)", src)
        n = page.evaluate("h => { const d = document.createElement('div'); d.innerHTML = h; "
                          "return d.querySelectorAll('script,img,[onmouseover],[onerror],a[href^=\"javascript\"]').length; }", got)
        if n:
            failed += 1
            print("不安全:", repr(src), "→", got)
    got = page.evaluate("s => stripMd(s)", PREVIEW[0])
    if got != PREVIEW[1]:
        failed += 1
        print("预览不一致:\n  得到:", repr(got), "\n  期望:", repr(PREVIEW[1]))
    browser.close()

total = len(CASES) + len(UNSAFE) + 1
print(f"Markdown 渲染检查：{total - failed}/{total} 通过")
sys.exit(1 if failed else 0)
