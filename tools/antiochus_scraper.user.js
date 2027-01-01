// ==UserScript==
// @name         Antiochus 碧蓝航线素材抓取器
// @namespace    blhx-screensaver
// @version      3.3
// @description  在 antiochus.dev 角色页把当前换装的素材（立绘/Live2D/动态立绘/缩略图）通过浏览器下载到「下载」文件夹。文件名以 __blhx__ 前缀编码目标路径，抓完导入数据目录即可。
// @match        https://antiochus.dev/*
// @connect      antiochus.dev
// @run-at       document-idle
// ==/UserScript==

(function () {
  'use strict';

  const BASE = 'https://antiochus.dev';
  const NAME_PREFIX = '__blhx__';
  const DELAY_MS = 2000;          // 每个资源之间的间隔（防风控，勿调小）

  // ---------------------------------------------------------------- 工具
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  // @grant none 模式：以下 fetch 全部运行在页面上下文，
  // Sec-Fetch-Site: same-origin / Referer / Cookie 由浏览器自动带上——与站点自身 JS 无法区分。
  async function pageFetch(url, init) {
    const r = await fetch(url, { credentials: 'include', ...init });
    if (!r.ok) throw new Error('HTTP ' + r.status + ' ' + url);
    return new Uint8Array(await r.arrayBuffer());
  }

  function saveFile(dest, u8) {
    // 经浏览器下载（Blob + a[download]）：纯浏览器内部操作，无网络请求、无 PNA/CORS 拦截面
    const fname = NAME_PREFIX + dest.replace(/\//g, '@@');
    const blob = new Blob([u8], { type: 'application/octet-stream' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = fname;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1500);
  }

  // ---------------------------------------------------------------- 任务清单
  function buildTasks(cat, shipId, skinId) {
    const tasks = [];
    const ship = (cat.ships || []).find((s) => String(s.id) === String(shipId));
    if (!ship) throw new Error('catalog 里没有舰船 ' + shipId);
    const skey = ship.key || (ship.thumb ? ship.thumb.split('/').pop().replace(/\.\w+$/, '') : shipId);
    let skin = (ship.skins || []).find((s) => String(s.id) === String(skinId));
    if (!skin && skinId) skin = (ship.skins || [])[0];
    if (!skin) throw new Error('catalog 里没有换装 ' + skinId);
    const sid = skin.id;
    // 新版 schema：资源直接挂在 skin 上；旧版在 skin.assets 里——两者都兼容
    const a = skin.assets || skin;

    if (skin.thumb) {
      tasks.push({ url: BASE + '/' + skin.thumb.replace(/^\//, ''),
                   dest: `thumb/${skey}/${sid}.webp`, label: '缩略图' });
    }
    for (const it of a.painting || []) {
      if (!it.path && !it.file) continue;
      const path = it.path || it.file.replace(/^(painting|spine)\//, 'painting/');
      const fname = path.split('/').pop();
      tasks.push({ url: BASE + '/f/' + it.rev + '/' + path.split('/').map(encodeURIComponent).join('/'),
                   dest: `painting/${skey}/${sid}/${fname}`, label: '立绘 ' + (it.label || it.key) });
    }
    for (const it of a.live2d || []) {
      if (!it.model) continue;
      const base = it.model.split('/').slice(0, -1).join('/');
      tasks.push({ url: BASE + '/f/' + it.rev + '/' + it.model.split('/').map(encodeURIComponent).join('/'),
                   dest: `live2d/${skey}/${sid}/${it.key}/${it.model.split('/').pop()}`,
                   label: 'Live2D 入口 ' + (it.label || it.key) });
      void base;
    }
    for (const it of a.spine || []) {
      if (!it.rev || !(it.base || it.dir)) continue;
      const base = (it.base || it.dir).replace(/\/$/, '');
      const destDir = `spine/${skey}/${sid}/${it.key}`;
      const names = [];
      for (const st of it.sets || []) {
        for (const layer of st.layers || []) {
          for (const fn of [layer.skel, layer.atlas, ...(layer.pages || [])]) {
            if (fn && !names.includes(fn)) names.push(fn);
          }
        }
      }
      for (const fn of names) {
        // 注意：只编码每个路径段，不能把整段目录一起 encode（斜杠会被写成 %2F）
        tasks.push({
          url: BASE + '/f/' + it.rev + '/' + [...base.split('/'), fn]
            .map(encodeURIComponent).join('/'),
          dest: `${destDir}/${fn}`,
          label: '动态立绘 ' + (it.label || it.key) + '/' + fn,
        });
      }
    }
    return { tasks, ship, skin, skey, sid };
  }

  // ---------------------------------------------------------------- AZCB 解包
  function tryUnpackAzcb(buf, destDir) {
    if (buf.length < 12 || buf[0] !== 0x41 || buf[1] !== 0x5a ||
        buf[2] !== 0x43 || buf[3] !== 0x42) return null;      // "AZCB"
    const dv = new DataView(buf.buffer, buf.byteOffset, buf.byteLength);
    const mlen = dv.getUint32(4);
    const man = JSON.parse(new TextDecoder().decode(new Uint8Array(buf.buffer, buf.byteOffset + 8, mlen)));
    let off = 8 + mlen;
    const files = [];
    for (const e of man.entries || []) {
      files.push({ name: e.name, u8: new Uint8Array(buf.buffer, buf.byteOffset + off, e.size) });
      off += e.size;
    }
    return files.map((f) => ({ dest: destDir.replace(/\/$/, '') + '/' + f.name, u8: f.u8,
                               label: 'AZCB 内 ' + f.name }));
  }

  // ---------------------------------------------------------------- 主流程
  function parseLocation() {
    // 兼容 /ship/<id>/<skin> 及其后缀斜杠、query、hash、带连字符的 id
    const m = location.pathname.match(/\/ship\/([^/?#]+)\/([^/?#]+)/);
    if (!m) return null;
    try {
      return { shipId: decodeURIComponent(m[1]),
               skinId: decodeURIComponent(m[2].replace(/\/+$/, '')) };
    } catch (_) {
      return { shipId: m[1], skinId: m[2].replace(/\/+$/, '') };
    }
  }

  async function fetchCatalog() {
    try {
      return JSON.parse(new TextDecoder().decode(
        await pageFetch(BASE + '/catalog.json', { cache: 'force-cache' })));
    } catch (_) {
      return JSON.parse(new TextDecoder().decode(
        await pageFetch(BASE + '/catalog.json')));
    }
  }

  async function runGrab(log, shipId, skinId) {
    if (!shipId || !skinId) {
      throw new Error('无法确定角色/换装：请在面板中填写舰船 ID 与换装 ID，或打开 /ship/<id>/<skin> 页面（当前路径 ' + location.pathname + '）');
    }
    log(`舰船 ${shipId} / 换装 ${skinId}`);

    log('获取清单（catalog.json，页面缓存优先）…');
    const cat = await fetchCatalog();
    const { tasks, skin } = buildTasks(cat, shipId, skinId);
    if (!tasks.length) throw new Error('该换装没有可抓的资源');
    log(`共 ${tasks.length} 个资源，开始抓取（每个间隔 ${DELAY_MS}ms）…`);

    let saved = 0, skip = 0;
    for (let i = 0; i < tasks.length; i++) {
      const t = tasks[i];
      log(`[${i + 1}/${tasks.length}] ${t.label} …`);
      let u8;
      try {
        // 页面上下文 fetch，优先命中浏览器内存/磁盘缓存（上次页面加载过的资源直接返回）
        u8 = await pageFetch(t.url, { cache: 'force-cache' });
      } catch (e) {
        // force-cache 失败（如 no-store 资源）→ 正常请求一次（依然与站点自身请求无异）
        u8 = await pageFetch(t.url);
      }
      let files;
      try {
        files = tryUnpackAzcb(u8, t.dest.replace(/\/[^/]+$/, '')) ||
                [{ dest: t.dest, u8, label: t.label }];
      } catch (e) {
        log(`  ✗ AZCB 解包失败 ${t.dest}: ${e.message}`); skip++; continue;
      }
      for (const f of files) {
        await saveFile(f.dest, f.u8);
        log(`  ✓ ${f.dest}（${f.u8.length} B）`);
        saved++;
      }
      await sleep(DELAY_MS);
    }
    log(`完成：已触发 ${saved} 个文件下载（浏览器下载文件夹），跳过 ${skip} 个。\n把下载文件夹路径告诉助手，我来整理进数据目录。`);
    return { saved, skip };
  }

  // ---------------------------------------------------------------- UI
  function panel() {
    if (document.getElementById('blhx-grab-panel')) return;
    const box = document.createElement('div');
    box.id = 'blhx-grab-panel';
    box.style.cssText = [
      'position:fixed', 'right:16px', 'bottom:16px', 'z-index:2147483647',
      'background:#ffffff', 'border:1px solid #d5dae2', 'border-radius:10px',
      'padding:12px', 'font-family:Microsoft YaHei UI,sans-serif', 'font-size:13px',
      'color:#2b3240', 'box-shadow:0 4px 18px rgba(0,0,0,.15)', 'width:340px',
    ].join(';');
    box.innerHTML = `
      <div style="font-weight:600;margin-bottom:8px;">碧蓝航线素材抓取器</div>
      <button id="blhx-grab-btn" style="background:#2f6bff;color:#fff;border:none;border-radius:6px;
        padding:7px 18px;cursor:pointer;font-size:13px;">抓取本页素材 → 浏览器下载</button>
      <button id="blhx-grab-hide" style="background:#f0f2f5;border:1px solid #d5dae2;border-radius:6px;
        padding:7px 10px;cursor:pointer;margin-left:6px;">隐藏</button>
      <div id="blhx-grab-log" style="margin-top:8px;max-height:220px;overflow-y:auto;
        font-family:Consolas,monospace;font-size:11px;color:#5a6472;white-space:pre-wrap;"></div>`;
    document.body.appendChild(box);
    document.getElementById('blhx-grab-hide').onclick = () => { box.style.display = 'none'; };
    const logEl = document.getElementById('blhx-grab-log');
    const log = (t) => {
      logEl.textContent += t + '\n';
      logEl.scrollTop = logEl.scrollHeight;
    };
    document.getElementById('blhx-grab-btn').onclick = async () => {
      const btn = document.getElementById('blhx-grab-btn');
      btn.disabled = true;
      try {
        const p = parseLocation();
        if (!p) {
          throw new Error('当前不是角色换装页：请打开形如 /ship/19904/qiershazhi_3 的页面后点抓取（当前路径 ' + location.pathname + '）');
        }
        log('开始抓取本页（页面上下文，无需本地服务）…');
        await runGrab(log, p.shipId, p.skinId);
      } catch (e) {
        log('✗ ' + e.message);
      } finally {
        btn.disabled = false;
      }
    };
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', panel);
  } else {
    panel();
  }
})();
