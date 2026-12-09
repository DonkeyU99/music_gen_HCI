// Runs before the shared editor. Keep all adaptation confined to the study iframe.
(() => {
  const basePath=document.querySelector('meta[name="study-base"]')?.content||'';
  window.__studyPath=path=>path.startsWith('/')&&!path.startsWith('//')&&basePath&&!path.startsWith(basePath+'/')?basePath+path:path;
  const query=new URLSearchParams(location.search),token=query.get('access'),trial=query.get('trial');
  const nativeFetch=window.fetch.bind(window);
  const originalFetch=(input,options)=>{
    const url=new URL(typeof input==='string'?input:input instanceof URL?input.href:input.url,location.href);
    if(url.origin===location.origin)url.pathname=window.__studyPath(url.pathname);
    return nativeFetch(input instanceof Request?new Request(url,input):url,options);
  };
  const hide=document.createElement('style');hide.id='studyLoadingStyle';hide.textContent='body{visibility:hidden}';document.head.append(hide);
  window.__studyHealth=null;
  window.fetch=async(input,options={})=>{
    const url=new URL(typeof input==='string'?input:input instanceof URL?input.href:input.url,location.href);
    if(query.get('guide')==='1'&&(options.method||(input instanceof Request?input.method:'GET')).toUpperCase()!=='GET')
      return new Response(JSON.stringify({error:'사용법 안내에서는 음악을 생성하지 않습니다.'}),{status:403,headers:{'Content-Type':'application/json'}});
    const headers=new Headers(options.headers||(input instanceof Request?input.headers:{}));
    if(url.origin===location.origin){headers.set('Authorization','Bearer '+token);headers.set('X-Study-Trial',trial);
      headers.set('X-Study-Phase',query.get('guide')==='1'?'guide':'task');}
    const operation=window.__studyOperation;
    if(operation&&url.origin===location.origin)headers.set('X-Study-Operation',operation);
    const music=operation&&['/generate','/edit'].includes(url.pathname);
    let response;
    try{response=await originalFetch(input,{...options,headers});}
    catch(e){if(!music)throw e;}
    if(music&&(!response||response.status===202)){
      for(let i=0;i<600;i++){
        try{
          const result=await originalFetch(`/study/api/operations/${operation}/result`,{headers});
          if(result.status!==202)return result;
          const op=await result.json();
          if(['failed','interrupted','cancelled','new'].includes(op.status))return new Response(JSON.stringify({error:op.error||'생성 연결이 중단되었습니다. 화면을 다시 불러와 주세요.'}),{status:503});
        }catch{}
        await new Promise(r=>setTimeout(r,1200));
      }
      throw Error('음악 처리 상태를 확인하지 못했습니다. 같은 링크를 다시 열어 복구해 주세요.');
    }
    if(url.pathname==='/health'){
      window.__studyHealth=response.ok?await response.clone().json():{error:true};
    }
    return response;
  };
})();
