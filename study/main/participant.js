import {ctx,$,el,page,button,act,queue,mutate,request,setError,progress,scale,wireForm,draftValues,submit,status,saved,media,timeLeft,now,presence,conditionName,setText} from './common.js';
import {getLanguage,onLanguageChange} from './i18n.js';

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
function guideSteps(){return ctx.session.step==='condition_guide'?ctx.protocol.conditionGuides[currentTrial().condition]:ctx.protocol.guide;}
function revisionIntro(condition){
  return `“수정 시작”을 누른 뒤 10분 동안 ${condition==='C2'?'음악 전체를 횟수 제한 없이 다시 만들':'원하는 구간을 횟수 제한 없이 수정할'} 수 있어요. 생성 대기도 포함됩니다.`;
}
const revisionEndNotice='시간이 끝나면 새 수정은 할 수 없어요. 생성 중인 음악은 완성 후 저장되며, 저장된 버전 중 최종 음악을 골라 주세요.';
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
  try{await rpc('guide_step',{step:guideSteps()[next].id});guideIndex=next;}
  finally{guideMoving=false;hud();}
}
window.addEventListener('message',e=>{
  if(!frame||e.source!==frame.contentWindow||e.origin!==location.origin||e.data?.channel!=='music-study-v1')return;
  const m=e.data;
  if(m.type==='bridge_ready') {
    post('init',{token:ctx.token,trialIndex:ctx.session.trialIndex,trial:currentTrial(),
      clip:guide?'guide.mp4':ctx.protocol.clips[currentTrial().clip].file,
      guide,guideStep:guide?guideSteps()[guideIndex].id:null,guideCondition:ctx.session.step==='condition_guide'?currentTrial().condition:null,
      language:getLanguage(),preview:ctx.preview,serverOffset:ctx.offset,operation:ctx.operation});
  } else if(m.type==='ready') {
    ready=true;state=m.state||{};ctx.operation=null;hud();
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
    setText($('guideHint'),['range','edit'].includes(step.id)?'예시 화면에서 직접 구간을 선택해 볼 수 있습니다. 안내 시간은 본 과제의 10분에 포함되지 않습니다.':
      ['seed','suggest','script'].includes(step.id)?'아래 버튼을 눌러 준비된 예시를 확인하거나 ‘다음’으로 넘겨 주세요. 실제 음악 생성이나 과제 시간은 시작되지 않습니다.':'지금은 예시 화면입니다. 강조된 위치를 확인하고 다음으로 넘겨 주세요. 안내 시간은 10분에 포함되지 않습니다.');
    if(guideRendered!==guideIndex){$('guideInstructions').replaceChildren(...(step.instructions||[step.description]).map(text=>el('li',{text})));guideRendered=guideIndex;}
    $('guidePrevious').disabled=!ready||guideMoving||guideIndex===0;
    $('guideNext').disabled=!ready||guideMoving;$('guideNext').hidden=last;
    $('guideDone').disabled=!ready||guideMoving;$('guideDone').hidden=!last;
    $('guideExampleFinish').hidden=!['finish','once','choose'].includes(step.id);
    $('guideExampleRevision').hidden=step.id!=='revision';
    $('guideLoading').hidden=ready;
    return;
  }
  if(ctx.session?.step!=='task')return;
  const t=currentTrial(),deadline=t.deadline,expired=deadline&&now()>=deadline*1000;
  const clock=$('clock'),note=$('taskNote'),start=$('revisionStart'),finish=$('finishTask');
  if(clock){clock.hidden=!deadline;setText(clock,deadline?timeLeft(deadline):'');clock.classList.toggle('low',!!expired);}
  if(start){start.hidden=t.condition==='C1'||!!deadline;start.disabled=!ready||!state.versions||state.busy||state.blocked;}
  if(finish){finish.disabled=!ready||!state.versions||state.busy||state.blocked;
    setText(finish,state.view?`${state.view} 음악으로 완료`:'이 음악으로 완료');}
  if(note)setText(note,!ready?'편집기를 준비하고 있어요…':
    ctx.connectOnly?'서버 연결 확인 중입니다. 음악 생성은 아직 사용할 수 없습니다.':
    state.blocked?'이전 생성 상태를 연구자가 확인해야 합니다. 초대 메시지로 연구자에게 연락해 주세요.':
    expired?(state.busy?'수정 시간이 끝났습니다. 진행 중인 작업을 마치면 최종 버전을 선택해 주세요.':'수정 시간이 끝났습니다. 버전을 비교해 듣고 최종 음악을 선택해 주세요.'):
    state.busy?'음악을 준비하고 있어요. 완료되면 자동으로 저장합니다. 화면이 끊겨도 같은 링크로 돌아와 주세요.':
    !state.versions?(t.condition==='C1'?'이번 과제는 음악을 한 번만 생성합니다. 원하는 느낌을 적고 첫 음악을 만들어 주세요.':'먼저 원하는 느낌을 적고 첫 음악을 만들어 주세요. 이후 “수정 시작”을 누르면 수정할 수 있어요.'):
    t.condition==='C1'?'음악을 들어보고 오른쪽 위의 완료 버튼을 눌러 주세요. 이번 과제에는 수정 단계가 없습니다.':
    !deadline?`${revisionIntro(t.condition)} ${revisionEndNotice}`:
    `남은 시간 동안 ${t.condition==='C2'?'음악 전체를 횟수 제한 없이 다시 만들':'원하는 구간을 횟수 제한 없이 수정할'} 수 있어요. 생성 대기도 포함되며, 만족하면 언제든 완료할 수 있어요.`);
}
function top(title,description) {
  return [progress(ctx.session.trialIndex),el('div',{class:'eyebrow',text:`과제 ${ctx.session.trialIndex+1} / 3`}),
    el('h1',{text:title}),description?el('p',{class:'lead',text:description}):null].filter(Boolean);
}
function conditionHelp() {
  const condition=currentTrial().condition;
  const steps=['원하는 음악 느낌을 한국어나 영어로 적고 Generate를 누르세요. Write the script가 먼저 나오면, 눌러서 설명을 확인한 뒤 Generate를 누르세요.',
    'Play를 눌러 첫 음악을 들어보세요.'];
  if(condition!=='C1')steps.push(revisionIntro(condition));
  if(condition==='C2')steps.push('Change the description을 눌러 설명을 바꾸고, Regenerate로 음악 전체를 다시 만드세요.');
  if(condition==='C3')steps.push('파형에서 바꿀 부분을 드래그하고 원하는 변화를 적은 뒤 Regenerate로 해당 구간을 수정하세요.');
  if(condition!=='C1')steps.push(revisionEndNotice);
  steps.push(condition==='C1'?'청취를 마치면 오른쪽 위 완료 버튼을 누르세요.':
    '위쪽 v1, v2 등의 버튼으로 버전을 골라 비교해 듣고, 사용할 버전을 연 상태에서 오른쪽 위 완료 버튼을 누르세요.');
  const helpNote=el('p',{class:'hint',hidden:true,text:'연구자 화면에 문제 발생을 표시했어요. 초대 메시지로도 상황을 알려 주세요.'});
  const help=button('연구자에게 문제 알리기',async()=>{await presence(true);helpNote.hidden=false;},false);
  return el('details',{class:'help'},el('summary',{text:'사용법 보기'}),
    el('ol',{},steps.map(text=>el('li',{text}))),
    el('p',{class:'hint',text:'문제가 생기면 초대 메시지를 보낸 연구자에게 알려 주세요. 같은 링크로 돌아오면 저장된 작업을 이어갈 수 있으며, 수정 시간은 초기화되지 않습니다.'}),help,helpNote);
}

export function renderParticipant() {
  const s=ctx.session,t=currentTrial(),p=ctx.protocol;
  if(s.step==='consent') {
    const check=el('input',{type:'checkbox'}),start=button('동의하고 시작하기',()=>act('consent',{agree:true}));start.disabled=true;
    check.onchange=()=>start.disabled=!check.checked;
    page(el('div',{class:'eyebrow',text:'참여 안내'}),el('h1',{text:'짧은 영상에 어울리는 음악을 만들어 주세요.'}),
      el('p',{class:'lead',text:'짧은 영상 3개에 각각 다른 방식으로 음악을 만듭니다. 각 작업을 마친 뒤 원했던 음악과 작업 경험에 대해 짧게 답해 주세요.'}),
      el('section',{class:'card'},el('h2',{text:'시작하기 전에'}),
        el('ul',{class:'numbered'},el('li',{text:'소리가 나는 PC 브라우저와 이어폰 또는 헤드폰을 준비해 주세요.'}),
          el('li',{text:'음악 전문 지식은 필요하지 않아요. 정답보다 본인이 원하는 결과를 만들어 주세요.'}),
          el('li',{text:'음악 결과, 입력한 설명, 사용 기록과 설문 응답은 참가자 번호로 저장되며 연구에 사용됩니다.'}),
          el('li',{text:'원하지 않으면 언제든 참여를 중단할 수 있어요. 문의는 초대 메시지를 보낸 연구자에게 해 주세요.'})),
        el('label',{class:'check'},check,'위 내용을 읽었고 연구 참여에 동의합니다.'),el('div',{class:'actions'},start)),
      el('p',{class:'footer-note',text:'세 과제 중 두 과제에는 각각 최대 10분의 수정 시간이 있습니다. 사용법 안내, 최초 음악 생성·청취, 설문 시간이 추가됩니다.'}));
  } else if(s.step==='guide'||s.step==='condition_guide') {
    $('app').className='task guide-page';
    const conditionGuide=s.step==='condition_guide';
    const previous=button('이전',()=>moveGuide(-1),false);previous.id='guidePrevious';
    const next=button('다음',()=>moveGuide(1));next.id='guideNext';
    const done=button(conditionGuide?'안내 마치고 과제 시작':'공통 안내 마치기',()=>act(conditionGuide?'start':'guide_done',{acknowledged:true}));done.id='guideDone';
    page(el('section',{class:'guide-bar'},
      conditionGuide?el('p',{class:'guide-context',text:`과제 ${s.trialIndex+1}/3 · ${conditionName(t.condition)}`}):null,
      el('div',{class:'row between'},el('span',{id:'guideCount',class:'eyebrow'}),
        el('button',{id:'guideExampleRevision',text:'수정 시작',disabled:true,class:'guide-example-finish'},
          el('span',{class:'guide-example-label',text:'수정 시작 버튼 예시'})),
        el('button',{id:'guideExampleFinish',text:'이 음악으로 완료',disabled:true,class:'guide-example-finish'},
          el('span',{class:'guide-example-label',text:'완료 버튼 예시'}))),
      el('h1',{id:'guideTitle'}),el('ol',{id:'guideInstructions',class:'guide-instructions','aria-live':'polite'}),
      el('div',{class:'row between'},el('span',{id:'guideHint',class:'hint'}),
        el('div',{class:'row'},previous,next,done))),
      el('p',{id:'guideLoading',class:'loading',text:'편집기 안내를 준비하고 있어요…'}),editor(true));hud();
  } else if(s.step==='intro') {
    page(...top(conditionName(t.condition),p.conditions[t.condition].description),
      el('section',{class:'card'},el('span',{class:'pill',text:'25초 영상'}),
        el('video',{class:'media',src:'/clips/'+p.clips[t.clip].file,controls:true,muted:true,preload:'metadata'}),
        el('p',{class:'hint',text:'음악을 만들 영상입니다. 원본 소리가 없는 것이 정상이에요.'}),
        el('p',{class:'hint',text:p.conditionGuides?'다음 화면에서 이번 방식의 사용법을 확인합니다. 아직 과제는 시작되지 않았어요.':t.condition==='C1'?'음악을 한 번만 생성하고 평가합니다. 수정 단계는 없습니다.':`첫 음악을 만든 뒤 ${revisionIntro(t.condition)} ${revisionEndNotice}`}),
        el('div',{class:'actions'},status(),button(p.conditionGuides?'이 과제 사용법 보기':'이 과제 시작하기',()=>act(p.conditionGuides?'condition_guide':'start')))));
  } else if(s.step==='task') {
    $('app').className='task';
    const start=button('수정 시작',async()=>{await checkpoint();await act('revision_start',{},false);post('permissions',{trial:currentTrial(),serverOffset:ctx.offset});hud();});start.id='revisionStart';start.disabled=true;
    const done=button('이 음악으로 완료',async()=>{post('accept');});done.id='finishTask';done.disabled=true;
    page(el('div',{class:'task-bar'},el('div',{class:'task-title',text:`과제 ${s.trialIndex+1}/3 · ${conditionName(t.condition)}`}),
      el('div',{class:'row'},status(),el('span',{id:'clock',class:'timer'}),start,done)),
      el('div',{id:'taskNote',class:'task-note','aria-live':'polite'}),conditionHelp(),editor());hud();
    if((ctx.pending||t.snapshot.busy)&&!ctx.operation){setError(new Error('저장된 버전부터 복구했습니다. 음악이 빠져 있다면 연구자에게 알려 주세요.'));ctx.pending=false;}
  } else if(s.step==='intent') {
    const values=draftValues(t.draft.intent);
    const form=el('form',{class:'card'},p.intentions.map(([k,text])=>el('label',{class:'field'},text,
      k==='I2'?el('span',{class:'hint',text:'정확한 시간 대신 장면을 설명해도 됩니다. 특별한 변화를 원하지 않았다면 ‘변화 의도 없음’이라고 적어 주세요.'}):null,
      el('textarea',{name:k,required:true,maxLength:2000,value:values[k]||'',placeholder:'간략히 적어 주세요.'}))),
      el('div',{class:'actions'},status(),submit()));
    page(...top('최종적으로 표현하려던 음악을 설명해 주세요.','작업 중 생각이 바뀌었다면 마지막에 원했던 방향을 기준으로, 간략히 적어 주세요.'),media(t.resultId),wireForm(form,'intent'));
  } else if(s.step==='ratings') {
    const values=draftValues(t.draft.ratings),form=el('form',{class:'card'},
      p.ratings.map(([k,text])=>scale(k,text,values[k],{na:k==='P2',
        hint:k==='P2'?'특별한 음악적 변화를 원하지 않았다면 ‘해당 없음’을 골라 주세요.':null})),
      el('div',{class:'actions'},status(),submit(s.trialIndex<2?'저장하고 다음 과제로':'저장하고 전체 평가로')));
    page(...top('방금 만든 결과와 경험을 평가해 주세요.','최종 음악과 방금 사용한 방식을 기준으로 답해 주세요.'),media(t.resultId),wireForm(form,'ratings'));
  } else if(s.step==='final') {
    const values=draftValues(s.finalDraft),form=el('form',{class:'card'},
      el('label',{class:'field',text:'비슷한 영상을 다시 작업한다면 어떤 방식을 가장 쓰고 싶나요?'}),
      el('div',{class:'choice-list'},p.preference.map(([v,text])=>el('label',{},el('input',{type:'radio',name:'F1',value:v,checked:values.F1===v,required:true}),p.conditions[v]?conditionName(v):text))),
      el('label',{class:'field'},'그렇게 답한 가장 큰 이유를 한두 문장으로 적어 주세요.',el('textarea',{name:'F2',required:true,maxLength:2000,value:values.F2||''})),
      el('div',{class:'actions'},status(),submit('응답을 저장하고 마치기')));
    page(el('div',{class:'eyebrow',text:'마지막 두 문항'}),el('h1',{text:'세 가지 방식을 모두 경험했어요.'}),wireForm(form,'final'));
  } else {
    page(el('div',{class:'success-mark',text:'✓'}),el('h1',{text:'참여해 주셔서 감사합니다.'}),
      el('p',{class:'lead',text:'세 과제의 음악, 의도와 설문 응답이 모두 저장됐어요. 이제 창을 닫아도 됩니다.'}),
      ctx.preview?el('p',{class:'footer-note'},el('a',{href:'/admin/',text:'연구자 화면에서 결과 확인하기'})):null);
  }
}
