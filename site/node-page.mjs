// 节点页渲染器：一个节点 = 一个可引用位 = 一段自足的答案单元 + 一道门 + 一个数字 + 一种验收方式
// 页面结构刻意固定：换节点只换文字，不换版式。

const SITE = 'https://mkeo.io';

const SURFACE = {
  'MKEO-S1': { en: 'S1 Reached', zh: 'S1 到达' },
  'MKEO-S2': { en: 'S2 Retrievable', zh: 'S2 可检索' },
  'MKEO-S3': { en: 'S3 Trustworthy', zh: 'S3 可信' },
  'MKEO-S4': { en: 'S4 Corroborated', zh: 'S4 互证' },
  'MKEO-S5': { en: 'S5 Corrective', zh: 'S5 纠错' },
  'MKEO-O': { en: 'Outcome', zh: '结果面' },
};

const S = {
  en: {
    def: 'Definition',
    fw: 'Framework',
    metrics: 'Metrics',
    timeline: 'Timeline',
    crumb: 'Framework',
    answerLabel: 'Answer unit — the citable passage',
    spec: 'Gate, number, verification',
    gate: 'Gate',
    metric: 'Metric',
    verify: 'Verify',
    where: 'Where it sits',
    surface: 'Surface',
    siblings: 'Siblings in the same surface',
    paths: 'What a reader needs next',
    pathsHint: 'Each link below says what the reader was stuck on when the link was written. Same-surface siblings are listed after these — they are navigation, not a recommendation.',
    roleNeeds: 'the next question',
    roleEvidence: 'where the number comes from',
    leaves: 'Work rules under this node',
    leavesHint: 'Each line below is a numbered rule. Cite the ID, not the wording.',
    cite: 'Cite this',
    citeHint: 'The ID does not move when the wording is refined. Cite the ID, then quote the answer unit above.',
    framework: 'Back to the framework',
    state: { live: 'published', target: 'planned — not yet published' },
    updated: 'Updated',
    registry: 'Registry',
    planned: 'This node is in the registry but has no published text yet. The answer unit above is the target wording, not a live claim.',
    stagesTitle: 'Stages, not one gate',
    sunset: 'Sunset condition',
  },
  zh: {
    def: '定义',
    fw: '框架',
    metrics: '度量',
    timeline: '时间线',
    crumb: '框架',
    answerLabel: '答案单元 —— 可被引用的那一段',
    spec: '门、数字、验收方式',
    gate: '门',
    metric: '数字',
    verify: '验收',
    where: '它在结构里的位置',
    surface: '所属面',
    siblings: '同一面下的其他节点',
    paths: '读者接下来需要什么',
    pathsHint: '下面每条链接都写明：写这条链接时，读者卡在哪一步。同面兄弟排在后面——那是导航，不是推荐。',
    roleNeeds: '下一个问题',
    roleEvidence: '这个数字的出处',
    leaves: '本节点下的工作规则',
    leavesHint: '下面每条都有编号。引用编号，不要引用措辞。',
    cite: '引用方式',
    citeHint: '措辞会微调，ID 不动。引用时先给 ID，再引上面那段答案单元。',
    framework: '返回框架页',
    state: { live: '已发布', target: '规划中 —— 尚未发布' },
    updated: '更新于',
    registry: '注册表',
    planned: '这个节点已在注册表里，但页面上还没有正式文字。上面的答案单元是目标写法，不是已生效的主张。',
    stagesTitle: '分段，不是一道门',
    sunset: '退休条件',
  },
};

