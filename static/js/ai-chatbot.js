(function(){
  'use strict';
  var p=window.location.pathname||'/';
  var hide=['/speaking','/listening','/reading','/writing','/full-test','/pte/','/ukvi/test','/ukvi/b2b/test','/admin'];
  for(var i=0;i<hide.length;i++){if(p.indexOf(hide[i])===0)return;}
  var isB2B=p.indexOf('/ukvi/b2b')===0;
  var S_KEY='sp_ai_hist_v2_'+(isB2B?'b2b':'std'), O_KEY='sp_ai_open';
  var hist=[];
  try{hist=JSON.parse(sessionStorage.getItem(S_KEY)||'[]');}catch(e){hist=[];}

  var st=document.createElement('style');var _sc=document.querySelector('script[nonce]');if(_sc)st.nonce=_sc.nonce||_sc.getAttribute('nonce');
  st.textContent=
    '#sp-ai-fab{position:fixed;right:20px;bottom:20px;z-index:9998;width:54px;height:54px;border-radius:50%;border:2px solid rgba(255,255,255,.25);cursor:pointer;background:linear-gradient(135deg,#1e3a8a,#4f46e5);color:#fff;box-shadow:0 10px 25px rgba(30,58,138,.4);display:flex;align-items:center;justify-content:center;padding:0;transition:transform .2s}'+
    '#sp-ai-fab:hover{transform:scale(1.06)}'+
    '#sp-ai-fab svg{width:26px;height:26px;display:block}'+
    '#sp-ai-box{direction:ltr;unicode-bidi:normal;text-align:left;transform:none!important;}#sp-ai-inp{direction:ltr!important;unicode-bidi:normal!important;text-align:left!important;flex:1 1 auto!important;width:100%!important;min-width:140px!important;height:40px!important;padding:8px 12px!important;background:#fff!important;color:#0f172a!important;border:1.5px solid #cbd5e1!important;border-radius:10px!important;box-sizing:border-box!important;}#sp-ai-send{flex:0 0 auto!important;width:auto!important;min-width:68px!important;height:40px!important;padding:0 16px!important;border-radius:10px!important;}#sp-ai-fab{width:52px!important;height:52px!important;min-width:52px!important;max-width:52px!important;border-radius:50%!important;padding:0!important;}#sp-ai-box{position:fixed;right:20px;bottom:84px;z-index:9999;width:355px;max-width:calc(100% - 24px);height:465px;max-height:74vh;background:#fff;border-radius:16px;box-shadow:0 20px 50px rgba(15,23,42,.28);border:1px solid #e2e8f0;display:none;flex-direction:column;overflow:hidden;font-family:system-ui,-apple-system,sans-serif}'+
    '#sp-ai-hdr{background:linear-gradient(135deg,#1e3a8a,#4f46e5);color:#fff;padding:12px 14px;display:flex;justify-content:space-between;align-items:center}'+
    '#sp-ai-msgs{flex:1;padding:12px;overflow-y:auto;background:#f8fafc;display:flex;flex-direction:column;gap:9px;font-size:13.5px;line-height:1.45}'+
    '.sp-msg-u{align-self:flex-end;background:#4f46e5;color:#fff;padding:8px 12px;border-radius:14px 14px 2px 14px;max-width:84%;word-wrap:break-word}'+
    '.sp-msg-b{align-self:flex-start;background:#fff;color:#1e293b;padding:9px 12px;border-radius:14px 14px 14px 2px;border:1px solid #e2e8f0;max-width:88%;white-space:pre-wrap;word-wrap:break-word}'+
    '#sp-ai-chips{padding:6px 10px;background:#f1f5f9;display:flex;gap:6px;overflow-x:auto;border-top:1px solid #e2e8f0;-webkit-overflow-scrolling:touch}'+
    '.sp-chip{background:#fff;border:1px solid #cbd5e1;color:#1e3a8a;border-radius:999px;padding:5px 10px;font-size:11.5px;font-weight:600;cursor:pointer;white-space:nowrap}'+
    '#sp-ai-inp-row{display:flex;gap:6px;padding:9px 10px;background:#fff;border-top:1px solid #e2e8f0}'+
    '#sp-ai-inp{flex:1;min-width:0;border:1.5px solid #cbd5e1;border-radius:10px;padding:8px 10px;font-size:14px;outline:none;color:#0f172a}'+
    '#sp-ai-send{background:#4f46e5;color:#fff;border:none;border-radius:10px;padding:0 14px;font-weight:700;cursor:pointer;font-size:13px;flex-shrink:0}'+
    '@media(max-width:600px){#sp-ai-fab{right:14px;bottom:calc(14px + env(safe-area-inset-bottom, 0px));width:48px;height:48px}#sp-ai-fab svg{width:23px;height:23px}#sp-ai-box{left:10px;right:10px;bottom:calc(70px + env(safe-area-inset-bottom, 0px));width:auto;max-width:none;height:66dvh;max-height:500px;border-radius:14px}#sp-ai-inp{font-size:16px}}';
  st.textContent += '#sp-ai-fab{position:fixed!important;right:16px!important;bottom:calc(74px + env(safe-area-inset-bottom,0px))!important;left:auto!important;top:auto!important;z-index:2147483000!important;width:58px!important;height:58px!important;min-width:58px!important;max-width:58px!important;min-height:58px!important;max-height:58px!important;border:2px solid rgba(56,189,248,0.65)!important;box-shadow:0 12px 28px rgba(30,58,138,0.55),0 0 18px rgba(56,189,248,0.35)!important;border-radius:50%!important;padding:0!important;margin:0!important;display:flex!important;align-items:center!important;justify-content:center!important;box-sizing:border-box!important;}#sp-ai-fab svg{width:28px!important;height:28px!important;flex-shrink:0!important;}#sp-ai-box{position:fixed!important;left:12px!important;right:12px!important;bottom:calc(134px + env(safe-area-inset-bottom,0px))!important;width:auto!important;max-width:420px!important;margin-left:auto!important;z-index:2147483001!important;}@media(min-width:601px){#sp-ai-fab{right:22px!important;bottom:22px!important;}#sp-ai-box{left:auto!important;right:22px!important;bottom:84px!important;width:360px!important;}}#sp-ai-inp-row{display:flex!important;align-items:center!important;gap:8px!important;padding:10px!important;background:#fff!important;}#sp-ai-inp{all:unset;box-sizing:border-box!important;display:block!important;flex:1 1 auto!important;min-width:0!important;height:42px!important;padding:0 12px!important;background:#ffffff!important;color:#0f172a!important;-webkit-text-fill-color:#0f172a!important;caret-color:#1e3a8a!important;font-family:system-ui,-apple-system,sans-serif!important;font-size:16px!important;line-height:42px!important;border:1.5px solid #cbd5e1!important;border-radius:10px!important;direction:ltr!important;unicode-bidi:normal!important;text-align:left!important;opacity:1!important;}#sp-ai-send{flex:0 0 auto!important;width:auto!important;min-width:68px!important;height:42px!important;padding:0 16px!important;background:#4f46e5!important;color:#ffffff!important;-webkit-text-fill-color:#ffffff!important;border:none!important;border-radius:10px!important;font-size:14px!important;font-weight:700!important;display:inline-flex!important;align-items:center!important;justify-content:center!important;}';
  document.head.appendChild(st);

  var svgLogo='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="8" width="18" height="11" rx="4"/><path d="M12 3v5"/><circle cx="12" cy="2.5" r="1.2" fill="currentColor"/><circle cx="9" cy="13.5" r="1.4" fill="currentColor"/><circle cx="15" cy="13.5" r="1.4" fill="currentColor"/><path d="M9.5 16.5c1.5 1 3.5 1 5 0"/></svg>';

  var fab=document.createElement('button');fab.id='sp-ai-fab';fab.type='button';fab.setAttribute('aria-label','Open AI Assistant');fab.innerHTML=svgLogo;
  var box=document.createElement('div');box.id='sp-ai-box';box.dir='ltr';box.setAttribute('translate','no');
  var title=isB2B?'Visa & Study Abroad AI':'SeltaPrep AI Assistant';
  var sub=isB2B?'UK, Australia, Canada, USA & EU Guide':'IELTS, PTE & Study Abroad 24/7';
  var wel=isB2B?'Namaste! Ask me anything about UK, Australia, Canada, USA, or Europe visa checklists, CAS/CoE, or UKVI interview prep (English / Nepali).':'Namaste! I am SeltaPrep AI. Ask me about IELTS/PTE band tips, grammar, or Study Abroad visa steps (English / Nepali).';
  var chips=isB2B?['UK vs Australia Docs','UKVI Interview Tips','Contact Support']:['IELTS Band 7+ Tips','PTE Speaking Tips','Contact Support'];
  box.innerHTML='<div id="sp-ai-hdr"><div style="display:flex;align-items:center;gap:9px;"><span style="width:28px;height:28px;border-radius:8px;background:rgba(255,255,255,.18);display:flex;align-items:center;justify-content:center;flex-shrink:0;">'+svgLogo.replace('width="24"','width="17"').replace('height="24"','height="17"')+'</span><div><div style="font-weight:700;font-size:14px;">'+title+'</div><div style="font-size:11px;opacity:.85;">'+sub+'</div></div></div><div style="display:flex;gap:8px;align-items:center;"><button type="button" id="sp-ai-clr" title="Clear Chat" style="background:rgba(255,255,255,.18);border:none;color:#fff;font-size:11px;padding:4px 8px;border-radius:6px;cursor:pointer;">Clear</button><button type="button" id="sp-ai-close" style="background:none;border:none;color:#fff;font-size:18px;cursor:pointer;padding:2px 4px;">✕</button></div></div><div id="sp-ai-msgs"><div class="sp-msg-b">'+wel+'</div></div><div id="sp-ai-chips">'+chips.map(function(c){return '<button type="button" class="sp-chip">'+c+'</button>';}).join('')+'</div><div id="sp-ai-inp-row"><input id="sp-ai-inp" type="text" placeholder="Ask in English or Nepali..."><button type="button" id="sp-ai-send">Send</button></div>';
  document.body.appendChild(fab);document.body.appendChild(box);

  var msgs=document.getElementById('sp-ai-msgs'),inp=document.getElementById('sp-ai-inp');
  function add(c,t){var d=document.createElement('div');d.className=c;d.textContent=t;msgs.appendChild(d);msgs.scrollTop=msgs.scrollHeight;return d;}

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
        var sup=(d&&d.support_email)?d.support_email:'support@seltaiprep.com';
        var a=(d&&d.reply)?d.reply:'Please contact support at '+sup;
        ty.textContent=a;
        if((d&&d.success===false)||/support|help|error|issue|problem|contact/i.test(q)){
          var btn=document.createElement('a');
          btn.href='mailto:'+sup+'?subject='+encodeURIComponent('SeltaPrep Support Request ('+p+')')+'&body='+encodeURIComponent('Page: '+window.location.href+'\nQuestion: '+q+'\n\nDetails: ');
          btn.textContent='📩 Email Support ('+sup+')';
          btn.style.cssText='display:inline-block;margin-top:8px;padding:6px 10px;background:#eef2ff;color:#1e3a8a;border:1px solid #c7d2fe;border-radius:8px;font-size:12px;font-weight:700;text-decoration:none;';
          ty.appendChild(document.createElement('br'));
          ty.appendChild(btn);
        }
        if(d&&d.success!==false){
          hist.push({role:'user',content:q},{role:'assistant',content:a});
          if(hist.length>12)hist=hist.slice(-12);
          try{sessionStorage.setItem(S_KEY,JSON.stringify(hist));}catch(e){}
        }
      })
      .catch(function(){
        ty.textContent='Connection issue. You can reach our support team directly below:';
        var btn=document.createElement('a');
        btn.href='mailto:support@' + 'https://seltaiprep.com' + encodeURIComponent('SeltaPrep Support ('+p+')');
        btn.textContent='📩 Email Support';
        btn.style.cssText='display:inline-block;margin-top:8px;padding:6px 10px;background:#fef2f2;color:#b91c1c;border:1px solid #fecaca;border-radius:8px;font-size:12px;font-weight:700;text-decoration:none;';
        ty.appendChild(document.createElement('br'));
        ty.appendChild(btn);
      })
      .finally(function(){busy=false;});
  }
  document.getElementById('sp-ai-send').onclick=function(e){if(e)e.preventDefault();ask();};
  inp.addEventListener('keydown',function(e){if(e.key==='Enter'){e.preventDefault();ask();}});
  box.querySelectorAll('.sp-chip').forEach(function(b){b.onclick=function(e){if(e)e.preventDefault();ask(b.textContent);};});
})();