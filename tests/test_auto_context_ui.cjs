// Exercise the actual page handlers without external browser dependencies.
// Chart rendering is covered separately; these tests focus on async data handling.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

class Element {
  constructor() { this.value=''; this.textContent=''; this.children=[]; this.disabled=false; this.events={}; }
  addEventListener(name, fn) { this.events[name]=fn; }
  replaceChildren(...children) { this.children=children; }
  append(...children) { this.children.push(...children); }
  appendChild(child) { this.children.push(child); }
}
const elements = new Map();
const get = id => { if(!elements.has(id)) elements.set(id,new Element()); return elements.get(id); };
get('ex').value='mt5';
let lookup;
const context=vm.createContext({console,URLSearchParams,setTimeout,
  document:{getElementById:get,createElement:()=>new Element()},
  window:{addEventListener(){}},
  fetch:async url=>url.startsWith('/api/tickers')?{json:async()=>({symbols:[]})}:lookup(url)
});
const html=fs.readFileSync(path.join(__dirname,'..','templates','master.html'),'utf8');
const script=html.split('<script>')[1].split('</script>')[0].replace('__DEF__','{"15m":96}');
vm.runInContext(script,context);
const signal={category:'macro',score:-.4,confidence:.6,summary:'Dollar source assessment',source:'https://fred.stlouisfed.org/series/DTWEXBGS',data_as_of:'2026-10-02'};
const result={context:{signals:[signal]},explanation:'Rules, not probabilities',warnings:[]};

(async()=>{
  await get('fetchContext').onclick();
  assert.match(get('contextStatus').textContent,/choose a ticker/);
  get('sym').value='XAUUSDm';
  lookup=async()=>({ok:true,json:async()=>result});
  await get('fetchContext').onclick();
  assert.equal(JSON.parse(get('context').value).signals[0].source,signal.source);
  assert.match(get('contextStatus').textContent,/Ready:/);
  assert.equal(get('contextEvidence').children.length,1);
  assert.equal(get('fetchContext').disabled,false);

  // A failed refresh preserves usable existing input, with a visible error.
  const previous=get('context').value;
  lookup=async()=>{throw new Error('Offline');};
  await get('fetchContext').onclick();
  assert.equal(get('context').value,previous);
  assert.match(get('contextStatus').textContent,/Offline/);

  // A late result for gold must not overwrite the newly selected currency.
  let release;
  lookup=()=>new Promise(resolve=>{release=resolve;});
  const pending=get('fetchContext').onclick();
  get('sym').value='EURUSDm';get('sym').events.input();
  release({ok:true,json:async()=>result});await pending;
  assert.equal(get('context').value,'');

  // Manual edits during a fetch also take precedence over its late response.
  const pendingEdit=get('fetchContext').onclick();
  get('context').value='{"signals":[],"manual":true}';get('context').events.input();
  release({ok:true,json:async()=>result});await pendingEdit;
  assert.equal(JSON.parse(get('context').value).manual,true);

  // No provider coverage explicitly clears evidence; no local-file fallback.
  lookup=async()=>({ok:true,json:async()=>({...result,context:{signals:[]}})});
  await get('fetchContext').onclick();
  assert.deepEqual(JSON.parse(get('context').value),{signals:[]});
  assert.match(get('contextStatus').textContent,/No usable information/);
  get('clearContext').onclick();
  assert.equal(get('context').value,'');
  console.log('PASS: empty ticker, automatic fill, refresh failure, ticker race, edit race, no coverage, clear; page JavaScript compiled.');
})().catch(e=>{console.error(e);process.exitCode=1;});
