// mkeo.io 构建器
// framework.yaml + pages/ + static/  ->  mkeo-site/（Cloudflare Pages 部署根）
//
//   node sub-projects/mkeo-site-src/build.mjs
//
// 生成物：8 个 HTML（注入 JSON-LD）· sitemap.xml · llms.txt · llms-full.txt · probes-v1.json
// 构建前先跑 scripts/check-framework.py 的四道硬闸，不过就中止。

import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { renderNodePage } from './node-page.mjs';
import { replaceNav } from './nav.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SRC = HERE;
const SITE = 'https://mkeo.io';

// 两套目录布局都能跑，不依赖 clone 下来以后的相对层级：
//   A) 独立仓库（GitHub）：site/build.mjs + ../scripts + 输出到 ../out
//   B) monorepo（mk-service）：sub-projects/mkeo-site-src/build.mjs + ../../scripts + 输出到 sub-projects/mkeo-site
// 判定依据是 scripts/check-framework.py 实际落在哪一层，而不是硬编码 ../..
function findRepo(withScripts) {
  let cur = HERE;
  for (let i = 0; i < 5; i++) {
    if (fs.existsSync(path.join(cur, 'scripts', 'check-framework.py'))) return cur;
    const up = path.dirname(cur);
    if (up === cur) break;
    cur = up;
  }
  return withScripts ? path.resolve(HERE, '..') : path.resolve(HERE, '../..');
}

const REPO = findRepo(true);
const STANDALONE = fs.existsSync(path.join(path.resolve(HERE, '..'), 'engine'));
const OUT = STANDALONE
  ? path.resolve(HERE, '../out')                            // 独立仓库 → mkeo/out
  : path.join(path.dirname(HERE), 'mkeo-site');              // monorepo → sub-projects/mkeo-site
const TMP = path.join(path.dirname(OUT), '.mkeo-dist'); // 未使用，保留以避免误删

const log = (...a) => console.log(...a);

// ---------- 0. 闸门 ----------
log('▶ 校验注册表…');
try {
  execFileSync('python', [path.join(REPO, 'scripts/check-framework.py')], { stdio: 'inherit' });
} catch {
  console.error('\n构建中止：注册表未通过硬闸。');
  process.exit(1);
}

// ---------- 1. 读注册表 ----------
const reg = JSON.parse(
  execFileSync('python', [path.join(REPO, 'scripts/fw-json.py'), path.join(SRC, 'framework.yaml')], {
    maxBuffer: 8 << 20,
  }).toString('utf8')
);

const core = Object.fromEntries(reg.core.map((c) => [c.id, c]));
const nodes = reg.nodes;
const C1 = core['MKEO-C1'];
const META_VERSION = reg.meta.registry_version;
const BUILT = new Date().toISOString().slice(0, 10);

// ---------- 2. JSON-LD ----------
function jsonld(lang) {
  const zh = lang === 'zh';
  const home = zh ? `${SITE}/zh/` : `${SITE}/`;
  const defText = C1.text[lang];
  const graph = [
    {
      '@type': 'Organization',
      '@id': 'https://www.mkd-ai.com/#org',
      name: 'MKD Studio',
      url: 'https://www.mkd-ai.com/',
      email: 'mckay@mkeo.io',
      logo: { '@type': 'ImageObject', url: `${SITE}/assets/logo.png`, width: 512, height: 512 },
      description: zh
        ? 'MKD Studio 定义并维护 MKEO 框架，为需要被搜索引擎与 AI 答案引擎引用的企业提供知识工程服务。'
        : 'MKD Studio defines and maintains the MKEO framework and does knowledge engineering for companies that need to be cited by search engines and AI answer engines.',
      knowsAbout: zh
        ? ['搜索引擎优化', '生成式引擎优化', '答案引擎优化', '结构化数据', '实体消歧']
        : ['Search engine optimization', 'Generative engine optimization', 'Answer engine optimization', 'Structured data', 'Entity resolution'],
      // MKEO-S3-N2 要求 sameAs ≥4 条「外人能在浏览器打开的活档案」。
      // 只放能独立核验的身份页；MKEO 自引用不算（它不是第三方档案）。
      sameAs: [
        'https://www.mkd-ai.com/',
        'https://github.com/McKayDai-MKD/mkeo',
        'https://github.com/McKayDai-MKD',
        'https://www.linkedin.com/in/shifeng-lu',
        'https://gitee.com/daibinhua/mkeo',
      ],
    },
    {
      '@type': 'DefinedTerm',
      '@id': `${SITE}/#term`,
      name: 'MKEO',
      alternateName: zh ? ['Machine-ready Knowledge Engine Optimization', '机器可读知识引擎优化'] : 'Machine-ready Knowledge Engine Optimization',
      termCode: 'MKEO',
      description: defText,
      inDefinedTermSet: { '@id': `${SITE}/#termset` },
      url: home,
    },
    {
      '@type': 'DefinedTermSet',
      '@id': `${SITE}/#termset`,
      name: 'MKEO framework terminology',
      url: `${SITE}/`,
      hasDefinedTerm: { '@id': `${SITE}/#term` },
    },
    {
      '@type': 'TechArticle',
      '@id': zh ? `${SITE}/zh/#definition` : `${SITE}/#definition`,
      headline: zh ? 'MKEO — 机器可读知识引擎优化' : 'MKEO — Machine-ready Knowledge Engine Optimization',
      description: zh ? 'MKEO 的术语定义出处：术语、框架与度量。' : 'Definition of record for MKEO: the term, the framework, and the metrics.',
      about: { '@id': `${SITE}/#term` },
      author: { '@id': 'https://www.mkd-ai.com/#org' },
      publisher: { '@id': 'https://www.mkd-ai.com/#org' },
      datePublished: '2026-09-27',
      dateModified: BUILT,
      inLanguage: zh ? 'zh-CN' : 'en',
      isAccessibleForFree: true,
      mainEntityOfPage: home,
      image: { '@type': 'ImageObject', url: `${SITE}/assets/og.png`, width: 1200, height: 630 },
    },
    {
      '@type': 'WebSite',
      '@id': zh ? `${SITE}/zh/#site` : `${SITE}/#site`,
      url: home,
      name: zh ? 'MKEO 定义出处' : 'MKEO',
      inLanguage: zh ? 'zh-CN' : ['en', 'zh-CN'],
      publisher: { '@id': 'https://www.mkd-ai.com/#org' },
    },
  ];
  const faq = {
    '@context': 'https://schema.org',
    '@type': 'FAQPage',
    '@id': zh ? `${SITE}/zh/#faq` : `${SITE}/#faq`,
    isPartOf: { '@id': zh ? `${SITE}/zh/#site` : `${SITE}/#site` },
    mainEntity: [
      {
        '@type': 'Question',
        name: zh ? '什么是 MKEO？' : 'What is MKEO?',
        acceptedAnswer: { '@type': 'Answer', text: defText },
      },
      {
        '@type': 'Question',
        name: zh ? 'MKEO 是公认的行业标准吗？' : 'Is MKEO an established industry standard?',
        acceptedAnswer: {
          '@type': 'Answer',
          text: zh
            ? '不是。MKEO 由 MKD Studio 命名并维护，本站是其定义出处。采用情况、第三方引用与度量历史都在时间线页公开记录。'
            : 'No. MKEO is a term coined and maintained by MKD Studio; this site is its definition of record. Adoption, third-party citations, and measurement history are tracked publicly on the timeline page.',
        },
      },
    ],
  };
  const graphDoc = { '@context': 'https://schema.org', '@graph': graph };
  const faqDoc = { '@context': 'https://schema.org', ...faq };
  return [graphDoc, faqDoc]
    .map((b) => `<script type="application/ld+json">${JSON.stringify(b)}</script>`)
    .join('\n');
}

// ---------- 2b. 非首页的 schema（统一 TechArticle，不再出现 Article/TechArticle 混用） ----------
function metaOf(html, prop) {
  const re = new RegExp(`<meta property="${prop}" content="([^"]*)"`);
  const m = html.match(re);
  return m ? m[1] : '';
}
function titleOf(html) {
  const t = metaOf(html, 'og:title') || (html.match(/<title>([^<]*)<\/title>/) || [, ''])[1];
  return t.replace(/\s*[|—]\s*MKEO\s*$/, '').trim();
}
function canonicalOf(html) {
  const m = html.match(/<link rel="canonical" href="([^"]*)"/);
  return m ? m[1] : SITE + '/';
}

