/* Editor integration; the guided example lives in editor-guide.js. Protocol: music-study-v1.
   All final/snapshot audio comes from the post-splice editor buffers (float32).
   The shared index.html is never rewritten on disk. */
(() => {
  const CHANNEL='music-study-v1';
  let config=null,initializing=false,initialized=false,committing=false,heard=false,listening=null,heardRanges=[];
  let known=new Set(),lastState='',originalUI,originalRun,offset=0,guide=null,recovery=null,locale=null,enforcePolicy=()=>{};
  let finishPanel=null,finishHint=null,finishButton=null,reviewButton=null,generationActions=null;
  const parentSaves=new Map();let saveSerial=0;
  function saveBeforeOperation(){
    return new Promise((resolve,reject)=>{const id=++saveSerial;
      const timer=setTimeout(()=>{parentSaves.delete(id);reject(Error('작업 저장을 확인하지 못했습니다. 연결을 확인해 주세요.'));},25000);
      parentSaves.set(id,{resolve,reject,timer});send('checkpoint_request',{id});
    });
  }
  const send=(type,data={})=>parent.postMessage({channel:CHANNEL,type,...data},location.origin);
  const tickNow=()=>Date.now()+offset;
  const versionMeta=v=>{
    const {buffer,peaks,wave,fromRoot,rating,...meta}=v;
    return JSON.parse(JSON.stringify(meta));
  };
  function observeListening(){
    if(!listening)return;
    const end=Math.min(listening.to,listening.from+Math.max(0,actx.currentTime-listening.at));
    const ranges=[...heardRanges,[listening.from,end]].sort((a,b)=>a[0]-b[0]),merged=[];
    for(const r of ranges){const last=merged.at(-1);if(last&&r[0]<=last[1]+.01)last[1]=Math.max(last[1],r[1]);else merged.push([...r]);}
    heardRanges=merged;heard=heard||merged.reduce((n,r)=>n+r[1]-r[0],0)>=S.dur-.25;
  }
  function canModify(){
    if(!initialized||committing||recovery?.locked)return false;
    if(window.__studyHealth?.studyConnectOnly)return false;
    if(config.guide)return false;
    if(!config.trial.startedAt)return false;
    if(config.trial.condition==='C1')return !S.versions.length;
    return !!config.trial.deadline&&tickNow()<config.trial.deadline*1000;
  }
  function setupFinishActions(){
    const style=document.createElement('style');
    style.textContent='.study-finish-panel{border:1px solid #bfdbfe;background:#eff6ff;border-radius:10px;padding:14px;margin-top:12px}.study-finish-panel p{margin:0 0 10px;font-size:14px;line-height:1.6;color:#334155}.study-finish-actions{display:flex;gap:10px;flex-wrap:wrap;align-items:center}.study-finish-actions .study-finish-button{flex:1;background:#2563eb;border-color:#2563eb;color:white;min-height:42px}.study-finish-actions .study-finish-button:hover:not(:disabled){background:#1d4ed8}.study-finish-actions button:disabled{cursor:default;opacity:.5}.study-generation-actions{margin-left:auto;min-width:0}.study-generation-actions.has-finish{width:460px;max-width:100%}.study-generation-actions>#gen{width:100%}';
    document.head.append(style);
    generationActions=el('div','study-generation-actions');generationActions.id='studyGenerationActions';
    $('gen').before(generationActions);generationActions.append($('gen'));
    finishPanel=el('div','study-finish-panel');finishPanel.id='studyFinishPanel';finishPanel.hidden=true;
    finishHint=el('p');finishHint.id='studyFinishHint';
    finishButton=el('button','study-finish-button');finishButton.id='studyFinishButton';finishButton.type='button';finishButton.onclick=accept;
    reviewButton=el('button');reviewButton.id='studyReviewButton';reviewButton.type='button';
    reviewButton.onclick=()=>{if(!reviewButton.disabled){go('version',S.view);play(cur().buffer,0);}};
    const actions=el('div','study-finish-actions');actions.append(finishButton,reviewButton);finishPanel.append(finishHint,actions);
  }
  function updateFinishActions(){
    if(!finishPanel)return;
    const version=cur(),seed=S.screen==='seed';
    finishPanel.hidden=!initialized||!version||!['seed','version'].includes(S.screen);
    generationActions.classList.toggle('has-finish',seed&&!finishPanel.hidden);
    if(finishPanel.hidden)return;
    const action=seed?$('gen'):can('range')?$('edit'):$('toSeed');
    if(finishPanel.previousElementSibling!==action)action.after(finishPanel);
    locale.setText(finishHint,can('regen')?'다시 만들기는 선택입니다. 지금 음악이 마음에 들면 이 버전으로 과제를 마칠 수 있습니다.':
      can('range')?'추가 수정은 선택입니다. 지금 음악이 마음에 들면 이 버전으로 과제를 마칠 수 있습니다.':'음악을 확인한 뒤 이 버전으로 과제를 마칠 수 있습니다.');
    locale.setText(finishButton,`${version.id} 음악으로 완료`);
    locale.setText(reviewButton,'현재 음악 다시 듣기');reviewButton.hidden=!seed;
    finishButton.disabled=reviewButton.disabled=!!(S.busy||committing||recovery?.locked);
  }
  function enforce(){
    if(!config)return;
    if(!config.guide)S.cond=config.trial.condition;
    for(const id of ['cond','pid','exportWav','exportLog','clipBtn','clipDemo','acceptBtn','finish'])if($(id))$(id).hidden=true;
    // Study completion belongs to the outer page; preserve all version navigation.
    for(const button of $('steps')?.querySelectorAll('button')||[]){
      if(/^Done(?: ✓)?$/.test(button.textContent)){
        button.hidden=true;
        if(button.previousElementSibling?.tagName==='I')button.previousElementSibling.hidden=true;
      }
    }
    if(guide){guide.enforce();enforcePolicy();return;}
    enforcePolicy();
    if($('projName'))$('projName').hidden=true;
    if($('clipName'))locale.setText($('clipName'),S.clipName?`${Math.round(S.dur)}초 영상`:'');
    if(!canModify()){
      for(const id of ['gen','edit','suggestBtn','clipChipsBtn','rangeChipsBtn','editSuggestBtn','toSeed','wholeBtn','instr','intent','prompt','script','abrupt','change'])if($(id))$(id).disabled=true;
    }
    if(!canModify())for(const button of document.querySelectorAll('#seedChips button,#editChips button,#sugg button,#editSugg button'))button.disabled=true;
    if(window.__studyHealth?.studyConnectOnly&&$('suggestBtn'))$('suggestBtn').disabled=true;
    if($('doneNote'))$('doneNote').hidden=true;
    updateFinishActions();
  }
  function report(){
    if(!initialized)return;
    observeListening();
    enforce();
    const state={versions:S.versions.length,busy:S.busy,view:cur()?.id,initialHeard:heard,blocked:!!recovery?.locked,error:!!S.err,
      ratings:JSON.stringify(S.versions.map(v=>[v.id,v.rating??null]))};
    const key=JSON.stringify(state);if(key!==lastState){lastState=key;send('state',{state});}
  }
  function snapshot(){
    const inputs={};for(const id of ['prompt','intent','instr','script','abrupt','change'])if($(id))inputs[id]=$(id).value;
    return {view:S.view,screen:S.screen,sel:S.sel,script:S.script,analysis:S.analysis,events:S.log.slice(),heardRanges,
      versionRatings:Object.fromEntries(S.versions.filter(v=>v.rating!=null).map(v=>[v.id,v.rating])),
      waitingMs:S.waitMs,sessionMs:Date.now()-S.t0,busy:S.busy,inputs,backend:modelName||'mock',
      suggestions:S.suggestions,suggestFollow:S.suggestFollow,chosen:S.chosen,editSuggestions:S.editSuggestions,editChosen:S.editChosen,
      clipChips:S.clipChips,rangeChips:S.rangeChips,rangeChipsFor:S.rangeChipsFor,studyCondition:config.trial.condition,features:config.conditions[config.trial.condition].features};
  }
  function checkpoint(){
    return {versions:S.versions.map(versionMeta),initialHeard:heard,snapshot:snapshot(),
      audio:S.versions.filter(v=>!known.has(v.id)).map(v=>({id:v.id,samples:v.buffer.getChannelData(0).slice().buffer}))};
  }
  function accept(){
    if(!initialized||config.guide||S.busy||!cur()||committing||recovery?.locked)return;
    if(!config.guide){committing=true;stop();}
    send('finish',{version:cur().id});enforce();
  }
  async function init(data){
    if(initializing||initialized)return;initializing=true;config=data;offset=data.serverOffset||0;
    locale=await import(window.__studyPath('/assets/i18n.js'));locale.setLanguage(data.language||'ko',{persist:false});
    const originalToast=toast;
    toast=function(){
      const message=S.err,label=S.busyLabel;
      try{S.err=locale.translate(message);S.busyLabel=locale.translate(label);originalToast();}
      finally{S.err=message;S.busyLabel=label;}
    };
    locale.onLanguageChange(()=>{toast();enforce();});
    if(typeof S!=='object'||typeof ui!=='function'||typeof addVersion!=='function'||!$('videoFile')?.onchange)throw Error('편집기 연결 규격이 바뀌었습니다. 연구자에게 알려 주세요.');
    for(let i=0;i<100&&!window.__studyHealth;i++)await new Promise(r=>setTimeout(r,100));
    if(!window.__studyHealth||window.__studyHealth.error||(!data.guide&&!data.preview&&!window.__studyHealth.model))throw Error('음악 서버를 확인하지 못했습니다. 연구자에게 알려 주세요.');
    enforcePolicy=(await import(window.__studyPath('/assets/editor-policy.js'))).installPolicy(data.conditions);
    if(!data.guide)setupFinishActions();
    S.cond=data.trial.condition;$('pid').value='';
    originalUI=ui;ui=function(){originalUI();enforce();};
    originalRun=run;run=async function(kind,fn,label){
      if(['generate','edit','compose','suggest','suggest_edit'].includes(kind)&&!canModify())throw Error('과제 준비 상태와 남은 시간을 확인해 주세요.');
      return recovery?recovery.run(kind,fn,label,originalRun):originalRun(kind,fn,label);
    };
    $('finish').onclick=accept;
    const response=await fetch('/clips/'+encodeURIComponent(data.clip));if(!response.ok)throw Error('영상을 불러오지 못했습니다.');
    const blob=await response.blob();
    const loaded=new Promise((resolve,reject)=>{vid.addEventListener('loadedmetadata',resolve,{once:true});vid.addEventListener('error',()=>reject(Error('영상을 재생할 수 없습니다.')),{once:true});});
    const file=new File([blob],data.clip,{type:'video/mp4'});
    const restoreAnalysis=!data.guide&&!!data.trial.snapshot?.analysis,analyzeEnabled=canAnalyze;
    if(restoreAnalysis)canAnalyze=false;
    if(typeof loadClip==='function')loadClip(file);
    else $('videoFile').onchange({target:{files:[file],value:''}});
    await loaded;
    if(restoreAnalysis)canAnalyze=analyzeEnabled;
    if(S.analysisPending)await S.analysisPending;
    if(!data.guide){
      const t=data.trial,snap=t.snapshot||{};
      heardRanges=snap.heardRanges||[];
      for(const meta of t.versions){
        const r=await fetch(`/study/api/audio/${data.trialIndex}/${meta.id}`);if(!r.ok)throw Error('저장된 음악을 복구하지 못했습니다.');
        const samples=new Float32Array(await r.arrayBuffer());
        const buffer=new AudioBuffer({numberOfChannels:1,length:samples.length,sampleRate:SR});buffer.copyToChannel(samples,0);
        addVersion({...meta,rating:snap.versionRatings?.[meta.id]??meta.rating,buffer});known.add(meta.id);
      }
      if(t.versions.length){
        S.view=Number.isInteger(snap.view)?Math.min(Math.max(0,snap.view),S.versions.length-1):S.versions.length-1;
        S.screen=['seed','version','accept'].includes(snap.screen)?snap.screen:'version';
      }
      for(const key of ['sel','script','analysis','suggestions','chosen','editSuggestions','editChosen','suggestFollow','clipChips','rangeChips','rangeChipsFor'])if(snap[key]!=null)S[key]=snap[key];
      for(const [id,value] of Object.entries(snap.inputs||{}))if($(id))$(id).value=value;
      S.log=snap.events||S.log;S.waitMs=snap.waitingMs||0;S.t0=t.startedAt?t.startedAt*1000:Date.now();
      heard=!!t.initialHeard;
      const originalPlay=play,originalStop=stop;
      stop=function(){observeListening();listening=null;originalStop();};
      play=function(...args){originalPlay(...args);if(S.playId==='v1')listening={from:args[1]||0,to:args[2]||S.dur,at:actx.currentTime};};
    }
    if(data.guide){guide=(await import(window.__studyPath('/assets/editor-guide.js'))).setupGuide({condition:data.guideCondition||'C1',onNavigate:step=>send('guide_navigate',{step})});guide.show(data.guideStep,data.guideAnchors);}
    else if(!data.preview){
      recovery=(await import(window.__studyPath('/assets/editor-recovery.js'))).setupRecovery(saveBeforeOperation);
      const originalAdd=addVersion;addVersion=function(v){recovery.added(v);return originalAdd(v);};
    }
    initialized=true;log('study_policy',{condition:data.trial.condition,features:data.conditions[data.trial.condition].features,upstreamCondition:data.conditions[data.trial.condition].upstreamCondition});ui();document.getElementById('studyLoadingStyle')?.remove();
    send('ready',{state:{versions:S.versions.length,busy:S.busy,initialHeard:heard}});report();
    if(data.operation&&recovery)recovery.resume(data.operation).catch(err=>send('error',{message:err.message}));
  }
  window.addEventListener('message',async e=>{
    if(e.origin!==location.origin||e.source!==parent||e.data?.channel!==CHANNEL)return;
    const m=e.data;
    try{
      if(m.type==='init')await init(m);
      else if(m.type==='language'&&locale)locale.setLanguage(m.language,{persist:false});
      else if(m.type==='checkpoint_complete'){
        const p=parentSaves.get(m.id);if(p){clearTimeout(p.timer);parentSaves.delete(m.id);m.error?p.reject(Error(m.error)):p.resolve();}
      }
      else if(m.type==='guide_step'&&initialized&&guide){guide.show(m.step,m.anchors);send('reply',{id:m.id,data:{step:m.step}});}
      else if(m.type==='checkpoint'&&initialized&&!config.guide)send('reply',{id:m.id,data:checkpoint()});
      else if(m.type==='saved'){known=new Set(m.ids);}
      else if(m.type==='permissions'){config.trial=m.trial;offset=m.serverOffset;ui();}
      else if(m.type==='accept')accept();
      else if(m.type==='release'){committing=false;ui();}
    }catch(err){
      if(m.id)send('reply',{id:m.id,error:err.message});else send('error',{message:err.message});
    }
  });
  setInterval(report,150);
  send('bridge_ready');
})();
