import {setupLanguageControl} from './i18n.js';
import {ctx,$,el,page,json,button,setError,acceptResponse,startPresence,conditionName,setText,routePath,timerContinuesNotice,resumeNotice,breakNotice} from './common.js';
import {renderParticipant,cleanupParticipant} from './participant.js';
import {renderListener} from './listener.js';

setupLanguageControl();

function landing() {
  setText($('contextLabel'),ctx.preview?'개발 미리보기':'사용자 스터디');
  const hero=el('div',{class:'hero'},
    el('h1',{text:'영상에 어울리는 음악을,\n직접 만들어 보는 시간.'}),
    el('p',{class:'lead',text:ctx.preview?'실험의 입장부터 음악 작업, 설문과 결과 확인까지 직접 진행해 볼 수 있어요.':'연구자에게 받은 개인 링크로 참여해 주세요.'}));
  if(!ctx.preview) return page(hero,el('p',{},el('strong',{text:timerContinuesNotice})),el('p',{class:'hint',text:resumeNotice}),el('p',{class:'hint',text:breakNotice}));
  const group=el('select',{'aria-label':'미리보기 그룹'},ctx.protocol.groups.map((_,i)=>el('option',{value:i+1,text:`그룹 ${i+1}`})));
  const sequence=el('p',{class:'hint'});
  const update=()=>{setText(sequence,ctx.protocol.groups[Number(group.value)-1].map(([c,v])=>`${conditionName(c)} · ${ctx.protocol.clips[v].title}`).join(' → '));};
  group.onchange=update;update();
  page(hero,el('div',{class:'grid'},
    el('section',{class:'card'},el('span',{class:'pill',text:'참가자'}),el('h2',{text:'네 가지 방식으로 음악 만들기'}),
      el('p',{class:'hint',text:'선택한 그룹의 영상·조건 순서대로 진행합니다. 새 미리보기 기록이 만들어집니다.'}),
      el('label',{class:'field'},'배정 그룹',group),sequence,
      button('참가자 흐름 열기',async()=>{const r=await json('/study/api/preview',{method:'POST',body:{group:Number(group.value)}});location.href=r.url;})),
    el('section',{class:'card'},el('span',{class:'pill',text:'연구자'}),el('h2',{text:'초대와 결과를 한곳에서'}),
      el('p',{class:'hint',text:'개인 링크를 만들고, 과제별 저장 상태와 음악을 확인합니다. 제작이 끝나면 별도 청취자 링크를 발급할 수 있어요.'}),
      el('a',{class:'primary-link',href:'/admin/',text:'연구자 화면 열기'}))),
    el('p',{class:'footer-note',text:'미리보기의 음악은 모의 생성 결과입니다. 기존 편집기의 조작과 실험 흐름을 확인하는 용도로 사용하세요.'}));
}

ctx.render=()=>{
  cleanupParticipant();ctx.renderId++;setError(null);
  $('app').className='';
  if(ctx.session) {
    setText($('contextLabel'),ctx.role==='participant'?`참가자 ${ctx.session.id}`:`청취 평가 ${ctx.session.id}`);
    if(ctx.role==='participant')renderParticipant();else renderListener();
  }
  scrollTo(0,0);
};

try {
  const config=await json('/study/config');
  ctx.finalSurvey=config.finalSurvey;
  ctx.testing=!!config.testing;ctx.protocol=config.protocol;ctx.studyId=config.studyId;ctx.preview=config.preview;ctx.connectOnly=!!config.connectOnly;ctx.offset=config.serverTime*1000-Date.now();
  $('previewBanner').hidden=!ctx.preview;
  if(config.connectOnly){$('previewBanner').hidden=false;setText($('previewBanner'),'서버 연결 확인 중 · 음악 생성은 아직 사용할 수 없습니다.');}
  if(ctx.testing){$('previewBanner').hidden=false;setText($('previewBanner'),'Version 1 · 팀원 테스트 · 실제 음악 API를 사용하며 본실험 기록과 분리됩니다.');}
  const path=routePath();
  if(path.startsWith('/study/recruit/')) {
    const {renderRecruit}=await import('./recruit.js');
    await renderRecruit(path.split('/').filter(Boolean).at(-1));
    document.querySelector('.brand').removeAttribute('href');
  } else if(path.startsWith('/study/join/')||path.startsWith('/listen/')) {
    ctx.token=path.split('/').filter(Boolean).at(-1);
    const data=await json('/study/api/session');acceptResponse(data);ctx.role=data.role;ctx.pending=data.pending;ctx.operation=data.operation;ctx.render();startPresence();
    document.querySelector('.brand').removeAttribute('href');
  } else if(path.startsWith('/admin')) {
    setText($('contextLabel'),'연구자 관리');const {renderAdmin}=await import('./admin.js');await renderAdmin();
  } else if(ctx.testing) {
    const {renderTeamTesting}=await import('./team-testing.js');await renderTeamTesting();
  } else landing();
  if(ctx.testing&&ctx.session&&ctx.role==='participant'){const {mountTestingNavigation}=await import('./team-testing.js');mountTestingNavigation();}
} catch(err) { page(el('h1',{text:'페이지를 열지 못했어요'}),el('p',{text:'참여 링크와 연결 상태를 확인해 주세요.'}));setError(err); }