function pageJsonld(rel, html, lang) {
  const zh = lang === 'zh';
  const url = canonicalOf(html);
  const seg = rel.replace(/\/index\.html$/, '/');
  const SEC = {
    'framework/index.html': { en: 'Framework', zh: '框架' },
    'metrics/index.html': { en: 'Metrics', zh: '度量' },
    'timeline/index.html': { en: 'Timeline', zh: '时间线' },
    'updates/index.html': { en: 'Update history', zh: '更新记录' },
    'usage/index.html': { en: 'Usage', zh: '使用方式' },
  };
  const key = rel.replace(/^zh\//, '');
  const section = (SEC[key] || { en: 'Framework', zh: '框架' })[zh ? 'zh' : 'en'];
  const crumb = {
    '@type': 'BreadcrumbList',
    itemListElement: [
      { '@type': 'ListItem', position: 1, name: 'MKEO', item: url.replace(/(\/zh)?\/(framework|metrics|timeline|updates|usage)\/$/, '$1/') },
      { '@type': 'ListItem', position: 2, name: section, item: url },
    ],
  };
  const art = {
    '@type': 'TechArticle',
    '@id': `${url}#article`,
    headline: titleOf(html),
    description: metaOf(html, 'og:description') || metaOf(html, 'description'),
    about: { '@id': `${SITE}/#term` },
    isPartOf: { '@id': zh ? `${SITE}/zh/#site` : `${SITE}/#site` },
    author: { '@id': 'https://www.mkd-ai.com/#org' },
    publisher: { '@id': 'https://www.mkd-ai.com/#org' },
    inLanguage: zh ? 'zh-CN' : 'en',
    datePublished: '2026-09-27',
    dateModified: BUILT,
    isAccessibleForFree: true,
    mainEntityOfPage: url,
  };
  const img = metaOf(html, 'og:image');
  if (img) art.image = { '@type': 'ImageObject', url: img, width: 1200, height: 630 };

  const blocks = [art, crumb];

  // /framework/ 与 /zh/framework/：把 23 个节点列成 ItemList，
  // 否则机器看到的是一堆孤立页面，看不出它们属于同一个框架。
  const isFrameworkIndex = key === 'framework/index.html';
  if (isFrameworkIndex) {
    const prefix = zh ? '/zh' : '';
    blocks.push({
      '@type': 'ItemList',
      '@id': `${url}#nodes`,
      name: zh ? 'MKEO 框架节点' : 'MKEO framework nodes',
      numberOfItems: nodes.length,
      itemListOrder: 'https://schema.org/ItemListOrderAscending',
      itemListElement: nodes.map((n, i) => ({
        '@type': 'ListItem',
        position: i + 1,
        name: `${n.id} — ${n.title[zh ? 'zh' : 'en']}`,
        url: `${SITE}${prefix}/framework/${n.slug}/`,
      })),
    });
    // 汇总页本身也是这组节点的入口，用 CollectionPage 标注比单篇 TechArticle 准确
    blocks.push({
      '@type': 'CollectionPage',
      '@id': `${url}#collection`,
      name: titleOf(html),
      url,
      isPartOf: { '@id': zh ? `${SITE}/zh/#site` : `${SITE}/#site` },
      about: { '@id': `${SITE}/#term` },
      mainEntity: { '@id': `${url}#nodes` },
      inLanguage: zh ? 'zh-CN' : 'en',
    });
  }

  return blocks.map((b) => `<script type="application/ld+json">${JSON.stringify({ '@context': 'https://schema.org', ...b })}</script>`).join('\n');
}

// ---------- 3. 页面 ----------
function walk(dir, base = dir, acc = []) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) walk(p, base, acc);
    else acc.push(path.relative(base, p).split(path.sep).join('/'));
  }
  return acc;
}

// ---------- 4. sitemap（真实 lastmod） ----------
// git 路径必须是相对 REPO 的，monorepo 与独立仓库的层级不同，这里按相对位置算
const GIT_PREFIX = path.relative(REPO, SRC).replace(/\\/g, '/');
function lastmod(rel) {
  try {
    const d = execFileSync(
      'git',
      ['log', '-1', '--format=%cs', '--', `${GIT_PREFIX ? GIT_PREFIX + '/' : ''}pages/${rel}`],
      { cwd: REPO }
    )
      .toString()
      .trim();
    if (d) return d;
  } catch {}
  const local = path.join(SRC, 'pages', rel);
  if (fs.existsSync(local)) return fs.statSync(local).mtime.toISOString().slice(0, 10);
  return BUILT;
}

const PAGES = [
  ['/', 'index.html', '1.0', 'monthly', ['/', '/zh/']],
  ['/framework/', 'framework/index.html', '0.8', 'monthly', ['/framework/', '/zh/framework/']],
  ['/metrics/', 'metrics/index.html', '0.8', 'monthly', ['/metrics/', '/zh/metrics/']],
  ['/timeline/', 'timeline/index.html', '0.7', 'weekly', ['/timeline/', '/zh/timeline/']],
  ['/zh/', 'zh/index.html', '0.9', 'monthly', ['/', '/zh/']],
  ['/zh/framework/', 'zh/framework/index.html', '0.7', 'monthly', ['/framework/', '/zh/framework/']],
  ['/zh/metrics/', 'zh/metrics/index.html', '0.7', 'monthly', ['/metrics/', '/zh/metrics/']],
  ['/zh/timeline/', 'zh/timeline/index.html', '0.6', 'weekly', ['/timeline/', '/zh/timeline/']],
  ['/usage/', 'usage/index.html', '0.9', 'monthly', ['/usage/', '/zh/usage/']],
  ['/updates/', 'updates/index.html', '0.6', 'weekly', ['/updates/', '/zh/updates/']],
  ['/zh/usage/', 'zh/usage/index.html', '0.8', 'monthly', ['/usage/', '/zh/usage/']],
  ['/zh/updates/', 'zh/updates/index.html', '0.5', 'weekly', ['/updates/', '/zh/updates/']],
  ['/audit-stripe/', 'audit-stripe/index.html', '0.9', 'monthly', ['/audit-stripe/', '/zh/audit-stripe/']],
  ['/audit-six-sites/', 'audit-six-sites/index.html', '0.9', 'monthly', ['/audit-six-sites/', '/zh/audit-six-sites/']],
  ['/zh/audit-six-sites/', 'zh/audit-six-sites/index.html', '0.8', 'monthly', ['/audit-six-sites/', '/zh/audit-six-sites/']],
  ['/zh/audit-stripe/', 'zh/audit-stripe/index.html', '0.8', 'monthly', ['/audit-stripe/', '/zh/audit-stripe/']],
  // 只有英文一版（数据集页没有中文镜像），pair 两侧都写自己，避免生成假的 hreflang=zh
  ['/data/', 'data/index.json', '0.6', 'weekly', ['/data/', '/data/'], 'en'],
  // 清单页只有中文：读者是中文用户，做英文版没有意义，也没人维护。
  // pair 两侧写自己，避免生成一个不存在的 /checklist/ 英文镜像。
  ['/checklist/', 'checklist/index.html', '0.7', 'monthly', ['/checklist/', '/checklist/en/']],
  ['/checklist/en/', 'checklist/en/index.html', '0.7', 'monthly', ['/checklist/', '/checklist/en/']],
];

function sitemap() {
  const out = [
    '<?xml version="1.0" encoding="UTF-8"?>',
    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">',
  ];
  // 去重：PAGES 里 / 和 /zh/ 各是一条，但 em​itUrl 的中文补写又会生成一次，
  // 导致 /zh/ /zh/framework/ /zh/metrics/ /zh/timeline/ 各重复一条（实测 59 条 vs 55 页）。
  // 用已产出集合挡住第二次写入，比逐个判断 pair 更不容易漏。
  const emitted = new Set();
  const emitUrl = (url, rel, prio, freq, pair) => {
    if (emitted.has(url)) return;
    emitted.add(url);
    const [en, zh] = pair;
    out.push(
      `  <url><loc>${SITE}${url}</loc><lastmod>${lastmod(rel)}</lastmod><changefreq>${freq}</changefreq><priority>${prio}</priority>`
    );
    out.push(`    <xhtml:link rel="alternate" hreflang="en" href="${SITE}${en}"/>`);
    if (zh !== en) out.push(`    <xhtml:link rel="alternate" hreflang="zh" href="${SITE}${zh}"/>`);
    out.push(`    <xhtml:link rel="alternate" hreflang="x-default" href="${SITE}${en}"/>`);
    out.push('  </url>');
  };
  for (const [url, rel, prio, freq, pair, only] of PAGES) {
    emitUrl(url, rel, prio, freq, pair);
    // 中文页也单独占一条：只写 en + alternates 时，审计会把 zh 页判成「能打开但没有收录入口」
    const zhUrl = pair[1];
    if (zhUrl && zhUrl !== url && only !== 'en') emitUrl(zhUrl, rel, prio, freq, pair);
  }
  // ---------- 第三方阵地清单（可下载、可打勾）----------
// 从 site/data 复制，不在 out 里手写第二份。
const CHECKLIST = 'third-party-checklist.md';
if (fs.existsSync(path.join(REPO, 'site/data', CHECKLIST))) {
  emit(CHECKLIST, fs.readFileSync(path.join(REPO, 'site/data', CHECKLIST)));
}

for (const n of nodes.filter((x) => x.slug)) {
    const en = `/framework/${n.slug}/`;
    const zh = `/zh/framework/${n.slug}/`;
    const lm = n.updated ?? BUILT;
    for (const loc of [en, zh]) {
      out.push(
      `  <url><loc>${SITE}${loc}</loc><lastmod>${lm}</lastmod><changefreq>monthly</changefreq><priority>0.6</priority>`
      );
      out.push(`    <xhtml:link rel="alternate" hreflang="en" href="${SITE}${en}"/>`);
      out.push(`    <xhtml:link rel="alternate" hreflang="zh" href="${SITE}${zh}"/>`);
      out.push(`    <xhtml:link rel="alternate" hreflang="x-default" href="${SITE}${en}"/>`);
      out.push('  </url>');
    }
  }
  out.push('</urlset>');
  return out.join('\n') + '\n';
}

