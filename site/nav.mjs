// 站点主导航：唯一定义处。
//
// 为什么有这个文件
// ----------------
// 2026-12-14：给主导航加「清单」一项时，只改了新页面，结果 68 个页面里
// 66 个的导航缺这一项，读者在老页面里根本看不到入口。
// 根因是导航当时有 11 份副本：9 个手写页各写一份，加 2 个生成器各写一份。
//
// 现在导航只在这里定义。手写 HTML 里保留的 <nav class="topnav"> 块在构建时
// 会被本文件的内容整段替换——所以手写页里那份是「过期也不用管」的，
// 构建会覆盖它；生成器则直接调用 navHtml()，不再自己拼。
//
// 加一项的正确做法：只改下面的 ITEMS，然后构建。导航一致性闸会检查
// 每个页面的实际产物，改漏了直接构建失败。

export const ITEMS = [
  { key: 'def',      en: 'Definition',  zh: '定义',     enHref: '/',            zhHref: '/zh/' },
  { key: 'fw',       en: 'Framework',   zh: '框架',     enHref: '/framework/',  zhHref: '/zh/framework/' },
  { key: 'metrics',  en: 'Metrics',     zh: '度量',     enHref: '/metrics/',    zhHref: '/zh/metrics/' },
  { key: 'timeline', en: 'Timeline',    zh: '时间线',   enHref: '/timeline/',   zhHref: '/zh/timeline/' },
  { key: 'updates',  en: 'Updates',     zh: '更新',     enHref: '/updates/',    zhHref: '/zh/updates/' },
  { key: 'usage',    en: 'Usage',       zh: '使用方式', enHref: '/usage/',      zhHref: '/zh/usage/' },
  { key: 'checklist',en: 'Checklist',   zh: '清单',     enHref: '/checklist/en/', zhHref: '/checklist/' },
];

/**
 * 生成导航 HTML。
 * @param {'en'|'zh'} lang  界面语言
 * @param {string} current  当前页的 key（用于高亮），可为空
 * @param {string} otherHref 语言切换链接指向（每个页面都不同，所以必须传入）
 * @param {string} otherLabel 语言切换的文字（EN / 中文）
 */
export function navHtml(lang, current, otherHref, otherLabel) {
  const zh = lang === 'zh';
  const rows = ITEMS.map((it) => {
    const href = zh ? it.zhHref : it.enHref;
    const label = zh ? it.zh : it.en;
    const cls = it.key === current ? ' class="on"' : '';
    return `    <a${cls} href="${href}">${label}</a>`;
  });
  rows.push('    <span class="langsep"></span>');
  rows.push(`    <a href="${otherHref}">${otherLabel}</a>`);
  return `<nav class="topnav">\n${rows.join('\n')}\n  </nav>`;
}

/** 把页面里已有的 <nav class="topnav">…</nav> 整段换成标准片段。 */
export function replaceNav(html, lang, current, otherHref, otherLabel) {
  const re = /<nav class="topnav">[\s\S]*?<\/nav>/;
  if (!re.test(html)) return { html, replaced: false };
  return { html: html.replace(re, navHtml(lang, current, otherHref, otherLabel)), replaced: true };
}
