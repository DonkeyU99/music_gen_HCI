import {el} from './common.js';

export function recruitmentSection(){
  return el('section',{id:'recruitmentSection',class:'card',hidden:true},
    el('h2',{text:'팀원별 모집 링크'}),
    el('p',{class:'hint',text:'각 팀원은 자기 링크를 공유합니다. 참여 시작 시 담당 순서의 빈 영상 배정 칸에 한 명씩 배정하며, 총 3명까지 받습니다. 참가자는 개인 링크로 이어갑니다.'}),
    el('div',{id:'researcherLinks'}),
    el('p',{class:'hint',text:'배정 칸은 아래 참가자 진행의 배정 칸과 같은 번호입니다. 같은 담당자의 세 칸은 조건 순서가 같고 영상 배정이 다릅니다. 참여 시 빈 칸을 무작위로 배정하므로 번호순으로 채워지지는 않습니다.'}));
}

export function paintRecruitment(data,table,copyLink){
  const section=document.getElementById('recruitmentSection'),rows=data.researchers||[];
  if(!section)return;
  section.hidden=!rows.length;
  document.getElementById('researcherLinks').replaceChildren(table(
    ['모집 담당','배정 칸','조건 순서','배정 / 완료','남은 자리','모집 링크'],
    rows.map(r=>[el('span',{text:r.name,translate:'no'}),r.groups.join(', '),r.order.join(' → '),`${r.assigned} / ${r.completed}`,String(r.remaining),copyLink(r.url)])));
}
