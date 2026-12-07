import {setText,translate,onLanguageChange} from './i18n.js';
// A guided example inside the shared editor. No model requests or study results.
export function setupGuide({condition=null,onNavigate=()=>{}}={}) {
  const targets={seed:['#seedView .card','#gen'],suggest:['#studyGuideRecommendations','#gen'],script:['#scriptBox','#gen'],play:['#verView .vcol'],
    finish:['#verView .vcol'],once:['#otherCard'],revision:['#verView .vcol'],
    whole:['#toSeed'],regenerate:['#scriptBox','#gen'],range:['#verTlSlot'],edit:['#instr','#edit'],choose:['#steps','#abSeg']};
  let step='seed',selectedSuggestion=-1,userFeeling=null,selectedRange=null,userInstruction=null;
  const seedSteps=['seed','suggest','script'];
  const style=document.createElement('style');
  style.textContent='.study-guide-target{outline:3px solid #2563eb!important;outline-offset:5px;border-radius:6px}body{padding-bottom:24px}button:disabled{opacity:.75}.study-guide-note{font-size:14px;line-height:1.65;color:#334155;margin-top:12px}.study-guide-note strong{display:block;color:#1d4ed8;margin-bottom:3px}.study-guide-generate{flex:1;margin-top:0}#seedView .foot #gen{flex-shrink:0}';
  document.head.append(style);
  style.textContent+='.study-guide-common #verView .vGrid{grid-template-columns:1fr}#seedView .foot #gen{margin-left:auto}';
  style.textContent+='.study-guide-target.study-guide-optional{outline-style:dashed!important;outline-width:2px!important}.study-guide-note:first-child{margin-top:0;margin-bottom:14px}.study-guide-optional-note strong{color:#475569}#studyGuideRecommendations.study-guide-target{padding:8px;margin-top:12px}#studyGuideRecommendations #promptBox{margin-top:14px}#sugg li:focus-visible{outline:2px solid #2563eb;outline-offset:2px}';
  function note(id,title,text){
    const box=document.createElement('div');box.id=id;box.className='study-guide-note';
    const heading=document.createElement('strong');setText(heading,title);
    const body=document.createElement('span');setText(body,text);box.append(heading,body);return box;
  }
  const feelingNote=note('studyGuideFeeling','선택 · 느낌 입력 또는 키워드 선택',
    '빈칸으로 진행할 수도 있습니다. 추천을 받고 싶다면 느낌을 먼저 입력해 주세요.');
  feelingNote.classList.add('study-guide-optional-note');$('intent').previousElementSibling.before(feelingNote);
  const suggestNote=note('studyGuideSuggest','선택 · Turn into prompts for my clip',
    '바로 위 버튼으로 추천을 받습니다. 추천을 생략하고 Write the script로 넘어가도 됩니다.');
  suggestNote.classList.add('study-guide-optional-note');$('suggestBtn').closest('.row').after(suggestNote);
  const resultNote=note('studyGuideResults','선택 · 추천 결과 예시',
    '후보를 하나 누르면 아래 Prompt for v1에 들어갑니다. 본 과제에서는 이 설명을 직접 고칠 수 있습니다.');
  resultNote.classList.add('study-guide-optional-note');$('sugg').before(resultNote);
  const recommendations=document.createElement('div');recommendations.id='studyGuideRecommendations';
  $('sugg').before(recommendations);recommendations.append($('sugg'),$('promptBox'));
  $('scriptBox').prepend(note('studyGuideScript','최종 설명 예시 · 직접 수정은 선택',
    'Write the script가 자동으로 채운 설명을 확인합니다. 새로 작성할 필요는 없습니다.'));
  const generateNote=note('studyGuideGenerate','필수 · 설명 확인 → 음악 생성',
    'Write the script로 설명을 확인한 뒤 Generate v1을 눌러 음악을 만듭니다. 추천은 생략해도 됩니다.');
  generateNote.classList.add('study-guide-generate');$('gen').before(generateNote);
  const rangeNote=note('studyGuideRange','아래 음악 파형을 마우스로 드래그해 보세요.',
    '양쪽 파란 손잡이로 범위를 조절할 수 있습니다. 선택한 뒤 ‘다음’을 눌러 원하는 변화를 적어 보세요.');
  const rangeStatus=document.createElement('p');rangeStatus.id='studyGuideRangeStatus';rangeStatus.setAttribute('aria-live','polite');
  rangeStatus.style.margin='6px 0 0';rangeNote.append(rangeStatus);$('verTlSlot').prepend(rangeNote);
  // Prepared data goes through the editor's own recommendation renderer. No suggestion/compose calls.
  const suggestionExamples=[
    {style:'따뜻한 피아노',role:'typical',instruments:['부드러운 피아노','잔잔한 스트링'],why:'차분하고 따뜻한 분위기를 유지합니다.',prompt:'Soft piano with gentle strings, calm and warm, a relaxed pace, instrumental, no vocals.'},
    {style:'포근한 어쿠스틱',role:'organic',instruments:['어쿠스틱 기타','가벼운 퍼커션'],why:'부드러운 리듬으로 편안한 느낌을 더합니다.',prompt:'Fingerpicked acoustic guitar with light percussion, cozy and gentle, a relaxed pace, instrumental, no vocals.'},
    {style:'몽환적인 신스',role:'contrast',instruments:['따뜻한 신스 패드','은은한 벨'],why:'여유로운 소리로 몽환적인 느낌을 더합니다.',prompt:'Warm synth pads with soft bell tones, dreamy and spacious, slowly evolving, instrumental, no vocals.'}
  ];
  // These guide-only handlers replace model-backed actions; the real task gets a fresh editor.
  $('intent').oninput=()=>{userFeeling=$('intent').value;ui();};
  $('suggestBtn').onclick=()=>{selectedSuggestion=-1;if(step==='suggest'){exampleCopy();ui();}else onNavigate('suggest');};
  $('gen').onclick=()=>onNavigate(step==='script'?'play':'script');
  $('instr').oninput=()=>{userInstruction=$('instr').value;ui();};
  $('edit').onclick=()=>{if(step==='edit'&&S.sel&&S.sel[1]-S.sel[0]>=.5)onNavigate('choose');};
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
  const whole=condition==='C2',start=whole?0:1,end=whole?S.dur:3;
  for(let i=start*SR;i<end*SR;i++){
    const t=i/SR,env=Math.min(1,(t-start)*10,(end-t)*10);
    changed[i]+=.05*env*Math.sin(2*Math.PI*440*t);
  }
  addVersion({parent:null,kind:'generate',prompt:'차분하고 따뜻한 음악',desc:'안내용 예시',score:null,buffer:first,label:'example'});
  addVersion({parent:0,kind:whole?'regenerate':'edit',prompt:'이 부분을 조금 더 밝게',
    ...(whole?{}:{range:[1,3]}),desc:'구간 수정 예시',score:null,buffer:second,label:whole?'full track':'example edit'});
  const versions=S.versions.slice();
  function prepareRangeExample(range){
    const buffer=new AudioBuffer({length:samples.length,sampleRate:SR,numberOfChannels:1});buffer.copyToChannel(samples,0);
    const data=buffer.getChannelData(0),[a,b]=range;
    for(let i=Math.round(a*SR);i<Math.round(b*SR);i++){
      const t=i/SR,env=Math.max(0,Math.min(1,(t-a)*10,(b-t)*10));data[i]+=.05*env*Math.sin(2*Math.PI*440*t);
    }
    S.versions=versions.slice(0,1);
    addVersion({parent:0,kind:'edit',prompt:userInstruction??translate('이 부분을 조금 더 밝게'),range:[...range],desc:translate('구간 수정 예시'),score:null,buffer,label:'example edit'});
    versions[1]=S.versions[1];
  }
  function exampleCopy(){
    $('intent').value=userFeeling??translate('차분하고 따뜻한 음악');$('instr').value=userInstruction??translate('이 부분을 조금 더 밝게');
    versions[0].prompt=translate('차분하고 따뜻한 음악');versions[0].desc=translate('안내용 예시');
    versions[1].prompt=whole?translate('음악 전체를 조금 더 밝게'):userInstruction??translate('이 부분을 조금 더 밝게');versions[1].desc=translate(whole?'전체 재생성 예시':'구간 수정 예시');
    if(seedSteps.includes(step)){
      const chosen=suggestionExamples[selectedSuggestion]||suggestionExamples[0];
      S.suggestions=step==='suggest'?suggestionExamples.map(s=>({...s,style:translate(s.style),instruments:s.instruments.map(v=>translate(v)),why:translate(s.why)})):[];
      S.chosen=step==='suggest'?selectedSuggestion:-1;$('prompt').value=step==='suggest'&&selectedSuggestion>=0?chosen.prompt:'';
      if(step==='script'){
        const script=chosen.prompt+' Keep a steady background rhythm, add a brief lift as the dancers jump near the end, then settle gently.';
        S.script={script,words:'',feeling:$('intent').value,source:'example'};$('script').value=script;
      }
    }
    if(step==='regenerate'){
      $('intent').value=translate('음악 전체를 조금 더 밝게');
      S.script={script:translate('밝고 따뜻한 피아노 음악'),words:'',feeling:$('intent').value,source:'example'};
      $('script').value=S.script.script;
    }
  }
  onLanguageChange(()=>{exampleCopy();ui();enforce();});
  function enforce(){
    const selecting=['range','edit'].includes(step),validRange=S.sel&&S.sel[1]-S.sel[0]>=.5;
    for(const node of document.querySelectorAll('button,input,select,textarea')){
      const playback=['playBtn','listenA','listenB'].includes(node.id);
      const version=step==='choose'&&node.parentElement?.id==='steps'&&/^v[12]$/.test(node.textContent);
      const example=seedSteps.includes(step)&&(node.id==='gen'||node.id==='suggestBtn'&&step!=='script'&&!!$('intent').value.trim())||step==='seed'&&(node.id==='intent'||node.parentElement?.id==='seedChips');
      const rangeControl=selecting&&(node.id==='clearSel'||node.id==='rangeBtn')&&!!validRange;
      const editExample=step==='edit'&&(node.id==='instr'||node.id==='edit'&&!!validRange);
      node.disabled=!(playback||version||example||rangeControl||editExample);
    }
    if(step==='seed')for(const chip of $('seedChips').children)chip.onclick=()=>{
      const words=$('intent').value.split(',').map(s=>s.trim()).filter(Boolean),word=chip.textContent;
      userFeeling=(words.some(s=>s.toLowerCase()===word)?words.filter(s=>s.toLowerCase()!==word):[...words,word]).join(', ');
      $('intent').value=userFeeling;ui();
    };
    setText($('projName'),'· 사용법 안내 예시');
    setText($('analysis'),'');
    $('seedNext').hidden=true;
    $('studyGuideFeeling').hidden=step!=='seed';$('studyGuideSuggest').hidden=!['seed','suggest'].includes(step);
    $('studyGuideResults').hidden=step!=='suggest';$('studyGuideScript').hidden=step!=='script';
    $('studyGuideGenerate').hidden=!seedSteps.includes(step);
    rangeNote.hidden=step!=='range';
    if(selecting){
      selectedRange=validRange?[...S.sel]:null;
      setText(rangeStatus,validRange?`선택한 구간: ${S.sel[0].toFixed(1)}–${S.sel[1].toFixed(1)}초`:'아직 선택된 구간이 없습니다. 파형 위에서 마우스를 누른 채 옆으로 움직여 보세요.');
      setText($('tlHint'),validRange?'손잡이: 길이 조절 · 안쪽: 구간 이동':'마우스를 누른 채 드래그해 구간 선택');
    }
    if(['seed','suggest'].includes(step))setText($('gen'),'Write the script →');
    if(step==='script'){setText($('gen'),'Generate v1 →');setText($('scriptWhy'),'');}
    if(step==='regenerate')setText($('gen'),'Regenerate → v2');
    if(step==='suggest')for(const [i,item] of [...$('sugg').children].entries()){
      item.setAttribute('role','button');item.tabIndex=0;item.setAttribute('aria-pressed',String(i===selectedSuggestion));
      item.onclick=()=>{selectedSuggestion=i;exampleCopy();ui();};
      item.onkeydown=e=>{if(e.target===item&&['Enter',' '].includes(e.key)){e.preventDefault();item.click();$('sugg').children[i].focus();}};
    }
    if(['play','finish'].includes(step))$('otherCard').hidden=true;
    // Reuse the editor's native drag/resize controls; no guide audio or actions are saved.
    $('tl').style.pointerEvents=selecting?'auto':'none';
  }
  function show(next){
    if(!targets[next])throw Error('사용법 안내 단계를 확인해 주세요.');
    stop();step=next;S.cond=condition||(['whole','regenerate'].includes(step)?'C2':['range','edit','choose'].includes(step)?'C3':'C1');
    if(step==='seed')selectedSuggestion=-1;
    document.body.classList.toggle('study-guide-common',['play','finish'].includes(step));
    if(step==='choose'&&S.cond==='C3')prepareRangeExample(selectedRange||[1,3]);
    S.versions=seedSteps.includes(step)?[]:step==='choose'?versions.slice():versions.slice(0,1);
    S.view=step==='choose'?1:0;S.screen=[...seedSteps,'regenerate'].includes(step)?'seed':'version';S.pos=0;S.script=null;
    S.suggestions=[];S.chosen=-1;$('prompt').value='';
    S.sel=['range','edit'].includes(step)?selectedRange?.slice()||(step==='edit'?[1,3]:null):null;
    exampleCopy();
    ui();enforce();
    document.querySelectorAll('.study-guide-target').forEach(n=>n.classList.remove('study-guide-target','study-guide-optional'));
    const nodes=targets[step].map(selector=>document.querySelector(selector));
    if(nodes.some(n=>!n))throw Error('편집기 화면이 바뀌어 안내 위치를 찾지 못했습니다. 연구자에게 알려 주세요.');
    nodes.forEach(n=>{n.classList.add('study-guide-target');if(['seed','suggest'].includes(step)&&n.id!=='gen')n.classList.add('study-guide-optional');});
    const y=Math.min(...nodes.map(n=>n.getBoundingClientRect().top+scrollY));
    scrollTo(0,Math.max(0,y-20));
  }
  return {show,enforce};
}
