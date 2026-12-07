import {setText,translate,onLanguageChange} from './i18n.js';
// A guided example inside the shared editor. No model requests or study results.
export function setupGuide() {
  const targets={seed:['#seedView .card','#gen'],play:['#verView .vcol'],
    whole:['#otherCard'],range:['#verTlSlot','#editCard'],choose:['#steps','#abSeg']};
  let step='seed';
  const style=document.createElement('style');
  style.textContent='.study-guide-target{outline:3px solid #2563eb!important;outline-offset:5px;border-radius:6px}body{padding-bottom:24px}button:disabled{opacity:.75}.study-guide-note{font-size:14px;line-height:1.65;color:#334155;margin-top:12px}.study-guide-note strong{display:block;color:#1d4ed8;margin-bottom:3px}.study-guide-generate{flex:1;margin-top:0}#seedView .foot #gen{flex-shrink:0}';
  document.head.append(style);
  function note(id,title,text){
    const box=document.createElement('div');box.id=id;box.className='study-guide-note';
    const heading=document.createElement('strong');setText(heading,title);
    const body=document.createElement('span');setText(body,text);box.append(heading,body);return box;
  }
  $('suggestBtn').closest('.row').after(note('studyGuideSuggest','Turn into prompts for my clip 버튼 · 추천 받기 (선택)',
    '바로 위 버튼을 누르면 입력한 느낌에 맞는 음악 설명 후보를 추천합니다. 추천 없이 다음 단계로 넘어가도 됩니다.'));
  const generateNote=note('studyGuideGenerate','Write the script → Generate v1',
    '먼저 음악 생성용 최종 설명문을 만들고 확인·수정합니다. 이후 Generate v1을 누르면 음악이 만들어집니다.');
  generateNote.classList.add('study-guide-generate');$('gen').before(generateNote);
  // Deterministic example audio prepared locally; it never uses the editor backend.
  const first=new AudioBuffer({length:Math.round(S.dur*SR),sampleRate:SR,numberOfChannels:1});
  const samples=first.getChannelData(0);
  for(let i=0;i<samples.length;i++){
    const t=i/SR,env=Math.min(1,t*5,(S.dur-t)*5);
    samples[i]=.075*env*(Math.sin(2*Math.PI*220*t)+.4*Math.sin(2*Math.PI*330*t));
  }
  const second=new AudioBuffer({length:samples.length,sampleRate:SR,numberOfChannels:1});
  second.copyToChannel(samples,0);
  const changed=second.getChannelData(0);
  for(let i=SR;i<3*SR;i++){
    const t=i/SR,env=Math.min(1,(t-1)*10,(3-t)*10);
    changed[i]+=.05*env*Math.sin(2*Math.PI*440*t);
  }
  addVersion({parent:null,kind:'generate',prompt:'차분하고 따뜻한 음악',desc:'안내용 예시',score:null,buffer:first,label:'example'});
  addVersion({parent:0,kind:'edit',prompt:'이 부분을 조금 더 밝게',range:[1,3],desc:'구간 수정 예시',score:null,buffer:second,label:'example edit'});
  const versions=S.versions.slice();
  function exampleCopy(){
    $('intent').value=translate('차분하고 따뜻한 음악');$('instr').value=translate('이 부분을 조금 더 밝게');
    versions[0].prompt=translate('차분하고 따뜻한 음악');versions[0].desc=translate('안내용 예시');
    versions[1].prompt=translate('이 부분을 조금 더 밝게');versions[1].desc=translate('구간 수정 예시');
  }
  onLanguageChange(()=>{exampleCopy();ui();enforce();});
  function enforce(){
    for(const node of document.querySelectorAll('button,input,select,textarea')){
      const playback=['playBtn','listenA','listenB'].includes(node.id);
      const version=step==='choose'&&node.parentElement?.id==='steps'&&/^v[12]$/.test(node.textContent);
      node.disabled=!(playback||version);
    }
    setText($('projName'),'· 사용법 안내 예시');
    setText($('analysis'),'');
    $('seedNext').hidden=true;
    if(step==='seed')setText($('gen'),'Write the script →');
    // Timeline selection is shown by the guide, not used as a practice task.
    $('tl').style.pointerEvents='none';
  }
  function show(next){
    if(!targets[next])throw Error('사용법 안내 단계를 확인해 주세요.');
    stop();step=next;S.cond=step==='whole'?'C2':'C3';
    S.versions=step==='seed'?[]:step==='choose'?versions.slice():versions.slice(0,1);
    S.view=step==='choose'?1:0;S.screen=step==='seed'?'seed':'version';S.pos=0;
    S.sel=step==='range'?[1,3]:null;
    exampleCopy();
    ui();enforce();
    document.querySelectorAll('.study-guide-target').forEach(n=>n.classList.remove('study-guide-target'));
    const nodes=targets[step].map(selector=>document.querySelector(selector));
    if(nodes.some(n=>!n))throw Error('편집기 화면이 바뀌어 안내 위치를 찾지 못했습니다. 연구자에게 알려 주세요.');
    nodes.forEach(n=>n.classList.add('study-guide-target'));
    const y=Math.min(...nodes.map(n=>n.getBoundingClientRect().top+scrollY));
    scrollTo(0,Math.max(0,y-20));
  }
  return {show,enforce};
}
