# -*- coding: utf-8 -*-
"""调音层的演示页：让评委亲眼看到「性格没变，说话方式在学」。

板子上直接开 http://<板子IP>:8080/tuning 就能看，不依赖任何外部 CDN，
断网也能打开。数据全部来自 /api/persona/state 和 /api/cloud/<编号>/tuning。
"""

PAGE = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>娃娃的说话方式在学习</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font:15px/1.7 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;
 background:#faf7f2;color:#3a3230;padding:20px 16px 60px;max-width:640px;margin:0 auto}
h1{font-size:20px;font-weight:600;margin-bottom:4px}
.sub{color:#8a7f76;font-size:13px;margin-bottom:18px}
.card{background:#fff;border:1px solid #e8e0d6;border-radius:14px;padding:16px;margin-bottom:14px}
.lock{display:inline-block;background:#efe9e1;color:#6b6058;border-radius:6px;
 padding:2px 8px;font-size:12px;margin-left:6px}
select,button{font:inherit;padding:8px 12px;border-radius:9px;border:1px solid #d8cec2;
 background:#fff;color:#3a3230}
button{background:#3a3230;color:#fff;border-color:#3a3230;cursor:pointer}
button:active{opacity:.8}
.row{display:flex;justify-content:space-between;align-items:center;gap:10px;margin-bottom:12px}
.knob{margin-bottom:13px}
.knob .top{display:flex;justify-content:space-between;font-size:13px;margin-bottom:4px}
.knob .val{font-variant-numeric:tabular-nums;color:#8a7f76}
.bar{height:9px;background:#f0eae2;border-radius:5px;overflow:hidden;position:relative}
.bar i{display:block;height:100%;background:#b08968;border-radius:5px;transition:width .5s}
.bar s{position:absolute;top:0;width:2px;height:100%;background:#3a3230;opacity:.45;text-decoration:none}
.chip{display:inline-block;background:#f4efe8;border:1px solid #e2d8ca;border-radius:8px;
 padding:5px 10px;margin:4px 6px 0 0;font-size:13px}
.empty{color:#a89c90;font-size:13px}
.log{border-left:2px solid #e8e0d6;padding-left:12px;margin-top:10px}
.log div{margin-bottom:11px;font-size:13px}
.log b{font-weight:600}
.log .why{color:#8a7f76;font-size:12px;display:block}
.delta{font-variant-numeric:tabular-nums;color:#a4703f}
.up{color:#4a7c59}.down{color:#a4703f}
h2{font-size:14px;font-weight:600;margin-bottom:10px;color:#6b6058}
.foot{color:#a89c90;font-size:12px;text-align:center;margin-top:20px}
</style></head><body>
<h1>它在学怎么跟你说话<span class="lock">性格骨架不变</span></h1>
<div class="sub">MBTI 永远是那个 MBTI，变的是表达方式。每一次调整都有依据，都能回滚。</div>

<div class="card"><div class="row">
<select id="doll" onchange="load()"></select>
<button onclick="recalc()">重新算一次</button>
</div>
<div id="who" class="sub" style="margin:0"></div></div>

<div class="card"><h2>七个旋钮</h2><div id="knobs"></div></div>

<div class="card"><h2>现在它会这样对你说话</h2><div id="rules"></div></div>

<div class="card"><h2>它学到了什么</h2><div id="log"></div></div>

<div class="foot">数据存在板子上 · 每聊一轮自动更新 · <span id="ts"></span></div>

<script>
var cur='';
function esc(s){return String(s==null?'':s).replace(/[&<>]/g,function(c){
 return {'&':'&amp;','<':'&lt;','>':'&gt;'}[c]})}
function pct(x){return Math.round(x*100)}

function load(){
 fetch('/api/persona/state').then(function(r){return r.json()}).then(function(d){
  var sel=document.getElementById('doll');
  if(!cur&&d.dolls.length)cur=d.dolls[0].id;
  sel.innerHTML=d.dolls.map(function(x){
   return '<option value="'+esc(x.id)+'"'+(x.id==cur?' selected':'')+'>'+
    esc(x.name||x.id)+' · '+esc(x.mbti)+'</option>'}).join('');
  if(!cur){document.getElementById('knobs').innerHTML='<div class="empty">还没有娃娃</div>';return}
  detail();
 })['catch'](function(e){document.getElementById('knobs').innerHTML='<div class="empty">'+e+'</div>'});
}

function detail(){
 fetch('/api/cloud/'+encodeURIComponent(cur)+'/tuning').then(function(r){return r.json()})
 .then(function(d){
  document.getElementById('who').textContent=
   '已调整 '+d.version+' 次 · 基于 '+d.based_on_messages+' 句主人说的话 · 当前学习步长 '+(d.learning_rate||'-');
  var ks=d.knobs||{},lb=d.labels||{};
  document.getElementById('knobs').innerHTML=Object.keys(lb).map(function(k){
   var v=ks[k]||0;
   return '<div class="knob"><div class="top"><span>'+esc(lb[k])+'</span>'+
    '<span class="val">'+v.toFixed(2)+'</span></div>'+
    '<div class="bar"><i style="width:'+pct(v)+'%"></i><s style="left:50%"></s></div></div>';
  }).join('');
  var rs=d.speaking_rules||[];
  document.getElementById('rules').innerHTML=rs.length?
   rs.map(function(t){return '<span class="chip">'+esc(t)+'</span>'}).join(''):
   '<div class="empty">还在用初始说话方式，聊几句就会有变化</div>';
  var cs=d.changes||[];
  document.getElementById('log').innerHTML=cs.length?'<div class="log">'+cs.map(function(c){
   var dir=c.to>c['from']?'up':'down';
   return '<div><b>'+esc(c.label)+'</b> <span class="delta '+dir+'">'+
    (c['from']!=null?Number(c['from']).toFixed(2):'-')+' → '+Number(c.to).toFixed(2)+'</span>'+
    '<span class="why">'+esc(c.why)+'</span></div>'}).join('')+'</div>':
   '<div class="empty">还没有调整记录</div>';
  document.getElementById('ts').textContent=new Date().toLocaleTimeString();
 });
}

function recalc(){
 fetch('/api/cloud/'+encodeURIComponent(cur)+'/tuning',{method:'POST',
  headers:{'Content-Type':'application/json'},body:'{}'}).then(function(){detail()});
}
load();
setInterval(function(){if(cur)detail()},6000);
</script></body></html>
"""
