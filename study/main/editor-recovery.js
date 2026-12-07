// Uses the shared editor's decoding and splice functions, never a second model call on recovery.
export function setupRecovery(saveBeforeOperation) {
  let operation=null,locked=false;
  const api=async(path,options={})=>{
    const response=await fetch(path,options);
    if(!response.ok)throw Error((await response.json()).error||'생성 기록을 확인하지 못했습니다.');
    return response;
  };
  const jsonPost=data=>({method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  function meta(kind){
    if(kind==='edit')return {parent:S.view,kind:'edit',prompt:$('instr').value.trim(),range:[...S.sel],
      abrupt:+$('abrupt').value/100,change:+$('change').value/100,label:`${fmt(S.sel[0])}–${fmt(S.sel[1])}`};
    const sc=S.script,prompt=sc?$('script').value.trim()||sc.script:seedPrompt();
    return {parent:S.versions.length?S.view:null,kind:S.versions.length?'regenerate':'generate',prompt,
      promptAuto:sc?!sc.words&&!sc.feeling:!$('prompt').value.trim()&&!$('intent').value.trim(),
      ...(sc?{words:sc.words,feeling:sc.feeling,scriptSource:sc.source,scriptEdited:prompt!==sc.script}:{}),label:'full track'};
  }
  async function run(kind,fn,label,originalRun){
    if(!['generate','edit'].includes(kind))return originalRun(kind,fn,label);
    return originalRun(kind,async()=>{
      await saveBeforeOperation();
      const data={id:crypto.randomUUID().replaceAll('-',''),trial:Number(new URLSearchParams(location.search).get('trial')),kind,meta:meta(kind)};
      operation=await(await api('/study/api/operations',jsonPost(data))).json();
      window.__studyOperation=operation.id;
      try{return await fn();}
      catch(e){
        await fetch(`/study/api/operations/${operation.id}/cancel`,{method:'POST'}).catch(()=>{});
        operation=null;window.__studyOperation=null;throw e;
      }
    },label);
  }
  function added(v){if(operation){v.operationId=operation.id;operation=null;window.__studyOperation=null;}}
  async function resume(pending){
    if(S.versions.some(v=>v.operationId===pending.id)){await saveBeforeOperation();return;}
    S.busy=true;S.busyLabel='이전에 요청한 음악을 복구하는 중';S.busyT=Date.now();ui();
    try{
      let op=pending;
      if(op.status==='new'){
        const r=await fetch(`/study/api/operations/${op.id}/cancel`,{method:'POST'});
        if(r.ok){log('recovery_cancelled',{operationId:op.id});return;}
      }
      while(true){
        op=await(await api(`/study/api/operations/${op.id}`)).json();
        if(op.status!=='running')break;
        await new Promise(r=>setTimeout(r,1200));
      }
      if(op.status==='interrupted'){locked=true;throw Error(op.error);}
      if(!['ready','saved'].includes(op.status))throw Error(op.error||'이전 생성을 완료하지 못했습니다. 연구자에게 알려 주세요.');
      if(op.version!==`v${S.versions.length+1}`){locked=true;throw Error('저장된 버전과 복구할 음악이 다릅니다. 연구자에게 알려 주세요.');}
      const r=await api(`/study/api/operations/${op.id}/result`);
      const generated=await toMono(await r.arrayBuffer(),Math.round(S.dur*SR));
      const m=op.meta,buffer=op.kind==='edit'?splice(S.versions[m.parent].buffer,generated,...m.range,fadeFor(m.abrupt)):generated;
      addVersion({...m,operationId:op.id,buffer,score:null,desc:op.model||'복구한 음악',...(op.grounded?{grounded:op.grounded}:{})});
      S.screen='version';S.script=null;
      const wait=Math.max(0,(op.completedAt-op.createdAt)*1000);S.waitMs+=wait;
      log('wait',{kind:op.kind,ms:wait,recovered:true});
      log(op.kind,{version:cur().id,range:m.range,prompt:m.prompt,recovered:true,operationId:op.id});
      log('recovery_complete',{version:cur().id,operationId:op.id});
    }finally{S.busy=false;ui();await saveBeforeOperation();}
  }
  return {run,added,resume,get locked(){return locked;}};
}
