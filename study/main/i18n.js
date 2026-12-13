// Study UI only: changing language never rerenders a form, media player or editor.
import {english,patterns} from './translations.js';

const storageKey='music-study-language';
let language='ko';
try{const saved=localStorage.getItem(storageKey);if(saved==='en')language=saved;}catch{}
const bindings=new Set(),textBindings=new WeakMap(),attributeBindings=new WeakMap(),listeners=new Set();
export const getLanguage=()=>language;

export function translate(source,locale=language){
  const text=String(source);
  if(locale!=='en'||!/[가-힣]/.test(text))return text;
  if(Object.hasOwn(english,text))return english[text];
  for(const [pattern,format] of patterns){const match=text.match(pattern);if(match)return format(match,(value)=>translate(value,locale));}
  // Compound UI labels are assembled from the same translated vocabulary.
  for(const separator of [' → ',' · '])if(text.includes(separator))return text.split(separator).map(value=>translate(value,locale)).join(separator);
  const sentences=text.split(/(?<=[.!?])\s+/);
  if(sentences.length>1)return sentences.map(value=>translate(value,locale)).join(' ');
  const trimmed=text.trim();
  if(trimmed!==text)return text.replace(trimmed,translate(trimmed,locale));
  return text;
}
function paint(binding){
  const value=translate(binding.source);
  if(binding.cue){
    if(binding.node.textContent!==value){
      const parts=value.split('▼'),content=[parts.shift()];
      for(const part of parts){const cue=document.createElement('span');cue.className='timeline-cue-symbol';cue.style.color='#c2410c';cue.textContent='▼';content.push(cue,part);}
      binding.node.replaceChildren(...content);
    }
  }
  else if(binding.attribute){if(binding.node.getAttribute(binding.attribute)!==value)binding.node.setAttribute(binding.attribute,value);}
  else if(binding.node.nodeValue!==value)binding.node.nodeValue=value;
}
export function localizedCueText(source){
  const node=document.createElement('span'),binding={node,source:String(source),cue:true};
  bindings.add(binding);paint(binding);return node;
}
export function localizedText(source){
  const node=document.createTextNode(''),binding={node,source:String(source)};
  textBindings.set(node,binding);bindings.add(binding);paint(binding);return node;
}
export function setText(node,source){
  if(!node)return;
  const only=node.childNodes.length===1&&node.firstChild.nodeType===Node.TEXT_NODE?node.firstChild:null;
  const existing=only&&textBindings.get(only);
  if(existing){existing.source=String(source);paint(existing);}
  else node.replaceChildren(localizedText(source));
}
export function setTextAttribute(node,attribute,source){
  let values=attributeBindings.get(node);if(!values){values=new Map();attributeBindings.set(node,values);}
  let binding=values.get(attribute);
  if(!binding){binding={node,attribute};values.set(attribute,binding);bindings.add(binding);}
  binding.source=String(source);paint(binding);
}
export function pruneTranslations(){for(const binding of bindings)if(!binding.node.isConnected)bindings.delete(binding);}
export function onLanguageChange(fn){listeners.add(fn);return()=>listeners.delete(fn);}
export function setLanguage(value,{persist=true}={}){
  if(!['ko','en'].includes(value))return;
  if(value===language){document.documentElement.lang=value;return;}
  language=value;
  if(persist)try{localStorage.setItem(storageKey,value);}catch{}
  document.documentElement.lang=language;
  pruneTranslations();for(const binding of bindings)paint(binding);
  for(const fn of listeners)fn(language);
}
export function setupLanguageControl(){
  for(const node of document.querySelectorAll('[data-i18n]'))setText(node,node.textContent);
  const select=document.getElementById('languageSelect');
  const update=()=>{if(select)select.value=language;document.title=translate('영상에 맞는 음악 만들기 · 사용자 스터디');};
  if(select)select.onchange=()=>setLanguage(select.value);
  onLanguageChange(update);document.documentElement.lang=language;update();
}
window.addEventListener('storage',event=>{if(event.key===storageKey)setLanguage(event.newValue||'ko',{persist:false});});
setInterval(pruneTranslations,30000);
