(function(){
  'use strict';
  var p=window.location.pathname||'/';
  var hide=['/speaking','/listening','/reading','/writing','/full-test','/pte/','/ukvi/test','/ukvi/b2b/test','/admin'];
  for(var i=0;i<hide.length;i++){if(p.indexOf(hide[i])===0)return;}
  var isB2B=p.indexOf('/ukvi/b2b')===0;
  var S_KEY='sp_ai_hist_v2_'+(isB2B?'b2b':'std'), O_KEY='sp_ai_open';
  var hist=[];
  try{hist=JSON.parse(sessionStorage.getItem(S_KEY)||'[]');}catch(e){hist=[];}

  var st=document.createElement('style');
  st.textContent='#sp-ai-fab{position:fixed;right:20px;bottom:20px;z-index:9998;width:54px;height:54px;border-radius:50%;border:none;cursor:pointer;background:linear-gradient(135deg,#1e3a8a,#4f46e5);color:#fff;font-size:24px;box-shadow:0 10px 25px rgba(30,58,138,.38);display:flex;align-items:center;justify-content:center}#sp-ai-box{position:fixed;right:20px;bottom:84px;z-index:9999;width:350px;max-width:calc(100vw - 32px);height:460px;max-height:74vh;background:#fff;border-radius:16px;box-shadow:0 20px 50px rgba(15,23,42,.25);border:1px solid #e2e8f0;display:none;flex-direction:column;overflow:hidden;font-family:system-ui,sans-serif}#sp-ai-hdr{background:linear-gradient(135deg,#1e3a8a,#4f46e5);color:#fff;padding:13px 16px;display:flex;justify-content:space-between;align-items:center}#sp-ai-msgs{flex:1;padding:12px;overflow-y:auto;background:#f8fafc;display:flex;flex-direction:column;gap:9px;font-size:13px;line-height:1.45}.sp-msg-u{align-self:flex-end;background:#4f46e5;color:#fff;padding:8px 12px;border-radius:14px 14px 2px 14px;max-width:82%;word-wrap:break-word}.sp-msg-b{align-self:flex-start;background:#fff;color:#1e293b;padding:9px 12px;border-radius:14px 14px 14px 2px;border:1px solid #e2e8f0;max-width:86%;white-space:pre-wrap;word-wrap:break-word}#sp-ai-chips{padding:6px 10px;background:#f1f5f9;display:flex;gap:6px;overflow-x:auto;border-top:1px solid #e2e8f0}.sp-chip{background:#fff;border:1px solid #cbd5e1;color:#1e3a8a;border-radius:999px;padding:4px 10px;font-size:11px;font-weight:600;cursor:pointer;white-space:nowrap}#sp-ai-inp-row{display:flex;gap:6px;padding:9px 10px;background:#fff;border-top:1px solid #e2e8f0}#sp-ai-inp{flex:1;border:1.5px solid #cbd5e1;border-radius:10px;padding:8px 10px;font-size:13px;outline:none;color:#0f172a}#sp-ai-send{background:#4f46e5;color:#fff;border:none;border-radius:10px;padding:0 14px;font-weight:700;cursor:pointer;font-size:13px}';
  document.head.appendChild(st);

  var fab=document.createElement('button');fab.id='sp-ai-fab';fab.type='button';fab.setAttribute('aria-label','Open AI Assistant');fab.textContent='💬';
  var box=document.createElement('div');box.id='sp-ai-box';
  var title=isB2B?'Visa & Study Abroad AI':'SeltaPrep AI Assistant';
  var sub=isB2B?'UK, Australia, Canada, USA & EU Guide':'IELTS, PTE & Study Abroad 24/7';
  var wel=isB2B?'Namaste! Ask me anything about UK, Australia, Canada, USA, or Europe visa checklists, CAS/CoE, or UKVI interview prep (English / Nepali).':'Namaste! I am SeltaPrep AI. Ask me about IELTS/PTE band tips, grammar, or Study Abroad visa steps (English / Nepali).';
  var chips=isB2B?['UK vs Australia Docs','UKVI Interview Tips','GS / GTE Checklist']:['IELTS Band 7+ Tips','PTE Speaking Tips','Study Abroad Docs'];
  box.innerHTML='<div id="sp-ai-hdr"><div><div style="font-weight:700;font-size:14px;">'+title+'</div><div style="font-size:11px;opacity:.85;">'+sub+'</div></div><div style="display:flex;gap:8px;align-items:center;"><button type="button" id="sp-ai-clr" title="Clear Chat" style="background:rgba(255,255,255,.18);border:none;color:#fff;font-size:11px;padding:3px 7px;border-radius:6px;cursor:pointer;">Clear</button><button type="button" id="sp-ai-close" style="background:none;border:none;color:#fff;font-size:18px;cursor:pointer;">✕</button></div></div><div id="sp-ai-msgs"><div class="sp-msg-b">'+wel+'</div></div><div id="sp-ai-chips">'+chips.map(function(c){return '<button type="button" class="sp-chip">'+c+'</button>';}).join('')+'</div><div id="sp-ai-inp-row"><input id="sp-ai-inp" type="text" placeholder="Ask in English or Nepali..."><button type="button" id="sp-ai-send">Send</button></div>';
  document.body.appendChild(fab);document.body.appendChild(box);

  var msgs=document.getElementById('sp-ai-msgs'),inp=document.getElementById('sp-ai-inp');
  function add(c,t){var d=document.createElement('div');d.className=c;d.textContent=t;msgs.appendChild(d);msgs.scrollTop=msgs.scrollHeight;return d;}

  // Restore previous messages & open state across page refreshes
  for(var j=0;j<hist.length;j++){add(hist[j].role==='user'?'sp-msg-u':'sp-msg-b',hist[j].content);}
  if(sessionStorage.getItem(O_KEY)==='1'){box.style.display='flex';}

  fab.onclick=function(e){if(e)e.preventDefault();var o=box.style.display==='flex';box.style.display=o?'none':'flex';sessionStorage.setItem(O_KEY,o?'0':'1');if(!o)setTimeout(function(){inp.focus();},60);};
  document.getElementById('sp-ai-close').onclick=function(){box.style.display='none';sessionStorage.setItem(O_KEY,'0');};
  document.getElementById('sp-ai-clr').onclick=function(){hist=[];sessionStorage.removeItem(S_KEY);msgs.innerHTML='<div class="sp-msg-b">'+wel+'</div>';};

  var busy=false;
  function ask(txt){
    if(busy)return;
    var q=(txt||inp.value||'').trim();if(!q)return;
    busy=true;inp.value='';add('sp-msg-u',q);
    var ty=add('sp-msg-b','Thinking...');
    fetch('/api/ai/chat',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({message:q,page:p,history:hist})})
      .then(function(r){return r.json();})
      .then(function(d){
        var a=(d&&d.reply)?d.reply:'Please try again.';
        ty.textContent=a;
        hist.push({role:'user',content:q},{role:'assistant',content:a});
        if(hist.length>12)hist=hist.slice(-12);
        try{sessionStorage.setItem(S_KEY,JSON.stringify(hist));}catch(e){}
      })
      .catch(function(){ty.textContent='Network error. Please try again.';})
      .finally(function(){busy=false;setTimeout(function(){inp.focus();},50);});
  }
  document.getElementById('sp-ai-send').onclick=function(e){if(e)e.preventDefault();ask();};
  inp.addEventListener('keydown',function(e){if(e.key==='Enter'){e.preventDefault();ask();}});
  box.querySelectorAll('.sp-chip').forEach(function(b){b.onclick=function(e){if(e)e.preventDefault();ask(b.textContent);};});
})();