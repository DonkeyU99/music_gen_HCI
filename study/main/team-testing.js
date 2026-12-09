import {ctx,el,page,json,button,setText,studyUrl,conditionName} from './common.js';

export async function renderTeamTesting(){
  const token=new URLSearchParams(location.hash.slice(1)).get('access');
  if(location.hash)history.replaceState(null,'',location.pathname);
  try{
    if(token)await json('/study/api/testing/access',{method:'POST',body:{token}});
    await json('/study/api/testing');
  }catch(e){
    if(e.status!==401)throw e;
    return page(el('h1',{text:'Version 1 팀원 테스트'}),el('p',{text:'공유받은 팀원 테스트 링크로 접속해 주세요.'}));
  }
  const key=`team-test:${ctx.studyId}`;
  let saved={};try{saved=JSON.parse(localStorage.getItem(key)||'{}');}catch{}
  const remember=()=>{try{localStorage.setItem(key,JSON.stringify(saved));}catch{}};
  const tester=el('select',{'aria-label':'테스트 담당자'},ctx.protocol.researchers.map(r=>el('option',{value:r.id,text:r.name,translate:'no'})));
  tester.value=saved.tester||ctx.protocol.researchers[0].id;
  const group=el('select',{'aria-label':'테스트 배정 칸'},ctx.protocol.groups.map((_,i)=>el('option',{value:i+1,text:`배정 칸 ${i+1}`})));
  group.value=String(saved.group||1);
  const sequence=el('p',{class:'hint'});
  const update=()=>setText(sequence,ctx.protocol.groups[Number(group.value)-1].map(([c,v])=>`${conditionName(c)} · ${ctx.protocol.clips[v].title}`).join(' → '));
  group.onchange=()=>{saved.pending=null;remember();update();};
  tester.onchange=()=>{group.value=String(ctx.protocol.researchers.find(r=>r.id===tester.value).groups[0]);saved.pending=null;remember();update();};update();
  const resume=typeof saved.path==='string'&&/^\/try\/study\/join\/P\d{2,4}\.[a-f0-9]{64}$/.test(saved.path);
  page(el('h1',{text:'Version 1 팀원 테스트'}),
    el('p',{class:'lead',text:'참가자 입장에서 써보고 개선할 점을 알려 주세요.'}),
    el('section',{class:'card'},
      el('p',{text:'실제 음악 API를 사용합니다. C1은 한 번 생성하고, C2·C3·C4는 7분 안에서 횟수 제한 없이 작업할 수 있습니다.'}),
      el('p',{class:'hint',text:'새 테스트마다 별도 번호와 기록이 만들어집니다. 본실험의 12자리와 결과에는 포함되지 않습니다. 여러 명이 동시에 진행할 수 있습니다.'}),
      el('label',{class:'field'},'테스트 담당자',tester),el('label',{class:'field'},'테스트 배정 칸',group),sequence,
      el('div',{class:'actions'},resume?button('이전 테스트 이어하기',()=>{location.href=saved.path;},false):null,
        button('새 테스트 시작하기',async()=>{
          saved.tester=tester.value;saved.group=Number(group.value);saved.pending ||= crypto.randomUUID();remember();
          const r=await json('/study/api/testing',{method:'POST',body:{tester:saved.tester,group:saved.group,requestId:saved.pending}});
          saved.path=new URL(r.url,location.origin).pathname;saved.pending=null;remember();location.href=saved.path;
        }))),
    el('p',{class:'hint',text:'써본 뒤 개선할 점을 팀 채팅으로 알려 주세요.'}));
}

export function mountTestingNavigation(){
  const footer=el('div',{class:'team-test-tools'},el('a',{href:studyUrl('/'),text:'테스트 시작 화면으로 돌아가기'}));
  document.body.append(footer);
}
