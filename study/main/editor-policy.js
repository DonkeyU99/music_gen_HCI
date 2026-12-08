// Apply the study's capability table without changing the teammate's editor.
export function installPolicy(conditions) {
  if(typeof COND!=='object'||!$('clipChipsBtn')||!$('rangeChipsBtn'))
    throw Error('편집기 연결 규격이 바뀌었습니다. 연구자에게 알려 주세요.');
  for(const [id,condition] of Object.entries(conditions))COND[id]={...condition.features};
  const originalDraw=draw;
  draw=function(){
    const spec=S.analysis?.spec,hits=spec?.hits;
    try{if(spec&&!can('range'))spec.hits=[];return originalDraw();}
    finally{if(spec)spec.hits=hits;}
  };
  return function enforcePolicy(){
    // Fixed wording chips are also hidden in the no-recommendation conditions.
    for(const id of ['seedChips','editChips','clipChipsBtn','clipChipsNote','rangeChipsBtn','editSuggestBtn','editSuggestNote','editSugg','suggFollow','sugg','suggestBtn','suggestNote']){
      if(!can('suggest')&&$(id))$(id).hidden=true;
    }
    if(!S.versions.length&&!$('intent').value.trim()&&!$('prompt').value.trim())$('gen').disabled=true;
  };
}
