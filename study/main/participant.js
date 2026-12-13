import {ctx,$,el,page,button,act,queue,mutate,request,setError,progress,scale,wireForm,draftValues,submit,status,saved,media,timeLeft,now,presence,conditionName,setText,timerContinuesNotice,resumeNotice,breakNotice} from './common.js';
import {getLanguage,onLanguageChange,localizedCueText} from './i18n.js';

let frame=null, timer=null, autosave=null, ready=false, pending=new Map(), serial=0, state={}, guide=false,guideIndex=0,guideMoving=false,guideRendered=-1;
export function cleanupParticipant() {
  clearInterval(timer);clearInterval(autosave);frame=null;ready=false;state={};guideIndex=0;guideMoving=false;guideRendered=-1;ctx.editorBusy=false;
  for(const request of pending.values()){clearTimeout(request.timeout);request.reject(new Error('화면이 바뀌었습니다.'));}
  pending.clear();
}
function post(type,data={}) { frame?.contentWindow?.postMessage({channel:'music-study-v1',type,...data},location.origin); }
onLanguageChange(language=>post('language',{language}));
function rpc(type,data={}) {
  return new Promise((resolve,reject)=>{
    const id=++serial,timeout=setTimeout(()=>{pending.delete(id);reject(new Error('편집기 응답을 기다리고 있습니다. 다시 시도해 주세요.'));},20000);
    pending.set(id,{resolve,reject,timeout});post(type,{id,...data});
  });
}
function currentTrial(){return ctx.session.trials[ctx.session.trialIndex];}
function conditionSteps(condition){
  const steps=ctx.protocol.conditionGuides[condition];
  if(!ctx.protocol.conditions[condition].features.suggest)return steps;
  // Display copy is shared by recommendation conditions; stored assignment/link metadata stays immutable.
  return steps.map(step=>step.id==='seed'?{...step,instructions:[step.instructions[0],
    'Suggest keywords from my clip을 눌러 영상에 맞는 키워드를 확인해 주세요. 마음에 드는 키워드를 누르면 입력칸에 들어가며, 반영하지 않아도 됩니다.',
    'Turn into prompts for my clip을 눌러 설명 후보를 확인해 주세요. 후보를 고르면 Prompt for v1에 들어가며, 아무것도 고르지 않아도 됩니다.',
    step.instructions[3]],notes:[]}:step);
}
function guideSteps(){return ctx.session.step==='condition_guide'?conditionSteps(currentTrial().condition):ctx.protocol.guide;}
function guideOffset(index=guideIndex){return guideSteps().slice(0,index).reduce((sum,step)=>sum+(step.instructions?.length||1),0);}
function guideAnchors(index=guideIndex){return (guideSteps()[index].anchors||[]).map(anchor=>({...anchor,number:anchor.number+guideOffset(index)}));}
const revisionEndNotice='7분이 끝나면 새로 생성·수정할 수 없습니다. 이미 생성 중인 음악은 완성 후 선택할 수 있습니다. 저장된 음악 중 최종 음악을 고른 뒤 설문으로 넘어가 주세요.';
async function checkpoint() {
  if(!ready||guide||ctx.session.step!=='task')return;
  return queue(async()=>{
    if(!ready||ctx.session.step!=='task')return;
    saved('저장 중…');const data=await rpc('checkpoint');
    const known=new Set(currentTrial().versions.map(v=>v.id));
    for(const audio of data.audio) if(!known.has(audio.id)) {
      await request(`/study/api/audio/${ctx.session.trialIndex}/${audio.id}`,{method:'PUT',body:audio.samples});
    }
    await mutate('checkpoint',{versions:data.versions,snapshot:data.snapshot,initialHeard:data.initialHeard});
    post('saved',{ids:currentTrial().versions.map(v=>v.id)});saved('저장 완료');
  });
}
function saveError(e){saved('저장 실패 · 다시 시도해 주세요');setError(e,e.status===409?null:checkpoint);}
async function finish(version) {
  try {
    await checkpoint();await act('finish',{version});
  } catch(e){post('release');setError(e,e.status===409?null:async()=>{await checkpoint();await act('finish',{version});});saved('저장 실패 · 다시 시도해 주세요');}
}
async function moveGuide(delta) {
  const next=guideIndex+delta;if(guideMoving||!ready||next<0||next>=guideSteps().length)return;
  guideMoving=true;hud();
  try{await rpc('guide_step',{step:guideSteps()[next].id,anchors:guideAnchors(next)});guideIndex=next;window.scrollTo(0,0);}
  finally{guideMoving=false;hud();}
}
window.addEventListener('message',e=>{
  if(!frame||e.source!==frame.contentWindow||e.origin!==location.origin||e.data?.channel!=='music-study-v1')return;
  const m=e.data;
  if(m.type==='bridge_ready') {
    post('init',{token:ctx.token,trialIndex:ctx.session.trialIndex,trial:currentTrial(),
      clip:guide?'guide.mp4':ctx.protocol.clips[currentTrial().clip].file,
      conditions:ctx.protocol.conditions,guide,guideStep:guide?guideSteps()[guideIndex].id:null,guideCondition:ctx.session.step==='condition_guide'?currentTrial().condition:null,
      guideAnchors:guide?guideAnchors():null,
      language:getLanguage(),preview:ctx.preview,serverOffset:ctx.offset,operation:ctx.operation});
  } else if(m.type==='ready') {
    state=m.state||{};ctx.operation=null;
    const enable=()=>{ready=true;post('permissions',{trial:currentTrial(),serverOffset:ctx.offset});hud();};
    if(!guide&&!ctx.connectOnly)act('task_ready',{},false).then(enable).catch(setError);else enable();
  } else if(m.type==='state') {
    const newVersion=m.state.versions>(state.versions||0),heard=m.state.initialHeard&&!state.initialHeard,busyChanged=m.state.busy!==state.busy,ratingChanged=m.state.ratings!==state.ratings;
    if(m.state.error&&!state.error){ctx.issue='editor';setError(new Error('음악 작업을 완료하지 못했습니다. 저장된 음악은 유지됩니다. 초대 메시지로 연구자에게 알려 주세요.'));}
    else if(!m.state.error&&!m.state.blocked&&ctx.issue==='editor'){ctx.issue=null;setError(null);}
    state=m.state;ctx.editorBusy=state.busy;hud();
    if(!guide&&(newVersion||heard||busyChanged||ratingChanged))checkpoint().catch(saveError);
  } else if(m.type==='guide_navigate'&&guide) {
    const next=guideSteps().findIndex(step=>step.id===m.step);
    if(next>=0)moveGuide(next-guideIndex).catch(setError);
  } else if(m.type==='reply') {
    const p=pending.get(m.id);if(p){clearTimeout(p.timeout);pending.delete(m.id);m.error?p.reject(new Error(m.error)):p.resolve(m.data);}
  } else if(m.type==='checkpoint_request') {
    checkpoint().then(()=>post('checkpoint_complete',{id:m.id})).catch(e=>{post('checkpoint_complete',{id:m.id,error:e.message});saveError(e);});
  } else if(m.type==='finish') {
    if(!guide)finish(m.version);
  } else if(m.type==='error') {ctx.issue='editor';setError(new Error(m.message));presence().catch(()=>{});}
});

