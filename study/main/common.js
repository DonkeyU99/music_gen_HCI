import {localizedText,setText,setTextAttribute,pruneTranslations} from './i18n.js';
export {setText} from './i18n.js';
export const basePath=document.querySelector('meta[name="study-base"]')?.content||'';
export const routePath=()=>location.pathname.slice(basePath.length)||'/';
export const studyUrl=path=>typeof path==='string'&&path.startsWith('/')&&!path.startsWith('//')&&basePath&&!path.startsWith(basePath+'/')?basePath+path:path;
export const ctx = {protocol:null, session:null, token:'', preview:false, offset:0, render:null, renderId:0};
export const $ = id => document.getElementById(id);
export const conditionName = id => ctx.protocol.conditions[id].name;
export const timerContinuesNotice='7분 제한이 있는 과제는 시작 후 창을 닫거나 연결이 끊겨도 시간이 계속 흐릅니다. 다시 접속해도 시간이 초기화되지 않습니다.';
export const resumeNotice='같은 개인 링크로 돌아오면 저장된 진행 상태부터 이어갈 수 있습니다. 시간이 끝난 과제에서는 새로 생성·수정할 수 없으며, 저장된 음악 선택과 설문을 진행할 수 있습니다.';
export const breakNotice='쉬어 가려면 현재 과제와 설문을 마친 뒤, 다음 과제를 시작하기 전에 쉬어 주세요. 사용법 안내와 설문에는 시간 제한이 없습니다.';
export function el(tag, attrs = {}, ...children) {
  const n = document.createElement(tag);
  for (const [key,value] of Object.entries(attrs)) {
    if (key === 'class') n.className = value;
    else if (key === 'text') n.append(attrs.translate==='no'?document.createTextNode(String(value)):localizedText(value));
    else if (key === 'translate') n.setAttribute(key,value);
    else if (['title','placeholder','aria-label'].includes(key)) setTextAttribute(n,key,value);
    else if (key.startsWith('aria-')) n.setAttribute(key,value);
    else n[key] = ['src','href'].includes(key)?studyUrl(value):value;
  }
  for (const child of children.flat(Infinity)) if (child != null) n.append(typeof child==='string'&&attrs.translate!=='no'?localizedText(child):child);
  return n;
}
export function page(...nodes) { $('app').replaceChildren(...nodes.filter(n=>n!=null));pruneTranslations(); }
export function setError(e,retry=null) {
  const box = $('error');
  box.hidden = !e;
  if(e)ctx.issue=ctx.issue||'save';
  if (e) box.replaceChildren(el('span',{text:e.message || String(e)}), el('button',{text:retry?'다시 시도':'다시 불러오기',onclick:async event=>{
    if(!retry)return location.reload();
    event.currentTarget.disabled=true;
    try{await retry();setError(null);}catch(err){setError(err,retry);}
  }}));
}
export async function request(path, opts = {}) {
  const headers = new Headers(opts.headers || {});
  if (ctx.token) headers.set('Authorization','Bearer '+ctx.token);
  let body = opts.body;
  if (body && !(body instanceof ArrayBuffer) && !(body instanceof Blob) && !ArrayBuffer.isView(body)) {
    headers.set('Content-Type','application/json'); body = JSON.stringify(body);
  }
  let r;
  const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),30000);
  try { r = await fetch(studyUrl(path),{...opts,headers,body,signal:opts.signal||controller.signal}); }
  catch { throw Object.assign(new Error('서버에 연결하지 못했습니다. 창을 닫지 말고 연결을 확인해 주세요.'),{network:true}); }
  finally{clearTimeout(timeout);}
  if (!r.ok) { const error = await r.json().catch(()=>({error:'서버에 연결하지 못했습니다.'})); throw Object.assign(new Error(error.error),{status:r.status}); }
  return r;
}
export async function json(path, opts) { return (await request(path,opts)).json(); }
let chain = Promise.resolve();
export function queue(fn) {
  const result = chain.then(fn);
  chain = result.catch(()=>{});
  return result;
}
export function acceptResponse(data) {
  ctx.session = data.session;
  if (data.serverTime) ctx.offset = data.serverTime * 1000 - Date.now();
}
export async function mutate(action,data={}) {
  const opts={method:'POST',body:{action,data,revision:ctx.session.revision,requestId:crypto.randomUUID()}};
  let result;
  try{result=await json('/study/api/session',opts);}
  catch(e){if(!e.network&&!(e.status>=500))throw e;result=await json('/study/api/session',opts);}
  acceptResponse(result); return ctx.session;
}
export function act(action,data={},render=true) {
  return queue(async()=>{ saved('저장 중…'); await mutate(action,data); saved('저장 완료'); if(render) ctx.render(); });
}
export function saved(text) {
  const node=$('saveStatus');if(node)setText(node,text);
  ctx.dirty=text!=='저장 완료';
  if(text==='저장 완료'&&ctx.issue==='save'){ctx.issue=null;setError(null);}
}
export function button(text, action, primary=true) {
  return el('button',{text,class:primary?'primary':'',type:'button',onclick:async e=>{
    const b=e.currentTarget; b.disabled=true; setError(null);
    try { await action(); } catch(err) { setError(err); saved('저장 실패 · 다시 시도해 주세요'); } finally { b.disabled=false; }
  }});
}
export function progress(index, total=4) {
  return el('div',{class:'steps','aria-label':`${index+1}/${total} 과제`},Array.from({length:total},(_,i)=>el('span',{class:i<index?'done':i===index?'current':''})));
}
export function scale(key,title,value,{na=false,disabled=false,hint=null,feature=false}={}) {
  const choice=v=>el('label',{class:typeof v==='string'?'extra':''},
    el('input',{type:'radio',name:key,value:String(v),checked:value===v,disabled,required:true}),
    v==='na'?'해당 없음':v==='unknown'?'판단 불가':v==='unused'?'사용하지 않음':String(v));
  return el('div',{class:'scale-question'},el('label',{class:'scale-title',text:title}),
    hint||feature?el('p',{class:'hint',text:hint||'4는 영향 없음입니다. 쓰지 않았다면 ‘사용하지 않음’을 골라 주세요.'}):null,
    el('div',{class:'scale'},
      el('div',{class:'scale-main'},el('div',{class:'scale-values'},[1,2,3,4,5,6,7].map(choice)),
        el('div',{class:'scale-ends'},el('span',{text:feature?'1 매우 방해됐다':'1 전혀 그렇지 않다'}),el('span',{text:feature?'7 매우 도움됐다':'7 매우 그렇다'}))),
      el('div',{class:'scale-extras'},[...(na?['na']:[]),...(feature?['unused']:[]),'unknown'].map(choice))));
}
export function formValues(form) {
  const out=Object.fromEntries(new FormData(form));
  for(const [k,v] of Object.entries(out)) if(/^(?:[PE][1-6]|F3_prompt|F3_timeline)$/.test(k)&&/^[1-7]$/.test(v)) out[k]=Number(v);
  if(form.elements.noTiming){out.hasTimingIntent=out.noTiming!=='on';if(!out.hasTimingIntent)out.I2='특정 시점 의도 없음';}
  if(form.elements.F5_noTimingAttempt){out.F5_noTimingAttempt=form.elements.F5_noTimingAttempt.checked;if(out.F5_noTimingAttempt)out.F5_timingExperience='';}
  return out;
}
export function localKey() { return `main-study:${ctx.studyId}:${ctx.role}:${ctx.session.id}:${ctx.session.trialIndex}:${ctx.session.step}`; }
export function draftValues(server={}) {
  try {
    const local=JSON.parse(localStorage.getItem(localKey())||'null');
    const savedAt=ctx.session.step==='final'?ctx.session.finalDraftSavedAt:ctx.session.trials[ctx.session.trialIndex].draftSavedAt?.[ctx.session.step];
    return local&&local.at>(savedAt||0)*1000?{...server,...local.values}:server;
  } catch { return server; }
}
export function wireForm(form,action) {
  let timer;
  const generation=ctx.renderId,key=localKey();
  const saveDraft=()=>queue(async()=>{if(ctx.renderId!==generation||!form.isConnected)return;await mutate('draft',formValues(form));saved('저장 완료');}).catch(setError);
  window.addEventListener('study-online',()=>{if(ctx.renderId===generation&&ctx.dirty)saveDraft();});
  form.addEventListener('input',()=>{
    const data=formValues(form); try { localStorage.setItem(key,JSON.stringify({values:data,at:now()})); } catch {}
    clearTimeout(timer); saved('저장 중…');
    timer=setTimeout(()=>{
      if(ctx.renderId!==generation) return;
      saveDraft();
    },700);
  });
  form.onsubmit=async e=>{
    e.preventDefault(); if(!form.reportValidity()) return;
    clearTimeout(timer); const b=form.querySelector('[type=submit]'); b.disabled=true;
    try { await act(action,formValues(form)); try{localStorage.removeItem(key);}catch{} }
    catch(err){setError(err);saved('저장 실패 · 다시 시도해 주세요');}
    finally {b.disabled=false;}
  };
  return form;
}
export function submit(text='저장하고 다음으로') { return el('button',{class:'primary',type:'submit',text}); }
export function status() { return el('span',{class:'save-status',id:'saveStatus',text:'저장 완료'}); }
export function media(resultId) {
  return el('video',{class:'media',controls:true,preload:'metadata',playsInline:true,
    src:`/study/media/${resultId}.mp4?access=${encodeURIComponent(ctx.token)}`});
}
export function now() { return Date.now()+ctx.offset; }
export function timeLeft(deadline) {
  const sec=Math.max(0,Math.ceil((deadline*1000-now())/1000));
  return `${Math.floor(sec/60)}:${String(sec%60).padStart(2,'0')}`;
}

export async function presence(help=false){
  if(!ctx.session||!ctx.token)return;
  await json('/study/api/presence',{method:'POST',body:{visible:!document.hidden,step:ctx.session.step,issue:ctx.issue||null,help}});
}
export function startPresence(){
  let failed=0;
  const pulse=async()=>{
    try{await presence();const restored=failed>0;failed=0;$('connection').hidden=true;if(restored||(ctx.issue==='save'&&ctx.dirty))window.dispatchEvent(new Event('study-online'));}
    catch{failed++;if(failed>=2||!navigator.onLine){$('connection').hidden=false;}}
  };
  window.addEventListener('offline',()=>{$('connection').hidden=false;});
  window.addEventListener('online',pulse);document.addEventListener('visibilitychange',pulse);
  window.addEventListener('beforeunload',e=>{if(ctx.dirty||ctx.editorBusy){e.preventDefault();e.returnValue='';}});
  pulse();setInterval(pulse,15000);
}
