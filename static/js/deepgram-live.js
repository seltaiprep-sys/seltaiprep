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
    let recorder = null;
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
            audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true }
          });
        } catch (_e) {
          stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        }
      }
      const rawLang = (opts.lang || 'en').trim();
      const lang = (rawLang.toLowerCase() === 'en-gb') ? 'en' : rawLang;
      const kwList = ['UKVI:2', 'CAS:2', 'IELTS:2', 'sponsor:1.5', 'tuition:1.5', 'Kathmandu:2', 'Nepal:2', 'visa:1.5', 'university:1.5', 'bachelor:1.5', 'masters:1.5'];
      const kwParams = kwList.map(k => '&keywords=' + encodeURIComponent(k)).join('');
      const url = 'wss://api.deepgram.com/v1/listen?model=nova-2&language=' + encodeURIComponent(lang) +
                  '&smart_format=true&punctuate=true&interim_results=true&endpointing=700&utterance_end_ms=1200&vad_events=true&numerals=true' + kwParams;
      ws = new WebSocket(url, ['token', key]);

      await new Promise((resolve, reject) => {
        const t = setTimeout(() => reject(new Error('DG timeout')), 3500);
        ws.onopen = () => { clearTimeout(t); resolve(); };
        ws.onerror = (err) => { clearTimeout(t); reject(err); };
      });

      const mime = (typeof MediaRecorder !== 'undefined' && MediaRecorder.isTypeSupported)
        ? (MediaRecorder.isTypeSupported('audio/webm;codecs=opus') ? 'audio/webm;codecs=opus'
          : (MediaRecorder.isTypeSupported('audio/webm') ? 'audio/webm' : ''))
        : '';
      if (!mime) throw new Error('WebM unsupported — use linear16 WS fallback');
      recorder = new MediaRecorder(stream, { mimeType: mime, audioBitsPerSecond: 128000 });

      recorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0 && ws && ws.readyState === WebSocket.OPEN) {
          ws.send(ev.data);
        }
      };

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

      recorder.start(250);
      if (opts.onStart) opts.onStart();

      return {
        stop: function() {
          closed = true;
          try { if (recorder && recorder.state !== 'inactive') recorder.stop(); } catch (e) {}
          try { if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: 'CloseStream' })); } catch (e) {}
          try { if (ws) ws.close(); } catch (e) {}
          try { if (stream) stream.getTracks().forEach(tr => tr.stop()); } catch (e) {}
          if (opts.onEnd) opts.onEnd();
        }
      };
    } catch (err) {
      try { if (ws) ws.close(); } catch (e) {}
      try { if (stream) stream.getTracks().forEach(tr => tr.stop()); } catch (e) {}
      return null;
    }
  };
})();
