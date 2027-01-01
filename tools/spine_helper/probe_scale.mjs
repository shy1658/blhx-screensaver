/**
 * 双层 Spine 几何探针：dump B/T 两层的 setup 尺寸与顶点包围盒，诊断相对比例。
 * 用法: node probe_scale.mjs <skelB> <skelT>
 */
import fs from 'fs';
import path from 'path';
import {
  SkeletonBinary, TextureAtlas, AtlasAttachmentLoader,
  Skeleton, AnimationState, AnimationStateData, SkeletonRendererCore,
} from '@esotericsoftware/spine-core';

function loadLayer(skelPath, opt) {
  const dir = path.dirname(skelPath);
  const atlasPath = path.join(dir, path.basename(skelPath).replace(/\.skel$/, '.atlas'));
  const atlas = new TextureAtlas(fs.readFileSync(atlasPath, 'utf8'));
  atlas.setTextures({
    get: (name) => ({ name, width: 4096, height: 4096, setFilters() {}, setWraps() {}, dispose() {} }),
  }, '');

  const bin = new SkeletonBinary(new AtlasAttachmentLoader(atlas));
  {
    const head = fs.readFileSync(atlasPath, 'utf8').slice(0, 4000);
    const m = head.match(/^scale:\s*([\d.]+)/m);
    const as = m ? parseFloat(m[1]) : 1;
    if (as !== 1) bin.scale = 1 / as;
  }
  const data = bin.readSkeletonData(new Uint8Array(fs.readFileSync(skelPath)));
  const skeleton = new Skeleton(data);
  if (data.defaultSkin) skeleton.setSkin(data.defaultSkin);
  skeleton.setupPose();
  skeleton.updateWorldTransform();

  // 采样 setup 顶点包围盒（用与 bake 相同的渲染路径）
  const renderer = new SkeletonRendererCore();
  const root = renderer.render(skeleton, false, undefined, 2, 0);
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  let c = root;
  while (c) {
    const nv = c.numVertices;
    for (let i = 0; i < nv; i++) {
      const x = c.positions[i * 2], y = c.positions[i * 2 + 1];
      if (x < minX) minX = x;
      if (x > maxX) maxX = x;
      if (y < minY) minY = y;
      if (y > maxY) maxY = y;
    }
    c = c.next;
  }
  return {
    file: path.basename(skelPath),
    atlasScale: atlas.scale,
    binScale: bin.scale,
    setupBounds: { x: data.x, y: data.y, width: data.width, height: data.height },
    vertexBounds: {
      minX: Math.round(minX * 10) / 10, minY: Math.round(minY * 10) / 10,
      maxX: Math.round(maxX * 10) / 10, maxY: Math.round(maxY * 10) / 10,
      w: Math.round((maxX - minX) * 10) / 10, h: Math.round((maxY - minY) * 10) / 10,
    },
    animations: data.animations.map((a) => a.name).slice(0, 10),
  };
}

const [a, b] = process.argv.slice(2);
if (!a || !b) { console.error('usage: node probe_scale.mjs <skel1> <skel2>'); process.exit(2); }
const A = loadLayer(a);
const B = loadLayer(b);
console.log(JSON.stringify({ layer1: A, layer2: B }, null, 2));
