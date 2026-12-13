import {ctx,el,page,json,button,timerContinuesNotice,resumeNotice,breakNotice} from './common.js';

export async function renderRecruit(token){
  const headers={Authorization:'Bearer '+token};
  const invite=await json('/study/api/recruit',{headers});
  const key=`study-invitation:${ctx.studyId}:${invite.id}`;
  let saved={};
  try{saved=JSON.parse(localStorage.getItem(key)||'{}')||{};}catch{}
  if(typeof saved.requestId!=='string')saved={};
  const persist=()=>{try{localStorage.setItem(key,JSON.stringify(saved));}catch{}};
  const resume=typeof saved.path==='string'&&/^\/study\/join\/P\d{2,4}\.[a-f0-9]{64}$/.test(saved.path);
  const start=button(resume?'내 참여 이어하기':'참여 시작하기',async()=>{
    if(resume){location.href=saved.path;return;}
    saved.requestId ||= crypto.randomUUID();persist();
    const result=await json('/study/api/recruit',{method:'POST',headers,body:{requestId:saved.requestId}});
    saved.path=new URL(result.url,location.origin).pathname;persist();location.href=saved.path;
  });
  const closed=!!invite.pending||(!invite.available&&!saved.requestId);
  start.hidden=closed;
  page(el('div',{class:'eyebrow',text:'연구 참여 초대'}),el('h1',{text:'짧은 영상에 어울리는 음악을 만들어 주세요.'}),
    el('p',{class:'lead'},el('span',{text:invite.name,translate:'no'}),' 연구자가 보낸 초대입니다.'),
    el('section',{class:'card'},
      el('p',{text:'네 가지 방식으로 음악을 만들고 짧은 설문에 답합니다. 안내와 설문을 포함해 전체 약 15~30분을 예상합니다.'}),
      el('p',{class:'hint',text:'PC 브라우저와 이어폰 또는 헤드폰을 준비해 주세요. 참여를 시작하면 개인 링크가 발급됩니다.'}),
      el('p',{},el('strong',{text:timerContinuesNotice})),
      el('p',{class:'hint',text:resumeNotice}),el('p',{class:'hint',text:breakNotice}),
      closed?el('p',{text:invite.pending?'본실험 시작 전입니다. 초대해 준 연구자의 안내를 기다려 주세요.':'이 초대의 모집이 마감되었습니다. 초대해 준 연구자에게 알려 주세요.'}):null,
      el('div',{class:'actions'},start)));
}