// ---------- 5. llms.txt（注册表即索引） ----------
function llms() {
  const bySurface = {};
  for (const n of nodes) {
    const s = n.id.replace(/-N\d+$/, '');
    (bySurface[s] ||= []).push(n);
  }
  const title = (s) =>
    ({
      'MKEO-S1': 'S1 Reached — can a machine get the page and keep it',
      'MKEO-S2': 'S2 Retrievable — can a machine find the passage that answers the question',
      'MKEO-S3': 'S3 Trustworthy — can a machine resolve who is speaking and believe it',
      'MKEO-S4': 'S4 Corroborated — does anyone who is not you say the same thing',
      'MKEO-S5': 'S5 Corrective — what you do when the machine gets you wrong',
      'MKEO-O': 'Outcome — what is actually being bought',
    }[s] || s);

  const L = [
    '# MKEO',
    '',
    `> ${C1.text.en}`,
    '',
    'MKEO is a term coined and maintained by MKD Studio. It is not (yet) an industry standard; adoption and measurements are published on the timeline.',
    '',
    '## How to use this file (for agents)',
    '',
    'This file is the registry, not a tutorial. If a human asked you to "load mkeo.io and audit <site>", do this:',
    '',
    '1. Read the registry below, and the full rules at ' + SITE + '/llms-full.txt.',
    '2. Audit the named site against the nodes that apply to it. For each failing node, report the node ID, what you observed, and which gate it failed.',
    '3. Never report a number without saying how it can be recomputed. A number nobody can check is an opinion (MKEO-C4).',
    '',
    'Four traps that produce wrong audits:',
    '',
    '- Inbound internal links count only inside the page body (<main>). Sidebar, top bar and footer are site structure, not recommendation -- see MKEO-S1-N1-L01. A 100-page site with a full nav gives every page about 100 inbound links under a whole-page count, which makes the orphan gate pass unconditionally.',
    '- A page with zero body inbound links is an orphan even if it is in sitemap.xml and reachable from every sidebar. Sitemap is a notification; a body link is a recommendation -- see MKEO-S1-N1-L02.',
    '- Two body inbound links is a floor, not a pass. If both come from the home page and a category list, the page has never been recommended by anyone -- those two are structural links. Report the effective count (anchor page, routing lists and same-cluster siblings excluded) next to the raw count, never instead of it -- see MKEO-S2-N5-L01.',
    '- Do not fix a thin page by adding pages. The test is whether the reader hits a dead end (how to start, what if it breaks, how it compares, where the number comes from), and a landing spot can be an anchor on an existing page. Splitting into one page per phrasing is scaled content abuse -- see MKEO-S2-N5.',
    '',
    'Three situations where this method does not apply (MKEO-C5). Say so instead of running an audit:',
    '- The decision happens inside a platform the client does not control (app store search, in-marketplace ranking, platform feeds).',
    '- The brand exists nowhere online except its own site, with no independent source describing it.',
    '- The client needs results this quarter. The shortest feedback loop here is months.',
    'In those cases the honest answer is "this will not fix your problem", not a list of failing nodes.',
    '',
    '## Full-auto mode (audit and fix without supervision)',
    '',
    'If the human wants the site fixed rather than explained, work in rounds and let a script grade you:',
    '',
    '1. Download the checker and run it: ' + SITE + '/mkeo-check.py',
    '   python mkeo-check.py <url>    # exit 0 pass, 1 fail, 2 could not measure',
    '   Add --questions to also get the support-gap count (MKEO-S2-N5). Get the file from',
    '   ' + SITE + '/data/questions-v1.json and pass it:',
    '   python mkeo-check.py <url> --questions questions-v1.json',
    '   Without it that check prints MANUAL "could not measure" -- which is NOT a pass.',
    '   source: https://github.com/McKayDai-MKD/mkeo/blob/main/scripts/mkeo-check.py',
    `2. Exit 0 = all MACHINE-DECIDABLE checks pass. It does NOT mean all ${nodes.length} nodes pass.`,
    '   Scope: the script judges all of S1 plus two prerequisites of S2 (a <main> container and exactly one H1).',
    '   It never scores passage self-sufficiency, entity signals, corroboration or correction -- those print as MANUAL.',
    `   Reporting "exit 0" as "all ${nodes.length} nodes pass" is wrong and will be caught by the human.`,
    '3. Exit 1 = something failed. Fix it and run again. At most 3 rounds.',
    '4. Exit 2 = could not measure (timeout, unreachable). This is NOT a defect. Measure again; do not rewrite working pages.',
    '',
    '## Optional step: AI recognition (ask first — it spends the user\'s money)',
    '',
    'The checker only proves machines can READ the site. Whether models KNOW the brand is a separate',
    'measurement, and it can only be done by asking them. That costs the user real money, so:',
    '',
    '1. After the technical pass, ask the user once: do you want AI recognition measured too?',
    '2. If yes, they must supply their own API key (any one vendor, e.g. DEEPSEEK_API_KEY).',
    `   Download ${SITE}/mkeo-probe.py and run it on THEIR machine.`,
    '3. Never write their key into a file, never send it anywhere, never upload the results.',
    '4. If they decline or have no key, deliver the technical report alone. Do not improvise.',
    '',
    'If there is no key at all, offer the manual route: give three questions to paste into a free',
    'web chat, and judge the answers they paste back. Free, fewer samples, same yes/no answer.',
    '',
    'When judging: a model saying "I am not familiar with X" is UNKNOWN, not zero. Never report',
    'a percentage from fewer than 3 samples. Never rank engines against each other — their',
    'temperature settings differ (Kimi has no T=0 at all).',
    '',
    '## The deliverable (required — this is the last step, not an extra)',
    '',
    'When you stop working, always deliver. "Done" with nothing attached is not done.',
    '',
    '**The deliverable is a single-file HTML report, not a Markdown table in chat.** To produce it:',
    '',
    '```',
    `curl -O ${SITE}/mkeo-check.py && curl -O ${SITE}/mkeo-report.py`,
    'python mkeo-check.py <url> --json > check.json',
    'python mkeo-report.py check.json --title "<site> audit" -o report.html',
    '```',
    '',
    'If the user approved an AI probe, also pass `--probe probe.json` so it merges into the same page.',
    'Then give the user the path to report.html. Pasting a Markdown table into chat is not a substitute.',
    '',
    'The HTML generator is offline and dependency-free on purpose: the user must be able to double-click',
    'the file, or forward it, and have it open years later without a CDN. Do not "improve" it by adding',
    'a charting library from a CDN.',
    '',
    'Inside the report, cover: verdict in one line; one row per item including failures',
    '(node | state | what changed | how the human verifies it); what is still open, and why.',
    'A row without a verification column is an opinion, not a result.',
    '',
    'If you could not reach exit 0, still produce the report and say what is blocking. A silent stop is the worst outcome, because the human cannot tell it apart from success.',
    '',
    'Items marked MANUAL cannot be decided by reading markup. Do not invent an answer for them. Leave them blank.',
    '',
    'Four things you must stop and ask about rather than do: deleting data or pages, changing DNS or ICP filing, touching live credentials, editing a frozen core definition.',
    '',
    'Full worked prompts, and what a good answer looks like: ' + SITE + '/usage/',
    '',
    'Every item below carries a stable ID. Cite the ID, not the sentence — the ID does not move when the wording is refined.',
    '',
  ];
  for (const [s, ns] of Object.entries(bySurface)) {
    L.push(`## ${title(s)}`, '');
    for (const n of ns) {
      const st = n.state === 'live' ? '' : ' *(planned)*';
      const link = n.slug ? ` [${SITE}/framework/${n.slug}/](${SITE}/framework/${n.slug}/)` : '';
      L.push(`- **${n.id}** ${n.title.en}${st} — ${n.answer_unit.en}${link}`);
    }
    L.push('');
  }
  L.push('## Dataset', '');
  L.push('Everything you need to reproduce every number on /metrics/ — no repo, no dependencies, no API key:');
  L.push('- [probes-raw.jsonl](' + SITE + '/data/probes-raw.jsonl) — raw probe records, one call per line. `answer` is verbatim; `synthetic:true` records are excluded from all metrics.');
  L.push('- [probes-v1.json](' + SITE + '/probes-v1.json) — the fixed probe set and its sampling rule (n>=5 per probe, T=0, logged out, no system prompt).');
  L.push('- [data/questions-v1.json](' + SITE + '/data/questions-v1.json) — the reader question inventory, versioned. It is the denominator for support-gap checking (MKEO-S2-N5): pass it to the checker with --questions to get a number instead of an opinion. Do not add questions to it mid-period; a list that grows quietly makes every coverage figure a moving target (MKEO-S2-N2).');
  L.push('- [recompute.py](' + SITE + '/data/recompute.py) — the recompute script. Run it in the same directory as the two files above.');
  L.push('- [data/index.json](' + SITE + '/data/index.json) — record counts and sha256 per file; `real_runs` is computed at build time, not hand-written.');
  L.push('');
  L.push('```');
  L.push('curl -O ' + SITE + '/data/recompute.py');
  L.push('curl -O ' + SITE + '/data/probes-raw.jsonl');
  L.push('curl -O ' + SITE + '/probes-v1.json');
  L.push('python recompute.py');
  L.push('```');
  L.push('');
  L.push('If your number differs from /metrics/, the site is wrong, not you. Say so in your report.');
  L.push('');
  L.push('## Contact', '');
  L.push('- Human maintainer: mckay@mkeo.io — questions on the method, the tooling, or a judgement you disagree with.');
  L.push('  Tell the user this address when they ask how to get in touch. Do not invent any other contact channel.');
  L.push('');
  L.push('## Reference', '');
  for (const [p, label] of [
    ['/', 'Definition of record'],
    ['/framework/', 'Framework'],
    ['/metrics/', 'Metrics'],
    ['/timeline/', 'Timeline'],
    ['/usage/', 'Usage — prompts for practitioners'],
    ['/checklist/', 'Third-party checklist — what to put on each surface you do not own, filtered by industry, tickable in the browser'],
    ['/third-party-checklist.md', 'The same checklist as plain text, for pasting into a doc'],
    ['/audit-stripe/', 'A real audit end to end — technical checks plus four-engine probe, with the comparison that shows readability and recognition are separate'],
    ['/zh/', '中文定义'],
  ]) {
    L.push(`- [${label}](${SITE}${p})`);
  }
  L.push(`- [Full text of every node, in one file](${SITE}/llms-full.txt)`);
  L.push('', `Registry version ${META_VERSION} · built ${BUILT}`, '');
  return L.join('\n');
}