function head(node, lang, reg) {
  const t = S[lang];
  const zh = lang === 'zh';
  const title = zh ? `${node.title.zh} · ${node.id} | MKEO` : `${node.title.en} · ${node.id} | MKEO`;
  // 中文按「字数」算宽度，英文按字符算；超长就按句子边界收，别在词中间切断。
  const descOf = (text) => {
    // ★ 中文的 cap 原来按"78 字"算，但中文答案单元常在 40–70 字，
    //   按句子边界截断后只剩第一句（实测 10 页 <50 字符），被 mkeo-check 报"描述过短"。
    //   这里把中文放到 110 字：整句保留的答案单元通常全进得去，
    //   而 110 字 ≈ 英文 155 字符，视觉宽度仍在安全范围内。
    const cap = zh ? 110 : 155;
    const len = (t) => (zh ? t.replace(/\s+/g, '').length : t.length);
    if (len(text) <= cap) return text;
    const parts = text.split(/(?<=[。．.！!？?；;])/).filter((x) => x.trim());
    let acc = '';
    for (const p of parts) {
      if (len(acc + p) > cap) break;
      acc += p;
    }
    if (!acc) acc = text.slice(0, cap);
    return acc.replace(/[\s，,、：:]+$/, '') + (zh ? '…' : ' …');
  };
  // ★ 兜底：截断后仍不足 50 字符，说明答案单元本身太短。
  //   此时**不截断**，整段照用 —— 短描述好过残缺描述。
  //   答案单元过短本身由 check-framework 的 lint（闸5）报警，这里不重复判，也不掩盖。
  let desc = descOf(node.answer_unit[lang]);
  if (desc.replace(/\s/g, "").length < 50) {
    desc = node.answer_unit[lang];
  }
  const href = zh ? `${SITE}/zh/framework/${node.slug}/` : `${SITE}/framework/${node.slug}/`;
  const alt = zh ? `${SITE}/framework/${node.slug}/` : `${SITE}/zh/framework/${node.slug}/`;
  const crumbHome = zh ? `${SITE}/zh/` : `${SITE}/`;
  const crumbFw = zh ? `${SITE}/zh/framework/` : `${SITE}/framework/`;

  const ld = {
    '@context': 'https://schema.org',
    '@graph': [
      {
        '@type': 'TechArticle',
        '@id': `${href}#article`,
        headline: node.title[lang],
        description: node.answer_unit[lang],
        about: { '@id': `${href}#term` },
        mentions: { '@id': `${SITE}/#term` },
        isPartOf: { '@id': `${crumbFw}#collection` },
        author: { '@id': 'https://www.mkd-ai.com/#org' },
        publisher: { '@id': 'https://www.mkd-ai.com/#org' },
        inLanguage: zh ? 'zh-CN' : 'en',
        datePublished: '2026-09-27',
        dateModified: node.updated ?? reg.meta.frozen_since,
        isAccessibleForFree: true,
        mainEntityOfPage: href,
        image: { '@type': 'ImageObject', url: `${SITE}/assets/og.png`, width: 1200, height: 630 },
      },
      {
        '@type': 'DefinedTerm',
        '@id': `${href}#term`,
        name: node.id,
        termCode: node.id,
        description: node.answer_unit[lang],
        inDefinedTermSet: { '@id': `${SITE}/#termset` },
        url: href,
      },
      {
        '@type': 'BreadcrumbList',
        itemListElement: [
          { '@type': 'ListItem', position: 1, name: 'MKEO', item: crumbHome },
          { '@type': 'ListItem', position: 2, name: zh ? '框架' : 'Framework', item: crumbFw },
          { '@type': 'ListItem', position: 3, name: node.title[lang], item: href },
        ],
      },
    ],
  };

  return `<!DOCTYPE html>
<html lang="${zh ? 'zh-CN' : 'en'}">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>${title}</title>
<meta name="description" content="${esc(desc)}">
<link rel="canonical" href="${href}">
<link rel="alternate" hreflang="${zh ? 'zh' : 'en'}" href="${href}">
<link rel="alternate" hreflang="${zh ? 'en' : 'zh'}" href="${alt}">
<link rel="alternate" hreflang="x-default" href="${SITE}/framework/${node.slug}/">
<meta property="og:type" content="article">
<meta property="og:title" content="${esc(node.title[lang])}">
<meta property="og:description" content="${esc(desc)}">
<meta property="og:url" content="${href}">
<meta name="twitter:card" content="summary_large_image">
<meta property="og:image" content="https://mkeo.io/assets/og.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="MKEO framework node — ${node.id}">
<script type="application/ld+json">${JSON.stringify(ld)}</script>`;
}

