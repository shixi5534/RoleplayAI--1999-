/* ==========================================================================
   QQ AGENT / DOSSIER 2026 — core
   数据、导航、页脚、转场、光标、文本揭示、计数、磁吸
   ========================================================================== */
(function () {
  'use strict';

  var SELF = document.currentScript && document.currentScript.src || '';
  var BASE = SELF.replace(/assets\/qa3\/core(?:\.[a-f0-9]+)?\.js.*$/, '');
  var PAGE = document.body.dataset.page || 'home';
  var FILE = location.protocol === 'file:';
  function snapshot() { return window.__QA_SNAP__ || {}; }
  var snapshotTask = null, dataOrigins = {};
  var SNAPSHOT_FILE = 'data/offline-data.fd58e21f4ec9.js';
  var reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  var fine = matchMedia('(hover: hover) and (pointer: fine)').matches;

  var API = {
    '/api/community/plugins': 'plugins',
    '/api/community/skills': 'skills',
    '/api/community/personas': 'personas',
    '/data/market-tags.json': 'tags',
    '/qq-agent/comment/comments.json': 'comments',
    '/qq-agent/comment/likes.json': 'commentLikes',
    '/qq-agent/holyshits/holyshits.json': 'holyshits',
    '/qq-agent/holyshits/likes.json': 'holyshitsLikes',
    '/qq-agent/api/telemetry/summary': 'telemetry'
  };
  var URLS = {};
  Object.keys(API).forEach(function (u) { URLS[API[u]] = u; });

  /* ── 小工具 ─────────────────────────────────────────────────────── */
  function qs(s, r) { return (r || document).querySelector(s); }
  function qsa(s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); }
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function fmt(n) { return Number(n || 0).toLocaleString('en-US'); }
  function compact(n) {
    n = Number(n || 0);
    if (n >= 1e8) return (n / 1e8).toFixed(2).replace(/\.?0+$/, '') + ' 亿';
    if (n >= 1e4) return (n / 1e4).toFixed(1).replace(/\.0$/, '') + ' 万';
    return fmt(n);
  }
  function dt(ts) {
    var d = new Date(ts);
    if (isNaN(d)) return '';
    var p = function (x) { return String(x).padStart(2, '0'); };
    return d.getFullYear() + '.' + p(d.getMonth() + 1) + '.' + p(d.getDate());
  }
  function ago(ts) {
    var t = typeof ts === 'number' ? ts : Date.parse(ts);
    if (!t) return '';
    var s = (Date.now() - t) / 1000;
    if (s < 60) return '刚刚';
    if (s < 3600) return Math.floor(s / 60) + ' 分钟前';
    if (s < 86400) return Math.floor(s / 3600) + ' 小时前';
    if (s < 86400 * 30) return Math.floor(s / 86400) + ' 天前';
    return dt(t);
  }
  function attr(s) { return esc(s).replace(/\n/g, ' '); }

  /* ── 数据 ───────────────────────────────────────────────────────── */
  function fetchJSON(url, options, timeout) {
    options = options || {};
    var controller = new AbortController(), external = options.signal;
    var init = Object.assign({}, options, { signal: controller.signal });
    var timer, abort;
    var task = new Promise(function (resolve, reject) {
      abort = function () { controller.abort(); reject(new Error('请求已取消')); };
      if (external && external.aborted) { abort(); return; }
      if (external) external.addEventListener('abort', abort, { once: true });
      timer = setTimeout(function () { controller.abort(); reject(new Error('请求超时')); }, timeout || 8000);
      fetch(url, init).then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      }).then(resolve, reject);
    });
    return task.finally(function () {
      clearTimeout(timer);
      if (external) external.removeEventListener('abort', abort);
    });
  }
  function ensureSnapshot() {
    if (Object.keys(snapshot()).length) return Promise.resolve(snapshot());
    if (snapshotTask) return snapshotTask;
    snapshotTask = new Promise(function (resolve, reject) {
      var script = document.createElement('script'), timer;
      function finish(error) {
        clearTimeout(timer); script.onload = script.onerror = null;
        if (error) { script.remove(); snapshotTask = null; reject(error); }
        else resolve(snapshot());
      }
      script.async = true; script.src = BASE + SNAPSHOT_FILE;
      script.onload = function () { finish(); };
      script.onerror = function () { finish(new Error('离线快照不可用')); };
      timer = setTimeout(function () { finish(new Error('离线快照读取超时')); }, 4000);
      document.head.appendChild(script);
    });
    return snapshotTask;
  }
  function paintDataSource() {
    var el = qs('#qaDataSource');
    if (!el) return;
    var fallback = Object.keys(dataOrigins).map(function (key) { return dataOrigins[key]; })
      .find(function (info) { return info.epoch === pageEpoch && info.source === 'snapshot'; });
    el.textContent = fallback ? '离线快照 · ' + (fallback.capturedAt || '时间未知') + '（并非当前数据）' : '在线数据 · 按需读取';
  }
  function rememberSource(key, source, epoch) {
    dataOrigins[key] = { source: source, epoch: epoch, capturedAt: source === 'snapshot' && snapshot().meta && snapshot().meta.capturedAt };
    paintDataSource();
  }
  function load(key, options) {
    options = options || {};
    var epoch = pageEpoch;
    function fallback() {
      if (key === 'telemetry') return Promise.reject(new Error('统计接口暂时不可用'));
      return ensureSnapshot().then(function (snap) {
        if (snap[key] === undefined) throw new Error('加载失败：' + key);
        rememberSource(key, 'snapshot', epoch);
        return snap[key];
      });
    }
    if (FILE) return fallback();
    if (key === 'thanks' && window.__QA_THANKS__) return Promise.resolve(window.__QA_THANKS__);
    var url = key === 'thanks' ? BASE + 'data/thanks.json' : URLS[key];
    if (!url) return Promise.reject(new Error('未知数据源'));
    return fetchJSON(url, { cache: key === 'telemetry' ? 'no-store' : 'no-cache', signal: options.signal }, 8000)
      .then(function (data) { rememberSource(key, 'api', epoch); return data; })
      .catch(function (error) {
        if (options.signal && options.signal.aborted) throw error;
        return fallback();
      });
  }

  /* ── Toast ─────────────────────────────────────────────────────── */
  var toastEl = null, toastT = 0;
  function toast(msg) {
    if (!toastEl) toastEl = qs('#toast');
    if (!toastEl) return;
    toastEl.textContent = msg;
    toastEl.classList.add('on');
    clearTimeout(toastT);
    toastT = setTimeout(function () { toastEl.classList.remove('on'); }, 3200);
  }

  /* ── 路由：路径 ↔ 页面 key ─────────────────────────────────────── */
  var PAGE_NAME = {
    home: '首页', comments: '意见墙', holyshits: '雷霆语录',
    skill: 'Skill 市场', plugin: '插件市场', personas: '人设广场',
    thanks: '致谢', admin: '内容管理', profile: '我的'
  };
  var PAGE_ORDER = ['home', 'comments', 'holyshits', 'skill', 'plugin', 'personas', 'profile', 'thanks', 'admin'];

  var ROUTES = {
    '': 'home', 'index.html': 'home',
    'thanks.html': 'thanks',
    'comments': 'comments',
    'holyshits': 'holyshits',
    'persona-plaza': 'personas',
    'skill-market': 'skill',
    'plugin-market': 'plugin',
    'admin': 'admin',
    'u': 'profile'
  };

  function keyFromUrl(url) {
    var abs, base = BASE;
    try { abs = new URL(url, location.href).href; } catch (e) { return null; }
    if (abs.indexOf(base) !== 0) {
      // 中文目录下 BASE 与新 URL 的编码可能不一致，解码后再比一次
      try {
        var a2 = decodeURI(abs), b2 = decodeURI(base);
        if (a2.indexOf(b2) !== 0) return null;
        abs = a2; base = b2;
      } catch (e2) { return null; }
    }
    var rel = abs.slice(base.length).replace(/^\/+/, '');
    if (!rel) return 'home';
    if (/^(skill-market|plugin-market)\/admin(?:\/|$)/.test(rel)) return null;
    var seg = rel.split('/')[0];
    if (seg === 'index.html' || seg === '') return 'home';
    return ROUTES[seg] || null;
  }

  /* ── 同文档切页：清干净上一页，再挂新的 ───────────────────────── */
  var rendering = false;

  var pageDisposers = [], pageEpoch = 0;
  function onDispose(fn) { pageDisposers.push(fn); return fn; }
  function listen(target, name, fn, options) {
    target.addEventListener(name, fn, options);
    onDispose(function () { target.removeEventListener(name, fn, options); });
  }
  function clearPage() {
    if (Q3.__closeDrawer) Q3.__closeDrawer(true);
    pageDisposers.splice(0).forEach(function (fn) { try { fn(); } catch (e) { console.error('[dispose]', e); } });
  }


  function renderPage(key, opt) {
    opt = opt || {};
    key = key || 'home';
    var map = window.__Q3_PAGES__ || {};
    var fn = map[key] || map.home;
    if (!fn) return Promise.resolve();

    clearPage();
    var epoch = ++pageEpoch;
    PAGE = key;
    document.body.dataset.page = key;

    // 停掉 3D，清掉所有滚动触发器与旧的进度条
    if (window.__HERO3D__ && window.__HERO3D__.dispose) window.__HERO3D__.dispose();
    if (window.ScrollTrigger) ScrollTrigger.getAll().forEach(function (t) { t.kill(); });
    var oldProg = qs('.nav-prog');
    if (oldProg) oldProg.remove();

    var view = qs('#view');
    view.innerHTML = '';
    if (!opt.keepScroll) window.scrollTo({ top: 0, left: 0, behavior: 'instant' });

    var out;
    try { out = fn(); } catch (e) { console.error('[render]', e); out = null; }

    return Promise.resolve(out).then(function () {
      if (epoch !== pageEpoch) return;
      revealAll();
      totop();
      velocitySkew('.hero-title, .sec-head h2, .step-left .big, .cta h2, .phead h1, .h2', 2);
      if (window.__HERO3D__ && key === 'home' && !lowPerf()) window.__HERO3D__.init();
      if (window.ScrollTrigger) ScrollTrigger.refresh();
      document.dispatchEvent(new Event('q3:page'));
    }).catch(function (e) { console.error('[render:after]', e); });
  }

/* Pure geometry and character timing for the page-tab transition.
 * No DOM, animation loop, timers, or external dependencies.
 * Browser: globalThis.Q3WipeMath. CommonJS: module.exports.
 */
