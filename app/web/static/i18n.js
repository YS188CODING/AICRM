/* 界面文案与公共工具：4 语言，运行时可切换
 *
 * 词表放在 i18n.dict.js（体积大、改动频繁），本文件只放机制。
 * 用法：
 *   <h1 data-i18n="board">项目看板</h1>
 *   <input data-i18n="placeholder|voice_ph">        翻译 placeholder
 *   <div data-i18n="title|idx_fullrank">            翻译 title 属性
 *   ETIA.T.t('days')
 *   ETIA.stageLabel('60')                          阶段名走专用函数，避免各页各写一套
 */
(function () {
  const LABELS = window.ETIA_DICT || { zh: {} };
  const LANGS = [['zh', '中'], ['en', 'EN'], ['th', 'ไทย'], ['vi', 'VI']];

  const T = {
    lang: localStorage.getItem('etia_lang') || 'zh',
    t(key) {
      const cur = LABELS[this.lang] || LABELS.zh;
      /* 缺翻译时回落到中文，而不是把键名露给用户 */
      return (cur && cur[key]) || (LABELS.zh && LABELS.zh[key]) || key;
    },
    /* 占位符替换：fmt('days_left', {n: 3}) → '3 天' */
    fmt(key, vars) {
      let s = this.t(key);
      Object.entries(vars || {}).forEach(([k, v]) => { s = s.split('{' + k + '}').join(v); });
      return s;
    },
    set(lang) {
      if (!LABELS[lang]) return;
      this.lang = lang;
      localStorage.setItem('etia_lang', lang);
      document.documentElement.lang = lang;
      this.apply();
      window.dispatchEvent(new CustomEvent('etia:lang', { detail: lang }));
    },
    /* 任何带 data-i18n 的元素自动替换文案；支持 "attr|key" 语法翻译属性 */
    apply(root) {
      (root || document).querySelectorAll('[data-i18n]').forEach(el => {
        const spec = el.dataset.i18n;
        if (spec.indexOf('|') > -1) {
          const [attr, key] = spec.split('|');
          const v = this.t(key);
          if (v && v !== key) el.setAttribute(attr, v);
          return;
        }
        const v = this.t(spec);
        if (v) el.textContent = v;
      });
      (root || document).querySelectorAll('.lang-sw button').forEach(b => {
        b.classList.toggle('on', b.dataset.lang === this.lang);
      });
    },
    /* 顶栏语言切换器 */
    switcher() {
      const div = document.createElement('div');
      div.className = 'lang-sw';
      div.innerHTML = LANGS.map(([c, label]) =>
        `<button data-lang="${c}" class="${c === this.lang ? 'on' : ''}">${label}</button>`).join('');
      div.addEventListener('click', e => {
        const b = e.target.closest('button');
        if (b) this.set(b.dataset.lang);
      });
      return div;
    },
    /* 开发期自检：哪些键在某个语言里没翻 */
    missing(lang) {
      const base = Object.keys(LABELS.zh || {});
      const cur = LABELS[lang] || {};
      return base.filter(k => !cur[k]);
    }
  };

  /* 阶段名：优先用租户配置（/api/tenant），词典作兜底。
     换一家公司时只要改 config/tenant.yaml 的阶段 label，
     前端不用动——这是"任何公司可用"的最小闭环。 */
  const STAGE_KEY = { START: 'stage_start', '30': 'stage_30', '60': 'stage_60',
                      '90': 'stage_90', '100': 'stage_100', CLOSE: 'stage_close' };
  const TENANT = { loaded: false, data: null, stages: {}, bus: {}, types: {} };

  function applyTenant(d) {
    TENANT.data = d; TENANT.loaded = true;
    (d.stages || []).forEach(s => { TENANT.stages[s.code] = s; });
    (d.business_units || []).forEach(b => { TENANT.bus[b.code] = b; });
    (d.customer_types || []).forEach(c => { TENANT.types[c.code] = c; });
    /* 换肤要换一整套：主色、渐变终点、行动色、按钮深色都得跟着走。
       只换 --brand 会留下"橙顶栏 + 绿按钮"的半套效果。 */
    if (d.brand && d.brand.primary) {
      document.documentElement.style.setProperty('--brand', d.brand.primary);
      document.documentElement.style.setProperty('--brand-grad', shade(d.brand.primary, 16));
    }
    if (d.brand && d.brand.secondary) {
      document.documentElement.style.setProperty('--brand2', d.brand.secondary);
      document.documentElement.style.setProperty('--brand-deep', shade(d.brand.secondary, -18));
    }
    /* 页面标题里的公司名：不猜原标题格式，直接记住原始值再替换首段 */
    if (d.name) {
      const orig = document.title;
      if (!document.documentElement.dataset.titleOrig) {
        document.documentElement.dataset.titleOrig = orig;
      }
      const base = document.documentElement.dataset.titleOrig;
      document.title = base.replace(/^[^·]*·\s*/, d.name + ' · ');
    }
    /* 品牌 logo 也走配置：换客户的 VI 只改 yaml，不动 HTML */
    if (d.brand) {
      document.querySelectorAll('img.logo-full').forEach(el => {
        if (d.brand.logo) el.src = d.brand.logo;
        if (d.logo_alt || d.name) el.alt = d.logo_alt || d.name;
      });
      document.querySelectorAll('img.logo-mark').forEach(el => {
        if (d.brand.logo_mark) el.src = d.brand.logo_mark;
        el.alt = d.name || el.alt;
      });
    }
  }

  /* 明暗微调：#1f3a5f +16 得到略亮的同色相，用来做渐变终点或按钮暗部。
     百分比按 HSL 亮度调，不按 RGB 线性调——线性调会把橙色调成土黄。 */
  function shade(hex, pct) {
    const m = /^#?([0-9a-f]{6})$/i.exec(String(hex).trim());
    if (!m) return hex;
    const n = parseInt(m[1], 16);
    let r = (n >> 16) & 255, g = (n >> 8) & 255, b = n & 255;
    r = Math.max(0, Math.min(255, Math.round(r + (pct / 100) * 255)));
    g = Math.max(0, Math.min(255, Math.round(g + (pct / 100) * 255)));
    b = Math.max(0, Math.min(255, Math.round(b + (pct / 100) * 255)));
    return '#' + [r, g, b].map(x => x.toString(16).padStart(2, '0')).join('');
  }

  /* 拉一次配置，全站共享；失败就退回词典，页面不会白屏 */
  const tenantReady = fetch('/api/tenant')
    .then(r => r.json()).then(applyTenant).catch(() => null);

  function stageLabel(stage) {
    const s = TENANT.stages[stage];
    if (s) return (T.lang === 'en' ? (s.label_en || s.label) : s.label) || s.code;
    return T.t(STAGE_KEY[stage] || 'stage_start');
  }
  /* 业务单元：配置里有就用配置的名字，没有才回落默认词典 */
  function buLabel(bu) {
    const b = TENANT.bus[bu];
    if (b) return (T.lang === 'en' ? (b.name_en || b.name) : b.name) || b.code;
    return T.t(bu === 'UV_SYSTEM' ? 'bu_uv' : 'bu_label');
  }

  /* 金额：按币种带符号，超过 1 万自动折成"万"，空值显式标待补而不是 0 */
  const SYM = { CNY: '¥', THB: '฿', VND: '₫', MYR: 'RM', USD: '$', CAD: 'C$' };
  function money(v, cur, opt) {
    opt = opt || {};
    if (v === null || v === undefined || v === '') {
      return `<span class="t-warn" style="font-size:11px">${T.t('missing')}</span>`;
    }
    const n = Number(v);
    if (!isFinite(n)) return String(v);
    const sym = SYM[cur] || '';
    if (opt.plain) return sym + n.toLocaleString('zh-CN', { maximumFractionDigits: 2 });
    if (n >= 1e8) return sym + (n / 1e8).toFixed(2) + '亿';
    if (n >= 1e4) return sym + Math.round(n / 1e4).toLocaleString() + '万';
    return sym + Math.round(n).toLocaleString();
  }

  function esc(s) {
    return String(s === null || s === undefined ? '' : s)
      .replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  }

  function ago(iso) {
    if (!iso) return '—';
    const d = new Date(iso);
    const days = Math.floor((Date.now() - d.getTime()) / 86400000);
    if (days <= 0) return T.t('today') || '今天';
    if (days === 1) return '1' + T.t('days');
    return days + T.t('days');
  }

  /* 底部导航（图标用内联 SVG，不依赖图标库） */
  const ICONS = {
    board: '<rect x="3" y="3" width="7" height="18" rx="1.5"/><rect x="14" y="3" width="7" height="10" rx="1.5"/>',
    rank: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
    visits: '<path d="M12 21s7-6.4 7-11a7 7 0 10-14 0c0 4.6 7 11 7 11z"/><circle cx="12" cy="10" r="2.5"/>',
    voice: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0014 0M12 18v3"/>',
    accounts: '<path d="M3 21V7l9-4 9 4v14"/><path d="M9 21v-6h6v6"/><path d="M7 11h2M15 11h2"/>',
    me: '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 3.6-6 8-6s8 2 8 6"/>',
    opps: '<path d="M3 5h18l-7 7v7l-4-2v-5z"/>'
  };

  function tabbar(active) {
    const items = [['/', 'board'], ['/accounts', 'accounts'], ['/opportunities', 'opps'],
                   ['/visits', 'visits'], ['/rank', 'rank'], ['/me', 'me']];
    const nav = document.createElement('nav');
    nav.className = 'tabbar';
    // 6 个 tab 时"项目看板"会被裁成"项目看…"，用短名 + 图标行高多给 2px
    nav.innerHTML = items.map(([href, k]) => {
      const key = k === 'board' ? 'board_short' : k;
      return `
      <a href="${href}" class="${k === active ? 'on' : ''}">
        <svg viewBox="0 0 24 24" stroke-linecap="round" stroke-linejoin="round">${ICONS[k]}</svg>
        <span data-i18n="${key}">${T.t(key)}</span>
      </a>`;
    }).join('');
    return nav;
  }

  window.ETIA = { T, money, esc, ago, tabbar, LABELS, LANGS, stageLabel, buLabel,
                  STAGE_KEY, TENANT, tenantReady };

  document.addEventListener('DOMContentLoaded', () => {
    document.documentElement.lang = T.lang;
    T.apply();
    document.querySelectorAll('[data-tabbar]').forEach(el => {
      el.replaceWith(tabbar(el.dataset.tabbar));
    });
    document.querySelectorAll('[data-lang-sw]').forEach(el => {
      el.replaceWith(T.switcher());
    });
  });
})();
