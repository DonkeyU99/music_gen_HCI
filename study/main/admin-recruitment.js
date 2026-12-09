import {el} from './common.js';

export function recruitmentSection(){
  return el('section',{id:'recruitmentSection',class:'card',hidden:true},
    el('h2',{text:'팀원별 모집 링크'}),
    el('p',{class:'hint',text:'각 팀원은 자기 링크를 공유합니다. 참여 시작 시 담당 순서의 빈 영상 배정 칸에 한 명씩 배정하며, 총 3명까지 받습니다. 참가자는 개인 링크로 이어갑니다.'}),
    el('div',{id:'researcherLinks'}));
}

export function paintRecruitment(data,table,copyLink){
  const section=document.getElementById('recruitmentSection'),rows=data.researchers||[];
  if(!section)return;
  section.hidden=!rows.length;
  document.getElementById('researcherLinks').replaceChildren(table(
    ['모집 담당','조건 순서','배정 / 완료','남은 자리','모집 링크'],
    rows.map(r=>[el('span',{text:r.name,translate:'no'}),r.order.join(' → '),`${r.assigned} / ${r.completed}`,String(r.remaining),copyLink(r.url)])));
}
