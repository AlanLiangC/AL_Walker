export const socialScenarios=[
  {id:'social-head-on',name:'窄道迎面会车',encounter:'head-on'},
  {id:'social-overtake',name:'同向跟随与超越',encounter:'overtake'},
  {id:'social-cross-flow',name:'交叉人流协商',encounter:'cross-flow'},
  {id:'social-group',name:'同行群体绕行',encounter:'group'},
  {id:'social-queue',name:'候车排队通行',encounter:'queue'},
  {id:'social-occlusion',name:'遮挡后行人出现',encounter:'occlusion'},
  {id:'social-signal',name:'信控横道与来车',encounter:'signal'},
  {id:'social-yield',name:'无灯横道安全间隙',encounter:'yield'},
  {id:'social-merge',name:'侧向人流并入',encounter:'merge',participants:2},
  {id:'social-stop-resume',name:'前方行人突然驻足',encounter:'stop-resume'},
  {id:'social-bidirectional',name:'双向人流交会',encounter:'bidirectional',participants:4},
  {id:'social-stop',name:'停牌横道停稳礼让',encounter:'stop'},
  {id:'social-guard',name:'学区护学横道通行',encounter:'guard'},
  {id:'social-chat-circle',name:'驻足交谈圈绕行',encounter:'chat-circle',participants:3},
  {id:'social-hesitate-uturn',name:'行人犹豫折返避让',encounter:'hesitate-uturn'},
  {id:'social-bottleneck',name:'窄道瓶颈交替通行',encounter:'bottleneck',participants:2},
  {id:'social-cyclist-pass',name:'共享通道骑行者会车',encounter:'cyclist-pass'},
  {id:'social-cafe-line',name:'沿街排队与慢行礼让',encounter:'cafe-line',participants:3},
  {id:'social-jaywalk-trap',name:'粗略引导寻斑马线过街',encounter:'jaywalk-trap',participants:2},
  {id:'social-sidewalk-detour',name:'占道窄缝动态会车绕行',encounter:'sidewalk-detour',participants:2},
  {id:'social-mixed-rush',name:'人车混行复杂路口协商',encounter:'mixed-rush',participants:3},
  {id:'social-night-glare',name:'恶劣能见度社交人群避让',encounter:'night-glare',participants:3},
].map(s=>({...s,density:1.45,slack:1.78,social:true}));

export const nativeSocialScenarios=[];

export const crossingEncounters=['signal','yield','stop','guard'];

export const encounterMinimum=scenario=>scenario.participants??
  ({'cross-flow':2,group:2,queue:3,'chat-circle':3,bottleneck:2,'cafe-line':3,
    'jaywalk-trap':1,'sidewalk-detour':1,'mixed-rush':2,'night-glare':2}[scenario.encounter]??1);