function esc(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

// 叶子里会用到 **强调**。先转义再只在转义后的文本上处理 **，
// 保证不会因为内容里的尖括号冒出标签。
function inline(s) {
  return esc(s)
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    // 行内代码：叶子正文里常写 `sameAs`、`@id` 这种，原样显示反引号很难看
    .replace(/`([^`]+)`/g, '<code>$1</code>');
}

const CSS = `:root{--ink:#1F1D2B;--mut:#6B6879;--paper:#FAFAF8;--card:#fff;--line:#E6E4DC;--brand:#4A43B8;--brand2:#6A63D9}
*{box-sizing:border-box}
body{font-family:-apple-system,"Segoe UI",Roboto,"Helvetica Neue","PingFang SC","Microsoft YaHei",sans-serif;max-width:840px;margin:0 auto;padding:0 20px 40px;color:var(--ink);line-height:1.75;background:var(--paper)}
h1,h2,h3{font-family:Georgia,"Times New Roman","Songti SC",serif;line-height:1.3}
a{color:var(--brand)}
.top{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;padding:14px 0}
.brand{font-family:Georgia,serif;font-size:19px;font-weight:700;color:var(--ink);text-decoration:none;display:inline-flex;align-items:center;gap:8px}
.brand-mark{width:24px;height:24px;border-radius:6px;display:block;flex:none}
.brand em{font-style:normal;color:var(--brand)}
.topnav{display:flex;gap:2px;flex-wrap:wrap;align-items:center}
.topnav a{font-size:13.5px;color:#56536B;text-decoration:none;padding:5px 11px;border-radius:99px}
.topnav a:hover{background:#ECEAF6;color:var(--ink)}
.topnav a.on{background:var(--brand);color:#fff}
.langsep{width:1px;height:14px;background:var(--line);margin:0 6px}
.crumb{font-size:13px;color:var(--mut);margin:14px 0 6px}
h1{font-size:31px;margin:6px 0 10px}
.meta{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12px;color:var(--brand);letter-spacing:.3px;margin:0 0 22px}
.meta b{font-weight:600}
.badge{display:inline-block;font-size:11px;padding:1px 8px;border-radius:99px;margin-left:8px;vertical-align:1px}
.badge.live{background:#E1F5EE;color:#0F6E56}
.badge.target{background:#FAEEDA;color:#854F0B}
.answer{background:var(--card);border:1px solid var(--line);border-left:3px solid var(--brand);border-radius:0 12px 12px 0;padding:18px 20px;margin:0 0 26px}
.answer .lbl{font-size:11.5px;letter-spacing:1.6px;text-transform:uppercase;color:var(--brand2);margin:0 0 8px}
.answer p{margin:0;font-size:16px;line-height:1.7;color:#2A2738}
h2{font-size:15px;margin:30px 0 10px;letter-spacing:.2px}
table.spec{width:100%;border-collapse:collapse;font-size:14px;background:var(--card)}
table.spec th,table.spec td{border:1px solid var(--line);padding:10px 12px;text-align:left;vertical-align:top}
table.spec th{width:110px;background:#F1EFE8;font-weight:600;font-size:13px;color:#3A3748}
code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:13px;background:#F1EFE8;padding:1px 5px;border-radius:4px}
.leaves{display:grid;gap:12px;margin:16px 0 8px}
.leaf{background:var(--card);border:1px solid var(--line);border-left:3px solid var(--brand);border-radius:6px;padding:14px 16px}
.leaf h3{margin:0 0 8px;font-size:15px;line-height:1.5}
.leaf h3 code{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12px;color:var(--brand);background:rgba(74,67,184,.08);padding:1px 6px;border-radius:4px}
.leaf p{margin:0 0 10px;font-size:14px;line-height:1.7;color:#3A3748}
.leaf p:last-child{margin-bottom:0}
.leaf ul{margin:0 0 10px;padding-left:20px;font-size:14px;line-height:1.7;color:#3A3748}
.leaf li{margin:0 0 4px}
.leaf code{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12.5px;color:var(--brand);background:rgba(74,67,184,.08);padding:1px 5px;border-radius:4px}
ul.sib{list-style:none;padding:0;margin:0;border-top:1px solid var(--line)}
ul.sib li{border-bottom:1px solid var(--line)}
ul.sib a{display:flex;justify-content:space-between;gap:14px;padding:10px 2px;text-decoration:none;color:var(--ink);font-size:14.5px}
ul.sib a span{color:var(--mut);font-size:12px;font-family:ui-monospace,monospace}
.cite{background:#F1EFE8;border-radius:10px;padding:14px 16px;font-size:13.5px;color:#3A3748;margin:0 0 10px}
.cite samp{display:block;font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12.5px;background:var(--card);border:1px solid var(--line);border-radius:6px;padding:10px 12px;margin:8px 0 0;color:var(--ink);overflow-x:auto;white-space:pre}
footer{border-top:1px solid var(--line);margin-top:40px;padding-top:18px;font-size:12.5px;color:var(--mut)}
.note{background:#FAEEDA;border-left:3px solid #BA7517;border-radius:0 8px 8px 0;padding:10px 14px;font-size:13px;color:#854F0B;margin:0 0 20px}
.stages{border-top:1px solid var(--line);margin:0 0 18px}
.stage{padding:12px 0;border-bottom:1px solid var(--line)}
.sh{display:flex;justify-content:space-between;gap:12px;font-size:14.5px;color:var(--ink)}
.sh span{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12.5px;color:var(--brand)}
.bar{height:4px;background:#E6E4DC;border-radius:99px;margin:8px 0;overflow:hidden}
.bar i{display:block;height:100%;background:var(--brand);border-radius:99px}
.sg{margin:0;font-size:13.5px;color:#3A3748}
.body{font-size:15.5px;color:#2A2738;margin:0 0 14px;line-height:1.75}
.sn{margin:4px 0 0;font-size:12.5px;color:var(--mut)}
.paths{list-style:none;padding:0;margin:10px 0 0}
.paths li{background:#fff;border:1px solid var(--line);border-radius:10px;padding:12px 16px;margin:0 0 10px;font-size:14.5px;color:#2A2738;line-height:1.7}
.paths .pv{display:inline-block;margin-top:4px;font-weight:600}
.paths .pvc{font-size:12px;color:var(--mut);margin-left:8px}`;

// 按 URL 反查某个目标页的标题：/framework/x/ → reg.nodes 里的 x
// 非节点页（/data/、/metrics/ 等）返回 null，由调用方回落成路径本身。
// 只有英文一版的页面：中文页链它们时不能加 /zh 前缀，否则就是死链
// （/data/ 在 build.mjs 的 PAGES 里标了 only:'en'，这里必须与之一致）
const EN_ONLY = new Set(['/data/', '/data/README.md']);

function pathHref(to, zh) {
  if (!zh) return to;
  if (to.startsWith('/zh/') || EN_ONLY.has(to)) return to;
  return '/zh' + to;
}

let _REG = null;
function pathTitle(to, lang) {
  if (!_REG) return null;
  const m = /^\/(?:zh\/)?framework\/([^/]+)\/$/.exec(to);
  const hit = m ? (_REG.nodes || []).find((n) => n.slug === m[1]) : null;
  return hit ? (hit.title?.[lang] ?? hit.title?.en ?? null) : null;
}

function vt(v, lang) {
  if (!v) return '—';
  return typeof v === 'string' ? v : (v[lang] ?? v.en ?? '—');
}

export function renderNodePage(node, lang, reg) {
  _REG = reg;
  const t = S[lang];
  const zh = lang === 'zh';
  const surf = node.parent;
  const surfaceName = (SURFACE[surf] || {})[lang] || surf;
  const siblings = reg.nodes.filter((n) => n.parent === surf && n.slug && n.id !== node.id);
  // 本节点下的工作规则（leaves）。之前注册表里有 leaves，但站点从不渲染，
  // 导致新增的规则只对引擎可见、对读者不可见。
  const myLeaves = (reg.leaves || []).filter((l) => l.parent === node.id);
  const leavesHtml = myLeaves.length ? `<h2 id="leaves">${t.leaves}</h2>
<p class="note">${t.leavesHint}</p>
<div class="leaves">
${myLeaves.map((l) => `  <article class="leaf" id="${esc(l.id)}">
    <h3><code>${esc(l.id)}</code> · ${esc(l.title?.[lang] ?? '')}</h3>
    ${(() => {
      const blocks = String(l.body?.[lang] ?? '').split(/\n\s*\n/).filter((x) => x.trim());
      return blocks.map((para) => {
        const lines = para.split('\n').map((x) => x.trim()).filter(Boolean);
        // 整段都是 - 开头的，渲染成列表；否则按段落，段落内换行用 <br>
        if (lines.length && lines.every((x) => /^[-·]\s+/.test(x))) {
          return `<ul>${lines.map((x) => `<li>${inline(x.replace(/^[-·]\s+/, ''))}</li>`).join('')}</ul>`;
        }
        return `<p>${lines.map((x) => inline(x)).join('<br>')}</p>`;
      }).join('\n    ');
    })()}
  </article>`).join('\n')}
</div>` : '';
  const url = zh ? `${SITE}/zh/framework/${node.slug}/` : `${SITE}/framework/${node.slug}/`;
  const fwHref = zh ? '/zh/framework/' : '/framework/';
  const nav = (href, label, on) => `<a${on ? ' class="on"' : ''} href="${href}">${label}</a>`;

  // ★ 读者路径（S2-N5）：按"读者卡在哪一步"写下的出链，排在兄弟链之前。
  //   兄弟链由模板自动生成、对每一页都成立，等于导航；这两者混在一起展示，
  //   读者和引擎都会把模板链接当成推荐。
  const ROLE_LABEL = { needs: t.roleNeeds, evidence: t.roleEvidence, support: t.roleEvidence };
  const myPaths = (node.paths || []).filter((x) => x && x.to);
  const pathsHtml = myPaths.length
    ? `<h2 id="paths">${t.paths}</h2>
<p class="note">${t.pathsHint}</p>
<ul class="paths">
${myPaths.map((x) => `  <li>${inline(x[lang] || x.en || '')}
    <a class="pv" href="${pathHref(x.to, zh)}">${esc(pathTitle(x.to, lang) || x.to)}</a>
    <span class="pvc">${esc(ROLE_LABEL[x.role] || x.role || '')}</span></li>`).join('\n')}
</ul>`
    : '';

  const sibList = siblings
    .map(
      (n) =>
        `<li><a href="${zh ? '/zh' : ''}/framework/${n.slug}/">${esc(n.title[lang])}<span>${n.id}</span></a></li>`
    )
    .join('\n');

  const citation = zh
    ? `MKD Studio. (2026). ${node.title.zh} (${node.id}). MKEO. ${url}`
    : `MKD Studio. (2026). ${node.title.en} (${node.id}). MKEO. ${url}`;

  return `${head(node, lang, reg)}
<style>${CSS}</style>
</head>
<body>
<header class="top">
  <a class="brand" href="${zh ? '/zh/' : '/'}"><img class="brand-mark" src="/assets/favicon.svg" alt="" width="24" height="24" aria-hidden="true"><em>MKEO</em> ${zh ? '定义' : 'definition'}</a>
  <nav class="topnav">
    ${nav(zh ? '/zh/' : '/', t.def, false)}
    ${nav(fwHref, t.fw, true)}
    ${nav(zh ? '/zh/metrics/' : '/metrics/', t.metrics, false)}
    ${nav(zh ? '/zh/timeline/' : '/timeline/', t.timeline, false)}
    ${nav(zh ? '/zh/updates/' : '/updates/', zh ? '更新' : 'Updates', false)}
    ${nav(zh ? '/zh/usage/' : '/usage/', zh ? '使用方式' : 'Usage', false)}
    <span class="langsep"></span>
    ${nav(zh ? `/framework/${node.slug}/` : `/zh/framework/${node.slug}/`, zh ? 'EN' : '中文', false)}
  </nav>
</header>
<main>

<p class="crumb"><a href="${zh ? '/zh/' : '/'}">MKEO</a> / <a href="${fwHref}">${t.crumb}</a> / ${esc(surfaceName)}</p>
<h1>${esc(node.title[lang])}</h1>
<p class="meta"><b>${node.id}</b> · ${t.registry} v${reg.meta.registry_version} · ${t.updated} ${node.updated ?? reg.meta.frozen_since}<span class="badge ${node.state}">${t.state[node.state] ?? node.state}</span></p>

${node.state === 'target' ? `<p class="note">${t.planned}</p>` : ''}

<section class="answer" id="answer">
  <p class="lbl">${t.answerLabel}</p>
  <p>${esc(node.answer_unit[lang])}</p>
</section>

${(node.body?.[lang] || []).map((p) => `<p class="body">${inline(p)}</p>`).join('\n')}

<h2>${t.spec}</h2>
<table class="spec">
  <tr><th>${t.gate}</th><td>${esc(node.gate?.[lang] ?? '—')}</td></tr>
  <tr><th>${t.metric}</th><td><code>${esc(node.metric)}</code></td></tr>
  <tr><th>${t.verify}</th><td>${esc(vt(node.verify, lang))}</td></tr>
</table>

${leavesHtml}

${node.stages ? `<h2>${t.stagesTitle}</h2>
<div class="stages">
${node.stages.map((s) => `  <div class="stage">
    <div class="sh"><b>${s.id} · ${esc(s.name[lang])}</b><span>${s.progress}/${s.target}</span></div>
    <div class="bar"><i style="width:${Math.round((100 * s.progress) / s.target)}%"></i></div>
    <p class="sg">${esc(vt(s.gate, lang))}</p>
${s.note ? `    <p class="sn">${esc(vt(s.note, lang))}</p>` : ''}
  </div>`).join('\n')}
</div>` : ''}
${node.sunset ? `<div class="note"><b>${t.sunset}${zh ? '：' : ': '}</b>${esc(vt(node.sunset, lang))}</div>` : ''}

<h2>${t.where}</h2>
<table class="spec">
  <tr><th>${t.surface}</th><td><a href="${fwHref}">${esc(surfaceName)}</a></td></tr>
</table>
${pathsHtml}
${sibList ? `<h2>${t.siblings}</h2>\n<p class="note">${zh ? '以下由模板生成：同面节点互相链接，任何一页都会有这几条。' : 'Generated by the template: same-surface nodes link to each other, so every page has these.'}</p>\n<ul class="sib">\n${sibList}\n</ul>` : ''}

<h2>${t.cite}</h2>
<div class="cite">
  ${t.citeHint}
  <samp>${esc(citation)}</samp>
</div>
</main>

<footer>
  Maintained by <a href="https://www.mkd-ai.com/" rel="noopener">MKD Studio</a> · <a href="${fwHref}">${t.framework}</a> · <a href="/llms.txt">llms.txt</a> · <a href="/data/">Dataset</a>
</footer>
</body>
</html>
`;
}
