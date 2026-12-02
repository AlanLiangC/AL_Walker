import { randomUUID } from 'node:crypto';
import { mkdir, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';

import { CityEngine } from '../src/engine.mjs';
import { visualState } from '../src/visual-state.mjs';

const [episodeId, endpoint, output, rawSpacing = '3'] = process.argv.slice(2);
const spacing = Number(rawSpacing);
if (!episodeId || !endpoint || !output || !Number.isFinite(spacing) || spacing <= 0) {
  throw new Error('Usage: node nav_baselines/capture_goal_images.mjs EPISODE RENDER_URL OUTPUT [SPACING_METERS]');
}

const engine = new CityEngine({episodeId, robotId:'go2', sensors:[]});
const { world } = engine;
const segments = engine.route.segments.filter(s => s.length > 0);
const stations = [];
const total = segments.at(-1).start + segments.at(-1).length;
for (let s = spacing; s < total; s += spacing) stations.push(s);
stations.push(total);
const stream = randomUUID();
const method = episodeId.startsWith('native-') ? 'city-native' : 'city-ue';
await mkdir(dirname(output), {recursive:true});
await mkdir(output);
const frames = [];

for (const [index, distance] of stations.entries()) {
  const segment = segments.find(s => distance < s.start + s.length) ?? segments.at(-1);
  const [dx, dz] = segment.to.map((v, i) => (v - segment.from[i]) / segment.length);
  const offset = Math.max(0, Math.min(segment.length, distance - segment.start));
  const [x, z] = segment.from.map((v, i) => v + offset * [dx, dz][i]);
  const y = world.surfaceAt(x, z) + .66;
  const eye = [x + dx * .25, y, z + dz * .25];
  const camera = {eye, target:[eye[0] + dx * 4, y, eye[2] + dz * 4], fov:86, far:160};
  const key = randomUUID();
  const snapshot = visualState(engine, camera);
  const response = await fetch(new URL('/eden/photo/frame', endpoint), {
    method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({...snapshot, actors:[], signals:{}, key, stream, method, imageFormat:'jpeg'}),
    signal:AbortSignal.timeout(900_000),
  });
  if (!response.ok || response.headers.get('X-CityNav-Frame') !== key) {
    throw new Error('Reference capture failed for ' + episodeId + ' at ' + distance.toFixed(2) + ' m (' + response.status + ')');
  }
  if (!response.headers.get('content-type')?.includes('image/jpeg')) {
    throw new Error('Reference renderer did not return a JPEG');
  }
  const file = String(index).padStart(4, '0') + '.jpg';
  await writeFile(join(output, file), Buffer.from(await response.arrayBuffer()));
  frames.push({file, routeDistanceM:distance});
  console.log(file, distance.toFixed(2) + ' m');
}
await writeFile(join(output, 'references.json'), JSON.stringify({episodeId, method, spacing, frames}, null, 2) + '\n');