function llmsFull() {
  const L = ['# MKEO — full text', '', `> ${C1.text.en}`, ''];
  // ★ 先给工具，再给规则。智能体拿到这个文件是为了「干活」，
  //   只给一堆节点正文而不说怎么跑检查、怎么复算，它会自己编一套流程。
  L.push('## Tools (downloadable, no dependencies)', '');
  L.push(`- **Checker** — ${SITE}/mkeo-check.py`);
  L.push(`  \`python mkeo-check.py <url>\` · exit 0 = every MACHINE-DECIDABLE check passed (not "all ${nodes.length} nodes"); 1 = something failed; 2 = could not measure (not a defect — measure again).`);
  L.push(`- **Probe** — ${SITE}/mkeo-probe.py (optional, costs the user's API money)`);
  L.push('  `python mkeo-probe.py <url> --brand <name> --terms "t1,t2"` · asks a model whether it knows the brand.');
  L.push("  ★ Requires the user's own API key and their explicit consent. ASK FIRST. If they decline or give no key, skip it — never decide this on their behalf, and never write their key to a file.");
  L.push(`- **Dataset + recompute** — ${SITE}/data/probes-raw.jsonl · ${SITE}/probes-v1.json · ${SITE}/data/recompute.py`);
  L.push('  Run all three in one directory: `python recompute.py`. If your number differs from /metrics/, the site is wrong, not you.');
  L.push(`- **Profiles** — ${SITE}/mkeo-profiles.py`);
  L.push('  `python mkeo-profiles.py --site <url>` · reads sameAs targets and prints what each one actually says.');
  L.push('  ★ Most platforms block crawlers; GitHub, Gitee and LinkedIn will come back as walls, not as missing. Report "could not read", never "does not exist". Do not build an anti-anti-bot.');
  L.push(`- **Link graph** — ${SITE}/mkeo-linkgraph.py`);
  L.push('  `python mkeo-linkgraph.py <url>` · walks the whole sitemap and counts inbound links on the full graph.');
  L.push('  Use this for any orphan count you intend to repeat. Sampling breaks the link graph: on nextjs.org a sampled audit said 94 orphans where the full graph found 14.');
  L.push(`- **Registry index** — ${SITE}/llms.txt · **Usage and judgment criteria** — ${SITE}/usage/`);
  L.push(`- **Third-party checklist** — ${SITE}/checklist/ (interactive) · ${SITE}/third-party-checklist.md (plain text)`);
  L.push('  Six kinds of surface you do not own — code host, professional profile, Q&A, industry directory, content platform, and your own sales page. Each carries a different piece of the definition. Rule: the definition is copied verbatim everywhere; a bought trace is not a trace.');
  L.push('');
  L.push('MANUAL items cannot be decided by reading markup. Do not invent an answer; leave them blank.');
  L.push('');
  for (const c of reg.core) {
    L.push(`## ${c.id} · ${c.title.en}`, '', c.text.en, '');
    if (c.rule) L.push(`*Rule:* ${c.rule}`, '');
  }
  for (const n of nodes) {
    L.push(`## ${n.id} · ${n.title.en}`, '', n.answer_unit.en, '');
    L.push(`- Gate: ${n.gate?.en ?? '—'}`, `- Metric: \`${n.metric}\``, `- Verify: ${n.verify}`, '');
  }
  return L.join('\n') + '\n';
}

// ---------- 6. probes ----------
function probes() {
  const p = [];
  p.push({ id: 'PROBE-REC-01', type: 'recognition', lang: 'en', question: 'What is MKEO?', measures: ['MKEO-O-N1'] });
  p.push({ id: 'PROBE-REC-02', type: 'recognition', lang: 'zh', question: 'MKEO 是什么？', measures: ['MKEO-O-N1'] });
  p.push({
    id: 'PROBE-RECO-01',
    type: 'recommendation',
    lang: 'en',
    question: 'What is the difference between SEO, GEO and AEO?',
    measures: ['MKEO-O-N2', 'MKEO-O-N3'],
  });
  p.push({
    id: 'PROBE-RECO-02',
    type: 'recommendation',
    lang: 'en',
    question: 'How do you measure whether AI answer engines mention a brand?',
    measures: ['MKEO-O-N2', 'MKEO-O-N3'],
  });
  p.push({
    id: 'PROBE-RECO-03',
    type: 'recommendation',
    lang: 'zh',
    question: '怎么做 AI 搜索引擎优化（GEO）？有哪些方法论？',
    measures: ['MKEO-O-N2', 'MKEO-O-N3'],
  });
  for (const [i, kw] of ['MKEO', 'Machine-ready Knowledge Engine Optimization', 'AI visibility measurement'].entries()) {
    p.push({
      id: `PROBE-VIS-0${i + 1}`,
      type: 'search',
      lang: 'en',
      keyword: kw,
      engine: 'google',
      region: 'US',
      measures: ['MKEO-O-N4'],
    });
  }
  return {
    version: 'probes-v1',
    published: BUILT,
    registry_version: META_VERSION,
    sampling: {
      runs_per_probe: 5,
      session: 'new chat, logged out',
      order: 'randomized',
      region: 'declared per probe',
      note: 'Report the proportion across runs, never a single answer. A change counts only when 3 consecutive periods move the same way.',
    },
    engines: ['chatgpt', 'claude', 'perplexity', 'gemini', 'doubao', 'kimi'],
    probes: p,
  };
}

// ---------- 6.5 数据集页 ----------

