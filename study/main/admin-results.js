import {ctx,el,button,conditionName} from './common.js';

function answered(answers,questions){
  return questions.filter(([key])=>answers?.[key]!==undefined&&answers[key]!=='').length;
}
function complete(trial){
  return answered(trial.intentions,ctx.protocol.intentions)===ctx.protocol.intentions.length
    &&answered(trial.ratings,ctx.protocol.ratings)===ctx.protocol.ratings.length;
}
function responseStatus(label,answers,questions){
  const count=answered(answers,questions),done=count===questions.length;
  return el('span',{class:'result-status'+(done?' complete':''),text:`${label} ${done?'완료':count?`${count}/${questions.length}`:'대기'}`});
}

export function paintResults(data,showDetail){
  const box=document.getElementById('results');
  const participants=data.participants.filter(p=>p.trials.some(t=>t.final||t.noOutput));
  if(!participants.length){box.replaceChildren(el('p',{class:'empty',text:'최종 음악을 선택하면 여기에 표시됩니다.'}));return;}
  const results=new Map(data.results.map(r=>[`${r.participant}:${r.trial}`,r]));
  box.replaceChildren(el('p',{class:'hint',text:'참가자별로 실제 진행한 과제 순서입니다. 최종 음악과 응답은 저장될 때마다 표시됩니다.'}),
    ...participants.map(p=>el('article',{class:'participant-results'},
      el('div',{class:'row between result-header'},
        el('div',{},el('h3',{text:`참가자 ${p.id}`}),
          el('div',{class:'row hint'},
            el('span',{text:ctx.testing?'테스터':'모집 담당'}),el('span',{text:p.testerName||p.researcherName||'—',translate:'no'}),
            el('span',{text:`배정 칸 ${p.group}`}))),
        button('응답·로그 보기',()=>showDetail(p.id),false)),
      el('div',{class:'row result-summary'},
        el('span',{text:`최종 음원 ${p.trials.filter(t=>t.final).length}/${p.trials.length}`}),
        el('span',{text:`과제 응답 ${p.trials.filter(complete).length}/${p.trials.length} 완료`}),
        el('span',{class:'result-status'+(p.step==='done'?' complete':''),text:p.step==='done'?'전체 설문 완료':'전체 설문 대기'})),
      el('ol',{class:'result-trials'},p.trials.map((trial,index)=>{
        const result=results.get(`${p.id}:${index}`);
        const state=result?`최종 ${result.final}`:trial.noOutput?'음악 없이 종료':trial.versions.length?'최종 선택 전':index===p.trialIndex&&p.step==='task'?'작업 중':'진행 전';
        return el('li',{class:'result-trial'},
          el('div',{class:'result-task'},el('span',{class:'pill',text:`과제 ${index+1}`}),
            el('strong',{text:conditionName(trial.condition)}),
            el('span',{class:'hint',text:ctx.protocol.clips[trial.clip].title,translate:'no'})),
          el('div',{class:'result-audio'},el('span',{class:'result-status'+(result?' complete':trial.noOutput?' attention':''),text:state}),
            result?el('span',{class:'hint',text:`청취 평가 ${data.listeners.filter(l=>l.ratings[result.resultId]?.E2!==undefined).length}명`}):null),
          el('div',{class:'result-responses'},
            responseStatus('의도',trial.intentions,ctx.protocol.intentions),
            responseStatus('평가',trial.ratings,ctx.protocol.ratings)),
          result?el('div',{class:'result-links'},
            el('a',{href:`/study/media/${result.resultId}.mp4`,target:'_blank',rel:'noopener',text:'영상·음악 재생'}),
            el('a',{href:`/study/media/${result.resultId}.wav`,download:result.resultId+'.wav',text:'음원 내려받기'})):null);
      })))));
}
