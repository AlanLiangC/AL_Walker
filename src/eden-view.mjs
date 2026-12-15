import { configuredEden,EdenSession } from './eden-session.mjs';
import { PhotoView,photoProfile,photoSupports,renderPhoto } from './photo-view.mjs';
import { worldProfile,worldContext,worldFrame } from './reference-world.mjs';
import { referenceStyles,resolveRtxLook } from './reference-styles.mjs';
import { LiveObservation } from './live-observation.mjs';
import { visualScene,visualState,visualWeather } from './visual-state.mjs';

const labels={ off:'原画',connecting:'正在连接',warming:'等待增强画面',live:'增强',fallback:'已退回原画' };
const parallelSize={ width:1280,height:704 };
const stepMethods=new Set(['cosmos','edge-turbo','sharp']);
const interactiveMethods=new Set(['eden-stream','regen']);

export function bindEdenView(renderer,onChange) {
  const backend=document.getElementById('render-backend');
  const originalBackend='WebGL 原画';
  const originalHint='当前画面由浏览器渲染。启动 UE5 服务并选择「写实」，可查看 UE5 画面。';
  backend.textContent=originalBackend;
  backend.title=originalHint;
  const config=configuredEden();
  if (!config) return null;
  const viewport=document.getElementById('viewport');
  const controls=document.getElementById('eden-controls');
  const status=document.getElementById('eden-status');
  const layer=document.getElementById('eden-output');
  const draft=document.getElementById('eden-draft');
  const main=document.getElementById('eden-main');
  const pairedDraft=document.createElement('canvas');
  const query=new URLSearchParams(location.search);
  const legacy=query.get('edenLegacy')==='1';
  const benchmark=query.has('renderBench')||['city-rtx','city-path'].includes(query.get('renderer'));
  const buttons=[...controls.querySelectorAll('[data-eden]')].filter(button=>
    legacy||['original','photo'].includes(button.dataset.eden));
  if (legacy) for (const button of buttons) button.hidden=false;
  const diagnostic=query.has('edenDiagnostics');
  const testReplay=diagnostic&&query.has('edenReplay');
  const contexts=[draft,main].map(canvas=>canvas.getContext('2d',{alpha:false}));
  const bitmapCanvas=document.createElement('canvas');
  bitmapCanvas.hidden=true;
  main.before(bitmapCanvas);
  const bitmapContext=bitmapCanvas.getContext('bitmaprenderer');
  let mode='original',cameraMode='chase',runMode='ready',scene={},state='off',lastMeta=null;
  let times=[],originalTick=null,profile,world,stream;
  let methods=[],customStyle='',rtxLook=referenceStyles.find(([id])=>id===query.get('look'))?.[0];
  const requestedLighting=query.get('presentation');
  let cinematic=requestedLighting!=='standard';
  let initialRenderer=query.get('renderer');
  let preferredMethod;
  let reference=null,appearanceGeneration=0,pendingStyle=null,liveStarted=false;
  let externalLive=null;
  let lastPhotoKey=null,realtimeTimes=[];
  const ueMethod=id=>id==='city-ue'||id==='city-native';
  const compatibleBaselines=()=>(profile?.methods??[]).filter(method=>
    (benchmark||method.interactive&&method.continuous)&&photoSupports(method,scene));
  const baselineMethods=()=>cameraMode==='robot'?compatibleBaselines():[];
  const parallel=()=>cameraMode!=='overhead'&&(mode==='parallel'||query.has('edenCompare')&&
    (liveReference()||regenSelected()||stepReference()||showPhoto()&&
      baselineMethods().some(method=>method.id===methodSelect.value&&method.interactive)));
  const baselineAvailable=()=>cameraMode==='robot'&&baselineMethods().some(method=>method.available);
  const referenceAvailable=()=>cameraMode!=='overhead'&&methods.some(method=>method.available&&referenceMethod(method.id));
  const referenceMethod=id=>world?.methods.find(method=>method.id===id);
  const canShowPhoto=()=>runMode!=='external'&&(baselineAvailable()||referenceAvailable());
  const showPhoto=()=>mode==='photo'&&canShowPhoto();
  const realtimeSelected=()=>showPhoto()&&ueMethod(methodSelect.value)&&
    methods.some(method=>method.id===methodSelect.value&&method.available&&method.continuous);
  const liveSelected=()=>showPhoto()&&methodSelect.value==='eden-stream';
  const liveReference=()=>liveSelected()&&reference?.method==='eden-stream';
  const regenSelected=()=>showPhoto()&&methodSelect.value==='regen';
  const stepReference=()=>showPhoto()&&reference?.method===methodSelect.value&&stepMethods.has(methodSelect.value);
  const projectedSelected=()=>showPhoto()&&methodSelect.value==='projected-photo';
  const projectedReference=()=>projectedSelected()&&reference?.method==='projected-photo';
  const photoLabel='写实';
  async function requestPhoto(engine,camera,id,requestStream,look,imageFormat='png',lighting) {
    const method=profile?.methods.find(item=>item.id===id);
    const state=visualState(engine,camera);
    if (!photoSupports(method,state)) {
      throw new Error('当前场景或环境没有可用的写实渲染器');
    }
    const presentation=lighting??(method.presentationLooks?.length?(cinematic?'cinematic':'standard'):undefined);
    if (presentation!==undefined&&(!ueMethod(id)||!['standard','cinematic'].includes(presentation)||
        presentation==='cinematic'&&!method.presentationLooks?.length)) {
      throw new Error('当前渲染器不支持指定的光照模式');
    }
    const frame=await renderPhoto(config,{...state,method:id,stream:requestStream,look,imageFormat,presentation},
      AbortSignal.timeout((method.timeout+130)*1000));
    return {...frame,presentationTime:state.renderTime,look:look??state.episodeLook};
  }
  const modelLabel=()=>lastMeta?.backend==='passthrough'?'回显':'写实';
  const photoButton=controls.querySelector('[data-eden=photo]');
  const methodSelect=document.getElementById('photo-method');
  const referenceControls=document.getElementById('reference-controls');
  const styleSelect=document.getElementById('reference-style');
  const presentationSelect=document.getElementById('photo-presentation');
  presentationSelect.value=cinematic?'cinematic':'standard';
  const prompt=document.getElementById('reference-prompt');
  const referenceStart=document.getElementById('reference-start');
  const domainStyle=new Option('跟随任务与仿真环境','domain');
  styleSelect.add(domainStyle,1);
  styleSelect.append(...referenceStyles.map(([id,label])=>new Option(label,id)));
  photoButton.textContent=photoLabel;
  const hasRtxLooks=()=>methods.find(method=>method.id===methodSelect.value)?.looks?.length>0;
  function updateStyleOptions() {
    const method=methods.find(item=>item.id===methodSelect.value);
    const supported=method?.presentationLooks;
    presentationSelect.hidden=presentationSelect.labels[0].hidden=!supported?.length;
    const allowed=presentationSelect.value==='cinematic'&&supported?supported:method?.looks;
    for(const item of styleSelect.options)if(referenceStyles.some(([id])=>id===item.value)) {
      item.disabled=!!allowed&&!allowed.includes(item.value);
      item.hidden=item.disabled;
    }
    if (styleSelect.selectedOptions[0]?.disabled) {
      styleSelect.value='domain';
      prompt.value='';
    }
  }
  function updateReferenceStart() {
    prompt.hidden=hasRtxLooks()&&styleSelect.value!=='';
    referenceStart.disabled=photo.phase==='waiting'&&(!realtimeSelected()||!photo.frame)||
      (!prompt.value.trim()&&!(hasRtxLooks()&&styleSelect.value==='domain'));
  }
  function photoUpdated() {
    const withReference=!!referenceMethod(methodSelect.value)&&!regenSelected();
    const withLook=hasRtxLooks();
    const method=methods.find(item=>item.id===methodSelect.value);
    const supportedLooks=(cinematic&&method?.presentationLooks)||method?.looks;
    if(withLook&&rtxLook&&supportedLooks&&!supportedLooks.includes(rtxLook)) {
      rtxLook=undefined;styleSelect.value='domain';
    }
    updateStyleOptions();
    const needsRobotView=cameraMode!=='robot'&&compatibleBaselines().length>0&&!referenceAvailable();
    photoButton.hidden=!needsRobotView&&!methods.some(method=>method.available);
    photoButton.disabled=!canShowPhoto();
    photoButton.title=needsRobotView?'切到机器人视角可用写实画面':'';
    methodSelect.hidden=!showPhoto()||!methodSelect.options.length;
    referenceControls.hidden=!showPhoto()||!(withReference||withLook);
    if (referenceControls.hidden) referenceControls.open=false;
    domainStyle.hidden=!withLook;
    updateReferenceStart();
    referenceStart.textContent=withLook?'应用场景风格':reference?'重新生成参考帧':'生成参考帧';
    if (!showPhoto()||regenSelected()) {
      if (mode==='original'&&needsRobotView) status.textContent='写实画面需机器人视角';
      return;
    }
    if (liveReference()&&photo.phase==='ready'&&!client.context) {
      client.start({...scene,cameraMode,referenceId:reference.sessionId,referenceSha256:reference.referenceSha256});
    }
    if (liveReference()&&lastMeta) return;
    if (projectedReference()) {
      viewport.removeAttribute('data-eden-live');
      layer.hidden=true;
      status.dataset.state='live';
      status.textContent='参考照片材质 · 同步 CityNav';
      onChange();
      return;
    }
    if (!photo.frame) viewport.removeAttribute('data-eden-live');
    else viewport.setAttribute('data-eden-live','');
    layout();
    layer.hidden=!photo.frame;
    status.dataset.state=photo.phase==='error'?'fallback':photo.phase;
    status.textContent=photo.phase==='error'?(realtimeSelected()?'渲染失败 · 点击「写实」重试':'渲染失败 · 已暂停推进'):
      photo.phase==='waiting'?
      (withReference&&!reference?'正在生成参考帧':
        photo.frame?'正在渲染下一状态 · 已显示第 '+photo.frame.tick+' 步':'正在渲染当前状态'):
      photo.frame?'第 '+photo.frame.tick+' 步'+
        (photo.frame.renderMs>0?' · '+Math.round(photo.frame.renderMs)+' ms':''):
        withReference&&!reference?'输入场景风格并生成参考帧':photoLabel;
    if (photo.phase==='ready'&&photo.frame.key!==lastPhotoKey) {
      lastPhotoKey=photo.frame.key;
      realtimeTimes=realtimeTimes.filter(time=>time>performance.now()-1000);
      realtimeTimes.push(performance.now());
      const {tick,key,method,renderMs,timings,capturedAt,captureMs,requestMs,paired}=photo.frame;
      emit('photo-present',{simTick:tick,frameId:key,method,renderMs,capturedAt,captureMs,requestMs,
        timings,realtime:!!realtimeSelected(),presentationTime:photo.frame.presentationTime,
        ...(paired?{originalTick:tick}:{}),at:performance.now()});
    }
    if (realtimeSelected()&&photo.frame&&photo.phase!=='error') status.textContent=runMode==='running'?
      realtimeTimes.length+' FPS · '+
        Math.round((photo.frame.presentedAt??performance.now())-photo.frame.capturedAt)+' ms 延迟':'画面已就绪';
    onChange();
  }
  const photo=new PhotoView(photoUpdated,(image,frame)=>{
    if (frame.paired) {
      if (draft.width!==pairedDraft.width||draft.height!==pairedDraft.height) {
        draft.width=pairedDraft.width;
        draft.height=pairedDraft.height;
      }
      contexts[0].drawImage(pairedDraft,0,0);
    }
    if (realtimeSelected()&&bitmapContext) {
      if (bitmapCanvas.width!==image.width||bitmapCanvas.height!==image.height) {
        bitmapCanvas.width=image.width;bitmapCanvas.height=image.height;
      }
      main.hidden=true;bitmapCanvas.hidden=false;
      bitmapContext.transferFromImageBitmap(image);
      return;
    }
    main.hidden=false;bitmapCanvas.hidden=true;
    if (main.width!==image.width||main.height!==image.height) {
      main.width=image.width;
      main.height=image.height;
    }
    contexts[1].drawImage(image,0,0);
  });
  const profileReady=config&&photoProfile(config).then(value=>{
    profile=value;
    if (!requestedLighting) {
      cinematic=profile?.methods.find(method=>ueMethod(method.id))?.defaultPresentation==='cinematic';
      presentationSelect.value=cinematic?'cinematic':'standard';
    }
    if (options()) restart();
    else photoUpdated();
  }).catch(()=>{ /* The photo renderer is optional. */ });
  const worldReady=config&&worldProfile(config).then(value=>{
    world=value;
    if (options()) restart();
    else photoUpdated();
  }).catch(()=>{ /* The reference service is optional. */ });
  function options() {
    const before=methodSelect.value;
    const referenceMethods=world?.methods??[];
    const shown=benchmark?referenceMethods.filter(method=>method.id!=='projected-photo'||renderer.photoSupported):
      referenceMethods.filter(method=>interactiveMethods.has(method.id)&&method.available);
    methods=[...shown,...baselineMethods()];
    methodSelect.replaceChildren(...methods.map(method=>{
      const item=new Option(method.label+(method.available?'':'（未就绪）'),method.id);
      item.disabled=!method.available;
      return item;
    }));
    const available=methods.filter(method=>method.available);
    const ue=available.find(method=>ueMethod(method.id));
    const initial=cameraMode==='robot'&&(available.find(method=>method.id===initialRenderer)??
      (ueMethod(initialRenderer)?ue:undefined));
    const selected=initial||available.find(method=>method.id===preferredMethod)||ue||available[0];
    if (selected) methodSelect.value=selected.id;
    if (initial) {
      preferredMethod=initial.id;
      mode='photo';
      initialRenderer=null;
    }
    if (hasRtxLooks()&&(!before||initial)) {
      styleSelect.value=rtxLook??'domain';
      prompt.value=referenceStyles.find(([id])=>id===rtxLook)?.[2]??'';
    }
    return !!initial||mode==='photo'&&before!==methodSelect.value;
  }

  function clearReference() {
    appearanceGeneration++;
    reference=null;
    pendingStyle=null;
    liveStarted=false;
  }
  function layout() {
    if (!realtimeSelected()) { main.hidden=false;bitmapCanvas.hidden=true; }
    const sideBySide=parallel();
    viewport.toggleAttribute('data-eden-parallel',sideBySide);
    viewport.toggleAttribute('data-native-pending',showPhoto()&&methodSelect.value==='city-native'&&
      !photo.frame&&photo.phase==='waiting');
    layer.dataset.mode=sideBySide?'parallel':mode;
    layer.hidden=projectedReference()||!(sideBySide||lastMeta||showPhoto()&&photo.frame);
    const shownMethod=showPhoto()&&photo.frame?methods.find(method=>method.id===photo.frame.method):null;
    const active=projectedReference()?'照片投影 · WebGL':
      !layer.hidden&&lastMeta?(lastMeta.backend==='passthrough'?'WebGL 回显':
        referenceMethod(methodSelect.value)?.label??lastMeta.backend):shownMethod?.label;
    const style=referenceStyles.find(([id])=>id===photo.frame?.look)?.[1];
    const lighting=shownMethod&&photo.frame.presentation==='cinematic'?
      ' · 电影光照'+(style?' · '+style:''):'';
    backend.textContent=active?(sideBySide?originalBackend+' / ':'')+active+lighting:originalBackend;
    backend.title=active?'当前显示的渲染结果：'+active:originalHint;
    const paired=sideBySide&&photo.frame?.paired;
    draft.nextElementSibling.textContent=sideBySide?(paired?'CityNav 原画 · 第 '+photo.frame.tick+' 步':'CityNav 原画 · 实时'):'源帧';
    main.nextElementSibling.textContent=sideBySide&&stepReference()&&photo.frame?
      referenceMethod(methodSelect.value).label+' · 第 '+photo.frame.tick+' 步':
      paired?methods.find(method=>method.id===photo.frame.method).label+' · 第 '+photo.frame.tick+' 步':
      lastMeta?(sideBySide?modelLabel():lastMeta.backend==='passthrough'?'回显':'增强'):
      runMode==='paused'?'增强已暂停':state==='fallback'?'增强暂不可用':'等待增强画面';
  }
  const emit=(type,detail)=>{
    if (diagnostic) dispatchEvent(new CustomEvent('citynav-eden',{detail:{...detail,type}}));
  };
  const client=config?new EdenSession(config,{
    status(value,reason) {
      if (value==='warming'&&reason==='regen') renderer.loadDetailedActors(config.endpoint);
      state=value;
      if (value!=='live') {
        delete viewport.dataset.edenAspect;
        if (!liveReference()||!photo.frame||value==='fallback') viewport.removeAttribute('data-eden-live');
        lastMeta=null;
        times=[];
      }
      layout();
      status.dataset.state=value;
      status.textContent=value==='off'&&cameraMode==='overhead'?'俯视 · 原画':
        labels[value]+(reason&&value==='fallback'?' · '+reason:'');
      emit('status',{state:value,reason,at:performance.now(),mode,cameraMode,weather:scene.weather});
      onChange();
    },
    present(video,meta,{width,height}) {
      [draft,main].forEach((canvas,index)=>{
        if (index===0&&mode!=='compare') return;
        if (canvas.width!==width||canvas.height!==height) {
          canvas.width=width;
          canvas.height=height;
        }
        contexts[index].drawImage(video,meta.referenceSha256?0:index*width,0,width,height,0,0,width,height);
      });
      const first=lastMeta===null;
      lastMeta=meta;
      if (meta.referenceSha256) liveStarted=true;
      times=times.filter(time=>time>=meta.submittedAt-1000);
      times.push(meta.submittedAt);
      viewport.dataset.edenAspect='fixed';
      viewport.setAttribute('data-eden-live','');
      if (first) layout();
      status.textContent=(meta.referenceSha256?'连续写实':meta.backend==='regen'?'REGEN':
        meta.backend==='passthrough'?'直通自检':meta.tier==='preview'?'增强预览':'增强')+
        ' · '+times.length+' FPS · '+(parallel()?'延迟 ':'')+Math.round(meta.ageMs)+' ms';
      const canvasSubmittedAt=performance.now();
      emit('present',{...meta,videoSubmittedAt:meta.submittedAt,submittedAt:canvasSubmittedAt,
        ageMs:canvasSubmittedAt-meta.input.capturedAt,...(parallel()?{originalTick}:{})});
    },
    input:input=>emit('input',input),
    drop:output=>emit('drop',output),
    unpaired:output=>emit('unpaired',output),
    stats:diagnostic?data=>emit('rtc-stats',data):undefined,
  }):null;

  function restart() {
    if (!liveReference()) photo.invalidate();
    stream=null;
    if (!referenceMethod(methodSelect.value)&&!baselineAvailable()&&referenceAvailable()) {
      methodSelect.value=methods.find(method=>method.available&&referenceMethod(method.id)).id;
    }
    if (mode==='photo'&&!canShowPhoto()) mode='original';
    for (const button of buttons) {
      button.disabled=cameraMode==='overhead'&&button.dataset.eden!=='original';
      button.setAttribute('aria-pressed',String(button.dataset.eden===(cameraMode==='overhead'?'original':mode)));
    }
    photoUpdated();
    layout();
    if (liveReference()) return;
    if (regenSelected()&&['ready','running'].includes(runMode)) {
      client.start({...scene,cameraMode,renderer:'regen'});
      return;
    }
    if (!['original','photo'].includes(mode)&&cameraMode!=='overhead'&&
        (['ready','running'].includes(runMode)||testReplay&&runMode==='external')) {
      client?.start({...scene,cameraMode});
    } else {
      if (client) client.stop();
      else if (mode==='original') {
        viewport.removeAttribute('data-eden-live');
        status.dataset.state='off';
        status.textContent='原画';
        onChange();
      }
      photoUpdated();
      if (runMode==='paused'&&!['original','photo'].includes(mode)&&cameraMode!=='overhead') status.textContent='已暂停 · 原画';
    }
  }
  methodSelect.addEventListener('change',()=>{
    initialRenderer=null;
    preferredMethod=methodSelect.value;
    clearReference();
    if (hasRtxLooks()) {
      styleSelect.value=rtxLook??'domain';
      prompt.value=referenceStyles.find(([id])=>id===rtxLook)?.[2]??'';
    } else if (styleSelect.value==='domain') styleSelect.value='';
    if (showPhoto()) restart();
  });
  styleSelect.addEventListener('change',()=>{
    prompt.setCustomValidity('');
    prompt.value=styleSelect.value==='domain'?'':referenceStyles.find(([id])=>id===styleSelect.value)?.[2]??customStyle;
    updateReferenceStart();
  });
  presentationSelect.addEventListener('change',()=>{
    prompt.setCustomValidity('');
    updateStyleOptions();
    updateReferenceStart();
  });
  prompt.addEventListener('input',()=>{
    customStyle=prompt.value;
    styleSelect.value='';
    prompt.setCustomValidity('');
    updateReferenceStart();
  });
  referenceStart.addEventListener('click',()=>{
    if (showPhoto()&&hasRtxLooks()) {
      const followDomain=styleSelect.value==='domain';
      const look=followDomain?undefined:resolveRtxLook(prompt.value);
      if (!followDomain&&!look) {
        prompt.setCustomValidity('请输入可映射的光照或天气，例如金色夕照、阴天、雨后湿路或薄雪。');
        prompt.reportValidity();
        return;
      }
      if (look&&styleSelect.querySelector(`option[value="${look}"]`)?.disabled) {
        prompt.setCustomValidity('当前渲染模式不支持该风格，请切换到电影光照。');
        prompt.reportValidity();
        return;
      }
      cinematic=presentationSelect.value==='cinematic';
      rtxLook=look;
      referenceControls.open=false;
      stream=null;
      photo.invalidate();
      photoUpdated();
      return;
    }
    if (!showPhoto()||!referenceMethod(methodSelect.value)?.available||!prompt.value.trim()) return;
    clearReference();
    if (client?.context) client.stop();
    pendingStyle=prompt.value.trim();
    referenceControls.open=false;
    photo.invalidate();
    photoUpdated();
  });
  for (const button of buttons) button.addEventListener('click',()=>{
    initialRenderer=null;
    if (mode===button.dataset.eden) {
      if (mode==='photo'&&photo.phase==='error') restart();
      return;
    }
    const switchingLive=!['original','photo'].includes(mode)&&!['original','photo'].includes(button.dataset.eden);
    if (liveReference()) clearReference();
    mode=button.dataset.eden;
    if (!switchingLive) return restart();
    if (mode==='compare') {
      viewport.removeAttribute('data-eden-live');
      lastMeta=null;
    }
    layout();
    onChange();
    for (const tab of buttons) tab.setAttribute('aria-pressed',String(tab.dataset.eden===mode));
  });
  addEventListener('pagehide',()=>{ client?.stop(); externalLive?.close(); });
  addEventListener('offline',()=>{
    if (client?.session) client.fail(client.session,'网络中断');
  });
  addEventListener('online',()=>{
    if (showPhoto()&&photo.phase==='error') restart();
    if (!['original','photo'].includes(mode)&&cameraMode!=='overhead') restart();
  });
  controls.hidden=false;
  restart();

  return {
    update(next) {
      const startsDriving=runMode==='ready'&&next.mode==='running';
      const contextChanged=scene.episodeId!==next.episodeId||scene.seed!==next.seed||cameraMode!==next.view||
        scene.weather!==next.weather||scene.domain!==next.domain||scene.robotId!==next.robotId||next.reset;
      const changed=contextChanged||runMode!==next.mode&&!startsDriving;
      if (contextChanged) {
        clearReference();
        externalLive?.close();
        externalLive=null;
      }
      scene={ episodeId:next.episodeId,seed:next.seed,weather:next.weather,domain:next.domain,
        robotId:next.robotId,sceneId:next.sceneId };
      cameraMode=next.view;
      runMode=next.mode;
      if (contextChanged) options();
      if (changed) restart();
    },
    invalidate() { if (mode!=='original'&&cameraMode!=='overhead') restart(); },
    invalidatePhoto() {
      if (!showPhoto()||referenceMethod(methodSelect.value)) return;
      photo.invalidate();
      stream=null;
      photoUpdated();
    },
    get realtime() { return realtimeSelected(); },
    get clocked() { return !this.realtime&&showPhoto()&&!regenSelected()&&!projectedReference()&&(!liveSelected()||!liveStarted); },
    get paced() { return showPhoto()&&methodSelect.value==='city-rtx'; },
    readyAt(tick) { return !liveSelected()&&photo.ready(tick); },
    async requestPhoto(engine,camera,id,renderStream,style,presentation) {
      await photo.pending;
      await profileReady;
      const look=style===undefined?undefined:resolveRtxLook(style);
      if (style!==undefined&&!look) throw new Error('无法将风格映射为 RTX 环境');
      const context={scene:visualScene(engine.world),episodeId:engine.world.episode?.id??engine.task.id,
        domain:engine.domain.id,weather:visualWeather(engine.domain),seed:engine.seed};
      const selected=id??profile?.methods.find(method=>photoSupports(method,context))?.id;
      return requestPhoto(engine,camera,selected,renderStream,look,'png',presentation);
    },
    async requestWorld(engine,camera,request) {
      await photo.pending;
      await worldReady;
      const dedicated=id=>!['eden-stream','projected-photo','regen'].includes(id);
      const defaultMethod=referenceMethod('cosmos')?.available?'cosmos':
        benchmark?world?.methods.find(item=>item.available&&dedicated(item.id))?.id:undefined;
      const method=request.method??defaultMethod;
      if (!dedicated(method)||!referenceMethod(method)?.available) {
        throw new Error('所选逐步写实渲染器未就绪');
      }
      return worldFrame(config,renderer,engine,camera,worldContext(engine,'robot',scene.weather),{...request,method});
    },
    async realtimeCapture(engine,method,style,presentation) {
      await profileReady;
      const renderer=profile?.methods.find(item=>item.id===method&&item.continuous);
      const context={scene:visualScene(engine.world),domain:engine.domain.id};
      if (!photoSupports(renderer,context)) throw new Error('当前场景没有兼容的 UE5 实时渲染器');
      const look=style===undefined?undefined:resolveRtxLook(style);
      if (style!==undefined&&!look) throw new Error('无法将风格映射为 RTX 环境');
      const session=crypto.randomUUID();
      const lighting=presentation??(renderer.presentationLooks?.length?(cinematic?'cinematic':'standard'):undefined);
      return camera=>requestPhoto(engine,camera,method,session,look,'jpeg',lighting);
    },
    closeLive() {
      externalLive?.close();
      externalLive=null;
    },
    async openLive(engine,camera,{method='eden-stream',style,styleSeed},observe) {
      await worldReady;
      const regen=method==='regen';
      if ((!regen&&method!=='eden-stream')||!referenceMethod(method)?.available) throw new Error('连续写实渲染器未就绪');
      const context=worldContext(engine,'robot',scene.weather),tick=engine.ticks,generation=appearanceGeneration;
      if (regen) await renderer.loadDetailedActors(config.endpoint);
      const reference=regen?null:await worldFrame(config,renderer,engine,camera,context,{method,style,styleSeed});
      if (runMode!=='external'||engine.ticks!==tick||appearanceGeneration!==generation) {
        throw new Error('建立会话期间仿真状态已改变');
      }
      externalLive?.close();
      externalLive=new LiveObservation(config,{episodeId:context.episode,robotId:context.robot,seed:context.seed,
        weather:context.weather,cameraMode:context.view,...(regen?{renderer:'regen'}:{})},reference,observe);
      const live=externalLive;
      return Object.freeze({referenceSha256:reference?.referenceSha256,next:options=>live.next(options),
        close:()=>{ live.close(); if (externalLive===live) externalLive=null; }});
    },
    get displaying() { return state==='live'&&lastMeta!==null; },
    render(engine,sensor,view,now,dirty,inputRevision,presentation=engine) {
      if (realtimeSelected()&&runMode==='running') photo.present(engine,now);
      if (externalLive) {
        externalLive.client.capture(now,({width,height})=>{
          const camera=renderer.displayCamera(engine,'robot',null,{yaw:0,pitch:0,zoom:1});
          renderer.renderDisplay(engine,camera,{width,height,showRobot:false,showRoute:false,detailed:true});
          const {signal}=engine.navigation();
          return {image:renderer.canvas,camera,simTick:engine.ticks,inputRevision,signalState:signal?.state,
            signalRegions:renderer.visibleSignalRegions(engine,camera,width/height),local:externalLive.observe()};
        });
      }
      if (projectedReference()) {
        if (dirty) {
          const camera=renderer.displayCamera(engine,cameraMode,null,{yaw:0,pitch:0,zoom:1});
          const {clientWidth,clientHeight}=renderer.canvas;
          const width=Math.max(1,Math.round(clientWidth*devicePixelRatio));
          const height=Math.max(1,Math.round(clientHeight*devicePixelRatio));
          const started=performance.now();
          renderer.renderDisplay(engine,camera,{width,height,showRobot:cameraMode==='chase',
            showRoute:false,projected:true});
          emit('projected-present',{simTick:engine.ticks,inputRevision,at:performance.now(),
            renderMs:performance.now()-started,referenceSha256:reference.referenceSha256});
        }
        return;
      }
      if (showPhoto()&&!liveReference()&&!regenSelected()) {
        if (dirty&&!photo.frame) renderer.render(engine,cameraMode,sensor,view);
        const method=methodSelect.value;
        if (referenceMethod(method)) {
          if (!pendingStyle&&!reference) return;
          const fixed=renderer.displayCamera(engine,cameraMode,null,{yaw:0,pitch:0,zoom:1});
          const context=worldContext(engine,cameraMode,scene.weather),generation=appearanceGeneration;
          photo.capture(engine,async()=>{
            const opening=pendingStyle;
            const geometry=opening&&method==='projected-photo'?renderer.photoGeometry(engine,fixed,1280/704):null;
            const settings=opening?{method,style:opening}:reference;
            const value=await worldFrame(config,renderer,engine,fixed,context,{...settings,
              displayOriginal:stepMethods.has(method)&&query.has('edenCompare')});
            if (geometry) {
              const image=await createImageBitmap(value.image);
              try { if (generation===appearanceGeneration) renderer.setProjection(image,geometry,opening); }
              finally { image.close(); }
            }
            if (generation===appearanceGeneration) {
              reference={method,sessionId:value.sessionId,referenceSha256:value.referenceSha256};
              pendingStyle=null;
            }
            return value;
          });
        } else if (baselineAvailable()) {
          const realtime=!!realtimeSelected();
          const display=realtime&&runMode==='running'?presentation:engine;
          photo.capture(engine,async()=>{
            const capturedAt=performance.now();
            const camera=renderer.displayCamera(display,cameraMode,sensor,view);
            const paired=parallel();
            if (paired) {
              const {width,height}=profile.methods.find(item=>item.id===method);
              renderer.renderDisplay(display,camera,{width,height,showRobot:false,showRoute:false});
              if (pairedDraft.width!==width||pairedDraft.height!==height) {
                pairedDraft.width=width;
                pairedDraft.height=height;
              }
              pairedDraft.getContext('2d',{alpha:false}).drawImage(renderer.canvas,0,0);
            }
            const requestedAt=performance.now();
            const frame=await requestPhoto(display,camera,method,stream??=crypto.randomUUID(),hasRtxLooks()?rtxLook:undefined,
              realtime?'jpeg':'png');
            return {...frame,paired,capturedAt,captureMs:requestedAt-capturedAt,requestMs:performance.now()-requestedAt};
          },{realtime:realtime&&runMode==='running',now});
        }
        return;
      }
      if (!client?.context) {
        if (dirty) renderer.render(engine,cameraMode,sensor,view);
        return;
      }
      const sideBySide=parallel();
      const draw=({width,height},detailed=liveReference()||client.session?.profile?.backend==='regen')=>{
        const camera=liveReference()?renderer.displayCamera(engine,cameraMode,null,{yaw:0,pitch:0,zoom:1}):
          renderer.displayCamera(engine,cameraMode,sensor,view);
        renderer.renderDisplay(engine,camera,{width,height,showRobot:cameraMode==='chase',showRoute:false,detailed});
        return camera;
      };
      const captured=client.capture(now,size=>{
        const camera=draw(sideBySide&&!liveReference()?parallelSize:size);
        const {signal}=engine.navigation();
        const signalRegions=liveReference()?renderer.visibleSignalRegions(engine,camera,size.width/size.height):undefined;
        return {image:renderer.canvas,camera,simTick:engine.ticks,inputRevision,signalState:signal?.state,signalRegions};
      });
      if (sideBySide) {
        if (dirty||captured) {
          if (liveReference()||!captured) draw(parallelSize,false);
          originalTick=engine.ticks;
          emit('parallel-original',{simTick:originalTick,at:performance.now()});
        }
        return;
      }
      if ((dirty||captured)&&!this.displaying) {
        const size=client.session?.capture;
        if (size&&captured) {
          viewport.dataset.edenAspect='fixed';
        }
        renderer.render(engine,cameraMode,sensor,view,size);
      }
    },
  };
}
