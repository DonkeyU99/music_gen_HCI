import {ctx,el,page,button,act,scale,media,formValues,status,setError,submit,setText} from './common.js';

export function renderListener(){
  const s=ctx.session,p=ctx.protocol;
  if(s.step==='consent'){
    const consent=el('input',{type:'checkbox'}),start=button('동의하고 평가 시작하기',()=>act('consent',{agree:true}));start.disabled=true;
    consent.onchange=()=>start.disabled=!consent.checked;
    page(el('div',{class:'eyebrow',text:'별도 청취 평가'}),el('h1',{text:'영상과 음악이 얼마나 어울리나요?'}),
      el('p',{class:'lead',text:`${s.count}개의 결과물을 보며 각각 2–3문항에 답합니다. 음악 취향만으로 판단하기보다 영상과의 어울림을 기준으로 평가해 주세요.`}),
      el('div',{class:'card'},el('ol',{class:'numbered'},el('li',{text:'영상과 음악을 끝까지 시청하고 전체 어울림을 평가합니다.'}),
        el('li',{text:'그다음 제작자의 의도를 읽고 전체 음악 의도와, 해당할 때 장면·순간의 타이밍을 평가합니다.'}),
        el('li',{text:`${p.listenerBlockSize}개마다 쉬는 화면이 나옵니다. 같은 링크로 이어서 할 수 있습니다.`})),
        el('p',{class:'hint',text:'이어폰·헤드폰을 사용해 주세요. 응답은 평가자 번호로 저장되며 연구에 사용됩니다. 언제든 중단할 수 있고, 문의는 초대 메시지를 보낸 연구자에게 해 주세요.'}),
        el('label',{class:'check'},consent,'위 내용을 읽었고 연구 참여에 동의합니다.'),el('div',{class:'actions'},start)));
    return;
  }
  if(s.step==='break')return page(el('div',{class:'success-mark',text:'✓'}),el('h1',{text:'잠깐 쉬어 가세요.'}),
    el('p',{class:'lead',text:`${s.count}개 중 ${s.index}개를 평가했어요. 응답은 저장됐고, 준비되면 이어서 진행할 수 있습니다.`}),
    el('div',{class:'actions'},button('다음 묶음 이어서 하기',()=>act('continue'))));
  if(s.step==='done')return page(el('div',{class:'success-mark',text:'✓'}),el('h1',{text:'모든 평가가 저장됐어요.'}),
    el('p',{class:'lead',text:'참여해 주셔서 감사합니다. 이제 창을 닫아도 됩니다.'}));
  const first=s.step==='e1',video=media(s.resultId);
  let heard=false,playbackError=false;
  const question=scale(first?'E1':'E2',p.listenerRatings[first?'E1':'E2'],undefined,{disabled:first});
  const hint=el('p',{class:'hint',text:first?'영상과 음악을 끝까지 시청하면 점수를 선택할 수 있어요.':'필요하면 영상을 다시 재생할 수 있어요.'});
  const next=submit(first?'어울림 평가 확정하고 의도 보기':'저장하고 다음 결과물로');next.disabled=first;
  const unlock=()=>{heard=true;question.querySelectorAll('input').forEach(x=>x.disabled=false);next.disabled=false;setText(hint,'전체 시청 완료 · 점수를 선택해 주세요.');};
  const checkWatched=()=>{
    // Native played ranges count unique viewed intervals, including the last frame;
    // seeking to the end or replaying one short section cannot satisfy this check.
    let watched=0;
    for(let i=0;i<video.played.length;i++)watched+=video.played.end(i)-video.played.start(i);
    if(Number.isFinite(video.duration)&&watched>=video.duration-.3)unlock();
  };
  video.ontimeupdate=checkWatched;
  video.onended=checkWatched;
  video.onerror=()=>{
    playbackError=true;setText(hint,'영상을 불러오지 못했습니다. 다시 시도하거나 ‘판단 불가’를 선택하고 연구자에게 알려 주세요.');
    question.querySelectorAll('input').forEach(x=>x.disabled=first&&x.value!=='unknown');next.disabled=false;
  };
  const form=el('form',{class:'card'},question,
    !first&&s.hasTimingIntent?scale('E3',p.listenerRatings.E3,undefined):null,
    !first?el('p',{class:'hint',text:'의도가 반영되지 않았다면 낮은 점수, 설명이 불명확하거나 재생 문제로 평가할 수 없다면 ‘판단 불가’를 골라 주세요. 특정 시점 의도가 없으면 타이밍 문항은 표시되지 않습니다.'}):null,
    el('div',{class:'actions'},status(),next));
  form.onsubmit=async e=>{
    e.preventDefault();if(!form.reportValidity())return;next.disabled=true;
    try{const values=formValues(form),value=values[first?'E1':'E2'];await act(s.step,{value,E3:values.E3,heard,playbackError});}
    catch(err){setError(err);next.disabled=false;}
  };
  page(el('div',{class:'eyebrow',text:`결과물 ${s.index+1} / ${s.count} · ${first?'1단계':'2단계'}`}),
    el('h1',{text:first?'영상과 음악의 어울림':'제작자가 원했던 음악'}),
    el('p',{class:'lead',text:first?'음악이 영상의 전체적인 분위기와 목적에 얼마나 어울리는지 평가해 주세요.':'확정한 전체 어울림 응답은 유지됩니다. 이제 제작자의 최종 의도를 읽고 답해 주세요.'}),
    ...(!first?[el('div',{class:'intent-box'},el('h3',{text:'원했던 음악의 느낌·특징'}),el('p',{text:s.intentions.I1,translate:'no'}),
      el('h3',{text:'맞추고 싶었던 장면·순간'}),el('p',{text:s.intentions.I2,translate:'no'}))]:[]),video,hint,form);
}
