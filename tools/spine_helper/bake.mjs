/**
 * Spine 动态立绘烘焙器（spine-core 4.3）。
 *
 * 把 Spine 骨骼动画循环烘焙成二进制帧缓存（.spbk），供屏保端用 OpenGL 绘制。
 * UV / 索引 / 顶点色等静态数据全局去重，每帧只存顶点坐标，体积小很多。
 *
 * 支持多层（如 catalog 里的 B=场景层 + T=上层）：多个 skel 依次作为命令序列拼接，
 * 第一层为主层（决定时长基准），后续层按各自动画循环独立推进。
 *
 * 用法:
 *   node bake.mjs <skel1> [skel2 ...] <out.spbk> [--fps 30] [--anim normal] [--seconds 0] [--max-frames 900]
 */
import fs from 'fs';
import path from 'path';
import {
  SkeletonBinary, TextureAtlas, AtlasAttachmentLoader, Skeleton,
  AnimationState, AnimationStateData, SkeletonRendererCore,
} from '@esotericsoftware/spine-core';

function pngSize(file) {
  const fd = fs.openSync(file, 'r');
  const buf = Buffer.alloc(24);
  fs.readSync(fd, buf, 0, 24, 0);
  fs.closeSync(fd);
  return { width: buf.readUInt32BE(16), height: buf.readUInt32BE(20) };
}

/** atlas 头部的 scale 字段：导出时骨架整体缩放比（如 0.5 = 骨骼坐标和贴图都减半导出）。
 *  spine-core 运行时不读这个字段，加载时必须用 SkeletonBinary.scale = 1/scale 补偿，
 *  否则该层世界尺寸比其他层小（多层立绘场景 B 层常为 0.5，角色 T 层为 1，不补偿人物就大 2 倍）。 */
function atlasScale(atlasPath) {
  try {
    const head = fs.readFileSync(atlasPath, 'utf8').slice(0, 4000);
    const m = head.match(/^scale:\s*([\d.]+)/m);
    return m ? parseFloat(m[1]) : 1;
  } catch {
    return 1;
  }
}

function parseArgs(argv) {
  const o = { fps: 30, anim: '', seconds: 0, maxFrames: 900 };
  const pos = [];
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--fps') o.fps = parseInt(argv[++i], 10);
    else if (a === '--anim') o.anim = argv[++i];
    else if (a === '--seconds') o.seconds = parseFloat(argv[++i]);
    else if (a === '--max-frames') o.maxFrames = parseInt(argv[++i], 10);
    else pos.push(a);
  }
  // 最后一个位置参数是输出，其余是 skel（1..N 层）
  o.skels = pos.slice(0, -1);
  o.out = pos[pos.length - 1];
  return o;
}

function pickAnimation(data, want) {
  const names = data.animations.map((a) => a.name);
  if (want && names.includes(want)) return want;
  const byName = (re) => names.find((n) => re.test(n));
  const candidates = [byName(/^normal$/i), byName(/idle|wait|loop|stand/i)];
  for (const c of candidates) if (c) return c;
  const withDur = data.animations.filter((a) => a.duration > 0.05);
  return (withDur[0] || data.animations[0]).name;
}

function loadLayer(skelPath, pages, pageIndex, opt) {
  const dir = path.dirname(skelPath);
  const atlasPath = path.join(dir, path.basename(skelPath).replace(/\.skel$/, '.atlas'));
  const atlas = new TextureAtlas(fs.readFileSync(atlasPath, 'utf8'));
  atlas.setTextures({
    get: (name) => {
      const { width, height } = pngSize(path.join(dir, name));
      const tex = { name, width, height, setFilters() {}, setWraps() {}, dispose() {} };
      if (!pageIndex.has(name)) {
        pageIndex.set(name, pages.length);
        pages.push({ name, width, height });
      }
      return tex;
    },
  }, '');

  const as = atlasScale(atlasPath);
  const bin = new SkeletonBinary(new AtlasAttachmentLoader(atlas));
  if (as !== 1) bin.scale = 1 / as; // 补偿 atlas 导出缩放，恢复骨架原始坐标系
  const data = bin.readSkeletonData(new Uint8Array(fs.readFileSync(skelPath)));
  const skeleton = new Skeleton(data);  if (data.defaultSkin) skeleton.setSkin(data.defaultSkin);
  const state = new AnimationState(new AnimationStateData(data));
  const animName = pickAnimation(data, opt.anim);
  state.setAnimation(0, animName, true);
  const anim = data.findAnimation(animName);
  const duration = opt.seconds > 0 ? opt.seconds : Math.max(0.5, anim ? anim.duration : 2);
  return { data, skeleton, state, animName, duration, loadScale: bin.scale };
}

