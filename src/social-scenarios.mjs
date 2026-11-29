export const socialScenarios=[
  {id:'social-head-on',name:'窄道迎面会车',encounter:'head-on'},
  {id:'social-overtake',name:'同向跟随与超越',encounter:'overtake'},
  {id:'social-cross-flow',name:'交叉人流协商',encounter:'cross-flow'},
  {id:'social-group',name:'同行群体绕行',encounter:'group'},
  {id:'social-queue',name:'候车排队通行',encounter:'queue'},
  {id:'social-occlusion',name:'遮挡后行人出现',encounter:'occlusion'},
  {id:'social-signal',name:'信控横道与来车',encounter:'signal'},
  {id:'social-yield',name:'无灯横道安全间隙',encounter:'yield'},
].map(s=>({...s,density:1.3,slack:1.65,social:true}));

export const nativeSocialScenarios=[
  {id:'social-merge',name:'侧向人流并入',encounter:'merge',participants:2},
  {id:'social-stop-resume',name:'前方行人突然驻足',encounter:'stop-resume'},
  {id:'social-bidirectional',name:'双向人流交会',encounter:'bidirectional',participants:4},
].map(s=>({...s,density:1.4,slack:1.75,social:true}));

export const encounterMinimum=scenario=>scenario.participants??
  ({'cross-flow':2,group:2,queue:3}[scenario.encounter]??1);
