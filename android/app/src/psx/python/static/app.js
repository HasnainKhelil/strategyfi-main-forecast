'use strict';
const $ = id => document.getElementById(id);
let companies = [], latest = null, busy = false;
const timeframeLabels = {'1D':'Daily','1W':'Weekly (experimental)','1M':'Monthly (experimental)'};
const windows={'5MIN':[480,96],'15MIN':[160,32],'30MIN':[120,24],'1H':[80,12],'4H':[90,18]};
Object.assign(timeframeLabels,{'5MIN':'5 minutes','15MIN':'15 minutes','30MIN':'30 minutes','1H':'1 hour','4H':'4 hours'});
for(const [value,label] of Object.entries(timeframeLabels).filter(([v])=>windows[v])){const o=document.createElement('option');o.value=value;o.textContent=label;$('timeframe').append(o);}
let candleCsv=null, fileSymbol=null, fileTimeframe=null;
const dateLabel=t=>typeof t==='number'?new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Karachi',dateStyle:'medium',timeStyle:'short'}).format(new Date(t*1000))+' PKT':typeof t==='object'?`${t.year}-${String(t.month).padStart(2,'0')}-${String(t.day).padStart(2,'0')}`:t;
const chart = LightweightCharts.createChart($('chart'), {
  autoSize:true, layout:{background:{color:'#101c24'},textColor:'#9aadb5'},
  grid:{vertLines:{color:'#1d2c35'},horzLines:{color:'#1d2c35'}},
  rightPriceScale:{borderColor:'#293a44',scaleMargins:{top:.12,bottom:.24}},
  timeScale:{borderColor:'#293a44',rightOffset:3},crosshair:{mode:0},
});
const actual = chart.addCandlestickSeries({upColor:'#80e1bb',downColor:'#d9797c',borderVisible:false,wickUpColor:'#80e1bb',wickDownColor:'#d9797c'});
const projected = chart.addCandlestickSeries({upColor:'#f9b86d',downColor:'#bc8b56',borderVisible:false,wickUpColor:'#f9b86d',wickDownColor:'#bc8b56'});
const closeLine = chart.addLineSeries({color:'#e8d4b8',lineWidth:2,lineStyle:2,priceLineVisible:false});
const volume = chart.addHistogramSeries({priceFormat:{type:'volume'},priceScaleId:'volume',priceLineVisible:false,lastValueVisible:false});
volume.priceScale().applyOptions({scaleMargins:{top:.84,bottom:0}});
function status(message,error=false){$('status').textContent=message;$('status').className=error?'error':'';}
function selection(){
  const symbol=$('ticker').value;
  if(fileSymbol && fileSymbol!==symbol){candleCsv=null;$('candle-file').value='';$('file-info').textContent='Company changed. Choose its candle export.';fileSymbol=null;}
  $('akd').hidden=!symbol;
  if(symbol)$('akd').href='https://akd.capitalstake.com/research/company/'+encodeURIComponent(symbol);
  $('generate').disabled=busy||!symbol;
  if(latest && latest.symbol!==symbol){
    latest=null;actual.setData([]);projected.setData([]);closeLine.setData([]);volume.setData([]);
    $('result').hidden=true;$('chart-title').textContent='Your company forecast';
    $('asof').textContent='Generate a forecast for the newly selected company.';
    $('hover').textContent='';$('warnings').replaceChildren();
    status(symbol?'Selected '+symbol+'. Click Generate forecast.':'No PSX company matches your search.');
  }
}
function updateTimeframe(){
  const tf=$('timeframe').value, label=timeframeLabels[tf];
  const simpleLabel=label.replace(' (experimental)','');
  const win=windows[tf]||[40,12];
  $('window').textContent=win.join(' → ');
  $('intraday-import').hidden=!windows[tf];
  if(fileTimeframe!==tf){candleCsv=null;$('candle-file').value='';$('file-info').textContent=`Automatic SCS Trade download (${win[0]} completed candles needed). No file required.`;}
  $('window-note').textContent='past '+simpleLabel.toLowerCase()+' candles → future candles';
  $('chart-foot-label').textContent=label+' · Kronos-small · No fundamental or technical overlays';
  if(!busy && latest){ latest=null; actual.setData([]);projected.setData([]);closeLine.setData([]);volume.setData([]);$('result').hidden=true;status('Timeframe changed. Click Generate forecast again.'); }
  selection();
}
function filter(){
  const old=$('ticker').value,q=$('search').value.toLowerCase();
  const rows=companies.filter(c=>(c.symbol+' '+c.name).toLowerCase().includes(q));
  $('ticker').replaceChildren(...rows.map(c=>{const o=document.createElement('option');o.value=c.symbol;o.textContent=c.symbol+' — '+c.name;return o;}));
  if(rows.some(c=>c.symbol===old))$('ticker').value=old;
  else if(!q&&rows.some(c=>c.symbol==='DCL'))$('ticker').value='DCL';
  $('ticker').disabled=busy||rows.length===0;selection();
}
async function load(){
  $('retry').hidden=true;status('Loading company list from PSX…');
  try{const r=await fetch('/api/tickers');const d=await r.json();if(!r.ok)throw Error(d.error);
    companies=d.tickers;filter();status(d.warning||`${companies.length} PSX companies available. Select one and click Generate forecast.`);
  }catch(e){status(e.message,true);$('retry').hidden=false;}
}
const price=x=>Number(x).toLocaleString('en-PK',{minimumFractionDigits:2,maximumFractionDigits:2});
function render(d){
  const intra=Boolean(windows[d.timeframe]);
  chart.applyOptions({timeScale:{timeVisible:intra},localization:{timeFormatter:dateLabel}});
  chart.timeScale().applyOptions({tickMarkFormatter:intra?(t)=>new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Karachi',hour:'2-digit',minute:'2-digit'}).format(new Date(t*1000)):undefined});
  latest=d;actual.setData(d.historical);
  projected.setData(d.forecast.filter((_,i)=>!d.invalid_candles[i]));
  const last=d.historical.at(-1),end=d.forecast.at(-1);
  document.querySelector('.legend span:first-child').innerHTML='<i class="history"></i>Actual '+timeframeLabels[d.timeframe].toLowerCase()+' candles';
  closeLine.setData([{time:last.time,value:last.close},...d.forecast.map(c=>({time:c.time,value:c.close}))]);
  volume.setData(d.historical.map(c=>({time:c.time,value:c.volume,color:c.close>=c.open?'#305b4d':'#59393e'})));
  projected.setMarkers([{time:d.forecast[0].time,position:'aboveBar',color:'#f9b86d',shape:'arrowDown',text:'Forecast begins'}]);
  chart.timeScale().fitContent();$('chart-title').textContent=d.symbol+' · '+d.company;
  $('asof').textContent='Last completed '+timeframeLabels[d.timeframe].toLowerCase()+' candle: '+d.last_session+' · Source: '+(d.source==='https://www.scstrade.com/TechnicalAnalysis/TA_RealTimeCharting.aspx'?'SCS Trade':d.source==='https://dps.psx.com.pk/historical'?'PSX':'Your CSV')+' · Future times are approximate';
  $('last').textContent='PKR '+price(last.close);$('next').textContent='PKR '+price(end.close);
  const change=(end.close/last.close-1)*100;$('change').textContent=(change>=0?'+':'')+change.toFixed(2)+'%';
  $('rows').replaceChildren(...d.forecast.map(c=>{const tr=document.createElement('tr');
    for(const value of [dateLabel(c.time),...['open','high','low','close','volume'].map(k=>price(c[k]))]){const td=document.createElement('td');td.textContent=value;tr.append(td);}return tr;}));
  $('warnings').replaceChildren(...d.warnings.map(w=>{const li=document.createElement('li');li.textContent=w;return li;}));
  document.querySelector('#result summary').textContent=`See all ${d.horizon} forecast candles`;
  $('result').hidden=false;status(`Forecast ready · ${d.horizon} ${timeframeLabels[d.timeframe]} candles · Average of 5 Kronos samples`);
}
async function generate(){
  if(busy)return;busy=true;$('generate').disabled=true;$('ticker').disabled=true;$('search').disabled=true;
  $('timeframe').disabled=true;$('candle-file').disabled=true;
  $('generate').textContent='Generating…';status((windows[$('timeframe').value]&&!candleCsv?'Fetching SCS Trade intraday candles':'Loading completed candles')+' and running Kronos. The first forecast may take a few minutes.');
  // Clear previous output so a failed new run never appears to be a fresh forecast.
  latest=null;$('result').hidden=true;actual.setData([]);projected.setData([]);closeLine.setData([]);volume.setData([]);
  $('chart-title').textContent=$('ticker').value+' · Forecast in progress';$('warnings').replaceChildren();
  $('asof').textContent='Generating a new forecast…';$('hover').textContent='';
  try{const r=await fetch('/api/forecast',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol:$('ticker').value,timeframe:$('timeframe').value,csv:windows[$('timeframe').value]?candleCsv:null})});
    const d=await r.json();if(!r.ok)throw Error(d.error||'Forecast failed. Please try again.');render(d);
  }catch(e){status(e.message,true);$('asof').textContent='Forecast unavailable. Please try again.';}
  finally{busy=false;$('ticker').disabled=false;$('search').disabled=false;$('timeframe').disabled=false;$('candle-file').disabled=false;$('generate').textContent='Generate forecast ↗';selection();}
}
chart.subscribeCrosshairMove(p=>{
  const candle=p.seriesData.get(actual)||p.seriesData.get(projected);
  $('hover').textContent=candle?`Open ${price(candle.open)}   High ${price(candle.high)}   Low ${price(candle.low)}   Close ${price(candle.close)}`:'Drag to pan · scroll to zoom · hover over a candle for prices';
});
$('search').addEventListener('input',filter);$('ticker').addEventListener('change',selection);
$('timeframe').addEventListener('change',updateTimeframe);
$('use-live').addEventListener('click',()=>{candleCsv=null;fileSymbol=null;fileTimeframe=null;$('candle-file').value='';$('file-info').textContent='Automatic SCS Trade download selected.';selection();});
$('candle-file').addEventListener('change',async()=>{
  candleCsv=null;const file=$('candle-file').files[0],symbol=$('ticker').value,tf=$('timeframe').value;selection();
  if(!file)return;
  if(file.size>6*1024*1024){status('Choose a candle CSV smaller than 6 MB.',true);return;}
  try{const text=await file.text();if(symbol!==$('ticker').value||tf!==$('timeframe').value)return;
    candleCsv=text;fileSymbol=symbol;fileTimeframe=tf;$('file-info').textContent=file.name+' · '+symbol+' · '+timeframeLabels[tf];status('File ready. Generate forecast will validate its candles.');selection();
  }catch(e){status('Could not read that file.',true);}
});
$('retry').addEventListener('click',load);$('generate').addEventListener('click',generate);
$('fit').addEventListener('click',()=>chart.timeScale().fitContent());
$('advanced').addEventListener('click',()=>{$('advanced-controls').hidden=!$('advanced-controls').hidden;});
$('logscale').addEventListener('change',()=>chart.priceScale('right').applyOptions({mode:$('logscale').checked?1:0}));
$('show-volume').addEventListener('change',()=>volume.applyOptions({visible:$('show-volume').checked}));
$('fullscreen').addEventListener('click',async()=>{try{await document.querySelector('.chart-panel').requestFullscreen();}catch(e){status('Full screen is unavailable in this browser. You can still zoom and pan the chart.');}});
$('download').addEventListener('click',()=>{
  if(!latest)return;
  const keys=['time','open','high','low','close','volume'];
  const csv=[keys.join(','),...latest.forecast.map(c=>keys.map(k=>c[k]).join(','))].join('\r\n');
  const url=URL.createObjectURL(new Blob([csv],{type:'text/csv'}));const a=document.createElement('a');a.href=url;a.download=latest.symbol+'-'+latest.timeframe+'-kronos-forecast.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
});
load();
