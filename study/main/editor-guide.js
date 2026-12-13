import {setText,translate,onLanguageChange,localizedCueText} from './i18n.js';
// A guided example inside the shared editor. No model requests or study results.
export function setupGuide({condition=null,onNavigate=()=>{}}={}) {
  const offersSuggestions=!!COND[condition||'C1'].suggest;
  const targets={seed:['#seedView .card','#gen'],keywords:['#studyGuideKeywordBlock'],range_keywords:['#studyGuideRangeKeywords'],edit_ideas:['#instr','#studyGuideEditIdeas'],suggest:['#suggestBtn','#studyGuideRecommendations','#gen'],script:['#scriptBox','#gen'],play:['#verView .vcol'],
    finish:['#verView .vcol'],once:['#verTlSlot'],revision:['#verView .vcol'],
    whole:['#toSeed'],regenerate:['#scriptBox','#gen'],range:['#verTlSlot','#studyGuideRangeControls'],edit_request:['#studyGuideChange','#instr'],edit_recommendations:['#studyGuideRangeKeywords','#studyGuideEditIdeas'],edit:['#studyGuideEdges','#edit'],choose:['#steps']};
  let step='seed',selectedSuggestion=-1,userFeeling=null,selectedRange=null,userInstruction=null,keywordShown=false,suggestionsShown=false,rangeKeywordsShown=false,ideasShown=false;
  const seedSteps=['seed','keywords','suggest','script'];
  const editSteps=['edit_request','edit_recommendations','edit','range_keywords','edit_ideas'];
  const style=document.createElement('style');
  style.textContent='.study-guide-target{outline:3px solid #2563eb!important;outline-offset:5px;border-radius:6px}body{padding-bottom:24px}button:disabled{opacity:.75}.study-guide-note{font-size:14px;line-height:1.65;color:#334155;margin-top:12px}.study-guide-note strong{display:block;color:#1d4ed8;margin-bottom:3px}.study-guide-generate{flex:1;margin-top:0}#seedView .foot #gen{flex-shrink:0}';
  document.head.append(style);
  style.textContent+='.study-guide-common #verView .vGrid{grid-template-columns:1fr}#seedView .foot #gen{margin-left:auto}';
  style.textContent+='.study-guide-target.study-guide-optional{outline-style:dashed!important;outline-width:2px!important}.study-guide-note:first-child{margin-top:0;margin-bottom:14px}.study-guide-optional-note strong{color:#475569}#studyGuideRecommendations.study-guide-target{padding:8px;margin-top:12px}#studyGuideRecommendations #promptBox{margin-top:14px}#sugg li:focus-visible{outline:2px solid #2563eb;outline-offset:2px}';
  style.textContent+='#studyGuideMarkers{position:absolute;left:0;top:0;width:0;height:0;z-index:40;pointer-events:none}.study-guide-marker{position:absolute;display:grid;place-items:center;width:26px;height:26px;border:2px solid white;border-radius:50%;background:#2563eb;color:white;font:750 14px/1 system-ui;box-shadow:0 0 0 1px #2563eb;pointer-events:none}.study-guide-marker[hidden]{display:none!important}';
  const markerLayer=document.createElement('div');markerLayer.id='studyGuideMarkers';markerLayer.setAttribute('aria-hidden','true');document.body.append(markerLayer);
  let markers=[],markerFrame=0;
  function positionMarkers(){
    if(markerFrame)return;
    markerFrame=requestAnimationFrame(()=>{
      markerFrame=0;
      for(const {node,badge} of markers){
        const r=node.getBoundingClientRect();badge.hidden=!r.width||!r.height;
        if(!badge.hidden){
          const wave=node.id==='tl';
          badge.style.left=`${Math.max(6,r.left+scrollX+(wave?GUT:0)-12)}px`;
          badge.style.top=`${Math.max(node.id==='steps'?scrollY+6:6,r.top+scrollY+(wave?RULER+CLIP+GAP-13:-24))}px`;
        }
      }
    });
  }
  function markAnchors(anchors){
    markerLayer.replaceChildren();markers=[];
    for(const anchor of anchors||[])if(anchor.frame!=='parent'){
      const node=document.querySelector(anchor.target);
      if(!node)throw Error('편집기 화면이 바뀌어 안내 위치를 찾지 못했습니다. 연구자에게 알려 주세요.');
      const badge=document.createElement('span');badge.className='study-guide-marker';badge.textContent=anchor.number;badge.dataset.target=anchor.target;
      markerLayer.append(badge);markers.push({node,badge});
    }
    positionMarkers();
  }
  window.addEventListener('scroll',positionMarkers,{passive:true});window.addEventListener('resize',positionMarkers);
  new ResizeObserver(positionMarkers).observe(document.body);
  function note(id,title,text){
    const box=document.createElement('div');box.id=id;box.className='study-guide-note';
    const heading=document.createElement('strong');setText(heading,title);
    const body=document.createElement('span');if(text.includes('▼'))body.append(localizedCueText(text));else setText(body,text);box.append(heading,body);return box;
  }
  const feelingNote=note('studyGuideFeeling','필수 · 원하는 느낌이나 요청',
    offersSuggestions?'원하는 느낌이나 요청을 자유롭게 적고, 필요하면 키워드로 덧붙일 수 있습니다.':'원하는 느낌이나 요청을 자유롭게 적어 주세요.');
  $('intent').previousElementSibling.before(feelingNote);
  const suggestNote=note('studyGuideSuggest','Turn into prompts for my clip · 추천 확인 후 반영은 선택',
    '입력한 느낌과 영상 정보를 바탕으로 설명 후보를 받습니다. 마음에 드는 후보가 있으면 골라 사용해도 됩니다.');
  suggestNote.classList.add('study-guide-optional-note');$('suggestBtn').closest('.row').after(suggestNote);
  const resultNote=note('studyGuideResults','추천 결과 예시 · 반영은 선택',
    '고른 후보는 Prompt for v1에 들어갑니다. Write the script는 이 내용과 입력한 느낌·영상 정보를 함께 반영해 최종 설명을 정리해 줍니다.');
  resultNote.classList.add('study-guide-optional-note');$('sugg').before(resultNote);
  const recommendations=document.createElement('div');recommendations.id='studyGuideRecommendations';
  $('sugg').before(recommendations);recommendations.append($('sugg'),$('promptBox'));
  $('scriptBox').prepend(note('studyGuideScript','최종 설명 예시 · 직접 수정은 선택',
    'Write the script가 자동으로 채운 설명을 확인합니다. 새로 작성할 필요는 없습니다.'));
  const generateNote=note('studyGuideGenerate','필수 · 설명 확인 → 음악 생성',
    offersSuggestions?'추천을 확인하고 사용할 내용만 골라 주세요. Write the script로 설명을 확인한 뒤 Generate v1을 눌러 음악을 만듭니다.':'Write the script로 설명을 확인한 뒤 Generate v1을 눌러 음악을 만듭니다.');
  generateNote.classList.add('study-guide-generate');$('gen').before(generateNote);
  const rangeNote=note('studyGuideRange','아래 음악 파형을 마우스로 드래그해 보세요.',
    '빨간색 ▼는 영상의 주요 순간을 가리킵니다. 이 예시의 ‘점프’처럼 음악을 맞추고 싶은 시점을 참고해 구간을 골라 보세요.');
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
  $('toSeed').onclick=()=>onNavigate('regenerate');
  $('suggestBtn').onclick=()=>{selectedSuggestion=-1;suggestionsShown=true;exampleCopy();ui();};
  $('gen').onclick=()=>onNavigate(step==='regenerate'?'choose':step==='script'?(COND[condition||'C1'].range?'range':whole?'whole':'once'):'script');
  $('instr').oninput=()=>{userInstruction=$('instr').value;ui();};
  $('edit').onclick=()=>{if(step==='edit'&&S.sel&&S.sel[1]-S.sel[0]>=.5)onNavigate('choose');};
  function block(id,before,nodes){const box=document.createElement('div');box.id=id;before.before(box);box.append(...nodes);return box;}
  const keywordBlock=block('studyGuideKeywordBlock',$('seedChips'),[$('seedChips'),$('clipChipsBtn').closest('.row')]);
  const suggestBlock=block('studyGuideSuggestBlock',$('suggestBtn').closest('.row'),[$('suggestBtn').closest('.row'),suggestNote,resultNote,recommendations]);
  const rangeBlock=block('studyGuideRangeKeywords',$('editChips'),[$('editChips'),$('rangeChipsBtn').closest('.row')]);
  const ideaBlock=block('studyGuideEditIdeas',$('editSuggestBtn').closest('.row'),[$('editSuggestBtn').closest('.row'),$('editSugg')]);
  const editRecommendations=block('studyGuideEditRecommendations',rangeBlock,[rangeBlock,ideaBlock]);
  $('rangePill').parentElement.id='studyGuideRangeControls';
  $('change').closest('.slider').id='studyGuideChange';
  $('abrupt').closest('.slider').id='studyGuideEdges';
  if(offersSuggestions)targets.seed=['#intent','#studyGuideKeywordBlock','#studyGuideSuggestBlock','#gen'];
  style.textContent+='#studyGuideKeywordBlock{margin-top:20px}#studyGuideSuggestBlock{margin-top:24px}#studyGuideSuggestBlock .row{margin-top:0}#studyGuideEditIdeas{margin-top:20px}';
  const chipExamples=()=>[
    {text:translate('따뜻함'),why:translate('안내용 예시'),group:'Feeling'},
    {text:translate('춤추는 호랑이'),why:translate('안내용 예시'),group:'You see'},
    {text:translate('끝부분의 점프'),why:translate('안내용 예시'),group:'Story'},
    {text:translate('가벼운 퍼커션'),why:translate('안내용 예시'),group:'Music'}];
  const ideaExamples=()=>[
    {instruction:translate('이 부분을 조금 더 밝게'),why:translate('안내용 예시'),role:'accent'},
    {instruction:translate('점프 순간에 가볍게 강조'),why:translate('안내용 예시'),role:'contrast'},
    {instruction:translate('리듬을 조금 더 부드럽게'),why:translate('안내용 예시'),role:'continuity'}];
  $('clipChipsBtn').onclick=()=>{keywordShown=true;S.clipChips=chipExamples();ui();};
  $('rangeChipsBtn').onclick=()=>{rangeKeywordsShown=true;S.rangeChips=chipExamples();S.rangeChipsFor=[...S.sel];ui();};
  $('editSuggestBtn').onclick=()=>{ideasShown=true;S.editSuggestions=ideaExamples();S.editSuggestRange=[...S.sel];ui();};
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
  const whole=COND[condition||'C1'].regen,start=whole?0:1,end=whole?S.dur:3;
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
    addVersion({parent:0,kind:'edit',prompt:translate(userInstruction??'이 부분을 조금 더 밝게'),range:[...range],change:+$('change').value/100,abrupt:+$('abrupt').value/100,desc:translate('구간 수정 예시'),score:null,buffer,label:'example edit'});
    versions[1]=S.versions[1];
  }
  function exampleCopy(){
    $('intent').value=userFeeling??(offersSuggestions&&step==='seed'?'':translate('차분하고 따뜻한 음악'));$('instr').value=translate(userInstruction??'이 부분을 조금 더 밝게');
    // Prepared timeline cue from make_tigers.py; never written to a participant's task analysis.
    S.analysis={spec:{bpm:120,mode:'major',hits:COND[condition||'C1'].range?[{t:3.4,event:translate('점프')}]:[]},summary:translate('안내용 예시')};
    versions[0].prompt=translate('차분하고 따뜻한 음악');versions[0].desc=translate('안내용 예시');
    versions[1].prompt=whole?translate('음악 전체를 조금 더 밝게'):translate(userInstruction??'이 부분을 조금 더 밝게');versions[1].desc=translate(whole?'전체 재생성 예시':'구간 수정 예시');
    if(keywordShown)S.clipChips=chipExamples();
    if(rangeKeywordsShown&&S.sel){S.rangeChips=chipExamples();S.rangeChipsFor=[...S.sel];}
    if(ideasShown&&S.sel){S.editSuggestions=ideaExamples();S.editSuggestRange=[...S.sel];}
    if(seedSteps.includes(step)){
      const chosen=suggestionExamples[selectedSuggestion]||suggestionExamples[0];
      const showSuggestions=step==='suggest'||step==='seed'&&suggestionsShown;
      S.suggestions=showSuggestions?suggestionExamples.map(s=>({...s,style:translate(s.style),instruments:s.instruments.map(v=>translate(v)),why:translate(s.why)})):[];
      S.chosen=showSuggestions?selectedSuggestion:-1;$('prompt').value=showSuggestions&&selectedSuggestion>=0?chosen.prompt:'';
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
    const selecting=step==='range'||editSteps.includes(step),validRange=S.sel&&S.sel[1]-S.sel[0]>=.5;
    for(const node of document.querySelectorAll('button,input,select,textarea')){
      const playback=['playBtn','listenA','listenB'].includes(node.id);
      const version=step==='choose'&&node.parentElement?.id==='steps'&&/^v[12]$/.test(node.textContent);
      const example=seedSteps.includes(step)&&(node.id==='gen'||node.id==='suggestBtn'&&step!=='script'&&!!$('intent').value.trim())||['seed','keywords'].includes(step)&&(node.id==='intent'||node.parentElement?.id==='seedChips');
      const rangeControl=selecting&&(node.id==='wholeBtn'||['clearSel','rangeBtn','rangePill'].includes(node.id)&&!!validRange);
      const editExample=editSteps.includes(step)&&(node.id==='instr'||node.parentElement?.id==='editChips'||node.id==='edit'&&step==='edit'&&!!validRange||['abrupt','change'].includes(node.id));
      const hints=['seed','keywords'].includes(step)&&offersSuggestions&&node.id==='clipChipsBtn'||editSteps.includes(step)&&offersSuggestions&&node.id==='rangeChipsBtn'&&!!validRange||editSteps.includes(step)&&offersSuggestions&&node.id==='editSuggestBtn'&&!!validRange&&!!$('instr').value.trim();
      const navigation=step==='whole'&&node.id==='toSeed'||step==='regenerate'&&node.id==='gen';
      node.disabled=!(playback||version||example||rangeControl||editExample||hints||navigation);
    }
    if(['seed','keywords'].includes(step))for(const chip of $('seedChips').querySelectorAll('button'))chip.onclick=()=>{
      const words=$('intent').value.split(',').map(s=>s.trim()).filter(Boolean),word=chip.textContent;
      userFeeling=(words.some(s=>s.toLowerCase()===word)?words.filter(s=>s.toLowerCase()!==word):[...words,word]).join(', ');
      $('intent').value=userFeeling;ui();
    };
    if(editSteps.includes(step))for(const chip of $('editChips').querySelectorAll('button')){const handler=chip.onclick;chip.onclick=()=>{handler();userInstruction=$('instr').value;};}
    if(editSteps.includes(step))for(const item of $('editSugg').children){const handler=item.onclick;item.tabIndex=0;item.setAttribute('role','button');item.onclick=()=>{handler();userInstruction=$('instr').value;};item.onkeydown=e=>{if(e.target===item&&['Enter',' '].includes(e.key)){e.preventDefault();item.click();}};}
    setText($('projName'),'· 사용법 안내 예시');
    setText($('analysis'),'');
    $('seedNext').hidden=true;
    $('studyGuideFeeling').hidden=step!=='seed';$('studyGuideSuggest').hidden=!can('suggest')||!['seed','suggest'].includes(step);
    $('studyGuideResults').hidden=!(step==='suggest'||step==='seed'&&suggestionsShown);$('studyGuideScript').hidden=step!=='script';
    suggestBlock.hidden=!can('suggest');
    editRecommendations.hidden=!offersSuggestions;
    $('studyGuideGenerate').hidden=!seedSteps.includes(step);
    if(!can('suggest'))setText($('studyGuideGenerate').lastElementChild,'Write the script로 설명을 확인한 뒤 Generate v1을 눌러 음악을 만듭니다.');
    rangeNote.hidden=step!=='range';
    if(selecting){
      selectedRange=validRange?[...S.sel]:null;
      setText(rangeStatus,validRange?`선택한 구간: ${S.sel[0].toFixed(1)}–${S.sel[1].toFixed(1)}초`:'아직 선택된 구간이 없습니다. 파형 위에서 마우스를 누른 채 옆으로 움직여 보세요.');
      setText($('tlHint'),validRange?'손잡이: 길이 조절 · 안쪽: 구간 이동':'마우스를 누른 채 드래그해 구간 선택');
    }
    if(['seed','keywords','suggest'].includes(step))setText($('gen'),'Write the script →');
    if(step==='script'){setText($('gen'),'Generate v1 →');setText($('scriptWhy'),'');}
    if(step==='regenerate')setText($('gen'),'Regenerate → v2');
    if(step==='suggest'||step==='seed'&&suggestionsShown)for(const [i,item] of [...$('sugg').children].entries()){
      item.setAttribute('role','button');item.tabIndex=0;item.setAttribute('aria-pressed',String(i===selectedSuggestion));
      item.onclick=()=>{selectedSuggestion=i;exampleCopy();ui();};
      item.onkeydown=e=>{if(e.target===item&&['Enter',' '].includes(e.key)){e.preventDefault();item.click();$('sugg').children[i].focus();}};
    }
    if(['play','finish'].includes(step))$('otherCard').hidden=true;
    // Reuse the editor's native drag/resize controls; no guide audio or actions are saved.
    $('tl').style.pointerEvents=selecting?'auto':'none';
    positionMarkers();
  }
  function show(next,anchors=[]){
    if(!targets[next])throw Error('사용법 안내 단계를 확인해 주세요.');
    stop();step=next;S.cond=condition||'C1';
    document.body.classList.toggle('study-guide-common',['play','finish'].includes(step));
    if(step==='choose'&&can('range'))prepareRangeExample(selectedRange||[1,3]);
    S.versions=seedSteps.includes(step)?[]:step==='choose'?versions.slice():versions.slice(0,1);
    S.view=step==='choose'?1:0;S.screen=[...seedSteps,'regenerate'].includes(step)?'seed':'version';S.pos=0;S.script=null;
    S.suggestions=[];S.chosen=-1;$('prompt').value='';
    S.sel=(step==='range'||editSteps.includes(step))?selectedRange?.slice()||(step!=='range'?[1,3]:null):null;
    exampleCopy();
    ui();enforce();
    document.querySelectorAll('.study-guide-target').forEach(n=>n.classList.remove('study-guide-target','study-guide-optional'));
    const nodes=targets[step].map(selector=>document.querySelector(selector));
    if(nodes.some(n=>!n))throw Error('편집기 화면이 바뀌어 안내 위치를 찾지 못했습니다. 연구자에게 알려 주세요.');
    nodes.forEach(n=>{n.classList.add('study-guide-target');if((['range_keywords','edit_ideas','edit_recommendations'].includes(step)||n.id==='studyGuideEditRecommendations')&&!['gen','instr'].includes(n.id))n.classList.add('study-guide-optional');});
    markAnchors(anchors);
    const y=Math.min(...nodes.map(n=>n.getBoundingClientRect().top+scrollY));
    scrollTo(0,step==='choose'?0:Math.max(0,y-20));
  }
  return {show,enforce};
}
