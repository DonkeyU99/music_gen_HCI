import {translate} from './i18n.js';
import {ctx,$,el,page,json,button,setError,timeLeft,conditionName,setText,routePath,timerContinuesNotice,resumeNotice,breakNotice} from './common.js';
import {recruitmentSection,paintRecruitment,replacementControls} from './admin-recruitment.js';
import {paintResults} from './admin-results.js';

const steps={consent:'입장 전',guide:'전체 진행 안내',intro:'과제 안내',condition_guide:'과제 사용법',task:'음악 작업',intent:'의도 기록',ratings:'과제 평가',final:'전체 평가',done:'완료',e1:'어울림 평가',e2:'의도 평가',break:'휴식'};
let refreshTimer,latest=null;
window.addEventListener('hashchange',()=>{
  if(['/admin','/admin/'].includes(routePath())&&location.hash.startsWith('#access='))renderAdmin().catch(setError);
});
function chooseSlot(counts){const min=Math.min(...counts),slots=counts.map((n,i)=>n===min?i+1:null).filter(Boolean);return slots[crypto.getRandomValues(new Uint32Array(1))[0]%slots.length];}
function copyLink(url,label='링크 복사'){
  const value=new URL(url,location.origin).href;
  return button(label,async()=>{$('inviteOutput').value=value;try{await navigator.clipboard.writeText(value);}catch{const box=$('inviteOutput');box.value=value;box.focus();box.select();}},false);
}
function table(headers,rows){
  return el('div',{class:'table-wrap'},el('table',{},el('thead',{},el('tr',{},headers.map(x=>el('th',{text:x})))),
    el('tbody',{},rows.map(row=>el('tr',{},row.map(x=>el('td',{},x)))))));
}
export async function renderAdmin(){
  clearInterval(refreshTimer);$('app').className='wide';
  let access=new URLSearchParams(location.hash.slice(1)).get('access');
  if(location.hash)history.replaceState(history.state,'',location.pathname+location.search);
  if(access){
    try{await json('/study/api/admin/access',{method:'POST',body:{token:access}});}
    catch(e){if(e.status!==401)throw e;return accessRequired(true);}
    finally{access=null;}
  }
  let overview;
  try{overview=await json('/study/api/admin/overview');}
  catch(e){if(e.status!==401)throw e;return accessRequired();}
  const group=el('select',{name:'group'},ctx.protocol.groups.map((_,i)=>el('option',{value:i+1,text:`배정 칸 ${i+1}`})));
  const leastUsed=rows=>ctx.protocol.groups.map((_,i)=>rows.filter(p=>p.group===i+1).length);
  const counts=leastUsed(overview.participants);group.value=String(chooseSlot(counts));
  const pid=el('input',{type:'text',name:'id',placeholder:'P01',required:true,pattern:'P[0-9]{2,4}',value:nextId(overview.participants,'P')});
  const sequence=el('p',{class:'hint'});
  group.onchange=()=>setText(sequence,ctx.protocol.groups[Number(group.value)-1].map(([c,v])=>`${conditionName(c)} · ${ctx.protocol.clips[v].title}`).join(' → '));
  group.onchange();
  const invite=el('form',{class:'admin-form'},el('label',{},'참가자 번호',pid),el('label',{},'배정 칸',group),el('button',{type:'submit',class:'primary',text:'참가자 링크 만들기'}));
  invite.onsubmit=async e=>{
    e.preventDefault();const b=invite.querySelector('button');b.disabled=true;
    try{const r=await json('/study/api/admin/participants',{method:'POST',body:{id:pid.value,group:Number(group.value)}});showLink(r.url);await refresh();pid.value=nextId(latest.participants,'P');const counts=leastUsed(latest.participants);group.value=String(chooseSlot(counts));group.onchange();}
    catch(err){setError(err);}finally{b.disabled=false;}
  };
  const lid=el('input',{type:'text',placeholder:'L01',value:nextId(overview.listeners,'L'),required:true,pattern:'L[0-9]{2,4}'});
  const listenerForm=el('form',{class:'admin-form'},el('label',{},'청취자 번호',lid),el('button',{type:'submit',text:'청취자 링크 만들기'}));
  listenerForm.onsubmit=async e=>{
    e.preventDefault();const b=listenerForm.querySelector('button');b.disabled=true;
    try{const r=await json('/study/api/admin/listeners',{method:'POST',body:{id:lid.value}});showLink(r.url);await refresh();lid.value=nextId(latest.listeners,'L');}
    catch(err){setError(err);}finally{b.disabled=false;}
  };
  page(el('div',{class:'row between'},el('div',{},el('div',{class:'eyebrow',text:'연구자 관리'}),el('h1',{text:'진행과 결과를 한눈에.'})),el('div',{class:'row'},button('새로고침',refresh,false),!ctx.preview?button('관리자 공유 링크 복사',copyResearcherLink,false):null,!ctx.preview?button('로그아웃',async()=>{await json('/study/api/admin/logout',{method:'POST',body:{}});clearInterval(refreshTimer);accessRequired();},false):null)),
    !ctx.preview?el('div',{},el('p',{id:'researcherLinkStatus',class:'hint',text:'연구자 링크는 팀원끼리만 공유해 주세요. 참가자에게는 아래 모집 링크를 전달합니다.'}),
      el('input',{id:'researcherLinkFallback',class:'link-output',type:'text',hidden:true,readOnly:true,'aria-label':'연구자 전용 링크'})):null,
    el('div',{id:'stats',class:'stats'}),
    !ctx.testing?recruitmentSection():null,
    Object.values(ctx.protocol.clips).some(c=>c.placeholder||!c.file)?el('p',{class:'connection-note',text:'네 번째 영상(D)이 아직 미정입니다. 체험에서는 대체 영상이 나오며 실제 수집 전에는 서로 다른 네 영상을 확정해야 합니다.'}):null,
    !ctx.testing?el('div',{class:'grid'},el('section',{class:'card'},el('h2',{text:'제작 참가자 초대'}),invite,sequence,
      el('p',{class:'hint',text:'일반 모집은 위의 팀원별 모집 링크를 사용합니다. 아래 직접 초대는 연구자가 특정 배정 칸을 지정해야 할 때만 사용합니다.'})),
      el('section',{class:'card'},el('h2',{text:'별도 청취자 초대'}),listenerForm,
        el('p',{class:'hint',text:'링크 발급 시점에 제작을 모두 마친 참가자의 결과물을 묶습니다. 참가자가 모두 끝난 뒤 발급하세요. 청취자 4명이 각각 48개를 다른 순서로 평가합니다. 12개마다 휴식합니다.'}))):null,
    el('input',{id:'inviteOutput',class:'link-output',type:'text',readOnly:true,'aria-label':'발급된 개인 링크',placeholder:'발급한 개인 링크가 여기에 표시됩니다.'}),
    el('div',{class:'actions'},el('span',{id:'inviteCopyStatus',class:'hint'}),button('참가 안내문 복사',copyInvitation,false)),
    el('textarea',{id:'inviteCopyFallback',hidden:true,readOnly:true,'aria-label':'복사할 참가 안내문'}),
    ctx.preview?el('p',{class:'hint',text:'현재 링크는 개발 미리보기용입니다. 외부 참여자에게 보낼 주소는 실제 모델과 공개 접속을 준비한 뒤 사용하세요.'}):null,
    !ctx.preview?el('p',{class:'hint',text:overview.connectOnly?'현재는 연결 확인 모드입니다. 발급한 링크는 테스트에만 사용하고, 실제 참가자 초대는 음악 생성 연결을 마친 뒤 진행해 주세요.':
      overview.publicUrl?'개인 링크는 설정한 공개 주소로 발급됩니다. 참가자마다 자신의 링크 하나만 전달해 주세요.':
      '공개 주소가 설정되지 않았습니다. 외부에 전달하기 전에 공개 주소를 설정하거나 공개 주소의 연구자 화면에서 링크를 복사해 주세요.'}):null,
    el('section',{class:'card'},el('h2',{text:'참가자 진행'}),el('div',{id:'participants'})),
    el('section',{id:'participantDetail',class:'card',hidden:true}),
    overview.reviewUrl?el('section',{class:'card'},el('h2',{text:'제작 실험 결과 공유'}),
      el('p',{class:'hint',text:'최종 음악·영상·질문·답변을 다운로드 없이 확인하는 화면입니다. 이 링크로는 실험 기록을 수정하거나 관리자 기능을 사용할 수 없습니다. 팀원끼리 공유해 주세요.'}),
      el('div',{class:'row'},el('a',{href:overview.reviewUrl,target:'_blank',rel:'noopener noreferrer',text:'결과 화면 열기'}),copyLink(overview.reviewUrl,'결과 공유 링크 복사'))):null,
    el('section',{class:'card'},el('h2',{text:'최종 결과물'}),el('div',{id:'results'})),
    el('section',{class:'card'},el('h2',{text:'청취 평가'}),el('div',{id:'listeners'})),
    el('section',{class:'card'},el('h2',{text:'결과 내려받기'}),el('div',{class:'row'},
      ...[['participants.csv','참가자 응답 CSV'],['listeners.csv','청취 평가 CSV'],['export.json','전체 기록 JSON'],['audio.zip','최종 음원 ZIP'],['events.jsonl','진행·오류 로그'],['backup.zip','전체 백업 ZIP']].map(([path,label])=>
        el('a',{href:'/study/api/admin/'+path,text:label,download:path}))),
      el('p',{class:'hint',text:'‘판단 불가’는 unknown, ‘해당 없음’은 na로 저장되며 숫자 점수와 분리됩니다. 음원 ZIP의 manifest.json으로 조건·영상·참가자를 연결할 수 있습니다.'})),
    el('section',{id:'teamTestingSection',class:'card',hidden:true}),
    el('p',{class:'footer-note',text:`실험 ${overview.protocolVersion} · 편집기 ${overview.editorVersion.slice(0,10)} · 기록은 서버에 저장됩니다.`}));
  paint(overview);
  refreshTimer=setInterval(()=>refresh().catch(e=>{if(e.status===401){clearInterval(refreshTimer);accessRequired();}else setError(e);}),10000);
}
function nextId(rows,prefix){const used=new Set(rows.map(x=>x.id));for(let i=1;i<9999;i++){const id=prefix+String(i).padStart(2,'0');if(!used.has(id))return id;}}
function showLink(url){$('inviteOutput').value=new URL(url,location.origin).href;$('inviteOutput').focus();$('inviteOutput').select();}
async function refresh(){const data=await json('/study/api/admin/overview');paint(data);}
function paint(data){
  latest=data;
  if(!ctx.testing)paintRecruitment(data,table,copyLink);
  paintTeamTesting(data);
  const completed=data.participants.filter(x=>x.step==='done').length;
  $('stats').replaceChildren(...[[completed+' / '+data.participants.length,'제작 참가자 완료'],[data.results.length,'최종 음원'],[data.listeners.filter(x=>x.step==='done').length+' / '+data.listeners.length,'청취 평가 완료']].map(([v,label])=>el('div',{class:'stat'},el('strong',{text:v}),el('span',{text:label}))));
  const groupCounts=ctx.protocol.groups.map((_,i)=>data.participants.filter(s=>s.group===i+1).length);
  $('participants').replaceChildren(el('p',{class:'hint',text:groupCounts.map((n,i)=>`배정 칸 ${i+1}: ${n}명`).join(' · ')}),
    data.participants.length?table(['번호',ctx.testing?'테스터':'모집 담당','배정 칸','현재 과제','단계','연결 / 확인 필요','남은 과제 시간','음원 / 설문','마지막 저장','관리'],data.participants.map(s=>[
      s.id,el('span',{text:s.testerName||s.researcherName||'—',translate:'no'}),String(s.group),s.step==='done'?`${s.trials.length} / ${s.trials.length}`:`${s.trialIndex+1}/${s.trials.length} · ${conditionName(s.trials[s.trialIndex].condition)}`,
      s.operations?.some(o=>o.status==='running')?'음악 생성 중':steps[s.step]||s.step,
      el('div',{},participantStatus(s),s.recruitmentStop?.confirmed?el('p',{class:'hint',text:'중단 확인됨 · 이어하기 유지'}):null,s.trials.some(t=>t.noOutput)?el('p',{class:'attention',text:'음악 없는 과제 있음'}):null),
      s.step==='task'&&s.trials[s.trialIndex].deadline?timeLeft(s.trials[s.trialIndex].deadline):'—',
      `${s.trials.filter(t=>t.final).length} / ${s.trials.filter(t=>Object.keys(t.ratings).length===6).length}`,
      new Date(s.updatedAt*1000).toLocaleTimeString(),el('div',{class:'row'},button('상세',()=>detail(s.id),false),copyLink(s.url),el('a',{href:s.url,target:'_blank',rel:'noopener',text:'열기'}))])):
      el('p',{class:'empty',text:'아직 참가자가 없습니다. 위에서 번호와 그룹을 지정해 링크를 만들어 주세요.'}));
  paintResults(data,detail);
  $('listeners').replaceChildren(data.listeners.length?table(['번호','진행','단계','개인 링크'],data.listeners.map(s=>[
    s.id,`${s.index} / ${s.order.length}`,steps[s.step]||s.step,el('div',{class:'row'},copyLink(s.url),el('a',{href:s.url,target:'_blank',rel:'noopener',text:'열기'}))])):
    el('p',{class:'empty',text:'제작을 모두 마친 참가자의 결과물이 있으면 청취자 링크를 만들 수 있습니다.'}));
}
function accessRequired(invalid=false){
  page(el('h1',{text:'연구자 관리'}),el('section',{class:'card'},
    el('p',{text:invalid?'연구자 링크를 확인해 주세요.':'연구자 전용 링크로 접속해 주세요.'}),
    el('p',{class:'hint',text:'공유받은 연구자 링크 전체를 다시 열어 주세요. 비밀번호 입력은 필요하지 않습니다.'})));
}
async function copyResearcherLink(){
  const {url}=await json('/study/api/admin/access-link'),value=new URL(url,location.origin).href;
  const box=$('researcherLinkFallback');box.hidden=true;box.value='';
  try{await navigator.clipboard.writeText(value);setText($('researcherLinkStatus'),'관리자 공유 링크를 복사했어요. 팀원끼리만 공유해 주세요.');}
  catch{box.hidden=false;box.value=value;box.focus();box.select();setText($('researcherLinkStatus'),'아래 관리자 공유 링크를 복사해 팀원끼리만 공유해 주세요.');}
}

