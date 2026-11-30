import { domainProfiles, SENSOR_LATENCY_MAX_MS, SENSOR_RATE_MAX_HZ, SENSOR_RATE_MIN_HZ } from './domain.mjs';
import { defaultSensor, robots, sensorTypes } from './sensors.mjs';
import { challengeCatalog, episodeCatalog, socialCatalog, findEpisode, findScene, sceneCatalog, sceneFamilies } from './scene-families.mjs';
import { describeUrbanEpisode } from './urban-episode.mjs';
import { getUrbanScene } from './urban-scene.mjs';

const $ = id => document.getElementById(id);

export function option(value,label) {
  const item=new Option(label,value);
  return item;
}

const fields = {
  forward:['前后（m）',-2,2], right:['左右（m）',-2,2], height:['离地高度（m）',.04,3],
  yaw:['偏航（°）',-180,180], pitch:['俯仰（°）',-80,80],
  fov:['水平视场（°）',20,145], range:['量程（m）',1,100], rays:['射线数',8,361],
  rateHz:['采样率（Hz）',SENSOR_RATE_MIN_HZ,SENSOR_RATE_MAX_HZ], latencyMs:['延迟（ms）',0,SENSOR_LATENCY_MAX_MS],
};

export function setupEditor(onSubmit) {
  const sceneSelect=$('scene-select');
  const episodesByScene=new Map(sceneCatalog.map(scene=>[scene.id,[]]));
  for (const episode of [...episodeCatalog,...challengeCatalog,...socialCatalog])
    episodesByScene.get(episode.sceneId).push(episode);
  const taskSelect=$('task-select'),robotSelect=$('robot-select'),settings=$('sensor-settings');
  const domainSelect=$('domain-select');
  function updateTaskOptions() {
    if (sceneSelect.value==='extreme'||sceneSelect.value==='social') {
      const groups=new Map();
      for (const item of sceneSelect.value==='social'?socialCatalog:challengeCatalog) {
        if (!groups.has(item.scenario)) {
          const group=document.createElement('optgroup');
          group.label=item.name;
          groups.set(item.scenario,group);
        }
        groups.get(item.scenario).append(option(item.id,item.sceneName));
      }
      taskSelect.replaceChildren(...groups.values());
      return;
    }
    const items=episodesByScene.get(sceneSelect.value);
    const groups=new Map();
    for(const item of items) {
      const kind=item.routeTier??item.difficulty??'standard';
      if(!groups.has(kind)) {
        const group=document.createElement('optgroup');
        group.label={standard:'标准路线',extended:'长距离路线',extreme:'极限挑战',social:'社会导航'}[kind];
        groups.set(kind,group);
      }
      groups.get(kind).append(option(item.id,item.id.split('-').at(-1).toUpperCase()+' · '+item.name));
    }
    taskSelect.replaceChildren(...groups.values());
  }
  const families=[...sceneFamilies.filter(family=>family.id==='native'),...sceneFamilies.filter(family=>family.id!=='native')];
  const groups=families.map(family=>{
    const group=document.createElement('optgroup');
    group.label=family.name;
    group.append(...sceneCatalog.filter(scene=>scene.family===family.id)
      .map(scene=>option(scene.id,scene.name)));
    return group;
  });
  sceneSelect.replaceChildren(option('extreme','极限挑战 · '+challengeCatalog.length+' 条'),
    option('social','社会导航 · '+socialCatalog.length+' 条'),...groups);
  robotSelect.replaceChildren(...Object.entries(robots).map(([id,robot]) => option(id,robot.name+' · '+robot.family)));
  let sensors=[];
  let previousRobot='go2';
  let nextId=1;

  function summaries() {
    const episode=findEpisode(taskSelect.value);
    const robot=robots[robotSelect.value];
    const split=findScene(episode.sceneId).split;
    const splitLabel={train:'训练集',validation:'验证集',test:'测试集'}[split];
    $('benchmark-count').textContent=taskSelect.options.length+' 条任务可选'+(splitLabel?' / '+splitLabel:'');
    if (episode.routeTier==='extended') {
      const {length,maxSeconds,crossings,checkpoints,turns}=describeUrbanEpisode(episode.id);
      $('task-detail').textContent=Math.round(length)+' m · '+turns+' 次转弯 · '+maxSeconds+' 秒';
      $('task-conditions').textContent=checkpoints.length+' 个必经点 · '+(crossings.length?crossings.length+' 处过街':'行人通道');
    } else if (episode.difficulty==='extreme'||episode.difficulty==='social') {
      const { length,maxSeconds,crossings,population }=describeUrbanEpisode(episode.id);
      const traffic=[population.pedestrians+' 名行人',population.vehicles+' 辆机动车',population.cyclists+' 辆自行车'];
      if (population.pedestrianStreams) traffic.push(population.pedestrianStreams+' 处人流交汇');
      $('task-detail').textContent=Math.round(length)+' m · '+maxSeconds+' 秒';
      $('task-conditions').textContent=[...traffic,...new Set(crossings.map(c=>c.name))].join(' · ');
    } else {
      const layout=getUrbanScene(episode.sceneId);
      const route=layout.routes[episode.routeIndex];
      $('task-detail').textContent=Math.round(route.length)+' m · 路点 '+(route.start+1)+' 至 '+(route.goal+1);
      $('task-conditions').textContent=[...new Set(route.crossings.map(id=>layout.crossings.find(c=>c.id===id).name))].join(' · ')||'无机动车道穿越';
    }
    $('robot-detail').textContent=robot.family+' · 机身高 '+robot.height.toFixed(2)+' m · 最高 '+robot.speed.toFixed(2)+' m/s';
    $('domain-detail').textContent=domainProfiles[domainSelect.value].description;
  }

  function drawSettings(openIds=new Set()) {
    settings.replaceChildren();
    for (const [index,config] of sensors.entries()) {
      const wrapper=document.createElement('details');
      wrapper.className='sensor-setting';
      wrapper.open=openIds.has(config.id);
      wrapper.dataset.id=config.id;
      const title=document.createElement('summary');
      title.textContent=sensorTypes[config.type]+' · '+config.height.toFixed(2)+' m';
      const row=document.createElement('div');
      row.className='sensor-row';
      const type=document.createElement('label');
      type.textContent='类型';
      const select=document.createElement('select');
      select.replaceChildren(...Object.entries(sensorTypes).map(([id,name]) => option(id,name)));
      select.value=config.type;
      select.addEventListener('change',() => {
        const { forward,right,height,yaw,pitch,rateHz,latencyMs }=config;
        sensors[index]={ ...defaultSensor(select.value,robotSelect.value,config.id),forward,right,height,yaw,pitch,rateHz,latencyMs };
        drawSettings(expanded());
      });
      type.append(select);
      row.append(type);
      const keys=['forward','right','height','yaw','pitch'];
      if (['rgb','depth','lidar'].includes(config.type)) keys.push('fov','range');
      if (config.type==='lidar') keys.push('rays');
      keys.push('rateHz','latencyMs');
      for (const key of keys) {
        const [display,min,max]=key==='fov'&&config.type==='lidar' ? ['水平视场（°）',5,360] : fields[key];
        const label=document.createElement('label');
        label.textContent=display;
        const input=document.createElement('input');
        const optional=key==='rateHz'||key==='latencyMs';
        Object.assign(input,{ type:'number',min,max,step:key==='rays'?'1':'any',
          value:config[key] == null ? '' : Number(config[key].toFixed(4)),required:!optional });
        if (optional) input.placeholder='按环境预设';
        input.addEventListener('input',() => {
          if (optional && input.value==='') delete config[key];
          else config[key]=input.valueAsNumber;
          if (key==='height' && Number.isFinite(config[key])) title.textContent=sensorTypes[config.type]+' · '+config.height.toFixed(2)+' m';
        });
        label.append(input);
        row.append(label);
      }
      const remove=document.createElement('button');
      Object.assign(remove,{ type:'button',className:'button quiet sensor-remove',textContent:'移除' });
      remove.addEventListener('click',() => {
        const open=expanded();
        sensors.splice(index,1);
        drawSettings(open);
      });
      row.append(remove);
      wrapper.append(title,row);
      settings.append(wrapper);
    }
    if (!sensors.length) settings.textContent='未安装传感器';
    $('add-sensor').disabled=sensors.length>=8;
  }

  const expanded=() => new Set([...settings.querySelectorAll('details[open]')].map(item => item.dataset.id));
  function chooseTask() {
    const episode=findEpisode(taskSelect.value);
    const profiles=getUrbanScene(episode.sceneId).profiles;
    domainSelect.replaceChildren(...(profiles??Object.keys(domainProfiles)).map(id=>option(id,domainProfiles[id].name)));
    $('seed').value=episode.seed;
    domainSelect.value=episode.domain??'ideal';
    summaries();
  }
  taskSelect.addEventListener('change',chooseTask);
  sceneSelect.addEventListener('change',()=>{
    updateTaskOptions();
    chooseTask();
  });
  domainSelect.addEventListener('change',summaries);
  robotSelect.addEventListener('change',() => {
    sensors=sensors.map(sensor => {
      const before=defaultSensor(sensor.type,previousRobot,sensor.id);
      const after=defaultSensor(sensor.type,robotSelect.value,sensor.id);
      const next={ ...sensor };
      for (const key of ['forward','height']) {
        if (Math.abs(before[key]-sensor[key])<.0001) next[key]=after[key];
      }
      return next;
    });
    previousRobot=robotSelect.value;
    summaries();
    drawSettings(expanded());
  });
  $('add-sensor').addEventListener('click',() => {
    const open=expanded();
    let id;
    do { id='custom-'+nextId++; } while (sensors.some(item => item.id===id));
    sensors.push(defaultSensor('depth',robotSelect.value,id));
    open.add(id);
    drawSettings(open);
  });
  const form=$('setup-form');
  form.addEventListener('invalid',event => {
    for (let group=event.target.closest('details');group;group=group.parentElement.closest('details')) {
      group.open=true;
    }
  },true);
  form.addEventListener('submit',event => {
    event.preventDefault();
    try {
      onSubmit({ episodeId:taskSelect.value,robotId:robotSelect.value,seed:$('seed').valueAsNumber,domain:domainSelect.value,
        sensors:sensors.map(sensor => ({ ...sensor })) }, event.submitter?.value==='start');
    } catch (error) {
      $('config-error').textContent=error.message;
    }
  });
  return engine => {
    const episode=engine.world.episode;
    sceneSelect.value=episode.sceneId;
    updateTaskOptions();
    taskSelect.value=engine.task.id;
    domainSelect.replaceChildren(...(engine.world.profiles??Object.keys(domainProfiles)).map(id=>option(id,domainProfiles[id].name)));
    robotSelect.value=previousRobot=engine.robotId;
    domainSelect.value=engine.domain.id;
    $('seed').value=engine.seed;
    sensors=structuredClone(engine.sensors);
    $('config-error').textContent='';
    summaries();
    drawSettings();
    $('setup').showModal();
    sceneSelect.focus();
  };
}
