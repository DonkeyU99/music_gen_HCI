import {el} from './common.js';

export function recruitmentSection(){
  return el('section',{id:'recruitmentSection',class:'card',hidden:true},
    el('h2',{text:'팀원별 모집 링크'}),
    el('p',{class:'hint',text:'각 팀원은 자기 링크를 공유합니다. 최종 완료 목표는 담당자당 3명이며, 접수 한도와 남은 자리는 아래 표에서 확인합니다. 참가자는 개인 링크로 이어갑니다.'}),
    el('div',{id:'researcherLinks'}),
    el('p',{class:'hint',text:'배정 칸은 아래 참가자 진행과 같은 번호입니다. 세 칸은 조건 순서가 같고 영상 배정이 다릅니다. 각 칸에서 마지막 설문까지 완료한 사람이 한 명씩 생기면 해당 담당자의 신규 접수가 자동 마감됩니다.'}),
    el('p',{class:'hint',text:'처음 세 명은 서로 다른 칸에 배정됩니다. 대체 모집은 아래 참가자 진행 → 상세에서 중단을 확인한 경우에만 열립니다. 연결 끊김만으로 자동 처리하지 않습니다.'}),
    el('p',{class:'hint',text:'남은 자리는 총 접수 한도입니다. 이미 참가자가 있는 칸은 중단 확인 전까지 새로 배정하지 않으며, 대체 참가자가 들어오면 다시 예약됩니다. 기존 개인 링크의 이어하기는 그대로 유지됩니다.'}));
}

export function paintRecruitment(data,table,copyLink){
  const section=document.getElementById('recruitmentSection'),rows=data.researchers||[];
  if(!section)return;
  section.hidden=!rows.length;
  document.getElementById('researcherLinks').replaceChildren(table(
    ['모집 담당','배정 칸','조건 순서','배정 / 완료','완료 배정 칸','접수 한도','남은 자리','모집 링크'],
    rows.map(r=>[el('span',{text:r.name,translate:'no'}),r.groups.join(', '),r.order.join(' → '),`${r.assigned} / ${r.completed}`,`${(r.completedGroups||[]).length} / ${r.groups.length}`,String(r.capacity??r.groups.length),String(r.remaining),
      el('div',{},copyLink(r.url),el('p',{class:'hint',text:r.targetReached?'목표 달성 · 자동 마감':!r.remaining?'접수 한도 도달':r.availableGroups?.length?'접수 중':'참여 중 · 대체 모집 대기'}))])));
}

export function replacementControls(s,confirmed,onChange){
  return el('div',{class:'card'},el('h3',{text:'중단 확인 · 대체 모집'}),
    el('p',{class:'hint',text:'참가자의 중단 의사를 확인한 뒤 사용해 주세요. 이 칸에 완료자나 중단 미확인 참가자가 없고 접수 한도가 남아 있을 때, 같은 팀원 링크로 대체 참가자 한 명을 받습니다.'}),
    el('p',{class:'hint',text:'기존 응답·음원·진행 상태·제한 시간·이어하기는 바뀌지 않습니다. 중단 확인을 취소해도 이미 발급한 대체 참가자의 링크는 유지됩니다.'}),
    el('p',{text:confirmed?'중단 확인됨 · 기존 개인 링크로 이어하기 가능':'아직 중단 확인하지 않음'}),
    el('button',{type:'button',disabled:s.step==='done'&&!confirmed,
      text:confirmed?'중단 확인 취소':'중단 확인 후 대체 모집 허용',onclick:onChange}));
}