function participantStatus(s){
  const m=s.monitor||{},needsHelp=(m.helpRequestedAt||0)>(m.helpResolvedAt||0);
  const interrupted=s.operations?.some(o=>o.status==='interrupted');
  const failed=s.operations?.at(-1)?.status==='failed';
  const online=m.lastSeen&&Date.now()/1000-m.lastSeen<50;
  const labels=[needsHelp?'도움 요청':null,interrupted?'생성 상태 확인':null,failed?'최근 생성 실패':null,
    m.issue?'저장·연결 확인':null,online?(m.visible?'접속 중':'다른 탭 확인 중'):(m.lastSeen?'연결 끊김 / 창 닫힘':'접속 전')].filter(Boolean);
  return el('span',{class:needsHelp||interrupted||m.issue?'attention':'hint',text:labels.join(' · ')});
}
async function detail(id){
  const data=await json(`/study/api/admin/participants/${id}.json`);
  const s={...data.session,monitor:data.monitor,operations:data.operations},box=$('participantDetail');
  const note=el('textarea',{value:s.monitor?.note||'',maxLength:2000,placeholder:'중단 이유, 특이 사항, 참가자 문의 등을 기록해 주세요.','aria-label':'연구자 메모'});
  const stamp=el('span',{class:'hint'});
  const save=button('메모 저장',async()=>{await json(`/study/api/admin/participants/${id}/note`,{method:'POST',body:{note:note.value}});setText(stamp,'메모 저장 완료');await refresh();});
  const clear=button('도움 요청 확인 완료',async()=>{await json(`/study/api/admin/participants/${id}/help-resolved`,{method:'POST',body:{}});await refresh();setText(stamp,'도움 요청을 확인한 것으로 기록했어요.');},false);
  const confirmed=data.recruitmentStop?.confirmed===true;
  const replacement=!ctx.testing?replacementControls(s,confirmed,async e=>{
    const message=confirmed?'중단 확인을 취소할까요? 기존 참가자와 대체 참가자의 기록·이어하기는 그대로 유지됩니다.':
      '이 참가자의 중단 의사를 확인했나요? 확인하면 이 배정 칸의 대체 모집을 허용합니다. 기존 참가자의 기록·이어하기는 그대로 유지됩니다.';
    if(!window.confirm(translate(message)))return;
    const b=e.currentTarget;b.disabled=true;
    try{await json(`/study/api/admin/participants/${id}/recruitment-stop`,{method:'POST',body:{confirmed:!confirmed}});await refresh();await detail(id);}
    catch(err){setError(err);}finally{b.disabled=false;}
  }):null;
  box.hidden=false;
  box.replaceChildren(el('div',{class:'row between'},el('h2',{text:`${id} · 배정 칸 ${s.group}`}),button('닫기',()=>{box.hidden=true;},false)),
    el('p',{},participantStatus(s)),el('div',{class:'row'},el('a',{href:`/study/api/admin/participants/${id}.json`,download:`${id}.json`,text:'이 참가자의 응답·로그 받기'}),clear),
    replacement,
    ...s.trials.map((t,i)=>el('details',{class:'trial-detail',open:i===s.trialIndex},
      el('summary',{text:`과제 ${i+1} · ${conditionName(t.condition)} · ${ctx.protocol.clips[t.clip].title} · ${t.final?'최종 '+t.final:'진행 전 / 진행 중'}`}),
      el('p',{class:'hint',text:`저장 버전 ${t.versions.length}개 · 의도 ${Object.keys(t.intentions).length}/2 · 평가 ${Object.keys(t.ratings).length}/6 · 대기 ${Math.round((t.snapshot.waitingMs||0)/1000)}초`}),
      ...ctx.protocol.intentions.map(([k,title])=>el('p',{},el('strong',{text:title+' '}),t.intentions[k]?el('span',{text:t.intentions[k],translate:'no'}):'아직 응답하지 않음')),
      table(['평가 문항','응답'],ctx.protocol.ratings.map(([k,q])=>[q,String(t.ratings[k]??'—')])),
      Object.keys(t.snapshot.versionRatings||{}).length?table(['수정 버전','선택 평가 (1–5)'],Object.entries(t.snapshot.versionRatings).map(([version,rating])=>[version,String(rating)])):null,
      t.resultId?el('a',{href:`/study/media/${t.resultId}.mp4`,target:'_blank',rel:'noopener',text:'최종 영상·음악 재생'}):null,
      el('details',{},el('summary',{text:'최근 사용 기록'}),table(['경과(초)','행동','버전'],(t.snapshot.events||[]).slice(-20).map(e=>[Math.round(e.t/1000),e.type,e.version||'—']))))),
    el('details',{},el('summary',{text:'생성 요청 기록'}),table(['과제','작업','상태','시간'],(s.operations||[]).map(o=>[o.trial+1,o.kind,
      ({new:'준비',running:'생성 중',ready:'복구 / 저장 대기',saved:'저장 완료',failed:'실패',interrupted:'연구자 확인 필요',cancelled:'준비 취소'})[o.status],new Date(o.createdAt*1000).toLocaleTimeString()]))),
    ...(s.operations||[]).filter(o=>o.status==='interrupted').map(o=>{
      const reason=el('input',{type:'text',placeholder:'서버 처리 상태 확인 결과','aria-label':'생성 중단 확인 메모'});
      return el('div',{class:'card'},el('p',{text:'서버 재시작으로 완료 여부가 불확실한 생성이 있습니다. 처리 상태를 확인하고 아래에 기록하면 참가자가 다시 시도할 수 있습니다.'}),reason,
        button('확인 후 재시도 허용',async()=>{if(!reason.value.trim())throw Error('확인 결과를 적어 주세요.');await json(`/study/api/admin/operations/${o.id}/release`,{method:'POST',body:{reason:reason.value}});await refresh();detail(id);},false));
    }),el('h3',{text:'연구자 메모'}),note,el('div',{class:'actions'},stamp,save));
  box.scrollIntoView({behavior:'smooth',block:'start'});
}