function editor(isGuide=false) {
  guide=isGuide;
  frame=el('iframe',{class:'editor',title:isGuide?'편집기 사용법 안내':'음악 편집기',allow:'autoplay',
    src:`/editor/?access=${encodeURIComponent(ctx.token)}&trial=${ctx.session.trialIndex}${isGuide?'&guide=1':''}`});
  if(!guide)autosave=setInterval(()=>checkpoint().catch(saveError),8000);
  timer=setInterval(hud,400);
  return frame;
}
function hud() {
  if(guide) {
    const steps=guideSteps(),step=steps[guideIndex],last=guideIndex===steps.length-1,conditionGuide=ctx.session.step==='condition_guide';
    setText($('guideCount'),`${conditionGuide?'과제 사용법':'공통 사용법'} ${guideIndex+1} / ${steps.length}`);
    setText($('guideTitle'),step.title);
    setText($('guideHint'),last?'지금은 사용법 안내입니다. 준비되면 ‘안내 마치고 과제 시작’을 눌러 주세요.':'아래 예시에서 번호가 같은 위치를 확인해 보세요. 안내 중에는 과제 시간이 시작되지 않습니다.');
    $('guideHint').hidden=last&&!!step.startNotice;
    if(guideRendered!==guideIndex){
      const offset=guideOffset();$('guideInstructions').start=offset+1;
      $('guideInstructions').replaceChildren(...(step.instructions||[step.description]).map((text,i)=>el('li',{},
        el('span',{class:'guide-number','aria-hidden':'true',text:offset+i+1}),el('span',{text}))));
      $('guideNotes').replaceChildren(...(step.notes||[]).map(text=>el('p',{class:'hint'},text.includes('▼')?localizedCueText(text):text)));
      const notice=last?step.startNotice:null;
      $('guideTiming').hidden=!notice;
      $('guideTiming').replaceChildren(...(notice?[el('strong',{text:notice.title}),el('p',{text:notice.body}),
        el('p',{},el('strong',{text:timerContinuesNotice})),el('p',{text:revisionEndNotice}),el('p',{text:breakNotice})]:[]));
      document.querySelectorAll('.guide-parent-marker').forEach(n=>n.remove());
      for(const anchor of guideAnchors())if(anchor.frame==='parent'){
        const target=document.querySelector(anchor.target);
        if(target){target.classList.add('guide-number-target');target.append(el('span',{class:'guide-number guide-parent-marker','aria-hidden':'true',text:anchor.number}));}
      }
      guideRendered=guideIndex;
    }
    $('guidePrevious').disabled=!ready||guideMoving||guideIndex===0;
    $('guideNext').disabled=!ready||guideMoving;$('guideNext').hidden=last;
    $('guideDone').disabled=!ready||guideMoving;$('guideDone').hidden=!last;
    $('guideExampleFinish').hidden=!['finish','once','choose'].includes(step.id);
    $('guideLoading').hidden=ready;
    return;
  }
  if(ctx.session?.step!=='task')return;
  const t=currentTrial(),deadline=t.deadline,expired=deadline&&now()>=deadline*1000;
  const clock=$('clock'),note=$('taskNote'),finish=$('finishTask');
  if(clock){clock.hidden=!deadline;setText(clock,deadline?timeLeft(deadline):'');clock.classList.toggle('low',!!expired);}
  if(finish){finish.disabled=!ready||!state.versions||state.busy||state.blocked;
    setText(finish,state.view?`${state.view} 음악으로 완료`:'이 음악으로 완료');}
  const empty=$('finishEmpty');if(empty)empty.hidden=!(ready&&expired&&!state.versions&&!state.busy&&!state.blocked);
  if(note)setText(note,!ready?'편집기를 준비하고 있어요…':
    ctx.connectOnly?'서버 연결 확인 중입니다. 음악 생성은 아직 사용할 수 없습니다.':
    state.blocked?'이전 생성 상태를 연구자가 확인해야 합니다. 초대 메시지로 연구자에게 연락해 주세요.':
    expired&&!state.versions&&!state.busy?'시간 안에 완성된 음악이 없습니다. 진행 중인 요청이 없다면 결과 없이 과제를 마치고 경험에 응답할 수 있습니다.':
    expired?(state.busy?'과제 시간이 끝났습니다. 진행 중인 작업을 마치면 최종 버전을 선택해 주세요.':'과제 시간이 끝났습니다. 버전을 비교해 듣고 최종 음악을 선택해 주세요.'):
    state.busy?'음악을 준비하고 있어요. 완료되면 자동으로 저장합니다. 화면이 끊겨도 같은 링크로 돌아와 주세요.':
    !state.versions?(t.condition==='C1'?'이번 과제는 음악을 한 번만 생성합니다. 원하는 느낌을 적고 첫 음악을 만들어 주세요.':ctx.protocol.conditions[t.condition].features.suggest?'과제가 시작되었습니다. 원하는 느낌을 적고 첫 음악을 만들어 주세요. 입력·추천·생성 대기를 포함해 7분 동안 작업합니다.':'과제가 시작되었습니다. 원하는 느낌을 적고 첫 음악을 만들어 주세요. 입력·생성 대기를 포함해 7분 동안 작업합니다.'):
    t.condition==='C1'?'음악을 들어보고 오른쪽 위의 완료 버튼을 눌러 주세요. 이번 과제에는 수정 단계가 없습니다.':
    `남은 시간 동안 ${ctx.protocol.conditions[t.condition].features.regen?'음악 전체를 횟수 제한 없이 다시 만들':'원하는 구간을 횟수 제한 없이 수정할'} 수 있어요. 생성 대기도 포함되며, 만족하면 언제든 완료할 수 있어요.`);
}
function top(title,description) {
  return [progress(ctx.session.trialIndex,ctx.session.trials.length),el('div',{class:'eyebrow',text:`과제 ${ctx.session.trialIndex+1} / ${ctx.session.trials.length}`}),
    el('h1',{text:title}),description?el('p',{class:'lead',text:description}):null].filter(Boolean);
}
function conditionHelp() {
  const condition=currentTrial().condition;
  const steps=conditionSteps(condition).flatMap(step=>step.instructions).filter(text=>!text.includes('예시')&&!text.includes('지금은')&&!text.includes('아래 버튼'));
  const helpNote=el('p',{class:'hint',hidden:true,text:'연구자 화면에 문제 발생을 표시했어요. 초대 메시지로도 상황을 알려 주세요.'});
  const help=button('연구자에게 문제 알리기',async()=>{await presence(true);helpNote.hidden=false;},false);
  return el('details',{class:'help'},el('summary',{text:'사용법 보기'}),
    el('ol',{},steps.map(text=>el('li',{text}))),
    el('p',{class:'hint',text:'문제가 생기면 초대 메시지를 보낸 연구자에게 알려 주세요.'}),
    el('p',{class:'hint',text:timerContinuesNotice}),el('p',{class:'hint',text:resumeNotice}),el('p',{class:'hint',text:breakNotice}),help,helpNote);
}