function main() {
  const opt = parseArgs(process.argv.slice(2));
  if (!opt.skels.length || !opt.out) {
    console.error('usage: node bake.mjs <skel1> [skel2 ...] <out.spbk> [--fps N] [--anim name]');
    process.exit(2);
  }

  const pages = [];
  const pageIndex = new Map();
  const layers = opt.skels.map((p) => loadLayer(p, pages, pageIndex, opt));
  const mainLayer = layers[0];
  const renderer = new SkeletonRendererCore();

  // ---- 主层时长为基准，逐帧渲染；每帧命令 = 各层命令依次拼接（先层先画）
  const staticMap = new Map();
  const statics = [];
  const frameData = [];
  const dt = 1 / opt.fps;
  const frames = Math.min(opt.maxFrames,
    Math.max(1, Math.round(mainLayer.duration * opt.fps)));

  for (let f = 0; f < frames; f++) {
    const frame = [];
    for (const layer of layers) {
      layer.state.update(dt);
      layer.state.apply(layer.skeleton);
      layer.skeleton.updateWorldTransform();
      const root = renderer.render(layer.skeleton, false, undefined, 2, 0);

      let c = root;
      while (c) {
        const nv = c.numVertices;
        const ni = c.numIndices;
        const page = pageIndex.get(c.texture?.name) ?? 0;
        const blend = c.blendMode ?? 0;
        // 注意：命令里的数组是对象池里的大数组视图，必须按实际数量拷贝出来
        const uvsF = new Float32Array(nv * 2);
        uvsF.set(c.uvs.subarray(0, nv * 2));
        const colsF = new Uint32Array(nv);
        colsF.set(c.colors.subarray(0, nv));
        const idxF = new Uint32Array(ni);
        idxF.set(c.indices.subarray(0, ni));
        const uvs = Buffer.from(uvsF.buffer);
        const cols = Buffer.from(colsF.buffer);
        const idx = Buffer.from(idxF.buffer);
        const key = `${page}|${blend}|${uvs.toString('base64')}|${cols.toString('base64')}|${idx.toString('base64')}`;
        let sid = staticMap.get(key);
        if (sid === undefined) {
          sid = statics.length;
          staticMap.set(key, sid);
          statics.push({ page, blend, nv, ni, uvs, cols, idx });
        }
        const pos = Buffer.alloc(nv * 8);
        for (let i = 0; i < nv * 2; i++) pos.writeFloatLE(c.positions[i], i * 4);
        frame.push({ sid, pos });
        c = c.next;
      }
    }
    frameData.push(frame);
  }

  // ---- 写文件（格式与单层版完全一致）
  const chunks = [];
  const push = (b) => chunks.push(b);
  const u32 = (v) => { const b = Buffer.alloc(4); b.writeUInt32LE(v >>> 0, 0); push(b); };
  const f32 = (v) => { const b = Buffer.alloc(4); b.writeFloatLE(v, 0); push(b); };
  const str = (s) => { const b = Buffer.from(s, 'utf8'); u32(b.length); push(b); };

  push(Buffer.from('SPBK', 'ascii'));
  u32(2);
  u32(opt.fps);
  u32(frames);
  const ls = mainLayer.loadScale || 1;
  f32(mainLayer.data.x * ls); f32(mainLayer.data.y * ls);
  f32(mainLayer.data.width * ls); f32(mainLayer.data.height * ls);
  u32(pages.length);
  for (const p of pages) { str(p.name); u32(p.width); u32(p.height); }
  u32(statics.length);
  for (const s of statics) {
    u32(s.page); u32(s.blend); u32(s.nv); u32(s.ni);
    push(s.uvs); push(s.cols); push(s.idx);
  }
  for (const frame of frameData) {
    u32(frame.length);
    for (const cmd of frame) { u32(cmd.sid); push(cmd.pos); }
  }

  const buf = Buffer.concat(chunks);
  fs.mkdirSync(path.dirname(path.resolve(opt.out)), { recursive: true });
  fs.writeFileSync(opt.out, buf);
  console.log(JSON.stringify({
    out: opt.out,
    anim: layers.map((l) => l.animName),
    animations: layers.map((l) => l.data.animations.map((a) => a.name)),
    layers: layers.length,
    fps: opt.fps, frames, pages: pages.map((p) => p.name),
    statics: statics.length, bytes: buf.length,
    bounds: [mainLayer.data.x * ls, mainLayer.data.y * ls,
             mainLayer.data.width * ls, mainLayer.data.height * ls],
  }));
}

main();
