(function() {
  'use strict';
  let _cachedKey = null;
  let _keyChecked = false;

  async function fetchDeepgramKey() {
    if (_keyChecked) return _cachedKey;
    _keyChecked = true;
    try {
      const r = await fetch('/api/deepgram/token', { credentials: 'same-origin' });
      if (!r.ok) return null;
      const d = await r.json();
      if (d && d.success && d.key) {
        _cachedKey = d.key;
        return _cachedKey;
      }
    } catch (e) {}
    return null;
  }

  window.startDeepgramLive = async function(opts) {
    const key = await fetchDeepgramKey();
    if (!key) return null;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return null;

    let stream = null;
    let ws = null;
    let audioCtx = null;
    let source = null;
    let processor = null;
    let closed = false;
    let finalText = opts.initialText || '';

    try {
      const extStream = (opts.stream && opts.stream.getAudioTracks().some(t => t.readyState === 'live'))
        ? opts.stream
        : ((typeof window.getRecordingStream === 'function') ? window.getRecordingStream() : null);
      if (extStream && extStream.getAudioTracks().some(t => t.readyState === 'live')) {
        stream = extStream.clone();
      } else {
        try {
          stream = await navigator.mediaDevices.getUserMedia({
            audio: { echoCancellation: true, noiseSuppression: false, autoGainControl: true, channelCount: 1 }
          });
        } catch (_e) {
          stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        }
      }

      const AC = window.AudioContext || window.webkitAudioContext;
      audioCtx = new AC();
      if (audioCtx.state === 'suspended') {
        try { await audioCtx.resume(); } catch (e) {}
      }
      const sampleRate = Math.round(audioCtx.sampleRate || 48000);

      const rawLang = (opts.lang || 'en').trim();
      const lang = (rawLang.toLowerCase() === 'en-gb') ? 'en' : rawLang;
      const kwList = ['UKVI:2', 'CAS:2', 'IELTS:2', 'sponsor:1.5', 'tuition:1.5', 'Kathmandu:2', 'Nepal:2', 'visa:1.5', 'university:1.5', 'bachelor:1.5', 'masters:1.5'];
      const kwParams = kwList.map(k => '&keyterm=' + encodeURIComponent(k.split(':')[0])).join('');
      const url = 'wss://api.deepgram.com/v1/listen?model=nova-3&language=' + encodeURIComponent(lang) +
                  '&encoding=linear16&sample_rate=' + sampleRate + '&channels=1' +
                  '&smart_format=true&punctuate=true&interim_results=true&endpointing=800&utterance_end_ms=1300&vad_events=true&numerals=true' + kwParams;

      ws = new WebSocket(url, ['token', key]);
      ws.binaryType = 'arraybuffer';

      await new Promise((resolve, reject) => {
        const t = setTimeout(() => reject(new Error('DG timeout')), 4000);
        ws.onopen = () => { clearTimeout(t); resolve(); };
        ws.onerror = (err) => { clearTimeout(t); reject(err); };
      });

      source = audioCtx.createMediaStreamSource(stream);
      processor = audioCtx.createScriptProcessor(4096, 1, 1);
      processor.onaudioprocess = (ev) => {
        if (closed || !ws || ws.readyState !== WebSocket.OPEN) return;
        const f32 = ev.inputBuffer.getChannelData(0);
        const i16 = new Int16Array(f32.length);
        for (let i = 0; i < f32.length; i++) {
          const s = Math.max(-1, Math.min(1, f32[i]));
          i16[i] = s < 0 ? (s * 0x8000) : (s * 0x7FFF);
        }
        ws.send(i16.buffer);
      };
      source.connect(processor);
      processor.connect(audioCtx.destination);

      ws.onmessage = (msg) => {
        try {
          const data = JSON.parse(msg.data);
          const alt = data && data.channel && data.channel.alternatives && data.channel.alternatives[0];
          if (!alt) return;
          const t = (alt.transcript || '').trim();
          if (!t) return;
          if (data.is_final) {
            finalText = (finalText ? finalText + ' ' : '') + t;
            if (opts.onTranscript) opts.onTranscript(finalText, '', true);
          } else {
            const combined = (finalText ? finalText + ' ' : '') + t;
            if (opts.onTranscript) opts.onTranscript(combined, t, false);
          }
        } catch (e) {}
      };

      ws.onclose = () => {
        if (!closed && opts.onEnd) opts.onEnd();
      };

      if (opts.onStart) opts.onStart();

      return {
        stop: function() {
          closed = true;
          try { if (processor) processor.disconnect(); } catch (e) {}
          try { if (source) source.disconnect(); } catch (e) {}
          try { if (audioCtx && audioCtx.state !== 'closed') audioCtx.close(); } catch (e) {}
          try { if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'CloseStream' })); } catch (e) {}
          try { if (ws) ws.close(); } catch (e) {}
          try { if (stream) stream.getTracks().forEach(tr => tr.stop()); } catch (e) {}
          if (opts.onEnd) opts.onEnd();
        }
      };
    } catch (err) {
      try { if (processor) processor.disconnect(); } catch (e) {}
      try { if (source) source.disconnect(); } catch (e) {}
      try { if (audioCtx && audioCtx.state !== 'closed') audioCtx.close(); } catch (e) {}
      try { if (ws) ws.close(); } catch (e) {}
      try { if (stream) stream.getTracks().forEach(tr => tr.stop()); } catch (e) {}
      return null;
    }
  };
})();