export function renderParticipant() {
  const s=ctx.session,t=currentTrial(),p=ctx.protocol;
  if(s.step==='consent') {
    const check=el('input',{type:'checkbox'}),start=button('동의하고 시작하기',()=>act('consent',{agree:true}));start.disabled=true;
    check.onchange=()=>start.disabled=!check.checked;
    const resumeLink=el('input',{value:location.href,readOnly:true,hidden:true,'aria-label':'이어하기 링크'});
    const resumeStatus=el('span',{class:'hint','aria-live':'polite'});
    const copyResume=button('이어하기 링크 복사',async()=>{
      try{await navigator.clipboard.writeText(location.href);setText(resumeStatus,'링크를 복사했어요. 다시 참여할 때 사용해 주세요.');}
      catch{resumeLink.hidden=false;resumeLink.focus();resumeLink.select();}
    },false);
    page(el('div',{class:'eyebrow',text:'참여 안내'}),el('h1',{text:'짧은 영상에 어울리는 음악을 만들어 주세요.'}),
      el('p',{class:'lead',text:'짧은 영상 4개에 각각 다른 방식으로 음악을 만듭니다. 각 작업을 마친 뒤 원했던 음악과 작업 경험에 대해 짧게 답해 주세요.'}),
      el('p',{class:'hint',text:'안내와 설문을 포함해 전체 약 15~30분을 예상합니다. 진행 속도와 생성 대기에 따라 달라질 수 있습니다.'}),
      el('section',{class:'card'},el('h2',{text:'시작하기 전에'}),
        el('ul',{class:'numbered'},el('li',{text:'소리가 나는 PC 브라우저와 이어폰 또는 헤드폰을 준비해 주세요.'}),
          el('li',{text:'음악 전문 지식은 필요하지 않아요. 정답보다 본인이 원하는 결과를 만들어 주세요.'}),
          el('li',{text:'음악 결과, 입력한 설명, 사용 기록과 설문 응답은 참가자 번호로 저장되며 연구에 사용됩니다.'}),
          el('li',{text:'원하지 않으면 언제든 참여를 중단할 수 있어요. 문의는 초대 메시지를 보낸 연구자에게 해 주세요.'})),
        el('label',{class:'check'},check,'위 내용을 읽었고 연구 참여에 동의합니다.'),el('div',{class:'actions'},start)),
      el('p',{class:'footer-note',text:'네 과제 중 세 과제는 각각 최대 7분입니다. 사용법 안내를 마치고 작업 화면이 준비되면 시간이 시작되며, 입력·추천·생성 대기도 포함됩니다.'}),
      el('p',{},el('strong',{text:timerContinuesNotice})),el('p',{class:'hint',text:resumeNotice}),el('p',{class:'hint',text:breakNotice}),
      el('div',{class:'row'},copyResume,resumeStatus),resumeLink);
  } else if(s.step==='guide'&&p.guide[0]?.id==='overview') {
    const overview=p.guide[0],done=button('첫 과제 확인하기',()=>act('guide_done',{acknowledged:true}));done.id='guideDone';
    page(el('div',{class:'eyebrow',text:'전체 진행 안내'}),el('h1',{text:overview.title}),el('p',{class:'lead',text:overview.description}),
      el('section',{class:'card overview-card'},
        el('ol',{class:'overview-steps'},overview.steps.map(step=>el('li',{},el('strong',{text:step.title}),el('p',{text:step.text})))),
        el('p',{class:'hint',text:'사용법 안내와 설문 시간은 과제 시간에 포함되지 않습니다.'})),
      el('p',{class:'hint',text:overview.footer}),el('div',{class:'actions'},done));
  } else if(s.step==='guide'||s.step==='condition_guide') {
    $('app').className='task guide-page';
    const conditionGuide=s.step==='condition_guide';
    const previous=button('이전',()=>moveGuide(-1),false);previous.id='guidePrevious';
    const next=button('다음',()=>moveGuide(1));next.id='guideNext';
    const done=button(conditionGuide?'안내 마치고 과제 시작':'공통 안내 마치기',()=>act(conditionGuide?'start':'guide_done',{acknowledged:true}));done.id='guideDone';
    page(el('section',{class:'guide-bar'},
      conditionGuide?el('p',{class:'guide-context',text:`과제 ${s.trialIndex+1}/${s.trials.length} · ${conditionName(t.condition)}`}):null,
      el('div',{class:'row between'},el('span',{id:'guideCount',class:'eyebrow'}),
        el('button',{id:'guideExampleFinish',text:'이 음악으로 완료',disabled:true,class:'guide-example-finish'},
          el('span',{class:'guide-example-label',text:'완료 버튼 예시'}))),
      el('h1',{id:'guideTitle'}),el('ol',{id:'guideInstructions',class:'guide-instructions','aria-live':'polite'}),
      el('div',{id:'guideNotes'}),
      el('div',{id:'guideTiming',class:'guide-time-note',hidden:true}),
      el('div',{class:'row between'},el('span',{id:'guideHint',class:'hint'}),
        el('div',{class:'row'},previous,next,done))),
      el('p',{id:'guideLoading',class:'loading',text:'편집기 안내를 준비하고 있어요…'}),editor(true));hud();
  } else if(s.step==='intro') {
    page(...top(conditionName(t.condition),p.conditions[t.condition].description),
      el('p',{class:'hint',text:t.condition==='C1'?'이번 과제는 한 번만 생성하며, 시간 제한은 없습니다.':'이번 과제는 최대 7분입니다. 사용법 안내를 마치고 작업 화면이 준비되면 시간이 시작되며, 입력과 음악 생성 대기도 포함됩니다.'}),
      t.condition!=='C1'?el('p',{},el('strong',{text:timerContinuesNotice})):null,
      el('p',{class:'hint',text:breakNotice}),
      el('section',{class:'card'},el('span',{class:'pill',text:'25초 영상'}),
        p.clips[t.clip].placeholder?el('p',{class:'hint',text:'체험용 대체 영상입니다. 실제 연구의 네 번째 영상은 선정 후 연결합니다.'}):null,
        el('video',{class:'media',src:'/clips/'+p.clips[t.clip].file,controls:true,muted:true,preload:'metadata'}),
        el('p',{class:'hint',text:'음악을 만들 영상입니다. 원본 소리가 없는 것이 정상이에요.'}),
        el('p',{class:'hint',text:'다음 화면에서 이번 방식의 사용법을 확인합니다. 아직 과제는 시작되지 않았어요.'}),
        el('div',{class:'actions'},status(),button(p.conditionGuides?'이 과제 사용법 보기':'이 과제 시작하기',()=>act(p.conditionGuides?'condition_guide':'start')))));
  } else if(s.step==='task') {
    $('app').className='task';
    const done=button('이 음악으로 완료',async()=>{post('accept');});done.id='finishTask';done.disabled=true;
    const empty=button('음악 없이 과제 마치기',async()=>{await checkpoint();await act('finish_empty');},false);empty.id='finishEmpty';empty.hidden=true;
    page(el('div',{class:'task-bar'},el('div',{class:'task-title',text:`과제 ${s.trialIndex+1}/${s.trials.length} · ${conditionName(t.condition)}`}),
      el('div',{class:'row'},status(),el('span',{id:'clock',class:'timer'}),empty,done)),
      el('div',{id:'taskNote',class:'task-note','aria-live':'polite'}),conditionHelp(),editor());hud();
    if((ctx.pending||t.snapshot.busy)&&!ctx.operation){setError(new Error('저장된 버전부터 복구했습니다. 음악이 빠져 있다면 연구자에게 알려 주세요.'));ctx.pending=false;}
  } else if(s.step==='intent') {
    const values=draftValues(t.draft.intent);
    const noTiming=el('input',{type:'checkbox',name:'noTiming',checked:values.noTiming==='on'});
    const form=el('form',{class:'card'},p.intentions.map(([k,text])=>el('label',{class:'field'},text,
      k==='I2'?el('span',{class:'hint',text:'핵심 장면 하나만 적어도 됩니다. 특정 순간에 맞출 의도가 없었다면 아래에 표시해 주세요.'}):null,
      el('textarea',{name:k,required:true,maxLength:2000,value:values[k]||'',placeholder:'간략히 적어 주세요.'}))),
      el('label',{class:'check'},noTiming,'특정 시점에 맞출 의도는 없었습니다.'),
      el('div',{class:'actions'},status(),submit()));
    noTiming.onchange=()=>{const field=form.elements.I2;field.disabled=noTiming.checked;field.required=!noTiming.checked;};noTiming.onchange();
    page(...top('최종적으로 표현하려던 음악을 설명해 주세요.','작업 중 생각이 바뀌었다면 마지막에 원했던 방향을 기준으로, 간략히 적어 주세요.'),t.resultId?media(t.resultId):el('p',{class:'hint',text:'완성된 음악이 없는 과제입니다. 음악 결과를 평가할 수 없는 문항은 ‘판단 불가’를 골라 주세요.'}),wireForm(form,'intent'));
  } else if(s.step==='ratings') {
    const values=draftValues(t.draft.ratings),form=el('form',{class:'card'},
      p.ratings.map(([k,text])=>scale(k,text,values[k],{na:k==='P2',
        hint:k==='P2'?'특정 시점에 맞출 의도가 없었다면 ‘해당 없음’을 골라 주세요.':null})),
      el('div',{class:'actions'},status(),submit(s.trialIndex<s.trials.length-1?'저장하고 다음 과제로':'저장하고 전체 평가로')));
    page(...top('방금 만든 결과와 경험을 평가해 주세요.','최종 음악과 방금 사용한 방식을 기준으로 답해 주세요.'),t.resultId?media(t.resultId):el('p',{class:'hint',text:'완성된 음악이 없는 과제입니다. 음악 결과를 평가할 수 없는 문항은 ‘판단 불가’를 골라 주세요.'}),wireForm(form,'ratings'));
  } else if(s.step==='final') {
    const values=draftValues(s.finalDraft),survey=ctx.finalSurvey;
    const noTiming=el('input',{type:'checkbox',name:'F5_noTimingAttempt',checked:values.F5_noTimingAttempt===true});
    const experiences=el('section',{id:'finalExperiences',class:'final-experiences','aria-labelledby':'experienceTitle'},
      el('h2',{id:'experienceTitle',text:survey.title}),el('p',{class:'hint',text:survey.hint}),
      survey.questions.map(q=>el('div',{class:'experience-question'},
        el('label',{class:'field',htmlFor:q.id},q.title,el('span',{class:'hint',id:q.id+'Hint',text:q.text})),
        q.id==='F5_timingExperience'?el('label',{class:'check'},noTiming,survey.noTimingLabel):null,
        el('textarea',{id:q.id,name:q.id,required:q.required,maxLength:2000,rows:3,value:values[q.id]||'',
          'aria-describedby':q.id+'Hint',placeholder:'짧게 적어 주셔도 괜찮습니다.'}))));
    const form=el('form',{class:'card'},
      el('input',{type:'hidden',name:'finalSurveyVersion',value:survey.version}),
      el('label',{class:'field',text:'비슷한 영상을 다시 작업한다면 어떤 방식을 가장 쓰고 싶나요?'}),
      el('div',{class:'choice-list'},p.preference.map(([v,text])=>el('label',{},el('input',{type:'radio',name:'F1',value:v,checked:values.F1===v,required:true}),text))),
      el('label',{class:'field'},'그렇게 답한 가장 큰 이유를 간략히 적어 주세요.',el('textarea',{name:'F2',required:true,maxLength:2000,value:values.F2||''})),
      el('h2',{text:'각 기능은 원하는 음악을 만드는 데 어떤 영향을 주었나요?'}),
      p.featureRatings.map(([key,title])=>scale(key,title,values[key],{feature:true})),
      experiences,
      el('div',{class:'actions'},status(),submit('응답을 저장하고 마치기')));
    noTiming.onchange=()=>{const field=form.elements.F5_timingExperience;field.disabled=noTiming.checked;field.required=!noTiming.checked;};noTiming.onchange();
    page(el('div',{class:'eyebrow',text:'전체 경험 평가'}),el('h1',{text:'네 가지 방식을 모두 경험했어요.'}),wireForm(form,'final'));
  } else {
    page(el('div',{class:'success-mark',text:'✓'}),el('h1',{text:'참여해 주셔서 감사합니다.'}),
      el('p',{class:'lead',text:'네 과제의 음악, 의도와 설문 응답이 모두 저장됐어요. 이제 창을 닫아도 됩니다.'}));
  }
}