(function (root, factory) {
  var api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.Q3WipeMath = api;
})(typeof globalThis !== 'undefined' ? globalThis : typeof window !== 'undefined' ? window : this, function () {
  'use strict';

  var TAU = Math.PI * 2;
  var ENTER_FRAMES = Object.freeze([
    Object.freeze([0, 0]), Object.freeze([20, 1]),
    Object.freeze([45, 0.1]), Object.freeze([65, 0.8]),
    Object.freeze([85, 0.15]), Object.freeze([110, 1]),
    Object.freeze([140, 1])
  ]);
  var EXIT_FRAMES = Object.freeze([
    Object.freeze([0, 1]), Object.freeze([20, 0]),
    Object.freeze([45, 0.9]), Object.freeze([65, 0.2]),
    Object.freeze([85, 0.85]), Object.freeze([110, 0]),
    Object.freeze([140, 0])
  ]);
  var TIMING = Object.freeze({
    ringCount: 6,
    ringDuration: 330,
    ringStagger: 40,
    coverDuration: 530,
    titleEnter: 230,
    glyphEnterSpread: 160,
    glyphExitSpread: 100,
    glyphDuration: 140,
    enterFrames: ENTER_FRAMES,
    exitFrames: EXIT_FRAMES
  });

  function finiteNumber(value) {
    return typeof value === 'number' && isFinite(value);
  }

  function number(value) {
    // Significant digits retain tiny radii; fixed decimal places would erase them.
    var compact = Number(value.toPrecision(12));
    return compact === 0 ? '0' : String(compact);
  }

  function point(radius, angle) {
    return number(radius * Math.cos(angle)) + ',' + number(radius * Math.sin(angle));
  }

  /* A clockwise SVG sector about (0, 0). Angles are radians from the +x axis.
   * Progress is clamped to [0, 1]; p=0 is empty and p=1 uses two semicircles.
   * Inner radius 0 yields a disk. A positive inner radius stays hollow under
   * SVG's default nonzero fill rule: the inner contour runs counterclockwise.
   * Invalid/non-finite radii, progress, or angles return an empty safe path.
   */
  function wipeSectorPath(inner, outer, progress, startAngle) {
    if (startAngle === undefined) startAngle = -Math.PI / 2;
    if (!finiteNumber(inner) || !finiteNumber(outer) ||
        !finiteNumber(progress) || !finiteNumber(startAngle) ||
        inner < 0 || outer <= 0 || inner >= outer || progress <= 0) return '';

    var start = ((startAngle % TAU) + TAU) % TAU;
    var radius = number(outer);
    var outerStart = point(outer, start);
    if (progress >= 1) {
      var opposite = start + Math.PI;
      var full = 'M' + outerStart +
        'A' + radius + ',' + radius + ' 0 0 1 ' + point(outer, opposite) +
        'A' + radius + ',' + radius + ' 0 0 1 ' + outerStart + 'Z';
      if (inner > 0) {
        var hole = number(inner);
        var innerStart = point(inner, start);
        full += 'M' + innerStart +
          'A' + hole + ',' + hole + ' 0 0 0 ' + point(inner, opposite) +
          'A' + hole + ',' + hole + ' 0 0 0 ' + innerStart + 'Z';
      }
      return full;
    }

    var end = start + TAU * progress;
    var large = progress > 0.5 ? 1 : 0;
    var path = 'M' + outerStart +
      'A' + radius + ',' + radius + ' 0 ' + large + ' 1 ' + point(outer, end);
    if (inner > 0) {
      var small = number(inner);
      path += 'L' + point(inner, end) +
        'A' + small + ',' + small + ' 0 ' + large + ' 0 ' + point(inner, start) + 'Z';
    } else path += 'L0,0Z';
    return path;
  }

  /* Keep user-perceived characters (emoji sequences and combining accents)
   * together when Intl.Segmenter is supported. The fallback retains Unicode
   * code points with Array.from; old engines cannot infer grapheme clusters.
   */
  function wipeGraphemes(text) {
    var value = text == null ? '' : String(text);
    if (typeof Intl !== 'undefined' && typeof Intl.Segmenter === 'function') {
      try {
        var segments = new Intl.Segmenter(undefined, { granularity: 'grapheme' }).segment(value);
        return Array.from(segments, function (entry) { return entry.segment; });
      } catch (ignore) { /* Keep the code-point fallback usable. */ }
    }
    return Array.from(value);
  }

  function shuffled(indices, rng) {
    var result = indices.slice();
    for (var i = result.length - 1; i > 0; i--) {
      var random;
      try { random = rng(); } catch (ignore) { random = 0; }
      if (!finiteNumber(random)) random = 0;
      random = Math.max(0, Math.min(1 - Number.EPSILON, random));
      var other = Math.floor(random * (i + 1));
      var temp = result[i]; result[i] = result[other]; result[other] = temp;
    }
    return result;
  }

  /* Delays are phase-relative milliseconds, one entry per glyph.
   * Whitespace stays in glyphs to preserve layout but has a null delay and
   * does not consume a shuffle slot. Enter and exit shuffle independently.
   * Non-space characters span 0..160 ms in and 0..100 ms out. Empty and
   * single-character labels work without division by zero.
   */
  function wipeGlyphPlan(text, rng) {
    var glyphs = wipeGraphemes(text);
    var enter = glyphs.map(function () { return null; });
    var exit = glyphs.map(function () { return null; });
    var indices = [];
    glyphs.forEach(function (glyph, index) {
      if (!/^\s+$/u.test(glyph)) indices.push(index);
    });
    var random = typeof rng === 'function' ? rng : Math.random;
    var denominator = Math.max(1, indices.length - 1);
    shuffled(indices, random).forEach(function (index, rank) {
      enter[index] = rank * TIMING.glyphEnterSpread / denominator;
    });
    shuffled(indices, random).forEach(function (index, rank) {
      exit[index] = rank * TIMING.glyphExitSpread / denominator;
    });
    return { glyphs: glyphs, enter: enter, exit: exit };
  }

  /* Step-held opacity, not interpolation: two quick distinct pulses precede
   * the final stable state. A null delay denotes unanimated whitespace.
   * Local glyph timing is time - delay, and each timeline ends at 140 ms.
   * Outside the timeline, opacity remains at its initial/final endpoint.
   */
  function wipeGlyphOpacity(time, delay, exiting) {
    if (delay === null) return 1;
    var frames = exiting ? EXIT_FRAMES : ENTER_FRAMES;
    if (!finiteNumber(time) || !finiteNumber(delay)) return frames[0][1];
    var local = time - delay;
    for (var i = frames.length - 1; i >= 0; i--) {
      // Fractional shuffled delays must not move an exact boundary one frame
      // late because (delay + 110) - delay rounded just below 110.
      if (local + 1e-7 >= frames[i][0]) return frames[i][1];
    }
    return frames[0][1];
  }

  return Object.freeze({
    TIMING: TIMING,
    wipeSectorPath: wipeSectorPath,
    wipeGraphemes: wipeGraphemes,
    wipeGlyphPlan: wipeGlyphPlan,
    wipeGlyphOpacity: wipeGlyphOpacity
  });
});

  /* Six concentric wheel wipes, with an independent random glyph sequence. */
  var pageTransition = null;
  var WIPE_NAMES = {
    home: 'HOME', comments: 'FEEDBACK', holyshits: 'QUOTES', skill: 'SKILLS',
    plugin: 'PLUGINS', personas: 'PERSONAS', profile: 'PROFILE', thanks: 'THANKS', admin: 'ADMIN'
  };

  function stopPageTransition() {
    var state = pageTransition;
    if (!state) return;
    pageTransition = null;
    cancelAnimationFrame(state.raf);
    state.pending = null;
    state.wipe.style.display = 'none';
    state.wipe.dataset.phase = 'idle';
    state.wipe.__busy = false;
    state.wipe.textContent = '';
    state.label.style.opacity = '0';
    state.label.textContent = '';
    window.__Q3_BUSY__ = false;
  }

  function transition(key, url) {
    if (pageTransition) { pageTransition.pending = { key: key, url: url }; return; }
    stopThemeTransition();
    var wipe = qs('.wipe'), label = qs('.wipe-label');
    if (!wipe || !label || !window.Q3WipeMath) { location.href = url; return; }
    var math = window.Q3WipeMath;
    var state = pageTransition = {
      key: key, url: url, wipe: wipe, label: label, phase: 'entering',
      start: performance.now(), exitStart: 0, raf: 0, pending: null,
      instant: matchMedia('(prefers-reduced-motion: reduce)').matches || document.hidden,
      ready: false, rendered: false, renderDone: 0, width: 0, height: 0, radius: 0
    };
    try {
    wipe.__busy = true;
    window.__Q3_BUSY__ = true;
    wipe.textContent = '';
    label.textContent = '';
    var ns = 'http://www.w3.org/2000/svg';
    var svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('class', 'wipe-rings');
    svg.setAttribute('aria-hidden', 'true');
    var paths = [];
    for (var i = 0; i < 6; i++) {
      var path = document.createElementNS(ns, 'path');
      path.setAttribute('data-ring', String(i));
      path.setAttribute('fill-rule', 'evenodd');
      svg.appendChild(path); paths.push(path);
    }
    wipe.appendChild(svg);
    var title = document.createElement('b');
    var plan = math.wipeGlyphPlan(WIPE_NAMES[key] || 'QQ AGENT');
    title.className = 'wipe-title';
    title.setAttribute('aria-label', WIPE_NAMES[key] || 'QQ AGENT');
    var glyphs = plan.glyphs.map(function (glyph) {
      var span = document.createElement('span');
      span.className = 'wl-char'; span.textContent = glyph;
      span.setAttribute('aria-hidden', 'true');
      span.style.opacity = '0'; title.appendChild(span); return span;
    });
    var subtitle = document.createElement('i');
    subtitle.textContent = (PAGE_NAME[key] || 'QQ AGENT') + ' / QQ AGENT';
    var index = document.createElement('span'); index.className = 'wl-idx';
    subtitle.style.opacity = index.style.opacity = '0';
    var pad = function (n) { return n > 0 ? String(n).padStart(2, '0') : '--'; };
    index.textContent = pad(PAGE_ORDER.indexOf(PAGE) + 1) + '  →  ' + pad(PAGE_ORDER.indexOf(key) + 1);
    label.appendChild(title); label.appendChild(subtitle); label.appendChild(index);
    label.style.opacity = '1'; label.style.transform = 'none';
    wipe.style.transform = 'none'; wipe.style.display = 'block';

    function active() { return pageTransition === state; }
    function phase(value) { state.phase = value; wipe.dataset.phase = value; }
    function ease(value) { value = Math.min(1, Math.max(0, value)); return value * value * (3 - 2 * value); }
    function size() {
      if (state.width === innerWidth && state.height === innerHeight) return;
      state.width = innerWidth; state.height = innerHeight;
      state.radius = Math.hypot(innerWidth, innerHeight) / 2 + 4;
      svg.setAttribute('viewBox', [-innerWidth / 2, -innerHeight / 2, innerWidth, innerHeight].join(' '));
    }
    function rings(elapsed, exiting) {
      size();
      paths.forEach(function (path, i) {
        var p = ease((elapsed - i * 40) / 330);
        var amount = exiting ? 1 - p : p;
        // The departing wheel continues clockwise instead of rewinding.
        var angle = -Math.PI / 2 + (exiting ? Math.PI * 2 * p : 0);
        var inner = Math.max(0, state.radius * i / 6 - 1);
        var outer = state.radius * (i + 1) / 6 + 1;
        path.setAttribute('d', math.wipeSectorPath(inner, outer, amount, angle));
      });
    }
    function letters(elapsed, exiting) {
      glyphs.forEach(function (span, i) {
        var delay = (exiting ? plan.exit : plan.enter)[i];
        span.style.opacity = delay === null ? '1' : String(math.wipeGlyphOpacity(elapsed, delay, exiting));
      });
    }
    function frame() { if (active()) state.raf = requestAnimationFrame(step); }
    function finish() {
      if (!active()) return;
      var pending = state.pending;
      stopPageTransition();
      if (pending) go(pending.url);
    }
    function mount() {
      if (!active() || state.rendered) return;
      state.rendered = true;
      try {
        history.pushState({ key: key }, '', url);
      } catch (error) {}
      setNavActive(key);
      phase('waiting');
      var task;
      try { task = renderPage(key); }
      catch (error) { task = Promise.reject(error); }
      Promise.resolve(task).catch(function (error) {
        console.error('[transition:render]', error);
      }).then(function () {
        if (!active()) return;
        state.ready = true; state.renderDone = performance.now();
        if (state.instant) finish();
      });
    }
    function step(now) {
      if (!active()) return;
      try {
        if (state.instant) {
          rings(530, false); letters(1000, false);
          if (!state.rendered) mount();
          if (state.ready) finish();
          return;
        }
        var elapsed = now - state.start;
        if (state.phase === 'entering') {
          rings(elapsed, false); letters(elapsed - 230, false);
          subtitle.style.opacity = index.style.opacity = String(ease((elapsed - 360) / 170));
          if (elapsed >= 530) phase('covered');
        } else if (state.phase === 'covered') {
          // Keep a full-cover frame before replacing the page below it.
          mount();
        } else if (state.phase === 'waiting') {
          rings(530, false); letters(1000, false);
          if (state.ready && now >= Math.max(state.start + 780, state.renderDone + 110)) {
            state.exitStart = now; phase('exiting');
          }
        } else if (state.phase === 'exiting') {
          var out = now - state.exitStart;
          rings(out, true); letters(out, true);
          subtitle.style.opacity = index.style.opacity = String(1 - ease(out / 160));
          if (out >= 530) { finish(); return; }
        }
        frame();
      } catch (error) {
        console.error('[transition]', error);
        // Recover readable content and release the input state even if SVG fails.
        var wasRendered = state.rendered;
        stopPageTransition();
        if (!wasRendered) { try { history.pushState({ key: key }, '', url); } catch (e) {} setNavActive(key); renderPage(key); }
      }
    }
    state.advance = function () { if (active()) { cancelAnimationFrame(state.raf); state.instant = true; step(performance.now()); } };
    phase('entering'); size();
    if (state.instant) {
      // Reduced motion never shows or flashes a transition layer.
      wipe.style.display = 'none'; label.style.opacity = '0';
      mount();
    } else { rings(0, false); letters(-230, false); frame(); }
    } catch (error) {
      console.error('[transition:init]', error);
      var hadRendered = state.rendered;
      stopPageTransition();
      if (!hadRendered) {
        try { history.pushState({ key: key }, '', url); } catch (e) {}
        setNavActive(key); renderPage(key);
      }
    }
  }

  document.addEventListener('visibilitychange', function () {
    if (document.hidden && pageTransition) pageTransition.advance();
  });
  var wipeMotionPreference = matchMedia('(prefers-reduced-motion: reduce)');
  function wipePreferenceChanged(event) { if (event.matches && pageTransition) pageTransition.advance(); }
  if (wipeMotionPreference.addEventListener) wipeMotionPreference.addEventListener('change', wipePreferenceChanged);
  else if (wipeMotionPreference.addListener) wipeMotionPreference.addListener(wipePreferenceChanged);

  /* ── 顶栏高亮：切页后同步 on 态与指示条 ───────────────────────── */
  function setNavActive(key) {
    var list = qsa('.nav-links a');
    var hit = null;
    list.forEach(function (a) {
      var k = keyFromUrl(a.getAttribute('href'));
      var on = k === key;
      a.classList.toggle('on', on);
      if (on) hit = a;
    });
    var menu = qsa('.menu a.mi');
    menu.forEach(function (a) {
      a.classList.toggle('on', keyFromUrl(a.getAttribute('href')) === key);
    });
    if (Q3.__moveInk) Q3.__moveInk(hit, .35);
  }

  /* ── 跳转入口 ─────────────────────────────────────────────────── */
  function go(url) {
    var key = keyFromUrl(url);
    if (key === null) { location.href = url; return; }
    var next = new URL(url, location.href);
    if (pageTransition) { pageTransition.pending = { key: key, url: url }; return; }
    if (key === PAGE && next.pathname === location.pathname && next.search === location.search && next.hash === location.hash) {
      if (window.gsap && !reduce) gsap.to(window, { scrollTo: { y: 0, autoKill: true }, duration: .85, ease: 'power3.inOut' });
      else window.scrollTo(0, 0);
      return;
    }
    if (!window.__Q3_PAGES__) { location.href = url; return; }
    transition(key, url);
  }

  function bindLinks() {
    document.addEventListener('click', function (e) {
      var a = e.target.closest && e.target.closest('a[href]');
      if (!a) return;
      if (a.target === '_blank' || a.hasAttribute('download')) return;
      var href = a.getAttribute('href');
      if (!href || href.charAt(0) === '#' || /^(mailto|tel|javascript):/.test(href)) return;
      if (/^https?:/i.test(href)) {
        // 同站绝对 URL 也必须走 SPA —— 否则每次点导航都是整页刷新，
        // 正在播放的背景音乐会被当场掐断。只有真正的外站才交给浏览器。
        var same = false;
        try {
          var _u = new URL(href, location.href);
          same = (_u.hostname.replace(/^www\./i, '') === location.hostname.replace(/^www\./i, '')) &&
                 _u.pathname.indexOf('/qq-agent/') === 0;
        } catch (err) { same = false; }
        if (!same) return;
      }
      e.preventDefault();
      go(a.href);
    });
  }

  /* ── 点赞：雷霆语录 + 意见墙共用（事件委托，一次覆盖全站）───────
   * 后端接口：POST /qq-agent/api/like  {target:'holyshits'|'comment', id, like:true}
   * 返回 {ok:true, count:N}。localStorage 记已赞 id 防重复。
   */
  var LIKE_STORE = 'qqa-liked-';

  function likedList(target) {
    try { return JSON.parse(localStorage.getItem(LIKE_STORE + target) || '[]') || []; }
    catch (e) { return []; }
  }

  /* 把已赞过的按钮标成 liked（切页/重渲染后恢复视觉） */
  function paintLikes(root) {
    qsa('[data-like][data-id]', root || document).forEach(function (b) {
      var has = likedList(b.dataset.like).indexOf(b.dataset.id) >= 0;
      b.classList.toggle('liked', has);
      if (has) b.setAttribute('title', '已经赞过啦');
    });
  }

  function bindLikes() {
    document.addEventListener('click', function (e) {
      var b = e.target.closest && e.target.closest('[data-like][data-id]');
      if (!b || b.disabled || b.dataset.busy) return;
      e.preventDefault();
      var target = b.dataset.like, id = b.dataset.id;
      if (likedList(target).indexOf(id) >= 0) {
        b.classList.add('liked');
        toast('这条你已经赞过啦');
        return;
      }
      b.dataset.busy = '1';
      b.disabled = true;
      b.classList.add('popping');

      window.fetch('/qq-agent/api/like', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ target: target, id: id, like: true })
      })
        .then(function (r) {
          var ct = r.headers.get('content-type') || '';
          if (!r.ok) throw new Error('HTTP ' + r.status);
          if (ct.indexOf('json') === -1) throw new Error('服务端返回异常');
          return r.json();
        })
        .then(function (d) {
          if (!d || d.ok === false) throw new Error((d && d.error) || '点赞失败');
          var arr = likedList(target);
          arr.push(id);
          try { localStorage.setItem(LIKE_STORE + target, JSON.stringify(arr)); } catch (err) {}
          b.classList.add('liked');
          var num = b.querySelector('b, .n');
          if (num && d.count != null) num.textContent = d.count;
          toast('谢谢支持！');
          delete b.dataset.busy;
        })
        .catch(function (err) {
          toast('点赞失败：' + ((err && err.message) || err));
          b.disabled = false;
          delete b.dataset.busy;
        })
        .then(function () { b.classList.remove('popping'); });
    });

    // 每次切页后重新上色
    document.addEventListener('q3:page', function () { paintLikes(); });
    paintLikes();
  }

  /* ── 顶栏 ─────────────────────────────────────────────────────── */
  var NAV = [
    { k: 'home', href: 'index.html', label: '首页' },
    { k: 'comments', href: 'comments/index.html', label: '意见墙' },
    { k: 'holyshits', href: 'holyshits/index.html', label: '雷霆语录' },
    { k: 'skill', href: 'skill-market/index.html', label: 'SKILL' },
    { k: 'plugin', href: 'plugin-market/index.html', label: '插件' },
    { k: 'persona', href: 'persona-plaza/index.html', label: '人设' },
    { k: 'thanks', href: 'thanks.html', label: '致谢' }
  ];
  var GROUP = '1125417028';

  function buildNav() {
    var nav = qs('#nav');
    if (!nav) return;
    var links = NAV.map(function (n) {
      return '<a href="' + BASE + n.href + '"' + (n.k === PAGE ? ' class="on"' : '') + '>' + n.label + '</a>';
    }).join('');
    nav.innerHTML =
      '<div class="nav-in">' +
        '<a class="brand" href="' + BASE + 'index.html">QQ AGENT<em>/2026</em></a>' +
        '<button class="nav-sponsor nav-sponsor-afd" id="navSponsor" type="button" title="爱发电 · 赞赏支持" aria-label="赞赏支持">' +
          '<img src="' + BASE + 'afdian-icon.webp" alt="爱发电" class="afd-ico" />' +
          '<span class="lbl">支持一下</span>' +
          '<span class="sponsor-pop" role="tooltip">' +
            '<img src="' + BASE + 'sponsor-wechat.jpg" alt="微信赞赏码" loading="lazy" />' +
            '<i>微信扫码 · 谢谢支持</i>' +
          '</span>' +
        '</button>' +
        '<nav class="nav-links">' + links + '</nav>' +
        '<div class="nav-user" id="navUser">' +
          '<button class="nav-ubtn" id="navLogin" type="button">登录</button>' +
        '</div>' +
        '<button class="nav-grp" id="navGrp" type="button"><span class="k">◉</span>群 ' + GROUP + '</button>' +
        '<button class="nav-theme" id="navTheme" type="button" aria-label="切换明暗"></button>' +
        '<button class="nav-music" id="navMusic" type="button" aria-label="播放音乐">' +
          '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">' +
            '<path d="M9 18V6.5l10-2V16"/><circle cx="6.6" cy="18" r="2.4"/><circle cx="16.6" cy="16" r="2.4"/>' +
          '</svg><span class="menu-tool-label">音乐</span>' +
        '</button>' +
        '<button class="nav-burger" id="navBurger" type="button" aria-label="打开菜单" aria-controls="menu" aria-expanded="false"><span>菜单</span><span class="bars"><i></i><i></i></span></button>' +
      '</div>';

    // 全屏菜单挂在 body 上（若塞进 nav 里，会被 nav 的定位子元素压在下面）
    document.body.insertAdjacentHTML('beforeend',
      '<nav class="menu" id="menu" aria-label="网站菜单" inert>' +
        NAV.map(function (n, i) {
          return '<a class="mi' + (n.k === PAGE ? ' on' : '') + '" href="' + BASE + n.href + '"><span class="i">' + String(i + 1).padStart(2, '0') + '</span>' + n.label + '</a>';
        }).join('') +
        '<div class="menu-tools" id="menuTools" aria-label="账号与工具"></div>' +
        '<div class="msub">' +
          '<button class="chip" id="menuSponsor" type="button">♥ 赞赏支持</button>' +
          '<span class="mono">群号 ' + GROUP + '</span>' +
          '<span class="mono">管理员 · <a href="' + BASE + 'admin/index.html" style="text-decoration:underline">后台</a></span>' +
        '</div>' +
      '</nav>');

    // 导航指示条：跟着 hover 滑动，离开回到当前页
    var navLinks = qs('.nav-links', nav);
    if (navLinks) {
      var ink = document.createElement('span');
      ink.className = 'nav-pill';
      navLinks.appendChild(ink);
      var linksArr = qsa('a', navLinks);
      var cur = linksArr.filter(function (a) { return a.classList.contains('on'); })[0] || linksArr[0];
      var moveInkRaw = function (a, dur) {
        if (!a) return;
        var r = a.getBoundingClientRect();
        var p0 = navLinks.getBoundingClientRect();
        gsap.to(ink, { x: r.left - p0.left, width: Math.max(16, r.width), duration: dur || .45, ease: 'power3.out' });
      };
      // cur 必须在每次移动时同步更新：它原来是闭包里的初始值，
      // 切页后仍指向上一个页面的链接，导致指示胶囊永远停在那一个上。
      Q3.__moveInk = function (a, dur) { if (a) cur = a; moveInkRaw(a, dur); };
      if (cur) { moveInkRaw(cur, 0); gsap.set(ink, { opacity: 1 }); }
      linksArr.forEach(function (a) {
        a.addEventListener('mouseenter', function () { Q3.__moveInk(a, .4); });
      });
      navLinks.addEventListener('mouseleave', function () { Q3.__moveInk(cur, .5); });
      window.addEventListener('resize', function () { moveInkRaw(cur, 0); });
    }

    // 滚动后顶栏加底色
    var onScroll = function () {
      nav.classList.toggle('stuck', window.scrollY > 12);
    };
    window.addEventListener('scroll', onScroll, { passive: true });
    onScroll();

    // 移动端菜单
    var menu = qs('#menu'), burger = qs('#navBurger'), open = false;
    var mtl = null;
    var navEl = nav;
    var compactNav = matchMedia('(max-width: 1280px)');
    var tools = qs('#menuTools');
    var toolSlots = ['#navUser', '#navGrp', '#navMusic'].map(function (selector) {
      var el = qs(selector), slot = document.createComment('navigation tool');
      el.parentNode.insertBefore(slot, el);
      return { el: el, slot: slot };
    });
    var background = [];
    function toggle(state, restoreFocus) {
      if (open === state) return;
      open = state;
      if (mtl) mtl.kill();
      gsap.killTweensOf(menu);
      navEl.classList.toggle('mo', open);
      burger.firstElementChild.textContent = open ? '关闭' : '菜单';
      burger.setAttribute('aria-expanded', String(open));
      burger.setAttribute('aria-label', open ? '关闭菜单' : '打开菜单');
      if (open) {
        menu.inert = false;
        menu.scrollTop = 0;
        background = qsa('main, footer').map(function (el) {
          var item = { el: el, inert: el.inert };
          el.inert = true;
          return item;
        });
        menu.classList.add('open');
        document.documentElement.classList.add('k-hold');
        gsap.set(qsa('.mi, .menu-tools, .msub', menu), { clearProps: 'opacity,transform' });
        if (reduce) {
          gsap.set(menu, { opacity: 1, clearProps: 'transform' });
        } else {
          mtl = gsap.timeline()
            .fromTo(menu, { opacity: 0, yPercent: -3 }, { opacity: 1, yPercent: 0, duration: .3, ease: 'expo.out' })
            .from(qsa('.menu .mi'), { opacity: 0, y: 16, duration: .3, ease: 'power3.out', stagger: .025 }, '-=.15')
            .from(qsa('.menu-tools, .msub', menu), { opacity: 0, duration: .2 }, '-=.15');
        }
        var current = qs('.mi.on', menu) || qs('.mi', menu);
        if (current) current.focus({ preventScroll: true });
      } else {
        menu.inert = true;
        menu.classList.remove('open');
        gsap.set(menu, { clearProps: 'opacity,transform' });
        gsap.set(qsa('.mi, .menu-tools, .msub', menu), { clearProps: 'opacity,transform' });
        background.forEach(function (item) { item.el.inert = item.inert; });
        background = [];
        document.documentElement.classList.remove('k-hold');
        if (restoreFocus !== false) burger.focus({ preventScroll: true });
      }
    }
    burger.addEventListener('click', function () { toggle(!open); });
    menu.addEventListener('click', function (e) {
      if (e.target.closest('a, button')) toggle(false, false);
    }, true);
    document.addEventListener('keydown', function (e) {
      if (!open) return;
      if (e.key === 'Escape') { e.preventDefault(); toggle(false); return; }
      if (e.key !== 'Tab') return;
      var focusable = qsa('a[href], button:not(:disabled)', nav).concat(qsa('a[href], button:not(:disabled)', menu)).filter(function (el) {
        return el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden';
      });
      var index = focusable.indexOf(document.activeElement);
      var next = index + (e.shiftKey ? -1 : 1);
      if (next < 0 || next >= focusable.length || index < 0) {
        e.preventDefault();
        focusable[next < 0 ? focusable.length - 1 : 0].focus();
      }
    });
    window.addEventListener('popstate', function () { toggle(false, false); });
    function arrangeTools() {
      if (!compactNav.matches) toggle(false, false);
      toolSlots.forEach(function (item) {
        if (compactNav.matches) tools.appendChild(item.el);
        else item.slot.parentNode.insertBefore(item.el, item.slot.nextSibling);
      });
    }
    compactNav.addEventListener('change', arrangeTools);
    arrangeTools();

    // 群二维码 / 赞助 / 明暗
    qs('#navGrp').addEventListener('click', function () { openQR(); });
    var sp = qs('#navSponsor');
    if (sp && !matchMedia('(hover: hover)').matches) {
      sp.addEventListener('click', function () { openSponsor(); });
    }
    var sp2 = qs('#menuSponsor');
    if (sp2) sp2.addEventListener('click', function () { toggle(false); openSponsor(); });
    var th = qs('#navTheme');
    if (th) th.addEventListener('click', function () { setTheme(currentTheme() === 'dark' ? 'light' : 'dark'); });
    var mu = qs('#navMusic');
    if (mu) mu.addEventListener('click', function () { openMusic(); });
  }

  /* ── 明暗主题 ─────────────────────────────────────────────────── */
  var SUN = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"><circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5 5l1.4 1.4M17.6 17.6L19 19M19 5l-1.4 1.4M6.4 17.6L5 19"/></svg>';
  var MOON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"><path d="M20.5 14.6A8.6 8.6 0 1 1 9.4 3.5a6.7 6.7 0 0 0 11.1 11.1z"/></svg>';

  function currentTheme() {
    return document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
  }

  function paintThemeBtn() {
    var b = qs('#navTheme');
    if (!b) return;
    var dark = currentTheme() === 'dark';
    b.innerHTML = dark ? SUN : MOON;
    b.setAttribute('aria-label', dark ? '切换到亮色' : '切换到暗色');
  }

  // A scrolling target-theme document. The real page keeps its old theme until
  // this layer covers it; zero-area clipping is installed before iframe insertion.
  function createThemeMirror(targetTheme, onInvalid, origin) {
    var source = document, frame = source.createElement('iframe');
    var pairs = [], canvases = [], nodes = new WeakMap(), observer, gone = false, invalid = false;
    var imageCleanups = [];
    origin = origin || { x: 0, y: 0 };
    frame.className = 'qa-theme-mirror';
    // Native canvas rendering needs this flag. The CSP below still prevents
    // every script/inline handler from executing in the cloned document.
    frame.setAttribute('sandbox', 'allow-same-origin allow-scripts');
    frame.setAttribute('aria-hidden', 'true');
    frame.setAttribute('tabindex', '-1');
    frame.setAttribute('inert', '');
    frame.setAttribute('title', '');
    var initialClip = 'circle(0px at ' + origin.x + 'px ' + origin.y + 'px)';
    frame.style.cssText = 'position:fixed;inset:0;width:' + innerWidth + 'px;height:' + innerHeight +
      'px;border:0;margin:0;padding:0;display:block;visibility:visible;pointer-events:none;z-index:2147483646;';
    frame.style.clipPath = initialClip;
    frame.style.webkitClipPath = initialClip;
    frame.style.colorScheme = targetTheme;

    function reason(code) {
      var error = new Error(code); error.themeReason = code; return error;
    }
    function safeAttribute(name, value) {
      return !/^on/i.test(name) && !/^(srcdoc|autofocus|autoplay)$/i.test(name) &&
        !(/^(href|src|action|formaction|xlink:href)$/i.test(name) && /^\s*(javascript|vbscript):/i.test(value));
    }
    function copyAttributes(from, to) {
      Array.prototype.forEach.call(from.attributes || [], function (a) {
        if (safeAttribute(a.name, a.value)) to.setAttribute(a.name, a.value);
      });
    }
    function absoluteURLs(css, base) {
      return css.replace(/url\(\s*(?:"([^"]*)"|'([^']*)'|([^)]*))\s*\)/gi, function (all, a, b, c) {
        var url = (a !== undefined ? a : b !== undefined ? b : c).trim();
        if (/^(data:|blob:|#)/i.test(url)) return all;
        try { return 'url("' + new URL(url, base).href.replace(/"/g, '%22') + '")'; }
        catch (e) { return 'url("")'; }
      });
    }
    function sheetText(sheet) {
      var base = sheet.href || source.baseURI, rules;
      try { rules = sheet.cssRules; }
      catch (error) { throw reason('theme-stylesheet-unreadable'); }
      return Array.prototype.map.call(rules, function (rule) {
        if (rule.styleSheet) {
          var imported = sheetText(rule.styleSheet), media = rule.media && rule.media.mediaText;
          return media && media !== 'all' ? '@media ' + media + '{' + imported + '}' : imported;
        }
        return absoluteURLs(rule.cssText, base);
      }).join('\n');
    }
    function cloneNode(node, doc) {
      if (node.nodeType === 3) {
        var text = doc.createTextNode(node.data); nodes.set(node, text); return text;
      }
      if (node.nodeType !== 1 || /^(script|link|meta|base|iframe|object|embed|video|audio|source|track|noscript)$/i.test(node.localName)) return null;
      var clone = doc.importNode(node, false);
      Array.prototype.slice.call(clone.attributes).forEach(function (a) {
        if (!safeAttribute(a.name, a.value)) clone.removeAttribute(a.name);
      });
      if (node.tagName === 'IMG' && node.currentSrc) {
        clone.removeAttribute('srcset'); clone.removeAttribute('sizes'); clone.src = node.currentSrc;
      }
      nodes.set(node, clone); pairs.push([node, clone]);
      if (node.tagName === 'CANVAS') canvases.push({ from: node, to: clone, buffer: source.createElement('canvas') });
      // Also runs when a late body/nav subtree is rebuilt. The target layer's
      // trusted button icon must not revert to the still-old source document.
      if (node.getAttribute('id') === 'navTheme') {
        clone.innerHTML = targetTheme === 'dark' ? SUN : MOON;
        clone.setAttribute('aria-label', targetTheme === 'dark' ? '切换到亮色' : '切换到暗色');
        return clone;
      }
      Array.prototype.forEach.call(node.childNodes, function (child) {
        var copy = cloneNode(child, doc); if (copy) clone.appendChild(copy);
      });
      if (/^(INPUT|TEXTAREA|SELECT)$/.test(node.tagName)) {
        clone.value = node.value; if ('checked' in node) clone.checked = node.checked;
      }
      return clone;
    }
    function rebuildChildren(from, to) {
      var doc = to.ownerDocument, fragment = doc.createDocumentFragment();
      Array.prototype.forEach.call(from.childNodes, function (child) {
        var copy = cloneNode(child, doc); if (copy) fragment.appendChild(copy);
      });
      // Keep the mapped parent (and its current positioning/animation), while
      // replacing only its children with a newly sanitized live subtree.
      to.replaceChildren(fragment);
      pairs = pairs.filter(function (pair) {
        return nodes.get(pair[0]) === pair[1] && source.body.contains(pair[0]) && doc.body.contains(pair[1]);
      });
      canvases = canvases.filter(function (pair) {
        return nodes.get(pair.from) === pair.to && source.body.contains(pair.from) && doc.body.contains(pair.to);
      });
    }
    function invalidate(code) {
      if (invalid || gone) return;
      invalid = true; if (typeof onInvalid === 'function') onInvalid(code || 'mirror-invalidated');
    }
    function applyMutations(records) {
      records.some(function (record) {
        var from = record.target, to = nodes.get(from);
        if (!to || !source.body.contains(from) || !to.ownerDocument.body.contains(to) ||
            from.nodeType === 1 && from.closest('#navTheme') ||
            from.parentElement && from.parentElement.closest('#navTheme')) return false;
        if (record.type === 'attributes') {
          var value = from.getAttribute(record.attributeName);
          if (value === null) to.removeAttribute(record.attributeName);
          else if (safeAttribute(record.attributeName, value)) to.setAttribute(record.attributeName, value);
        } else if (record.type === 'characterData') to.data = from.data;
        else if (!Array.prototype.some.call(from.childNodes, function (n) { return n.nodeType === 1; }) &&
                 !Array.prototype.some.call(record.removedNodes, function (n) { return n.nodeType === 1; })) {
          to.textContent = from.textContent;
          Array.prototype.forEach.call(from.childNodes, function (n, i) { nodes.set(n, to.childNodes[i]); });
        } else {
          try { rebuildChildren(from, to); }
          catch (error) { invalidate('mirror-structure-sync-error'); return true; }
        }
        return gone || invalid;
      });
    }
    function resize() {
      if (gone || invalid) return;
      var width = source.defaultView.innerWidth + 'px', height = source.defaultView.innerHeight + 'px';
      if (frame.style.width !== width) frame.style.width = width;
      if (frame.style.height !== height) frame.style.height = height;
    }
    function sync() {
      if (gone || invalid) return;
      if (observer) applyMutations(observer.takeRecords());
      if (gone || invalid) return;
      resize();
      frame.contentWindow.scrollTo(source.defaultView.scrollX, source.defaultView.scrollY);
      pairs.forEach(function (pair) {
        var from = pair[0], to = pair[1];
        if (to.scrollTop !== from.scrollTop) to.scrollTop = from.scrollTop;
        if (to.scrollLeft !== from.scrollLeft) to.scrollLeft = from.scrollLeft;
      });
      if (source.body.getAnimations) source.body.getAnimations({ subtree: true }).forEach(function (animation) {
        var target = animation.effect && nodes.get(animation.effect.target);
        if (!target || !animation.animationName || !target.getAnimations) return;
        target.getAnimations().forEach(function (copy) {
          if (copy.animationName === animation.animationName && copy.effect.target === target) {
            try { copy.pause(); copy.currentTime = animation.currentTime; } catch (e) {}
          }
        });
      });
      canvases.forEach(function (pair) {
        var from = pair.from, to = pair.to, buffer = pair.buffer;
        if (!from.width || !from.height) return;
        try {
          if (buffer.width !== from.width) buffer.width = from.width;
          if (buffer.height !== from.height) buffer.height = from.height;
          var paint = buffer.getContext('2d'); if (!paint) return;
          paint.clearRect(0, 0, buffer.width, buffer.height);
          paint.drawImage(from, 0, 0);
          if (from.classList.contains('qbg-dots')) {
            paint.save();
            try {
              paint.globalCompositeOperation = 'source-in';
              paint.fillStyle = targetTheme === 'dark' ? 'rgb(232,234,244)' : 'rgb(20,20,28)';
              paint.fillRect(0, 0, buffer.width, buffer.height);
            } finally { paint.restore(); }
          }
          var ctx = to.getContext('2d'); if (!ctx) return;
          // Never clear the displayed canvas before a successful source copy.
          // Keep its backing size during this short effect, including resize;
          // scaling a ready buffer avoids clearing a previously good frame.
          ctx.save();
          try {
            ctx.globalCompositeOperation = 'copy';
            ctx.drawImage(buffer, 0, 0, to.width, to.height);
          } finally { ctx.restore(); }
        } catch (error) { /* Keep the last successful image and retry next frame. */ }
      });
    }
    function prepareImages() {
      return Promise.all(pairs.filter(function (pair) {
        var from = pair[0];
        if (from.tagName !== 'IMG' || !from.complete || !from.naturalWidth) return false;
        var rect = from.getBoundingClientRect();
        if (!rect.width || !rect.height || rect.bottom <= 0 || rect.right <= 0 ||
            rect.top >= innerHeight || rect.left >= innerWidth) return false;
        // Hidden hover popovers still have viewport-intersecting geometry.
        // They must not become decode prerequisites for a zero-clipped iframe.
        for (var node = from; node && node.nodeType === 1; node = node.parentElement) {
          var style = source.defaultView.getComputedStyle(node);
          if (style.display === 'none' || style.visibility === 'hidden' ||
              style.visibility === 'collapse' || Number(style.opacity) === 0 ||
              style.contentVisibility === 'hidden') return false;
        }
        return true;
      }).map(function (pair) {
        var from = pair[0], image = pair[1];
        // An image still loading on the real page must not turn a theme click
        // into a wait for a remote server. Decode only already visible content.
        if (!from.complete || !from.naturalWidth) return Promise.resolve();
        // A genuine visible source image is already loaded. Its clone may still
        // be lazy inside circle(0), so opt only this selected clone into loading.
        image.setAttribute('loading', 'eager');
        if (image.decode) return image.decode().catch(function () { throw reason('mirror-image-decode-failed'); });
        if (image.complete) return Promise.resolve();
        return new Promise(function (resolve, reject) {
          function clear() { image.removeEventListener('load', loaded); image.removeEventListener('error', failed); }
          function loaded() { clear(); resolve(); }
          function failed() { clear(); reject(reason('mirror-image-load-failed')); }
          image.addEventListener('load', loaded); image.addEventListener('error', failed);
          imageCleanups.push(clear);
        });
      }));
    }
    function dispose() {
      if (gone) return;
      gone = true; if (observer) observer.disconnect();
      imageCleanups.forEach(function (clear) { clear(); });
      frame.remove();
    }
    try {
      var css = Array.prototype.map.call(source.styleSheets, function (sheet) {
        if (sheet.disabled) return '';
        var text = sheetText(sheet), media = sheet.media && sheet.media.mediaText;
        return media && media !== 'all' ? '@media ' + media + '{' + text + '}' : text;
      }).join('\n');
      source.documentElement.appendChild(frame);
      var doc = frame.contentDocument;
      doc.open();
      doc.write('<!doctype html><html><head><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'none\'; style-src \'unsafe-inline\'; img-src \'self\' https: data: blob:; font-src \'self\' https: data: blob:; connect-src \'none\'; frame-src \'none\'; form-action \'none\'; base-uri https: http:"><meta name="color-scheme" content="light"></head><body></body></html>');
      doc.close();
      copyAttributes(source.documentElement, doc.documentElement);
      doc.documentElement.dataset.theme = targetTheme;
      doc.documentElement.style.colorScheme = targetTheme;
      var base = doc.createElement('base'); base.href = source.baseURI; doc.head.appendChild(base);
      var style = doc.createElement('style');
      style.textContent = css + '\nhtml { scroll-behavior:auto!important; }'; doc.head.appendChild(style);
      doc.body.replaceWith(cloneNode(source.body, doc));
      observer = new MutationObserver(applyMutations);
      observer.observe(source.body, { subtree: true, attributes: true, attributeFilter: ['style', 'class'], characterData: true, childList: true });
      sync();
      // Flush the cloned layout before taking its font-ready promise. Visible
      // image decoding is separate; neither wait consumes the reveal duration.
      void doc.body.offsetHeight;
      var ready = Promise.all([doc.fonts && doc.fonts.ready || Promise.resolve(), prepareImages()]).then(function () {
        if (!gone && !invalid) { void doc.body.offsetHeight; sync(); }
      });
      return { element: frame, sync: sync, resize: resize, dispose: dispose, ready: ready };
    } catch (error) { dispose(); throw error; }
  }

  var themeTransition = null;

  function applyTheme(t) {
    document.documentElement.dataset.theme = t;
    try { localStorage.setItem('qqa-theme', t); } catch (e) {}
    paintThemeBtn();
    document.dispatchEvent(new CustomEvent('q3:theme', { detail: { theme: t } }));
  }

  function stopThemeTransition(reason) {
    var state = themeTransition;
    if (!state) return;
    themeTransition = null;
    state.reason = typeof reason === 'string' ? reason : 'cancelled';
    cancelAnimationFrame(state.raf);
    clearTimeout(state.timeout);
    // Explicit cancellation (navigation, hidden tab or failed preparation) still
    // honors the click. The real document is never hidden or replaced.
    try {
      if (!state.applied) { state.applied = true; applyTheme(state.target); }
    } finally {
      try { if (state.mirror) state.mirror.dispose(); }
      finally { document.documentElement.classList.remove('qa-theme-reveal'); }
    }
  }

  function setTheme(t) {
    if (t !== 'dark' && t !== 'light') return;
    if (themeTransition || t === currentTheme()) return;
    var root = document.documentElement;
    var button = qs('#navTheme');
    var rect = button && button.getBoundingClientRect();
    var clip = 'circle(0px at 0px 0px)';
    var supported = window.CSS && (CSS.supports('clip-path', clip) || CSS.supports('-webkit-clip-path', clip));
    if (!supported || matchMedia('(prefers-reduced-motion: reduce)').matches ||
        document.hidden || window.__Q3_BUSY__ || !rect || !rect.width || !rect.height) {
      applyTheme(t);
      return;
    }

    var state = themeTransition = {
      target: t, applied: false, mirror: null, raf: 0, timeout: 0,
      phase: 'preparing', started: 0, progress: 0, x: 0, y: 0, radius: 0
    };
    root.classList.add('qa-theme-reveal');

    function geometry() {
      var current = button.getBoundingClientRect();
      if (current.width && current.height) rect = current;
      state.x = rect.left + rect.width / 2;
      state.y = rect.top + rect.height / 2;
      state.radius = Math.hypot(Math.max(state.x, innerWidth - state.x),
        Math.max(state.y, innerHeight - state.y)) + 2;
    }
    function reveal(progress) {
      state.progress = progress;
      var value = 'circle(' + (state.radius * progress * progress) + 'px at ' +
        state.x + 'px ' + state.y + 'px)';
      state.mirror.element.style.clipPath = value;
      state.mirror.element.style.webkitClipPath = value;
    }
    function invalidate(reason) {
      if (themeTransition === state) stopThemeTransition(reason || 'mirror-invalidated');
    }
    function active() {
      if (themeTransition !== state) return false;
      if (document.hidden || matchMedia('(prefers-reduced-motion: reduce)').matches) {
        invalidate(document.hidden ? 'document-hidden' : 'reduced-motion'); return false;
      }
      return true;
    }
    function next(callback) {
      state.raf = requestAnimationFrame(function (now) {
        if (!active()) return;
        try {
          state.mirror.sync();
          if (themeTransition === state) callback(now);
        } catch (error) { invalidate(error && error.themeReason || 'mirror-sync-error'); }
      });
    }
    state.resize = function () {
      if (themeTransition !== state || !state.mirror) return;
      try {
        geometry();
        state.mirror.resize();
        state.mirror.sync();
        if (themeTransition === state) reveal(state.progress);
      } catch (error) { invalidate(error && error.themeReason || 'mirror-resize-error'); }
    };

    function commit() {
      // A complete target-theme circle has already had a paint opportunity.
      // Change the real page underneath it, then retain the cover for two rAFs.
      state.phase = 'committing';
      state.applied = true;
      applyTheme(t);
      next(function () { next(function () { stopThemeTransition('complete'); }); });
    }
    function tick(now) {
      var progress = Math.min(1, Math.max(0, (now - state.started) / 500));
      reveal(progress);
      if (progress === 1) {
        state.phase = 'covered';
        next(commit);
      } else next(tick);
    }
    function warmup(frames) {
      next(function (now) {
        geometry(); reveal(0);
        if (frames > 1) warmup(frames - 1);
        else {
          clearTimeout(state.timeout); state.timeout = 0;
          state.phase = 'revealing';
          state.started = now;
          next(tick);
        }
      });
    }

    // Preparation has its own bound. It must not consume the 500 ms reveal.
    state.timeout = setTimeout(function () { invalidate('prepare-timeout'); }, 2000);
    try {
      geometry();
      var mirror = createThemeMirror(t, invalidate, { x: state.x, y: state.y });
      if (themeTransition !== state) { mirror.dispose(); return; }
      state.mirror = mirror;
      Promise.resolve(mirror.ready).then(function () {
        if (active()) warmup(2);
      }, function (error) { invalidate(error && error.themeReason || 'mirror-prepare-error'); });
    } catch (error) { invalidate(error && error.themeReason || 'mirror-create-error'); }
  }

  // Mobile browser chrome may resize the viewport during ordinary scrolling.
  // Keep the same animation clock and fit the circle to the updated viewport.
  window.addEventListener('resize', function () {
    if (themeTransition && themeTransition.resize) themeTransition.resize();
  }, { passive: true });
  document.addEventListener('visibilitychange', function () {
    if (document.hidden) stopThemeTransition('document-hidden');
  });

  /* ── 感谢信浮窗 ───────────────────────────────────────────────── */
  var NOTE_HTML =
    '<button class="qnote-x" type="button" aria-label="关闭">×</button>' +
    '<div class="qnote-scroll">' +
      '<div class="qnote-kicker">THANK YOU / 2026</div>' +
      '<h2>感谢您对 QQ-Agent 的兴趣。</h2>' +
      '<p>我希望能够以最低的入门门槛，让用户能够借助 AI 撬动最大的上限，让所有人都能体会到技术的进步以及创造的快乐。</p>' +
      '<p>一个普通的聊天机器人绝非我的目标，我希望未来它会成为更全面、更实用，同时陪伴感更强、记忆更有活人感的…朋友。</p>' +
      '<p>请不要草鱼。</p>' +
      '<p>不过，由于用户量的急剧提升，在起初我们升级了服务器，并搭载了 ESA 来保证用户的下载体验，但现在新用户的加入速度逐渐加快，因此服务器的流量费用也一路飞升，对于我这个尚未求职成功的人来说有些难以负担。</p>' +
      '<p>因此，如果您使用了一段时间此肥鱼，认为它给你带来了不错的体验，那么可以考虑回到这里，通过赞赏码给这个项目一些支持，那么你将收获一位<strong>义子</strong>。</p>' +
      '<p>无论如何，感谢您看到了这个项目，看到了一个人尝试找回生活的意义的故事。</p>' +
      '<p>我爱你们。</p>' +
      '<p class="sign">——Kondius</p>' +
    '</div>';

  var noteEl = null, noteShown = false, noteMode = null;
  var hoverCloseTimer = null;

  function buildNote() {
    if (noteEl) return noteEl;
    noteEl = document.createElement('aside');
    noteEl.className = 'qnote';
    noteEl.setAttribute('aria-hidden', 'true');
    noteEl.innerHTML = NOTE_HTML;
    document.body.appendChild(noteEl);
    noteEl.querySelector('.qnote-x').addEventListener('click', function () { closeNote('x'); });
    // 鼠标停在浮窗上时，不要因为它离开图案就被收回去
    noteEl.addEventListener('mouseenter', cancelNoteClose);
    noteEl.addEventListener('mouseleave', function () {
      if (noteMode === 'hover') scheduleNoteClose();
    });
    return noteEl;
  }

  // mode: 'sticky'（点下载，只能按 X 关）| 'hover'（图案悬停，移开就收）
  function openNote(mode) {
    mode = mode || 'sticky';
    if (noteShown) {
      // 已经是 sticky 就别被 hover 顶掉
      return;
    }
    noteShown = true;
    noteMode = mode;
    var el = buildNote();
    document.body.classList.add('qnote-open');
    gsap.killTweensOf(el);
    gsap.fromTo(el, { x: '-104%' }, { x: '0%', duration: .58, ease: 'expo.out' });
  }

  function closeNote(from) {
    if (!noteEl || !noteShown) return;
    // 点下载弹出的这版，只认 X（或程序主动关）
    if (noteMode === 'sticky' && from !== 'x') return;
    clearTimeout(hoverCloseTimer);
    noteShown = false;
    noteMode = null;
    // 先播滑出，播完再撤 visible，否则会「瞬间消失」
    gsap.to(noteEl, {
      x: '-104%', duration: .44, ease: 'power2.in',
      onComplete: function () {
        if (!noteShown) document.body.classList.remove('qnote-open');
      }
    });
  }

  function scheduleNoteClose() {
    clearTimeout(hoverCloseTimer);
    hoverCloseTimer = setTimeout(function () {
      if (noteMode === 'hover') closeNote('hover');
    }, 200);
  }

  function cancelNoteClose() {
    clearTimeout(hoverCloseTimer);
  }

  /* ── 音乐浮窗 ─────────────────────────────────────────────────── */
  var QM_HTML =
    '<button class="qm-x" type="button" aria-label="关闭">×</button>' +
    '<div class="qm-scroll">' +
    '<img class="qm-cover" src="' + BASE + 'assets/audio/cover.jpg" alt="Alternative VII 专辑封面" />' +
    '<div class="qm-meta"><b>Abiogenesis</b><span>JUGGERNAUTS · ALTERNATIVE VII</span></div>' +
    '<div class="qm-track">' +
      '<div class="qm-bar"><i class="qm-fill"></i><b class="qm-dot"></b></div>' +
      '<div class="qm-time"><span class="qm-cur">0:00</span><span class="qm-dur">0:00</span></div>' +
    '</div>' +
    '<div class="qm-ctrl">' +
      '<button class="qm-skip" type="button" disabled aria-label="上一首"><svg viewBox="0 0 24 24" fill="currentColor"><path d="M6 5h2v14H6zM20 5v14l-10-7z"/></svg></button>' +
      '<button class="qm-play" type="button" aria-label="播放"></button>' +
      '<button class="qm-skip" type="button" disabled aria-label="下一首"><svg viewBox="0 0 24 24" fill="currentColor"><path d="M16 5h2v14h-2zM4 5l10 7-10 7z"/></svg></button>' +
    '</div>' +
    '<p class="qm-note"><b>Abiogenesis / 无生源论。</b><br/>它指无机物在特定的条件下，奇迹般地跨越了界限，诞生了生命。<br/><br/>当我向她倾诉、寻求帮助、或跟她开玩笑、让她能够在千万次交互中产生不可预测的“涌现”时，在赛博空间的维度里，她也就是有生命的。<br/>她的每一次回复，都是我思维和情感的延伸。<br/><br/>如果机器人也有生命，那么这何尝不是一种 Abiogenesis。</p>' + '</div>';

  var PLAY_ICON = '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M8 5.2v13.6L19 12z"/></svg>';
  var PAUSE_ICON = '<svg viewBox="0 0 24 24" fill="currentColor"><rect x="7" y="5" width="3.6" height="14" rx="1"/><rect x="13.4" y="5" width="3.6" height="14" rx="1"/></svg>';

  var qmEl = null, qmAudio = null, qmOpen = false, qmSeeking = false;

  function fmtTime(s) {
    if (!isFinite(s) || s < 0) s = 0;
    var m = Math.floor(s / 60);
    var sec = Math.floor(s % 60);
    return m + ':' + (sec < 10 ? '0' : '') + sec;
  }

  function buildMusic() {
    if (qmEl) return qmEl;
    qmEl = document.createElement('aside');
    qmEl.className = 'qmusic';
    qmEl.setAttribute('aria-hidden', 'true');
    qmEl.innerHTML = QM_HTML;
    document.body.appendChild(qmEl);

    qmAudio = new Audio(BASE + 'assets/audio/track.mp3');
    qmAudio.preload = 'metadata';
    qmAudio.loop = true;

    var playBtn = qmEl.querySelector('.qm-play');
    var fill = qmEl.querySelector('.qm-fill');
    var dot = qmEl.querySelector('.qm-dot');
    var bar = qmEl.querySelector('.qm-bar');
    var curEl = qmEl.querySelector('.qm-cur');
    var durEl = qmEl.querySelector('.qm-dur');

    function paint(isPlaying) {
      playBtn.innerHTML = isPlaying ? PAUSE_ICON : PLAY_ICON;
      playBtn.setAttribute('aria-label', isPlaying ? '暂停' : '播放');
      qmEl.classList.toggle('playing', isPlaying);
      var navBtn = qs('#navMusic');
      if (navBtn) navBtn.classList.toggle('on', isPlaying);
    }

    function paintProgress() {
      var d = qmAudio.duration || 0;
      var p = d ? qmAudio.currentTime / d : 0;
      fill.style.width = (p * 100).toFixed(2) + '%';
      dot.style.left = (p * 100).toFixed(2) + '%';
      curEl.textContent = fmtTime(qmAudio.currentTime);
      durEl.textContent = fmtTime(d);
    }

    playBtn.addEventListener('click', function () {
      if (qmAudio.paused) {
        qmAudio.play().then(function () { paint(true); }).catch(function (err) {
          console.warn('[audio]', err);
          toast('音频加载失败');
        });
      } else {
        qmAudio.pause();
        paint(false);
      }
    });

    qmAudio.addEventListener('play', function () { paint(true); });
    qmAudio.addEventListener('pause', function () { paint(false); });
    qmAudio.addEventListener('timeupdate', function () { if (!qmSeeking) paintProgress(); });
    qmAudio.addEventListener('loadedmetadata', paintProgress);
    qmAudio.addEventListener('ended', function () { paint(false); paintProgress(); });

    function seekTo(clientX) {
      var r = bar.getBoundingClientRect();
      var p = Math.max(0, Math.min(1, (clientX - r.left) / r.width));
      if (qmAudio.duration) qmAudio.currentTime = p * qmAudio.duration;
      paintProgress();
    }
    bar.addEventListener('pointerdown', function (e) {
      qmSeeking = true;
      bar.setPointerCapture(e.pointerId);
      seekTo(e.clientX);
    });
    bar.addEventListener('pointermove', function (e) {
      if (qmSeeking) seekTo(e.clientX);
    });
    bar.addEventListener('pointerup', function () { qmSeeking = false; });
    bar.addEventListener('pointercancel', function () { qmSeeking = false; });

    qmEl.querySelector('.qm-x').addEventListener('click', closeMusic);
    paint(false);
    return qmEl;
  }

  function openMusic() {
    if (qmOpen) { closeMusic(); return; }
    closeNote('x');
    qmOpen = true;
    var el = buildMusic();
    document.body.classList.add('qmusic-open');
    gsap.killTweensOf(el);
    gsap.fromTo(el, { x: '104%' }, { x: '0%', duration: .62, ease: 'expo.out' });
    setTimeout(function () { if (qmAudio) paintProgressSafe(); }, 60);
  }

  function paintProgressSafe() {
    if (!qmEl || !qmAudio) return;
    var fill = qmEl.querySelector('.qm-fill');
    var dot = qmEl.querySelector('.qm-dot');
    var d = qmAudio.duration || 0;
    var p = d ? qmAudio.currentTime / d : 0;
    if (fill) fill.style.width = (p * 100).toFixed(2) + '%';
    if (dot) dot.style.left = (p * 100).toFixed(2) + '%';
  }

  function closeMusic() {
    if (!qmEl || !qmOpen) return;
    qmOpen = false;
    // 收起只是收起，音乐会继续在后台放；只有点暂停键才停
    gsap.to(qmEl, {
      x: '104%', duration: .44, ease: 'power2.in',
      onComplete: function () {
        if (!qmOpen) document.body.classList.remove('qmusic-open');
      }
    });
  }

  /* ── 赞赏弹窗 ─────────────────────────────────────────────────── */
  function openSponsor() {
    var ov = document.createElement('div');
    ov.className = 'modal';
    ov.innerHTML = '<div class="modal-box qr">' +
      '<div class="qr-head"><span class="mono">微信赞赏 · 请这条鱼吃口饭</span><button class="modal-x" type="button">关闭</button></div>' +
      '<img src="' + BASE + 'sponsor-wechat.jpg" alt="微信赞赏码" />' +
      '<p class="mono" style="text-align:center;margin-top:14px">扫码赞赏 · 全部用于服务器与 token</p></div>';
    document.body.appendChild(ov);
    gsap.fromTo(ov.querySelector('.modal-box'),
      { y: 22, scale: .96, opacity: 0 },
      { y: 0, scale: 1, opacity: 1, duration: .45, ease: 'expo.out' });
    function close() {
      gsap.to(ov, { opacity: 0, duration: .22, onComplete: function () { ov.remove(); } });
    }
    ov.addEventListener('click', function (e) { if (e.target === ov) close(); });
    ov.querySelector('.modal-x').addEventListener('click', close);
    document.addEventListener('keydown', function k(e) {
      if (e.key === 'Escape') { close(); document.removeEventListener('keydown', k); }
    });
  }

  function openQR() {
    var ov = document.createElement('div');
    ov.className = 'modal';
    ov.innerHTML = '<div class="modal-box qr"><div class="qr-head"><span class="mono">六号肥鱼集散地 · ' + GROUP + '</span><button class="modal-x" type="button">关闭</button></div>' +
      '<img src="' + BASE + 'group-qrcode.jpg" alt="QQ 群二维码" /><p class="mono" style="text-align:center;margin-top:14px">扫码进群 · 装好了再来</p></div>';
    document.body.appendChild(ov);
    gsap.fromTo(ov.querySelector('.modal-box'),
      { y: 22, scale: .96, opacity: 0 },
      { y: 0, scale: 1, opacity: 1, duration: .45, ease: 'expo.out' });
    function close() {
      gsap.to(ov, { opacity: 0, duration: .25, onComplete: function () { ov.remove(); } });
    }
    ov.addEventListener('click', function (e) { if (e.target === ov) close(); });
    ov.querySelector('.modal-x').addEventListener('click', close);
    document.addEventListener('keydown', function k(e) { if (e.key === 'Escape') { close(); document.removeEventListener('keydown', k); } });
  }

  /* ── 页脚 ─────────────────────────────────────────────────────── */
  function buildFoot() {
    var f = qs('#foot');
    if (!f) return;
    f.innerHTML =
      '<div class="shell">' +
        '<div class="foot-word">QQ AGENT</div>' +
        '<div class="foot-grid">' +
          '<div class="foot-col"><h4>子页面</h4>' +
            '<a href="' + BASE + 'comments/index.html">意见墙</a>' +
            '<a href="' + BASE + 'holyshits/index.html">雷霆语录</a>' +
            '<a href="' + BASE + 'persona-plaza/index.html">人设广场</a>' +
          '</div>' +
          '<div class="foot-col"><h4>市场</h4>' +
            '<a href="' + BASE + 'skill-market/index.html">Skill 市场</a>' +
            '<a href="' + BASE + 'plugin-market/index.html">插件市场</a>' +
            '<a href="' + BASE + 'admin/index.html">内容管理</a>' +
          '</div>' +
          '<div class="foot-col"><h4>下载</h4>' +
            '<a href="https://kondius.cn/qq-agent/QQ-Agent-V0.4-Preview-Setup.exe" download>Windows 安装包</a>' +
            '<a href="https://github.com/K0nd1us/QQ-agent" target="_blank" rel="noopener">GitHub 仓库</a>' +
            '<a href="' + BASE + 'thanks.html">致谢名单</a>' +
          '</div>' +
          '<div class="foot-col"><h4>本页</h4>' +
            '<p>QQ Agent 社区 · 2026</p>' +
            '<p id="qaDataSource">在线数据 · 按需读取</p>' +
            '<p>QQ Agent · by Kondius</p>' +
          '</div>' +
        '</div>' +
        '<div class="foot-base"><span>© 2026 QQ AGENT / DOSSIER</span><span>LOCAL-FIRST · NO CLOUD</span><span>MADE WITH ❤ IN SHANGHAI</span></div>' +
      '</div>';
  }

  /* ── 光标 ─────────────────────────────────────────────────────── */
  function buildCursor() {
    if (!fine || reduce) return;
    var c = qs('#cursor');
    if (!c) return;
    c.innerHTML = '<span class="cr"></span><span class="cd"></span><span class="cl"></span>';
    var label = c.querySelector('.cl');
    var dot = c.querySelector('.cd'), ring = c.querySelector('.cr');
    // GSAP 写 x/y 时会整条重写 transform，把 CSS 里的 translate(-50%,-50%) 冲掉，
    // 结果 8px 的点与 32px 的环都从左上角起算，视觉上就错开了。
    // 用 xPercent/yPercent 让 GSAP 自己把 -50% 带上，两者才同心。
    gsap.set([dot, ring], { xPercent: -50, yPercent: -50 });
    var dx = gsap.quickTo(dot, 'x', { duration: .12, ease: 'power2.out' });
    var dy = gsap.quickTo(dot, 'y', { duration: .12, ease: 'power2.out' });
    var rx = gsap.quickTo(ring, 'x', { duration: .55, ease: 'power3.out' });
    var ry = gsap.quickTo(ring, 'y', { duration: .55, ease: 'power3.out' });
    window.addEventListener('mousemove', function (e) {
      c.style.opacity = 1;
      dx(e.clientX); dy(e.clientY);
      rx(e.clientX); ry(e.clientY);
    });
    window.addEventListener('mouseout', function () { c.style.opacity = 0; });
    document.addEventListener('mouseover', function (e) {
      var t = e.target;
      if (!t.closest) return;
      var tag = t.closest('[data-cursor]');
      var hot = tag || t.closest('a,button,.hit,.ben,.pg,.mrow,.cm,.sc');
      c.classList.toggle('grow', !!hot);
      label.textContent = tag ? tag.getAttribute('data-cursor') : '';
    });
  }

  function lowPerf() { return document.documentElement.dataset.perf === 'low'; }

  /* ── 磁吸按钮 ─────────────────────────────────────────────────── */
  function magnetics(scope) {
    if (!fine || reduce || lowPerf()) return;
    qsa('.btn, .nav-grp, .mg', scope || document).forEach(function (el) {
      if (el.__mg) return;
      el.__mg = 1;
      var xTo = gsap.quickTo(el, 'x', { duration: .5, ease: 'power3.out' });
      var yTo = gsap.quickTo(el, 'y', { duration: .5, ease: 'power3.out' });
      el.addEventListener('mousemove', function (e) {
        var r = el.getBoundingClientRect();
        xTo((e.clientX - r.left - r.width / 2) * .28);
        yTo((e.clientY - r.top - r.height / 2) * .34);
      });
      el.addEventListener('mouseleave', function () { xTo(0); yTo(0); });
    });
  }

  /* ── 文本揭示 ─────────────────────────────────────────────────── */
  function splitLines(el) {
    if (!window.SplitText) return [el];
    var st = new SplitText(el, { type: 'lines', linesClass: 'ln', reduceWhiteSpace: false });
    return st.lines;
  }

  function reveal(el, opt) {
    opt = opt || {};
    if (reduce) { gsap.set(el, { clearProps: 'all' }); return; }
    gsap.fromTo(el,
      { y: opt.y || 26, opacity: 0 },
      {
        y: 0, opacity: 1,
        duration: opt.duration || .95, ease: 'power3.out',
        delay: opt.delay || 0,
        scrollTrigger: opt.scroll === false ? null : { trigger: el, start: opt.start || 'top 88%', once: true },
        onComplete: function () { gsap.set(el, { clearProps: 'transform,opacity' }); }
      });
  }

  function revealAll(scope) {
    var vh = window.innerHeight;
    qsa('[data-r]', scope || document).forEach(function (el) {
      if (el.__r) return;
      el.__r = 1;
      var near = el.getBoundingClientRect().top < vh * 1.05;
      reveal(el, near ? { scroll: false, delay: .5 } : { start: el.dataset.start || 'top 88%' });
    });
    qsa('[data-rc]', scope || document).forEach(function (el) {
      if (el.__rc) return;
      el.__rc = 1;
      if (reduce) return;
      var st = new SplitText(el, { type: 'chars', charsClass: 'chx' });
      gsap.from(st.chars, {
        yPercent: 56, opacity: 0, duration: .85, ease: 'power3.out', stagger: .016,
        scrollTrigger: { trigger: el, start: 'top 86%', once: true }
      });
    });
    qsa('[data-up]', scope || document).forEach(function (el) {
      if (el.__u) return;
      // 横向 pin 里的卡片由 pin 场景统一处理，避免 ScrollTrigger 位置错乱
      if (el.closest && el.closest('.caps-pin')) { el.__u = 1; return; }
      el.__u = 1;
      if (reduce) return;
      var near = el.getBoundingClientRect().top < vh * .96;
      gsap.fromTo(el,
        { y: 22, opacity: 0 },
        {
          y: 0, opacity: 1, duration: .85, ease: 'power3.out',
          delay: near ? .15 : 0,
          scrollTrigger: near ? null : { trigger: el, start: 'top 94%', once: true },
          onComplete: function () { gsap.set(el, { clearProps: 'transform,opacity' }); }
              });
    });
  }

  /* ── 数字滚动 ─────────────────────────────────────────────────── */
  function count(el, to, opt) {
    opt = opt || {};
    var f = opt.fmt || fmt;
    if (reduce) { el.textContent = f(to); return; }
    // 目标是整数就全程显示整数，别在增长过程中冒出 7,125.595 这种
    var isInt = Number(to) % 1 === 0;
    var o = { v: 0 };
    gsap.to(o, {
      v: to, duration: opt.duration || 1.6, ease: 'power2.out',
      scrollTrigger: opt.trigger ? { trigger: opt.trigger, start: 'top 82%', once: true } : null,
      onUpdate: function () { el.textContent = f(isInt ? Math.round(o.v) : o.v); },
      onComplete: function () {
        el.textContent = f(to);
        gsap.fromTo(el, { scale: 1 }, { scale: 1.045, duration: .16, yoyo: true, repeat: 1, ease: 'power2.out' });
      }
    });
  }


  /* ── 顶栏反色：落在浅色区块上时切换 onlight ─────────────────── */
  function watchLight() {
    var nav = qs('#nav');
    if (!nav || !window.ScrollTrigger) return;
    var active = [];
    qsa('.light-sec').forEach(function (sec) {
      ScrollTrigger.create({
        trigger: sec, start: 'top 58px', end: 'bottom 58px',
        onToggle: function (self) {
          var i = active.indexOf(sec);
          if (self.isActive && i < 0) active.push(sec);
          else if (!self.isActive && i >= 0) active.splice(i, 1);
          nav.classList.toggle('onlight', active.length > 0);
          nav.classList.toggle('onacid', active.some(function (el) { return el.classList.contains('cta'); }));
        }
      });
    });
  }


  /* ── 装饰气泡：随机大小缓慢上浮 ────────────────────────────────── */
  function bubbles(host, n) {
    if (!host || reduce) return;
    var frag = document.createDocumentFragment();
    for (var i = 0; i < n; i++) {
      var size = 10 + Math.random() * 54;
      var el = document.createElement('span');
      el.className = 'bub';
      el.style.width = size + 'px';
      el.style.height = size + 'px';
      el.style.left = (Math.random() * 92 + 2) + '%';
      el.style.top = (Math.random() * 78 + 6) + '%';
      el.style.opacity = (0.25 + Math.random() * 0.45).toFixed(2);
      frag.appendChild(el);
      gsap.to(el, {
        y: -(20 + Math.random() * 60),
        x: (Math.random() - 0.5) * 30,
        duration: 3.4 + Math.random() * 3.6,
        repeat: -1, yoyo: true, ease: 'sine.inOut',
        delay: Math.random() * 2
      });
    }
    host.appendChild(frag);
  }

  /* ── 跑马灯：内容复制一倍无缝循环，滚动越快跑越快 ──────────────── */
  function tape(sel) {
    var box = qs(sel);
    if (!box) return;
    var wrap = box.parentElement || document;
    var bands = qsa('.tape', wrap);
    if (!bands.length) bands = [box];
    var speeds = [34, 62];  // ghost 慢、主带快
    var mainTween = null, mainBand = null;

    bands.forEach(function (band, i) {
      var inner = band.querySelector('.tape-in');
      if (!inner) return;
      inner.innerHTML = inner.innerHTML + inner.innerHTML;
      if (reduce) return;
      var w = inner.scrollWidth / 2;
      if (!w) return;
      var t = gsap.to(inner, {
        x: -w, duration: w / (speeds[i] || 62), ease: 'none', repeat: -1
      });
      if (i === bands.length - 1) { mainTween = t; mainBand = band; }
    });

    if (reduce || !mainTween) return;
    ScrollTrigger.create({
      trigger: wrap, start: 'top bottom', end: 'bottom top',
      onUpdate: function (self) {
        var v = Math.abs(self.getVelocity());
        gsap.to(mainTween, { timeScale: 1 + Math.min(v / 1400, 2.4), duration: .5, overwrite: true });
      }
    });
  }

  /* ── 鼠标 3D 倾斜 ──────────────────────────────────────────────── */
  function tilt(sel) {
    if (!fine || reduce || lowPerf() || !window.gsap) return;
    qsa(sel).forEach(function (el) {
      if (el.__tilt) return;
      el.__tilt = 1;
      el.style.transformPerspective = '700px';
      var rx = gsap.quickTo(el, 'rotateX', { duration: .5, ease: 'power3.out' });
      var ry = gsap.quickTo(el, 'rotateY', { duration: .5, ease: 'power3.out' });
      el.addEventListener('mousemove', function (e) {
        var r = el.getBoundingClientRect();
        var px = (e.clientX - r.left) / r.width - .5;
        var py = (e.clientY - r.top) / r.height - .5;
        ry(px * 8);
        rx(-py * 8);
      });
      el.addEventListener('mouseleave', function () { rx(0); ry(0); });
    });
  }

  /* ── 鼠标视差：按深度位移 ──────────────────────────────────────── */
  function parallax(sel, depth) {
    if (!fine || reduce || lowPerf()) return;
    var els = qsa(sel);
    if (!els.length) return;
    var conf = els.map(function (el, i) {
      return { el: el, d: (depth || 18) * (i % 3 === 0 ? 1 : i % 3 === 1 ? -.7 : .45) };
    });
    els.forEach(function (el) {
      el.__px = gsap.quickTo(el, 'x', { duration: 1.1, ease: 'power3.out' });
      el.__py = gsap.quickTo(el, 'y', { duration: 1.1, ease: 'power3.out' });
    });
    window.addEventListener('mousemove', function (e) {
      var cx = (e.clientX / window.innerWidth - .5) * 2;
      var cy = (e.clientY / window.innerHeight - .5) * 2;
      conf.forEach(function (o) {
        o.el.__px(cx * o.d);
        o.el.__py(cy * o.d * .6);
      });
    });
  }

  /* ── 回到顶部 ──────────────────────────────────────────────────── */
  function totop() {
    var existed = qs('.totop');
    if (existed) {
      // 切页后 ScrollTrigger 被清空，这里只重建触发器
      ScrollTrigger.create({
        start: 'top -600',
        onToggle: function (self) { existed.classList.toggle('on', self.isActive); }
      });
      var fg0 = existed.querySelector('.tr-fg');
      if (fg0) {
        ScrollTrigger.create({
          start: 0, end: 'max',
          onUpdate: function (self) { fg0.style.strokeDashoffset = (125.6 * (1 - self.progress)).toFixed(1); }
        });
      }
      return;
    }
    var b = document.createElement('button');
    b.className = 'totop';
    b.type = 'button';
    b.setAttribute('aria-label', '回到顶部');
    b.innerHTML = '<svg viewBox="0 0 44 44" aria-hidden="true">' +
      '<circle class="tr-bg" cx="22" cy="22" r="20"></circle>' +
      '<circle class="tr-fg" cx="22" cy="22" r="20"></circle></svg><span>↑</span>';
    document.body.appendChild(b);
    b.addEventListener('click', function () {
      if (reduce) { window.scrollTo(0, 0); return; }
      gsap.to(window, { scrollTo: { y: 0, autoKill: true }, duration: .9, ease: 'power3.inOut' });
    });
    ScrollTrigger.create({
      start: 'top -600',
      onToggle: function (self) { b.classList.toggle('on', self.isActive); }
    });
    var fg = b.querySelector('.tr-fg');
    var CIRC = 125.6;
    ScrollTrigger.create({
      start: 0, end: 'max',
      onUpdate: function (self) {
        fg.style.strokeDashoffset = (CIRC * (1 - self.progress)).toFixed(1);
      }
    });
  }

  /* ── 滚动速度倾斜：快滑时标题轻微推倒 ─────────────────────────── */
  function velocitySkew(sel, max) {
    if (reduce || !window.ScrollTrigger) return;
    max = max || 2.2;
    qsa(sel).forEach(function (el) {
      if (el.__sk) return;
      el.__sk = 1;
      var to = gsap.quickTo(el, 'skewY', { duration: .45, ease: 'power2.out' });
      ScrollTrigger.create({
        trigger: el, start: 'top bottom', end: 'bottom top',
        onUpdate: function (self) {
          to(gsap.utils.clamp(-max, max, self.getVelocity() / -520));
        }
      });
    });
  }

  /* ── 右侧章节索引 ─────────────────────────────────────────────── */
  function rail(items) {
    if (!items || !items.length || !window.ScrollTrigger) return;
    var el = document.createElement('nav');
    el.className = 'rail';
    el.setAttribute('aria-label', '章节索引');
    el.innerHTML = items.map(function (it, i) {
      return '<a href="#' + it.id + '"><span>' + esc(it.t) + '</span><i>' + String(i).padStart(2, '0') + '</i><em></em></a>';
    }).join('');
    document.body.appendChild(el);
    var links = qsa('a', el);

    var navH = parseInt(getComputedStyle(document.documentElement).getPropertyValue('--nav-h'), 10) || 64;
    el.addEventListener('click', function (e) {
      var a = e.target.closest('a');
      if (!a) return;
      e.preventDefault();
      var t = qs(a.getAttribute('href'));
      if (!t) return;
      var y = t.getBoundingClientRect().top + window.scrollY - navH - 8;
      if (reduce) { window.scrollTo(0, y); return; }
      gsap.to(window, { scrollTo: { y: y, autoKill: true }, duration: .95, ease: 'power3.inOut' });
    });

    ScrollTrigger.create({
      start: 'top -160', end: 'max',
      onToggle: function (self) { el.classList.toggle('on', self.isActive); }
    });

    items.forEach(function (it, i) {
      var sec = qs('#' + it.id);
      if (!sec) return;
      ScrollTrigger.create({
        trigger: sec, start: 'top 42%', end: 'bottom 42%',
        onToggle: function (self) {
          if (!self.isActive) return;
          links.forEach(function (x) { x.classList.remove('on'); });
          links[i].classList.add('on');
        }
      });
    });
  }



  /* ── 字符乱码揭示：先随机跳动再定格 ─────────────────────────────── */
  function scramble(sel, delay) {
    if (reduce) return;
    var els = typeof sel === 'string' ? qsa(sel) : (sel.tagName ? [sel] : qsa(sel));
    els.forEach(function (el, idx) { scrambleOne(el, (delay || 0) + idx * 0.06); });
  }

  function scrambleOne(el, delay) {
    var final = el.textContent;
    var glyphs = 'ABCDEFGHJKLMNPQRSTUVWXYZ0123456789/#*—+';
    var o = { p: 0 };
    var run = function () {
      gsap.to(o, {
        p: 1, duration: 1.1, ease: 'none',
        onUpdate: function () {
          var cut = Math.floor(final.length * o.p);
          var tail = '';
          for (var i = cut; i < final.length; i++) {
            var c = final.charAt(i);
            tail += /\s/.test(c) ? c : glyphs.charAt(Math.floor(Math.random() * glyphs.length));
          }
          el.textContent = final.slice(0, cut) + tail;
        },
        onComplete: function () { el.textContent = final; }
      });
    };
    ScrollTrigger.create({
      trigger: el, start: 'top 90%', once: true,
      onEnter: function () { gsap.delayedCall(delay || 0, run); }
    });
  }

  /* ── 卡片内部视差：鼠标移动时图标/标题/正文以不同幅度偏移 ──────── */
  function cardParallax(sel) {
    if (!fine || reduce || lowPerf()) return;
    qsa(sel).forEach(function (card) {
      if (card.__cp) return;
      card.__cp = 1;
      var layers = qsa('.bi, h3, p', card);
      if (!layers.length) return;
      var tos = layers.map(function (el, i) {
        return {
          x: gsap.quickTo(el, 'x', { duration: .6, ease: 'power3.out' }),
          y: gsap.quickTo(el, 'y', { duration: .6, ease: 'power3.out' }),
          d: 8 - i * 3
        };
      });
      card.addEventListener('mousemove', function (e) {
        var r = card.getBoundingClientRect();
        var cx = (e.clientX - r.left) / r.width - .5;
        var cy = (e.clientY - r.top) / r.height - .5;
        tos.forEach(function (o) { o.x(cx * o.d * 2); o.y(cy * o.d * 1.2); });
      });
      card.addEventListener('mouseleave', function () {
        tos.forEach(function (o) { o.x(0); o.y(0); });
      });
    });
  }

  /* ── 大标题磁吸：整块随鼠标轻移 ─────────────────────────────────── */
  function magneticText(sel, amp) {
    if (!fine || reduce || lowPerf()) return;
    qsa(sel).forEach(function (el) {
      if (el.__mt) return;
      el.__mt = 1;
      var x = gsap.quickTo(el, 'x', { duration: 1, ease: 'power3.out' });
      var y = gsap.quickTo(el, 'y', { duration: 1, ease: 'power3.out' });
      var a = amp || 10;
      window.addEventListener('pointermove', function (e) {
        var r = el.getBoundingClientRect();
        if (r.bottom < -200 || r.top > innerHeight + 200) return;
        x((e.clientX / innerWidth - .5) * a);
        y((e.clientY / innerHeight - .5) * a * .6);
      }, { passive: true });
    });
  }


  /* ── 图标微浮动：让静态卡片也有呼吸 ─────────────────────────────── */
  function floatIcons(sel) {
    if (reduce) return;
    qsa(sel).forEach(function (el, i) {
      if (el.__fl) return;
      el.__fl = 1;
      gsap.to(el, {
        y: -5, duration: 2.4 + (i % 5) * .3,
        repeat: -1, yoyo: true, ease: 'sine.inOut',
        delay: (i % 7) * .18
      });
    });
  }

  /* ── 启动 ─────────────────────────────────────────────────────── */
  function boot() {
    // The server-rendered first screen is already visible in its final layout.
    // Never put an opaque startup veil over content after it has been painted.
    function finishStartup() {
      var veil = qs('.veil');
      if (veil) veil.style.display = 'none';
      document.documentElement.classList.remove('k-hold');
    }
    finishStartup();

    buildNav();
    paintThemeBtn();
    buildFoot();
    buildCursor();
    bindLinks();
    bindLikes();
    bindComments();
    bindAuth();

    // 点「下载安装包」后，过一会儿把感谢信划出来
    document.addEventListener('click', function (e) {
      var a = e.target.closest && e.target.closest('a[download]');
      if (!a) return;
      setTimeout(function () { openNote('sticky'); }, 700);
    });

    var run = renderPage(PAGE);
    run.then(function () {
      finishStartup();
      window.__Q3_READY__ = true;
      document.dispatchEvent(new Event('q3:ready'));
      if (window.ScrollTrigger) ScrollTrigger.refresh();
    }).catch(function (err) {
      console.error(err);
      var v = qs('#view');
      if (v) v.innerHTML = '<div class="shell" style="padding:120px 0"><p class="mono" style="color:var(--coral)">BOOT ERROR</p><p style="margin-top:12px">' + esc(err && err.message) + '</p></div>';
      // Error recovery must also work without another GSAP veil animation.
      finishStartup();
    });
  }

  var Q3 = {
    BASE: BASE, PAGE: PAGE, FILE: FILE, GROUP: GROUP,
    listen: listen, onDispose: onDispose, epoch: function () { return pageEpoch; }, isCurrent: function (epoch) { return epoch === pageEpoch; },
    qs: qs, qsa: qsa, esc: esc, fmt: fmt, compact: compact, dt: dt, ago: ago, attr: attr,
    load: load, fetchJSON: fetchJSON, toast: toast, go: go, renderPage: renderPage, keyFromUrl: keyFromUrl,
    reveal: reveal, revealAll: revealAll,
    count: count, magnetics: magnetics, splitLines: splitLines, openQR: openQR, reduce: reduce,
    bubbles: bubbles, tape: tape, tilt: tilt, parallax: parallax, totop: totop,
    velocitySkew: velocitySkew, rail: rail, scramble: scramble,
    cardParallax: cardParallax, magneticText: magneticText, floatIcons: floatIcons,
    setTheme: setTheme, openSponsor: openSponsor, openNote: openNote, closeNote: closeNote,
    scheduleNoteClose: scheduleNoteClose, cancelNoteClose: cancelNoteClose,
    openMusic: openMusic, closeMusic: closeMusic,
    me: function () { return AUTH_ME; },
    token: authToken, authHeader: authHeader, openAuth: openAuth, refreshMe: refreshMe,
    rememberReplies: rememberReplies,
  };
  /* ── 雷霆语录评论区（2026-10-19，无人机验证）────────────────────
     接口：POST /qq-agent/api/reply  {target:'holyshits', id, nickname, text}
     后端已去掉验证码校验，改由「同 IP 对同一条 20 秒冷却」防刷。 */
  var _CMT = { data: {} };

  function cmtKey(id) { return 'qqa-cmts-' + id; }
  function cmtList(id) {
    try { return JSON.parse(localStorage.getItem(cmtKey(id)) || '[]') || []; } catch (e) { return []; }
  }
  function cmtSave(id, arr) {
    try { localStorage.setItem(cmtKey(id), JSON.stringify(arr.slice(-100))); } catch (e) {}
  }
  function cmtNick() {
    try { return localStorage.getItem('qqa-nick') || ''; } catch (e) { return ''; }
  }

  // 服务端已有评论（replies）要和本地新发的合并显示，否则旧评论「消失」。
  // 列表接口已经带 replies，pages.js 渲染卡片时通过 rememberReplies() 灌进来。
  function rememberReplies(id, replies) {
    if (id && replies && replies.length) _CMT.data[id] = replies;
  }

  function renderCmtBox(host, id) {
    var seen = {}, merged = [];
    // 先服务端（灌进来的），再本地新发的，按时间去重
    ((_CMT.data[id] || []).concat(cmtList(id))).forEach(function (r) {
      if (!r || !r.at) return;
      var duplicate = merged.some(function (prior) {
        if (r.id && prior.id) return r.id === prior.id;
        return r.nickname === prior.nickname && r.text === prior.text && Math.abs(r.at-prior.at) < 5000;
      });
      if (!duplicate) merged.push(r);
    });
    merged.sort(function (a, b) { return a.at - b.at; });
    _CMT.data[id] = merged;
    host.innerHTML =
      (merged.length ? merged.map(function (r) {
        return '<div class="cmt-row"><b>' + esc(r.nickname || '匿名') + '</b><span>' + esc(r.text || '') + '</span></div>';
      }).join('') : '<div class="cmt-empty">还没有评论，来说第一句</div>') +
      '<div class="cmt-form">' +
        '<input class="cmt-nick" maxlength="32" placeholder="你的昵称" value="' + esc(cmtNick()) + '" />' +
        '<input class="cmt-text" maxlength="500" placeholder="说点什么…" />' +
        '<button class="cmt-send" type="button" data-send="' + esc(id) + '">发送</button>' +
      '</div>';
  }

  function bindComments() {
    document.addEventListener('click', function (e) {
      var tg = e.target.closest && e.target.closest('.cmt-toggle');
      if (tg) {
        var id = tg.dataset.cmt;
        var box = document.getElementById('cmt-' + id);
        if (!box) return;
        if (!box.hidden) { box.hidden = true; tg.classList.remove('on'); return; }
        box.hidden = false; tg.classList.add('on');
        renderCmtBox(box, id);
        return;
      }
      var sb = e.target.closest && e.target.closest('[data-send]');
      if (!sb) return;
      var sid = sb.dataset.send;
      var bx = document.getElementById('cmt-' + sid);
      if (!bx) return;
      var nick = (bx.querySelector('.cmt-nick').value || '').trim();
      var txt = (bx.querySelector('.cmt-text').value || '').trim();
      if (!nick) { toast('先填个昵称'); return; }
      if (!txt) { toast('评论不能为空'); return; }
      sb.disabled = true; sb.textContent = '发送中…';
      fetch('/qq-agent/api/reply', {
        method: 'POST', headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ target: 'holyshits', id: sid, nickname: nick, text: txt })
      }).then(function (r) {
        var ct = r.headers.get('content-type') || '';
        if (!r.ok || ct.indexOf('json') === -1) throw new Error('HTTP ' + r.status);
        return r.json();
      }).then(function (d) {
        if (!d || d.ok === false) throw new Error((d && d.error) || '发送失败');
        try { localStorage.setItem('qqa-nick', nick); } catch (err) {}
        var arr = cmtList(sid);
        if (d.reply) arr.push(d.reply);
        cmtSave(sid, arr);
        bx.querySelector('.cmt-text').value = '';
        renderCmtBox(bx, sid);
        toast('评论已发布');
      }).catch(function (err) {
        toast('发送失败：' + ((err && err.message) || err));
      }).then(function () { sb.disabled = false; sb.textContent = '发送'; });
    });

    document.addEventListener('keydown', function (e) {
      if (e.key !== 'Enter' || !e.target.classList || !e.target.classList.contains('cmt-text')) return;
      var bx = e.target.closest('.cmt-box');
      var send = bx && bx.querySelector('[data-send]');
      if (send) send.click();
    });
  }

  /* ══ 账号系统（2026-10-19 恢复并全站贯彻）═════════════════════
     接口沿用旧版（后端未变，账号数据一直在）：
       POST /api/community/auth/register  {loginId, displayName, password} -> {token, account}
       POST /api/community/auth/login     {loginId, password}                 -> {token, account}
       GET  /api/community/auth/whoami     (X-Account-Token 头)              -> {account}
     token 存 localStorage['qqa-market-token']，与旧版 u/ 页共用同一个 key。
     ══════════════════════════════════════════════════════════════ */
  var AUTH_API = '/api/community';
  var AUTH_KEY = 'qqa-market-token';
  var AUTH_MODE = 'login';
  var AUTH_ME = null;

  function authToken() {
    try { return localStorage.getItem(AUTH_KEY) || ''; } catch (e) { return ''; }
  }

  function setAuthBar() {
    var box = qs('#navUser');
    if (!box) return;
    if (AUTH_ME) {
      var nm = AUTH_ME.displayName || AUTH_ME.username || AUTH_ME.loginId || '我';
      var uid = AUTH_ME.id || '';
      box.innerHTML =
        '<a class="nav-ubtn nav-ubtn-me" href="' + BASE + 'u/' + encodeURIComponent(uid) + '" title="我的主页">' +
          '<span class="nav-ava">' + esc(String(nm).slice(0, 1).toUpperCase()) + '</span>' +
          '<span class="nav-uname">' + esc(nm) + '</span>' +
        '</a>' +
        '<button class="nav-ubtn nav-uout" id="navLogout" type="button" title="退出登录">登出</button>';
      var lo = qs('#navLogout');
      if (lo) lo.addEventListener('click', function () {
        var token = authToken();
        lo.disabled = true;
        fetch(AUTH_API + '/auth/logout', { method: 'POST', headers: { 'X-Account-Token': token } })
          .then(function (r) { if (!r.ok) throw new Error('撤销未确认'); return r.json(); })
          .then(function (d) { if (!d.ok) throw new Error('撤销未确认'); toast('已退出登录'); })
          .catch(function () { toast('本机已退出；服务器凭据撤销未确认，请检查网络'); })
          .then(function () {
            try { localStorage.removeItem(AUTH_KEY); } catch (e) {}
            AUTH_ME = null;
            setAuthBar();
            document.dispatchEvent(new Event('q3:auth'));
          });
      });
    } else {
      box.innerHTML = '<button class="nav-ubtn nav-ulog" id="navLogin" type="button">登录 / 注册</button>';
      var li = qs('#navLogin');
      if (li) li.addEventListener('click', function () { openAuth('login'); });
    }
  }

  function openAuth(mode) {
    AUTH_MODE = mode || 'login';
    var old = qs('#authModal');
    if (old) old.remove();
    var ov = document.createElement('div');
    ov.className = 'modal auth-modal';
    ov.id = 'authModal';
    ov.innerHTML =
      '<div class="modal-box auth-box">' +
        '<button class="modal-x" type="button" aria-label="关闭">×</button>' +
        '<div class="auth-tabs">' +
          '<button class="auth-tab' + (AUTH_MODE === 'login' ? ' on' : '') + '" data-mode="login" type="button">登录</button>' +
          '<button class="auth-tab' + (AUTH_MODE === 'register' ? ' on' : '') + '" data-mode="register" type="button">注册</button>' +
        '</div>' +
        '<label class="auth-f"><span>登录 ID</span>' +
          '<input id="amLoginId" maxlength="32" placeholder="邮箱或用户名" autocomplete="username" /></label>' +
        '<label class="auth-f" id="amDnWrap"><span>展示用户名</span>' +
          '<input id="amDisplayName" maxlength="32" placeholder="别人看到的名字" /></label>' +
        '<label class="auth-f"><span>密码</span>' +
          '<input id="amPassword" type="password" maxlength="64" autocomplete="current-password" /></label>' +
        '<label class="auth-f" id="amPw2Wrap"><span>确认密码</span>' +
          '<input id="amPassword2" type="password" maxlength="64" autocomplete="new-password" /></label>' +
        '<div class="auth-err" id="amErr"></div>' +
        '<button class="auth-go" id="amGo" type="button">确认登录</button>' +
        '<p class="auth-tip">登录后可以发布插件 / Skill / 人设，并在全站看到「我发布的」。</p>' +
      '</div>';
    document.body.appendChild(ov);

    var dn = qs('#amDnWrap'), pw2 = qs('#amPw2Wrap'), go = qs('#amGo');
    var setMode = function (m) {
      AUTH_MODE = m;
      dn.style.display = (m === 'register') ? '' : 'none';
      pw2.style.display = (m === 'register') ? '' : 'none';
      go.textContent = (m === 'login') ? '确认登录' : '确认注册';
      qsa('.auth-tab', ov).forEach(function (t) { t.classList.toggle('on', t.dataset.mode === m); });
    };
    setMode(AUTH_MODE);

    qsa('.auth-tab', ov).forEach(function (t) {
      t.addEventListener('click', function () { setMode(t.dataset.mode); });
    });
    ov.querySelector('.modal-x').addEventListener('click', function () { ov.remove(); });
    ov.addEventListener('click', function (e) { if (e.target === ov) ov.remove(); });

    var submit = function () {
      var loginId = qs('#amLoginId').value.trim();
      var pw = qs('#amPassword').value;
      var dn2 = qs('#amDisplayName').value.trim();
      var pw2v = qs('#amPassword2').value;
      var err = qs('#amErr');
      err.textContent = '';
      if (!loginId || !pw) { err.textContent = '登录 ID 和密码都要填'; return; }
      if (AUTH_MODE === 'register') {
        if (!dn2) { err.textContent = '展示用户名不能为空'; return; }
        if (pw !== pw2v) { err.textContent = '两次输入的密码不一致'; return; }
      }
      go.disabled = true; go.textContent = '处理中…';
      var body = (AUTH_MODE === 'login') ? { loginId: loginId, password: pw }
                                       : { loginId: loginId, displayName: dn2, password: pw };
      fetch(AUTH_API + (AUTH_MODE === 'login' ? '/auth/login' : '/auth/register'), {
        method: 'POST', headers: { 'content-type': 'application/json' },
        body: JSON.stringify(body)
      }).then(function (r) { return r.json(); })
        .then(function (d) {
          if (!d || d.ok === false) throw new Error((d && d.error) || '操作失败');
          try { localStorage.setItem(AUTH_KEY, d.token); } catch (e) {}
          AUTH_ME = d.account;
          ov.remove();
          setAuthBar();
          document.dispatchEvent(new Event('q3:auth'));
          toast((AUTH_MODE === 'login' ? '欢迎回来，' : '注册成功，') +
                (d.account.displayName || d.account.username || ''));
        })
        .catch(function (e) { err.textContent = (e && e.message) || '失败'; })
        .then(function () { go.disabled = false; go.textContent = (AUTH_MODE === 'login' ? '确认登录' : '确认注册'); });
    };
    go.addEventListener('click', submit);
    qs('#amPassword').addEventListener('keydown', function (e) { if (e.key === 'Enter') submit(); });
    qs('#amPassword2').addEventListener('keydown', function (e) { if (e.key === 'Enter') submit(); });
    qs('#amLoginId').addEventListener('keydown', function (e) { if (e.key === 'Enter') submit(); });

    gsap.fromTo(ov.querySelector('.auth-box'), { y: 18, opacity: 0, scale: .97 },
      { y: 0, opacity: 1, scale: 1, duration: .34, ease: 'power3.out' });
    setTimeout(function () { var input = qs('#amLoginId'); if (input) input.focus(); }, 120);
  }

  function refreshMe() {
    var t = authToken();
    if (!t) { AUTH_ME = null; setAuthBar(); return Promise.resolve(null); }
    return fetchJSON(AUTH_API + '/auth/whoami', { headers: { 'X-Account-Token': t }, cache: 'no-cache' }, 6000)
      .then(function (d) {
        if (d && d.ok) AUTH_ME = d.account;
        else { AUTH_ME = null; try { localStorage.removeItem(AUTH_KEY); } catch (e) {} }
      })
      .catch(function () { AUTH_ME = null; })
      .then(function () { setAuthBar(); document.dispatchEvent(new Event('q3:auth')); return AUTH_ME; });
  }

  /* 给各页面用：Q3.me() 取当前账号，Q3.authHeader() 生成带 token 的请求头 */
  function authHeader(extra) {
    var h = extra || {};
    var t = authToken();
    if (t) h['X-Account-Token'] = t;
    return h;
  }

  function bindAuth() {
    setAuthBar();
    var ready = refreshMe();
    document.addEventListener('q3:auth', function () {
      if (PAGE === 'profile') renderPage('profile');
    });
    // 切页后如果顶栏被重建，重新挂一次
    document.addEventListener('q3:page', function () { setAuthBar(); });
    return ready;
  }

  Object.defineProperty(Q3, 'SNAP', { get: snapshot });
  window.Q3 = Q3;

  // 页面模块通过 Q3.page(fn) 注册渲染函数
  Q3._pending = null;
  Q3.page = function (fn) { Q3._pending = fn; window.__Q3_PAGE__ = fn; };

  // 浏览器前进/后退：同文档重渲染
  window.addEventListener('popstate', function () {
    stopPageTransition();
    stopThemeTransition();
    if (!window.__Q3_PAGES__) return;
    var k = keyFromUrl(location.href);
    if (k) { setNavActive(k); renderPage(k); }
  });

  // 页面模块注册后立即渲染；网络与字体就绪只负责后续增强。
  var booted = false;
  function start() {
    if (booted || !window.__Q3_PAGES__ || !qs('#view')) return;
    booted = true;
    boot();
    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(function () {
        if (window.ScrollTrigger) ScrollTrigger.refresh();
      }).catch(function () {});
    }
  }
  Q3.start = start;
  document.addEventListener('DOMContentLoaded', start, { once: true });
  if (document.readyState !== 'loading') start();

  // 保险：3 秒后仍未 boot 完就撤掉遮幕
  setTimeout(function () {
    var v = qs('.veil');
    if (v && v.style.display !== 'none' && document.documentElement.classList.contains('k-hold')) {
      v.style.display = 'none';
      document.documentElement.classList.remove('k-hold');
    }
  }, 3000);
})();
