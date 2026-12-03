import { writeFileSync } from 'node:fs';
import { benchmarkCatalog, benchmarkVersion, challengeVersion, sceneCatalog,
  socialBenchmarkVersion } from '../src/scene-families.mjs';
import { describeUrbanEpisode } from '../src/urban-episode.mjs';

function serializeEpisode({id}) {
  const { sceneName,benchmarkVersion:bv,challengeVersion:cv,crossings,speedZones,restricted,...episode }=describeUrbanEpisode(id);
  return { ...episode,crossings:crossings.map(({id:cid,mode})=>({ id:cid,mode })) };
}
const allEpisodes=benchmarkCatalog.map(serializeEpisode);
const splitCounts={
  train:allEpisodes.filter(e=>e.split==='train').length,
  validation:allEpisodes.filter(e=>e.split==='validation').length,
  test:allEpisodes.filter(e=>e.split==='test').length,
};
const manifest={
  version:benchmarkVersion,
  challengeVersion,
  socialVersion:socialBenchmarkVersion,
  totalEpisodes:allEpisodes.length,
  splits:splitCounts,
  scenes:sceneCatalog,
  episodes:allEpisodes,
  challenges:allEpisodes.filter(e=>e.category==='challenge'),
  socialEpisodes:allEpisodes.filter(e=>e.category==='social'||e.category==='understanding'),
};
const encoded=JSON.stringify(manifest)+'\n';
const name=process.argv[2];
if (name) writeFileSync(name,encoded);
else process.stdout.write(encoded);