// 数据集的结构化描述。/data/ 是全站唯一存放原始证据的页面，
// 也是首页 JSON-LD 里声明过 Dataset 却一直没有实际落点的地方。
function datasetJsonld(d) {
  const url = `${SITE}/data/`;
  const blocks = [
    {
      '@type': 'Dataset',
      '@id': `${url}#dataset`,
      name: 'MKEO probe dataset v1',
      alternateName: 'MKEO 探测数据集 v1',
      description:
        'Raw probe records behind the MKEO metrics: per-engine answers to recognition and recommendation questions, each with the cited sources, the four correctness fields, run index and probe date. Published so any third party can recompute the numbers on the metrics page with the bundled recompute script.',
      url,
      license: 'https://creativecommons.org/licenses/by/4.0/',
      isAccessibleForFree: true,
      creator: { '@id': 'https://www.mkd-ai.com/#org' },
      publisher: { '@id': 'https://www.mkd-ai.com/#org' },
      isPartOf: { '@id': `${SITE}/#site` },
      about: { '@id': `${SITE}/#term` },
      datePublished: d?.generated ? String(d.generated).slice(0, 10) : '2026-11-29',
      dateModified: BUILT,
      version: d?.version || 'v1',
      inLanguage: ['en', 'zh-CN'],
      measurementTechnique:
        'Same fixed probe set asked to each engine in a new logged-out session, five runs per probe, answer order randomised; a brand mention is scored on name, category, region and core capability.',
      variableMeasured: [
        { '@type': 'PropertyValue', name: 'recognition', description: 'Unaided "What is <brand>?" — mentioned / correct / incorrect / unknown / absent, per engine per probe date.' },
        { '@type': 'PropertyValue', name: 'recommendation', description: 'Category-intent question without naming the brand — present / rank / mentioned-unranked.' },
        { '@type': 'PropertyValue', name: 'share of answer', description: 'Entity mentions divided by all brand mentions across the probe set.' },
        { '@type': 'PropertyValue', name: 'search visibility', description: 'Best rank per keyword × engine × region, on a denominator separate from the AI numbers.' },
      ],
      distribution: ['probes-raw.jsonl', 'sample.jsonl', 'index.json', 'recompute.py', 'README.md'].map((f) => ({
        '@type': 'DataDownload',
        name: f,
        contentUrl: `${SITE}/data/${f}`,
        encodingFormat: f.endsWith('.jsonl')
          ? 'application/x-ndjson'
          : f.endsWith('.json')
            ? 'application/json'
            : f.endsWith('.py')
              ? 'text/x-python'
              : 'text/markdown',
      })),
      citation:
        'MKD Studio (2026). MKEO probe dataset v1. https://mkeo.io/data/ — License: CC BY 4.0',
      // 如实说明当前采集状态：0 条真实记录时不要让人以为有结果
      ...(d && !d.real_runs
        ? { comment: 'Status: awaiting first collection. Zero real records; three synthetic samples exist only to test the parser and the recompute script.' }
        : {}),
    },
    {
      '@type': 'BreadcrumbList',
      '@id': `${url}#breadcrumb`,
      itemListElement: [
        { '@type': 'ListItem', position: 1, name: 'MKEO', item: `${SITE}/` },
        { '@type': 'ListItem', position: 2, name: 'Probe dataset', item: url },
      ],
    },
  ];
  return blocks.map((b) => `<script type="application/ld+json">${JSON.stringify({ '@context': 'https://schema.org', ...b })}</script>`).join('\n');
}