async function copyInvitation(){
  const url=$('inviteOutput').value;if(!url)throw Error('먼저 개인 링크를 발급하거나 링크 복사를 눌러 주세요.');
  const listener=url.includes('/listen/'),recruit=url.includes('/study/recruit/');
  const message=translate(`${listener?'영상과 음악을 듣고 어울림을 평가하는 연구':'짧은 영상 네 개에 음악을 만드는 연구'} 참여를 부탁드립니다.\n\n${url}\n\n소리가 나는 PC 브라우저와 이어폰·헤드폰을 준비해 주세요. 화면 안내에 따라 진행하면 결과와 응답은 자동 저장됩니다. 중간에 창을 닫았다면 같은 개인 링크로 이어갈 수 있습니다. 문제가 생기면 이 메시지에 답장해 주세요.`)
    +(!listener?'\n\n'+[timerContinuesNotice,resumeNotice,breakNotice].map(text=>translate(text)).join('\n'):'')
    +(recruit?'\n\n'+translate('예약한 시간에 참여 시작을 눌러 주세요. 발급되는 이어하기 링크는 본인만 사용합니다.'): '');
  try{await navigator.clipboard.writeText(message);setText($('inviteCopyStatus'),'안내문을 복사했어요. 예약 시간과 연락 방법을 덧붙여 보내 주세요.');}
  catch{const box=$('inviteCopyFallback');box.hidden=false;box.value=message;box.focus();box.select();}
}

function paintTeamTesting(data){
  const box=$('teamTestingSection');if(!box)return;
  box.hidden=!data.testing&&!data.teamTestUrl;
  if(data.testing){
    box.replaceChildren(el('h2',{text:'Version 1 팀원 테스트'}),el('p',{class:'hint',text:'테스트 기록은 본실험과 분리됩니다. 같은 배정 칸으로 여러 번 테스트할 수 있습니다.'}),
      el('a',{href:'/',text:'테스트 시작 화면 열기'}));
  }else{
    box.replaceChildren(el('h2',{text:'Version 1 팀원 테스트'}),
      el('p',{class:'hint',text:data.recruitmentClosed?'현재 본실험 신규 접수는 대기 중입니다. 팀원에게는 아래 테스트 링크를 전달해 주세요.':'팀원 테스트에는 아래 별도 링크를 사용해 주세요. 본실험 참가자 자리는 사용하지 않습니다.'}),
      el('div',{class:'row'},el('a',{href:data.teamTestUrl,target:'_blank',rel:'noopener',text:'팀원 테스트 열기'}),copyLink(data.teamTestUrl),
        el('a',{href:data.teamTestAdminUrl,target:'_blank',rel:'noopener',text:'테스트 연구자 관리 열기'})));
  }
}
