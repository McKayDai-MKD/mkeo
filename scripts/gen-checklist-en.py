#!/usr/bin/env python3
"""从中文版清单页生成英文版，保证两页结构与样式完全一致。

    python scripts/gen-checklist-en.py

为什么用脚本而不是手写第二份：
两页共用一套 CSS、一套 JS 逻辑。手写第二份，改一处样式就要记得改两处，
迟早会分叉（本站已经有过多份副本互相矛盾的教训）。
所以英文版永远由中文版派生：结构、样式、脚本都继承，只替换文案。

★ 脚本只改它明确认识的字符串。如果中文版改了某句提示语而这里没跟着改，
  英文版会残留中文——所以运行后会自检：英文版正文里不允许出现中日韩字符。
"""
import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ZH = os.path.join(ROOT, 'site', 'pages', 'checklist', 'index.html')
EN_DIR = os.path.join(ROOT, 'site', 'pages', 'checklist', 'en')
EN = os.path.join(EN_DIR, 'index.html')

BODY_EN = open(os.path.join(ROOT, 'scripts', 'checklist-en-body.html'), encoding='utf-8').read() \
    if os.path.exists(os.path.join(ROOT, 'scripts', 'checklist-en-body.html')) else None


def main():
    src = io.open(ZH, encoding='utf-8').read()
    style = re.search(r'<style>([\s\S]*?)</style>', src).group(1)
    script = re.search(r'<script>([\s\S]*?)</script>', src).group(1)

    # ---- 脚本里的界面文案 ----
    pairs = [
        ("'从第 0 步开始，先定那句定义'", "'Start at step 0 — freeze the definition'"),
        ("'全部完成 —— 去第 4 步如实上报'", "'All done — go to step 4 and report it'"),
        ("'选一个开始；不选也可以，下面会全部显示。'", "'Pick one to start; leave it blank and everything shows.'"),
        ("software:'软件 / SaaS',service:'服务型公司',industry:'工业制造外贸',local:'本地服务门店',b2b:'B2B 知识型',oss:'开源 / 开发者工具'",
         "software:'Software / SaaS',service:'Service firm',industry:'Industrial / export',local:'Local / storefront',b2b:'B2B knowledge',oss:'Open source'"),
        ("'已按「'+(names[current]||'')+'」筛选。再点一次同一个按钮可取消。'",
         "'Filtered to '+(names[current]||'')+'. Click the same button again to clear.'"),
        ("'第三方阵地清单 · 填写结果'", "'Third-party checklist — what I filled in'"),
        ("s0:'第0步 定义',s1:'① 代码托管',s2:'② 职业档案',s3:'③ 问答平台',s4:'④ 行业目录',s5:'⑤ 知识库图谱',s6:'⑥ 内容平台',s7:'⑦ 自有销售站',s8:'第2步 禁止项',s9:'第3步 资产投放'",
         "s0:'Step 0 definition',s1:'1 Code host',s2:'2 Professional profile',s3:'3 Q&A',s4:'4 Directories',s5:'5 Knowledge base',s6:'6 Content',s7:'7 Own sales site',s8:'Step 2 prohibitions',s9:'Step 3 assets'"),
        ("'【填写的链接 / 回答】'", "'【Links filled in】'"),
        ("'【如实上报】'", "'Honest report'"),
        ("['1. 真痕迹数','2. 抓不到而非没有','3. 人工核验过']",
         "['1. Real traces','2. Unreadable, not absent','3. Read by hand']"),
        ("'（未填）'", "'(not filled)'"),
        ("'清空所有勾选和填写内容？这一步不能撤销。'",
         "'Clear every tick and every field? This cannot be undone.'"),
        # 英文版独立存储，不与中文版共用进度
        ("var KEY='mkeo-checklist-v1';", "var KEY='mkeo-checklist-en-v1';"),
    ]
    for a, b in pairs:
        if a not in script:
            print(f'  ! 脚本里找不到这句，英文版会残留中文：{a[:40]}')
        script = script.replace(a, b)

    if BODY_EN is None:
        print('缺少 scripts/checklist-en-body.html', file=sys.stderr)
        return 2

    html = f'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Third-party checklist · MKEO</title>
<meta name="description" content="A tickable checklist for stage 1 of MKEO corroboration: six kinds of third-party surface, what each one must carry, and which ones fit your industry. Progress stays in your browser.">
<link rel="canonical" href="https://mkeo.io/checklist/en/">
<link rel="alternate" hreflang="zh" href="https://mkeo.io/checklist/">
<link rel="alternate" hreflang="en" href="https://mkeo.io/checklist/en/">
<style>{style}</style>
</head>
<body>
{BODY_EN}
<script>{script}</script>
</body>
</html>
'''
    os.makedirs(EN_DIR, exist_ok=True)
    io.open(EN, 'w', encoding='utf-8', newline='\n').write(html)

    # ---- 自检：正文不能残留中日韩字符 ----
    body = html.split('<body>')[1].split('</body>')[0]
    body_no_script = re.sub(r'<script>[\s\S]*?</script>', '', body)
    # 「中文」是语言切换链接的文字，属于有意保留，自检时排除
    scan = re.sub(r'<a[^>]*href="/checklist/"[^>]*>[^<]*</a>', ' ', body_no_script)
    scan = re.sub(r'<[^>]+>', ' ', scan)
    scan = scan.replace('中文版', ' ').replace('中文', ' ')
    cjk = re.findall(r'[\u4e00-\u9fff\u3040-\u30ff]+', scan)
    if cjk:
        print(f'  ! 英文版正文残留中文 {len(cjk)} 处，前几处：{cjk[:6]}')
        return 1
    print(f'  英文版已生成：{len(html)} 字节，正文无中文残留')
    return 0


if __name__ == '__main__':
    sys.exit(main())