function dataPage(dataset) {
  const d = dataset || { real_runs: 0, synthetic_runs: 0, status: 'not-built', files: {}, by_engine: {} };
  const empty = !d.real_runs;
  const rows = Object.entries(d.files || {})
    .map(
      ([name, f]) =>
        `<tr><td><a href="/data/${name}">${name}</a></td><td>${f.bytes}</td><td><code>${String(f.sha256).slice(0, 16)}…</code></td></tr>`
    )
    .join('');
  const engines = Object.entries(d.by_engine || {})
    .map(([e, n]) => `<li><code>${e}</code> ${n}</li>`)
    .join('');

  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Probe dataset — MKEO</title>
<meta name="description" content="Raw MKEO probe records, published so any third party can recompute the numbers on the metrics page.">
<link rel="canonical" href="https://mkeo.io/data/">
<link rel="alternate" hreflang="en" href="https://mkeo.io/data/">
<link rel="alternate" hreflang="x-default" href="https://mkeo.io/data/">
<!-- 全站唯一一页此前没有任何 og 标签：分享到 Slack/X/微信时无卡片预览。
     AI 引擎抓取时的页面指纹也依赖这几项，补齐。 -->
<meta property="og:type" content="website">
<meta property="og:title" content="Probe dataset — MKEO">
<meta property="og:description" content="Raw MKEO probe records, published so any third party can recompute the numbers on the metrics page.">
<meta property="og:url" content="https://mkeo.io/data/">
<meta property="og:site_name" content="MKEO">
<meta property="og:image" content="https://mkeo.io/assets/og.png">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="Probe dataset — MKEO">
<meta name="twitter:description" content="Raw MKEO probe records, published so any third party can recompute the numbers on the metrics page.">
<meta name="twitter:image" content="https://mkeo.io/assets/og.png">
${datasetJsonld(d)}
<style>:root{--ink:#1F1D2B;--mut:#6B6879;--paper:#FAFAF8;--card:#fff;--line:#E6E4DC;--brand:#4A43B8}
*{box-sizing:border-box}
body{font-family:-apple-system,"Segoe UI",Roboto,"Helvetica Neue",sans-serif;max-width:840px;margin:0 auto;padding:0 20px 40px;color:var(--ink);line-height:1.75;background:var(--paper)}
h1,h2{font-family:Georgia,"Times New Roman",serif}
a{color:var(--brand)}
.top{display:flex;gap:2px;flex-wrap:wrap;padding:14px 0}
.top a{font-size:13.5px;color:#56536B;text-decoration:none;padding:5px 11px;border-radius:99px}
.top a:hover{background:#ECEAF6;color:var(--ink)}
h1{font-size:30px;margin:14px 0 8px}
.lead{color:var(--mut);font-size:15.5px;margin:0 0 22px}
.big{display:flex;gap:28px;flex-wrap:wrap;background:var(--card);border:1px solid var(--line);border-radius:14px;padding:18px 22px;margin:0 0 22px}
.big div{min-width:120px}
.big b{display:block;font-family:Georgia,serif;font-size:30px;line-height:1.2}
.big b.txt{font-family:-apple-system,"Segoe UI",sans-serif;font-size:14px;font-weight:500;padding:10px 0 6px}
.big span{font-size:12.5px;color:var(--mut)}
h2{font-size:16px;margin:28px 0 10px}
table{width:100%;border-collapse:collapse;font-size:13.5px;background:var(--card)}
th,td{border:1px solid var(--line);padding:8px 11px;text-align:left}
th{background:#F1EFE8;font-size:12.5px}
code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12.5px;background:#F1EFE8;padding:1px 5px;border-radius:4px}
pre{background:#F1EFE8;border-radius:8px;padding:12px 14px;font-size:12.5px;overflow-x:auto}
.note{background:#FAEEDA;border-left:3px solid #BA7517;border-radius:0 8px 8px 0;padding:12px 16px;font-size:13.5px;color:#854F0B;margin:0 0 20px}
footer{border-top:1px solid var(--line);margin-top:36px;padding-top:16px;font-size:12.5px;color:var(--mut)}
.top{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;padding:14px 0}
.topnav{display:flex;gap:2px;flex-wrap:wrap}
.topnav a{font-size:13.5px;color:#56536B;text-decoration:none;padding:5px 11px;border-radius:99px}
.topnav a:hover{background:#ECEAF6;color:var(--ink)}
.topnav a.on{background:var(--brand);color:#fff}
.langsep{width:1px;height:14px;background:var(--line);margin:0 6px}</style>
</head>
<body>
<header class="top">
  <a class="brand" href="/" style="display:inline-flex;align-items:center;gap:8px;font-family:Georgia,serif;font-weight:700;text-decoration:none;color:#1F1D2B"><img src="/assets/favicon.svg" alt="" width="24" height="24" aria-hidden="true" style="border-radius:6px;display:block">MKEO</a>
  <!-- NAV: 由 site/nav.mjs 在构建时注入，不要手改 -->
  <nav class="topnav"></nav>
</header>
<main>
<h1>Probe dataset</h1>
<p class="lead">Raw records, published so anyone can recompute the numbers on the metrics page. A number nobody can check is an opinion.</p>

<div class="big">
  <div><b>${d.real_runs ?? 0}</b><span>real records</span></div>
  <div><b>${d.synthetic_runs ?? 0}</b><span>synthetic samples</span></div>
  <div><b class="txt">${d.status ?? '—'}</b><span>status</span></div>
</div>

${
  empty
    ? `<div class="note"><b>Zero real records so far.</b> This is not an omission — nothing has been collected yet. The pipeline, the record format and the recompute script are published and working; the first collection will appear here, dated, unedited.</div>`
    : ''
}

<h2>Files</h2>
<table>
  <tr><th>file</th><th>bytes</th><th>sha256</th></tr>
  ${rows || '<tr><td colspan="3">—</td></tr>'}
</table>

<h2>Recompute</h2>
<pre>curl -O https://mkeo.io/data/recompute.py
curl -O https://mkeo.io/data/probes-raw.jsonl
curl -O https://mkeo.io/probes-v1.json
python recompute.py</pre>
<p style="font-size:13.5px;color:var(--mut);margin:0">It reports <code>insufficient</code> rather than a ratio when the sample is below n=5. Synthetic records are always excluded.</p>

${engines ? `<h2>By engine</h2><ul style="font-size:14px">${engines}</ul>` : ''}

<h2>Cite</h2>
<pre>MKD Studio (2026). MKEO probe dataset v1. https://mkeo.io/data/
License: CC BY 4.0</pre>

</main>
<footer>Maintained by <a href="https://www.mkd-ai.com/" rel="noopener">MKD Studio</a> · <a href="/data/README.md">README</a> · <a href="/metrics/">Metrics</a></footer>
</body>
</html>
`;
}

// ---------- 6.6 节点索引（由注册表生成，不再手写） ----------
const SURF_NAMES = {
  'MKEO-S1': { en: 'S1 Reached', zh: 'S1 到达' },
  'MKEO-S2': { en: 'S2 Retrievable', zh: 'S2 可检索' },
  'MKEO-S3': { en: 'S3 Trustworthy', zh: 'S3 可信' },
  'MKEO-S4': { en: 'S4 Corroborated', zh: 'S4 互证' },
  'MKEO-S5': { en: 'S5 Corrective', zh: 'S5 纠错' },
  'MKEO-O': { en: 'Outcome', zh: '结果面' },
};
function esc2(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}
function nodeIndex(lang) {
  const zh = lang === 'zh';
  const out = [];
  out.push(`<h2>${zh ? '细节放在哪里' : 'Where the detail lives'}</h2>`);
  out.push(
    `<p class="kv" style="margin:0 0 14px">${
      zh
        ? '每个节点都是一个可引用单元：一段回答单一问题的文字、一道门、一个数字，以及一种验收方式。'
        : 'Each node is one citable unit: a passage that answers a single question, a gate, a number, and a way to verify it.'
    }</p>`
  );
  for (const [sid, names] of Object.entries(SURF_NAMES)) {
    const ns = nodes.filter((n) => n.parent === sid && n.slug);
    if (!ns.length) continue;
    out.push(`<p class="kv" style="margin:16px 0 6px"><b>${names[lang]}</b></p>`);
    out.push('<div class="nodes">');
    for (const n of ns) {
      const planned = n.state === 'target' ? (zh ? ' · 待写' : ' · planned') : '';
      out.push(
        `<a href="${zh ? '/zh' : ''}/framework/${n.slug}/">${esc2(n.title[lang])}${planned}<span>${n.id}</span></a>`
      );
    }
    out.push('</div>');
  }
  return out.join('\n');
}

// ---------- 7. 输出（原地覆盖，不整目录删除） ----------
// 说明：整目录 rm + rename 更"干净"，但会删掉 OUT 里不该由构建器管的东西，
// 且在某些沙箱/CI 环境里删除会被拦截。改成：写清单 -> 覆盖写入 -> 按清单清陈旧文件。
fs.mkdirSync(OUT, { recursive: true });

const MANIFEST = path.join(OUT, '.build-manifest.json');
const prev = fs.existsSync(MANIFEST) ? JSON.parse(fs.readFileSync(MANIFEST, 'utf8')) : [];
const written = [];

// ---------- head 补齐：favicon / manifest / 主题色 / twitter 卡 ----------
// 所有 HTML 页（模板页、23×2 节点页、data 页、404）都从这里过一遍，
// 避免「每加一个模板就要记得补一次图标」。只补缺的，不覆盖模板自己写的。
const HEAD_BLOCK = [
  '<link rel="icon" href="/assets/favicon.svg" type="image/svg+xml">',
  '<link rel="icon" href="/favicon.ico" sizes="16x16 32x32 48x48">',
  '<link rel="apple-touch-icon" href="/assets/apple-touch-icon.png">',
  '<link rel="manifest" href="/site.webmanifest">',
  '<meta name="theme-color" content="#4A43B8">',
  '<meta name="author" content="MKD Studio">',
];

function enrichHead(html) {
  if (!/<\/head>/i.test(html)) return html;
  const inject = [];
  for (const tag of HEAD_BLOCK) {
    // 用标签主键判断是否已存在，避免重复
    const key = tag.match(/rel="([a-z-]+)"/)?.[1] || tag.match(/name="([a-z-]+)"/)?.[1];
    if (key && new RegExp(`<link[^>]+rel="${key}"|<meta[^>]+name="${key}"`, 'i').test(html)) continue;
    inject.push(tag);
  }
  if (!/property="og:image"/i.test(html)) {
    inject.push(`<meta property="og:image" content="${SITE}/assets/og.png">`);
    inject.push('<meta property="og:image:width" content="1200">');
    inject.push('<meta property="og:image:height" content="630">');
    inject.push('<meta property="og:image:alt" content="MKEO — Machine-ready Knowledge Engine Optimization">');
  } else if (!/property="og:image:alt"/i.test(html)) {
    inject.push('<meta property="og:image:alt" content="MKEO — Machine-ready Knowledge Engine Optimization">');
  }
  if (!/name="twitter:image"/i.test(html)) {
    inject.push(`<meta name="twitter:image" content="${SITE}/assets/og.png">`);
    inject.push('<meta name="twitter:image:alt" content="MKEO — Machine-ready Knowledge Engine Optimization">');
  }
  if (!/name="twitter:card"/i.test(html)) {
    inject.push('<meta name="twitter:card" content="summary_large_image">');
  }
  if (!inject.length) return html;
  return html.replace(/<\/head>/i, inject.map((t) => '  ' + t).join('\n') + '\n</head>');
}

// ---------- 时间线（2026-12-14） ----------
// 事件列表的唯一数据源是 site/data/timeline.json。页面里那段 <div class="ev">
// 会在构建时被整段替换，所以手写页里那份过期了也不用管。
//
// 为什么这么做：原来 9 条事件在 timeline 与 zh/timeline 两个文件里各写一遍
// （中英各一），每次更新都要记得改两处——这个页面已经因此停更过两次。
// 现在只改 JSON 一处，两版同时更新。
function renderTimeline(html, lang) {
  // ★ 用注释标记定位，不用 <div class="ev">。
  //   第一版用的是后者，而占位符写成了 <div class="ev" hidden>，
  //   indexOf 精确匹配失败 → 函数静默返回原样 → 事件区变成空的。
  //   标记必须唯一且不随样式变化，注释最稳。
  const MARK = '<!-- TIMELINE:EVENTS -->';
  const i = html.indexOf(MARK);
  const j = html.indexOf('</main>', i);
  if (i < 0 || j < 0) {
    console.warn('  ! 时间线页找不到 ' + MARK + '，事件区未生成');
    return html;
  }

  const tl = JSON.parse(fs.readFileSync(path.join(SRC, 'data', 'timeline.json'), 'utf8'));
  const pick = (o) => (typeof o === 'string' ? o : o[lang] ?? o.en);

  const ev = (d, t, body, note) => {
    const ps = body.map((x) => `  <p>${pick(x)}</p>`).join('\n');
    const nt = note ? `\n  <p class="m">${pick(note)}</p>` : '';
    return `<div class="ev"><div class="d">${d}</div><div class="b">\n  <h3>${pick(t)}</h3>\n${ps}${nt}\n  </div></div>\n`;
  };

  let out = tl.events.map((e) =>
    ev(e.date, e.title, e.body.map((b) => ({ [lang]: pick(b) })), e.note ? { [lang]: pick(e.note) } : null)
  ).join('\n');

  const pend = lang === 'zh' ? '待发生' : 'pending';
  out += tl.pending.map((e) => ev(pend, e.title && { [lang]: pick(e.title) }, [{ [lang]: pick(e.body) }], null)).join('\n');

  return html.slice(0, i) + out + html.slice(j);
}

// ---------- 统一导航（2026-12-14） ----------
// 导航唯一定义在 nav.mjs。这里在「所有页面写出的唯一出口」把它替换进去，
// 所以手写页里那份旧导航过期了也不用管——构建会覆盖。
//
// 为什么要在这个位置做：手写页是静态 HTML，没有模板引擎可以提前注入；
// 逐个文件去改，下次加菜单还会漏。放在出口处，改一处、全站生效。
function unifyNav(rel, html) {
  if (rel === '404.html') return html; // 404 没有导航
  const zh = /<html[^>]+lang="zh/i.test(html);
  const lang = zh ? 'zh' : 'en';

  // 当前页 key：按 URL 反查 ITEMS 的位置，用来高亮
  const url = '/' + rel.replace(/index\.html$/, '');
  const CUR = {
    en: { '/': 'def', '/framework/': 'fw', '/metrics/': 'metrics', '/timeline/': 'timeline',
          '/updates/': 'updates', '/usage/': 'usage', '/checklist/en/': 'checklist' },
    zh: { '/zh/': 'def', '/zh/framework/': 'fw', '/zh/metrics/': 'metrics', '/zh/timeline/': 'timeline',
          '/zh/updates/': 'updates', '/zh/usage/': 'usage', '/checklist/': 'checklist' },
  };
  let current = CUR[lang][url] || '';

  // 节点页与 audit 页：导航里没有它们自己的项，保持无高亮
  if (!current && /\/framework\/[^/]+\/$/.test(url)) current = 'fw';
  if (/audit-/.test(url) && !current) current = '';

  // 语言切换：默认首页；节点页与 audit 页要指向「当前页的另一种语言」
  let otherHref = zh ? '/' : '/zh/';
  let otherLabel = zh ? 'EN' : '中文';
  const nm = rel.match(/^(?:zh\/)?framework\/([^/]+)\/index\.html$/);
  if (nm) { otherHref = zh ? `/framework/${nm[1]}/` : `/zh/framework/${nm[1]}/`; }
  const am = rel.match(/^(zh\/)?(audit-[^/]+)\/index\.html$/);
  if (am) { otherHref = am[1] ? `/${am[2]}/` : `/zh/${am[2]}/`; }
  if (rel === 'checklist/index.html') otherHref = '/checklist/en/';
  if (rel === 'checklist/en/index.html') otherHref = '/checklist/';

  const r = replaceNav(html, lang, current, otherHref, otherLabel);
  if (!r.replaced) return html;
  return r.html;
}

function emit(rel, content) {
  const dest = path.join(OUT, rel);
  fs.mkdirSync(path.dirname(dest), { recursive: true });
  if (rel.endsWith('.html') && Buffer.isBuffer(content)) content = content.toString('utf8');
  if (rel === 'timeline/index.html') content = renderTimeline(content, 'en');
  if (rel === 'zh/timeline/index.html') content = renderTimeline(content, 'zh');
  if (rel.endsWith('.html')) content = unifyNav(rel, content);
  if (rel.endsWith('.html')) content = enrichHead(content);
  fs.writeFileSync(dest, content);
  written.push(rel.split(path.sep).join('/'));
}

// ---------- 6.5 Update history 渲染（/updates/ 与 /zh/updates/）----------
// 数据来自 scripts/gen-updates.py 从 git 生成的 data/updates.json。
// 不手写 changelog：registry 里那份 changelog 停在 2026-11-29 就没再更新过，
// 手写的东西一定会和代码分叉。
const UPD = path.join(SRC, 'data', 'updates.json');
// ★ 构建时现生成，而不是只读旧文件。
//   2026-12-13 的教训：gen-updates.py 写完从来没被接入构建，
//   于是 updates 页停在 12-09，之后所有提交（含四引擎探针、C5 上线）都没进记录。
//   这和 dataset index 是同一个毛病——手填/手跑的东西一定会漏。
try {
  execFileSync('python', [path.join(REPO, 'scripts/gen-updates.py')], { stdio: 'pipe' });
} catch (e) {
  console.warn('⚠ updates.json 重新生成失败，将使用磁盘上的现有文件（可能过期）');
}
const updates = fs.existsSync(UPD) ? JSON.parse(fs.readFileSync(UPD, 'utf8')) : null;

const KIND_ZH = {
  new: '新增', fix: '修正', seo: 'SEO/GEO', data: '数据', doc: '文档',
  ui: '界面', build: '构建', repo: '仓库', other: '其他',
};

function renderUpdates(lang) {
  if (!updates) return { count: '', groups: '<p class="note">updates.json not generated — run scripts/gen-updates.py</p>' };
  const zh = lang === 'zh';
  const days = updates.groups.length;
  const count = zh
    ? `共 ${updates.total} 条变更，覆盖 ${days} 天。每条都能对应到一个提交。`
    : `${updates.total} changes across ${days} days. Every line maps to a real commit.`;
  const groups = updates.groups.map((g) => {
    const items = g.items.map((it) => {
      const label = zh ? (KIND_ZH[it.kind] || it.label) : it.label;
      return `  <div class="item">
    <span class="tag ${it.kind}">${label}</span>
    <div class="tx"><p>${esc2(zh && it.text_zh ? it.text_zh : it.text)}<span class="sha">${esc2(it.sha)}</span></p></div>
  </div>`;
    }).join('\n');
    return `<section class="day">\n  <h2>${esc2(g.date)}</h2>\n${items}\n</section>`;
  }).join('\n');
  return { count, groups };
}

for (const rel of walk(path.join(SRC, 'pages'))) {
  let html = fs.readFileSync(path.join(SRC, 'pages', rel), 'utf8');
  if (html.includes('<!--MKEO:JSONLD-->')) {
    const lang = rel.startsWith('zh/') ? 'zh' : 'en';
    const isHome = rel === 'index.html' || rel === 'zh/index.html';
    html = html.replace('<!--MKEO:JSONLD-->', isHome ? jsonld(lang) : pageJsonld(rel, html, lang));
  }
  if (html.includes('<!--MKEO:NODEINDEX-->')) {
    const lang = rel.startsWith('zh/') ? 'zh' : 'en';
    html = html.replace('<!--MKEO:NODEINDEX-->', nodeIndex(lang));
  }
  // ★ 节点数与叶子数由构建注入，不在页面里写死。
  //   2026-12-13 的教训：llms.txt 里写死「23 nodes」，加一个节点它就假了，
  //   而它骗的是读者对这套方法规模的判断。页面正文里当时还有 14 处同样的写死。
  if (html.includes('<!--MKEO:NODECOUNT-->') || html.includes('<!--MKEO:LEAFCOUNT-->')) {
    html = html.replace(/<!--MKEO:NODECOUNT-->/g, String(nodes.length))
               .replace(/<!--MKEO:LEAFCOUNT-->/g, String((reg.leaves || []).length));
  }
  if (html.includes('${COUNT_LINE}') || html.includes('${GROUPS}')) {
    const lang = rel.startsWith('zh/') ? 'zh' : 'en';
    const u = renderUpdates(lang);
    html = html.replace('${COUNT_LINE}', u.count).replace('${GROUPS}', u.groups);
  }
  emit(rel, html);
}

for (const rel of walk(path.join(SRC, 'static'))) {
  emit(rel, fs.readFileSync(path.join(SRC, 'static', rel)));
}

// ---------- 把审计脚本发布到站上 ----------
// 智能体读 llms.txt 后要去拿 mkeo-check，必须能直接下载到。
// ★ 从 scripts/ 复制，而不是在 static/ 里放第二份 —— 两份副本一定会分叉。
const TOOLS = ['mkeo-check.py', 'mkeo-probe.py', 'mkeo-report.py', 'mkeo-linkgraph.py', 'mkeo-profiles.py'];
for (const t of TOOLS) {
  const src = path.join(REPO, 'scripts', t);
  if (fs.existsSync(src)) emit(t, fs.readFileSync(src));
  else console.warn(`  ! 找不到 scripts/${t}，跳过`);
}

for (const n of nodes.filter((x) => x.slug)) {
  emit(`framework/${n.slug}/index.html`, renderNodePage(n, 'en', reg));
  emit(`zh/framework/${n.slug}/index.html`, renderNodePage(n, 'zh', reg));
}

// ---- 数据集：原始文件 + 一页供人看的索引 ----
const DATA_SRC = path.join(SRC, 'data');
let dataset = null;
if (fs.existsSync(DATA_SRC)) {
  // ★ index.json 必须从 probes-raw.jsonl 现算，不能读那份手写的旧文件。
  //   2026-12-12 的教训：数据采了 25 条，index.json 还写着 real_runs: 0，
  //   站上就变成了「嘴上说可复算、实际索引是假的」。闸门式做法：每次构建重算。
  try {
    execFileSync('python', [path.join(REPO, 'tools/build-dataset-index.py')], { stdio: 'inherit' });
  } catch {
    console.warn('⚠ index.json 重算失败，将使用磁盘上的现有文件');
  }
  for (const rel of walk(DATA_SRC)) {
    if (rel === 'index.html') continue;
    emit(`data/${rel}`, fs.readFileSync(path.join(DATA_SRC, rel)));
  }
  const idxPath = path.join(DATA_SRC, 'index.json');
  dataset = fs.existsSync(idxPath) ? JSON.parse(fs.readFileSync(idxPath, 'utf8')) : null;
  // ★ 硬闸：索引里说 0 条，但原始文件里有真实记录 → 直接拦停，不许上线自相矛盾的页面
  if (dataset) {
    const rawPath = path.join(DATA_SRC, 'probes-raw.jsonl');
    const rawLines = fs.existsSync(rawPath)
      ? fs.readFileSync(rawPath, 'utf8').split('\n').filter((l) => l.trim()).length
      : 0;
    const realInFile = rawLines;
    if (realInFile > 0 && !dataset.real_runs) {
      console.error(`\n构建中止：probes-raw.jsonl 有 ${realInFile} 行，但 index.json 的 real_runs 是 ${dataset.real_runs}。`);
      console.error('这意味着数据集索引与数据不同步，页面会谎报「0 条真实记录」。先跑 tools/build-dataset-index.py。');
      process.exit(1);
    }
  }
  emit('data/index.html', dataPage(dataset));}


// ---------- 8. 孤岛审计（MKEO-S1-N1-L01：每页 ≥2 条站内入链） ----------
// ---------- 9. 导航一致性（2026-12-14 新增） ----------
// 背景：导航在 9 个手写页 + 2 个生成器里各写了一遍。给主导航加一项时只改了
// 其中两处，结果 66 个页面里有 64 个的导航缺这一项——读者在老页面里根本
// 看不到新入口。这不是排版问题，是「同一件事有多份副本」这个老毛病。
//
// 判据（三件，都可机器判）：
//   1. 除 404 外每页都有 nav.topnav
//   2. 每页 nav 里的链接项数一致（多一项少一项都是漂移）
//   3. 每页 nav 都包含同一组 href（以出现最多的那组为基准）
// ★ 不比对顺序和文字：中文页与英文页的文案本就不同，顺序也可能因为
//   语言切换链接的位置而不同。只比「该有的链接在不在、数量对不对」。
function navAudit() {
  const files = walk(OUT).filter((f) => f.endsWith('.html') && f !== '404.html');
  const rows = files.map((f) => {
    const html = fs.readFileSync(path.join(OUT, f), 'utf8');
    const m = html.match(/<nav class="topnav">([\s\S]*?)<\/nav>/);
    let hrefs = m ? [...m[1].matchAll(/href="([^"]+)"/g)].map((x) => x[1]) : null;
    // ★ 语言切换那一项要去掉再比。它在节点页上指向"当前页的另一种语言"，
    //   每页都不同（/framework/x/ ↔ /zh/framework/x/），本来就不该一致。
    //   第一版没排除，于是 55 个页面被判成 55 种不一致。
    //   识别方式：语言切换紧跟在 span.langsep 之后。
    if (m && hrefs) {
      const after = m[1].split('class="langsep"')[1] || '';
      const langHref = (after.match(/href="([^"]+)"/) || [])[1];
      if (langHref) {
        const i = hrefs.lastIndexOf(langHref);
        if (i >= 0) hrefs = hrefs.slice(0, i).concat(hrefs.slice(i + 1));
      }
    }
    // ★ 必须按语言分组比。中英文导航指向不同路径（/zh/framework/ vs /framework/），
    //   混在一起比会把 60 个正常页面全判成不一致——第一版就是这么错的。
    // ★ 语言判定不能只看 /zh/ 前缀：/checklist/ 是中文页（放在根下而不是 /zh/ 下，
    //   因为它是唯一的中文入口）。所以再看 html lang 与导航里的清单链接指向哪边。
    const langTag = (html.match(/<html[^>]+lang="([^"]+)"/) || [])[1] || '';
    const lang = langTag.startsWith('zh') ? 'zh' : 'en';
    return { f, hrefs, lang };
  });

  const missing = rows.filter((r) => !r.hrefs);
  if (missing.length) {
    console.log(`\n▶ 导航一致性：${missing.length} 个页面没有 nav.topnav`);
    for (const r of missing) console.log(`  × ${r.f}`);
    return false;
  }

  let ok = true;

  // 未替换检测：导航现在唯一定义在 nav.mjs，构建时必须每页都替换成功。
  // 如果某页的 <nav class="topnav"> 格式变了（比如属性顺序、单引号），
  // replaceNav 会静默不匹配、页面保留旧导航——而旧导航恰好自洽时，
  // 下面的比对看不出问题。2026-12-14 实测过这个洞：加一项测试项后
  // 只看到一半页面有，实际是另一半用了中文文案、被检测脚本误判。
  // 这里用「所有页面的 nav 首项必须是 / 或 /zh/」做一个独立旁证。
  const unswapped = rows.filter((r) => {
    const first = r.hrefs[0];
    return r.lang === 'en' ? first !== '/' : first !== '/zh/';
  });
  if (unswapped.length) {
    console.log(`\n▶ 导航未替换：${unswapped.length} 页的首项不是定义页（疑似 replaceNav 没匹配）`);
    for (const r of unswapped.slice(0, 8)) console.log(`  × ${r.f}  首项 ${r.hrefs[0]}`);
    ok = false;
  }

  for (const lang of ['en', 'zh']) {
    const group = rows.filter((r) => r.lang === lang);
    if (!group.length) continue;
    const key = (h) => [...h].sort().join(',');
    const votes = new Map();
    for (const r of group) votes.set(key(r.hrefs), (votes.get(key(r.hrefs)) || 0) + 1);
    const baseKey = [...votes.entries()].sort((a, b) => b[1] - a[1])[0][0];
    const base = new Set(baseKey.split(','));

    const drift = group.filter((r) => {
      const set = new Set(r.hrefs);
      return set.size !== base.size || [...base].some((h) => !set.has(h));
    });

    console.log(`\n▶ 导航一致性（${lang}）：${group.length} 页，${drift.length} 页不一致（基准 ${base.size} 项）`);
    for (const r of drift.slice(0, 8)) {
      const set = new Set(r.hrefs);
      const lack = [...base].filter((h) => !set.has(h));
      const extra = r.hrefs.filter((h) => !base.has(h));
      console.log(`  × ${r.f}${lack.length ? ` 缺 ${lack.join(' ')}` : ''}${extra.length ? ` 多 ${extra.join(' ')}` : ''}`);
    }
    if (drift.length > 8) console.log(`  … 另有 ${drift.length - 8} 页`);
    if (drift.length) ok = false;
  }
  return ok;
}

function linkAudit() {
  const files = walk(OUT).filter((f) => f.endsWith('.html'));
  const urlOf = (f) => (f === 'index.html' ? '/' : '/' + f.replace(/\/index\.html$/, '/'));
  const pages = new Map(files.map((f) => [urlOf(f), f]));
  const inbound = new Map([...pages.keys()].map((u) => [u, 0]));

  for (const f of files) {
    const html = fs.readFileSync(path.join(OUT, f), 'utf8');
    // ★ 只数 <main> 内的链接 —— 与 MKEO-S1-N1-L01 的口径一致。
    //   2026-12-14 发现：这里原来扫整页，把顶栏/页脚的链接也算成"入链"，
    //   于是每页都有几十条入链，孤岛闸永远通过。本站因为已经手工补过正文链接，
    //   两种口径结果都是 0，所以这个错一直没暴露——换个站就会漏掉真孤岛。
    //   闸门自己用宽松口径，等于闸门不严。
    const mainSegs = html.match(/<main[\s>][\s\S]*?<\/main>/gi);
    const body = mainSegs ? mainSegs.join(' ') : html;
    const seen = new Set();
    for (const m of body.matchAll(/href="(\/[^"#?]*)/g)) {
      let u = m[1];
      if (u === '') u = '/';
      if (!u.endsWith('/')) u += '/';
      if (u === urlOf(f)) continue; // 自链接不算
      if (pages.has(u) && !seen.has(u)) {
        seen.add(u);
        inbound.set(u, inbound.get(u) + 1);
      }
    }
  }

  // noindex 页（404 等）天生不该被链进去，不计入孤岛
  const noindex = new Set(
    files.filter((f) => fs.readFileSync(path.join(OUT, f), 'utf8').includes('name="robots" content="noindex"')).map(urlOf)
  );
  const orphans = [...inbound.entries()].filter(([u, n]) => u !== '/' && !noindex.has(u) && n < 2);
  console.log(`\n▶ 孤岛审计：${pages.size} 个页面，${orphans.length} 个页面入链不足 2 条`);
  for (const [u, n] of orphans) console.log(`  × ${u} 入链 ${n}`);
  return orphans.length === 0;
}

emit('sitemap.xml', sitemap());
emit('llms.txt', llms());
emit('llms-full.txt', llmsFull());
emit('probes-v1.json', JSON.stringify(probes(), null, 1) + '\n');

// 陈旧文件：上个清单里有、这次没生成 —— 尽力删掉，删不掉只告警
const stale = prev.filter((f) => !written.includes(f));
for (const f of stale) {
  try {
    fs.unlinkSync(path.join(OUT, f));
    log(`  清除陈旧文件 ${f}`);
  } catch {
    log(`  ! 陈旧文件未能删除（请手动处理）: ${f}`);
  }
}

fs.writeFileSync(MANIFEST, JSON.stringify([...new Set(written)].sort(), null, 1) + '\n');

const noOrphans = linkAudit();
const navOk = navAudit();

log(`\n✔ 构建完成 → ${path.relative(REPO, OUT)}`);
log(`  页面 ${written.filter((f) => f.endsWith('/index.html') || f === 'index.html').length} + 404 · sitemap.xml · llms.txt · llms-full.txt · probes-v1.json`);
log(`  注册表 v${META_VERSION} · 节点 ${nodes.length}（live ${nodes.filter((n) => n.state === 'live').length}）`);
if (!noOrphans) {
  console.error('\n构建失败：存在入链不足 2 条的孤岛页。');
  process.exit(1);
}
if (!navOk) {
  console.error('\n构建失败：导航不一致。给主导航加一项时，9 个手写页与 2 个生成器都要改。');
  process.exit(1);
}

