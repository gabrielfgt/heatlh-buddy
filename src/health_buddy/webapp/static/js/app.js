// Health Buddy — enhancements progressivos (sem dependências).
(function () {
  "use strict";

  var root = document.documentElement;

  // --- Tema (light/dark), persistido ---
  var toggle = document.getElementById("hb-theme-toggle");
  if (toggle) {
    toggle.addEventListener("click", function () {
      var cur = root.getAttribute("data-theme");
      var next = cur === "dark" ? "light" : "dark";
      root.setAttribute("data-theme", next);
      try { localStorage.setItem("hb-theme", next); } catch (e) {}
    });
  }

  // --- Menu lateral (mobile) ---
  var sideToggle = document.getElementById("hb-sidebar-toggle");
  var sidebar = document.getElementById("hb-sidebar");
  if (sideToggle && sidebar) {
    sideToggle.addEventListener("click", function () { sidebar.classList.toggle("is-open"); });
  }

  // --- Estado "processando" ao submeter (feedback imediato) ---
  document.querySelectorAll("form").forEach(function (form) {
    form.addEventListener("submit", function () {
      var btn = form.querySelector('button[type="submit"]:focus') ||
                form.querySelector('button[type="submit"]');
      if (btn && !btn.dataset.noBusy) {
        btn.disabled = true;
        btn.dataset.original = btn.innerHTML;
        btn.innerHTML = "analisando…";
        setTimeout(function () {
          if (document.body.contains(btn) && btn.disabled) {
            btn.disabled = false;
            if (btn.dataset.original) btn.innerHTML = btn.dataset.original;
          }
        }, 120000);
      }
    });
  });

  // --- Dropzones: mostra o nome do arquivo escolhido ---
  document.querySelectorAll("[data-dropzone]").forEach(function (dz) {
    var input = dz.querySelector('input[type="file"]');
    var label = dz.querySelector("[data-filename]");
    if (!input) return;
    var original = label ? label.textContent : "";
    input.addEventListener("change", function () {
      if (input.files && input.files.length) {
        if (label) label.textContent = input.files[0].name;
        dz.classList.add("is-filled");
      } else {
        if (label) label.textContent = original;
        dz.classList.remove("is-filled");
      }
    });
    ["dragover", "dragenter"].forEach(function (ev) {
      dz.addEventListener(ev, function (e) { e.preventDefault(); dz.classList.add("is-drag"); });
    });
    ["dragleave", "drop"].forEach(function (ev) {
      dz.addEventListener(ev, function () { dz.classList.remove("is-drag"); });
    });
  });

  // --- Gravador de áudio → WAV 16 kHz mono → POST ---
  document.querySelectorAll("[data-recorder]").forEach(setupRecorder);

  function setupRecorder(el) {
    var btn = el.querySelector("[data-rec-toggle]");
    var statusEl = el.querySelector("[data-rec-status]");
    var hintEl = el.querySelector("[data-rec-hint]");
    var timeEl = el.querySelector("[data-rec-time]");
    var errEl = document.querySelector("[data-rec-error]");
    var scenarioSel = document.querySelector("[data-rec-scenario]");
    var action = el.getAttribute("data-action");
    var AC = window.AudioContext || window.webkitAudioContext;

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || !AC) {
      if (btn) btn.disabled = true;
      if (hintEl) hintEl.textContent = "Gravação não suportada neste navegador — use o envio de arquivo.";
      return;
    }

    var stream, ctx, source, processor, chunks = [], recording = false, startTs, timer;

    btn.addEventListener("click", function () {
      if (!recording) start(); else stop();
    });

    function start() {
      hideErr();
      navigator.mediaDevices.getUserMedia({ audio: true }).then(function (s) {
        stream = s;
        ctx = new AC();
        source = ctx.createMediaStreamSource(stream);
        processor = ctx.createScriptProcessor(4096, 1, 1);
        var mute = ctx.createGain(); mute.gain.value = 0;
        chunks = [];
        processor.onaudioprocess = function (ev) {
          chunks.push(new Float32Array(ev.inputBuffer.getChannelData(0)));
        };
        source.connect(processor); processor.connect(mute); mute.connect(ctx.destination);
        recording = true;
        el.classList.add("is-recording");
        statusEl.textContent = "Gravando… clique para parar";
        if (hintEl) hintEl.textContent = "Fale normalmente; ao parar, a IA transcreve e analisa.";
        startTs = Date.now(); tick(); timer = setInterval(tick, 500);
      }).catch(function () {
        showErr("Não foi possível acessar o microfone. Verifique a permissão do navegador.");
      });
    }

    function tick() {
      var s = Math.floor((Date.now() - startTs) / 1000);
      timeEl.textContent = fmt(s);
    }

    function stop() {
      recording = false;
      clearInterval(timer);
      el.classList.remove("is-recording");
      statusEl.textContent = "Processando gravação…";
      btn.disabled = true;
      var sampleRate = ctx.sampleRate;
      try { processor.disconnect(); source.disconnect(); } catch (e) {}
      if (stream) stream.getTracks().forEach(function (t) { t.stop(); });
      var merged = mergeBuffers(chunks);
      ctx.close().then(function () {
        if (merged.length < sampleRate * 0.4) {
          showErr("Gravação muito curta. Tente novamente.");
          reset(); return;
        }
        var wav = encodeWav(downsample(merged, sampleRate, 16000), 16000);
        var fd = new FormData();
        fd.append("file", new Blob([wav], { type: "audio/wav" }), "consulta.wav");
        fd.append("source_kind", "record");
        fd.append("scenario", scenarioSel ? scenarioSel.value : "altered");
        fetch(action, { method: "POST", body: fd }).then(function (resp) {
          // O POST redireciona (303) para o workspace do paciente; seguir a URL
          // final do fetch evita voltar para uma rota inexistente.
          window.location = resp.url || action;
        }).catch(function () {
          showErr("Falha ao enviar a gravação."); reset();
        });
      });
    }

    function reset() {
      btn.disabled = false;
      statusEl.textContent = "Gravar consulta";
      timeEl.textContent = "00:00";
    }
    function showErr(m) { if (errEl) { errEl.textContent = m; errEl.style.display = "block"; } }
    function hideErr() { if (errEl) errEl.style.display = "none"; }
  }

  function fmt(s) {
    var m = Math.floor(s / 60), r = s % 60;
    return (m < 10 ? "0" : "") + m + ":" + (r < 10 ? "0" : "") + r;
  }

  function mergeBuffers(chunks) {
    var len = 0, i;
    for (i = 0; i < chunks.length; i++) len += chunks[i].length;
    var out = new Float32Array(len), off = 0;
    for (i = 0; i < chunks.length; i++) { out.set(chunks[i], off); off += chunks[i].length; }
    return out;
  }

  function downsample(buffer, inRate, outRate) {
    if (outRate >= inRate) return buffer;
    var ratio = inRate / outRate;
    var newLen = Math.round(buffer.length / ratio);
    var out = new Float32Array(newLen);
    var pos = 0, off = 0;
    while (pos < newLen) {
      var next = Math.round((pos + 1) * ratio);
      var sum = 0, count = 0;
      for (var i = off; i < next && i < buffer.length; i++) { sum += buffer[i]; count++; }
      out[pos] = count ? sum / count : 0;
      pos++; off = next;
    }
    return out;
  }

  function encodeWav(samples, rate) {
    var buffer = new ArrayBuffer(44 + samples.length * 2);
    var view = new DataView(buffer);
    function str(off, s) { for (var i = 0; i < s.length; i++) view.setUint8(off + i, s.charCodeAt(i)); }
    str(0, "RIFF");
    view.setUint32(4, 36 + samples.length * 2, true);
    str(8, "WAVE"); str(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);           // PCM
    view.setUint16(22, 1, true);           // mono
    view.setUint32(24, rate, true);
    view.setUint32(28, rate * 2, true);    // byte rate
    view.setUint16(32, 2, true);           // block align
    view.setUint16(34, 16, true);          // bits
    str(36, "data");
    view.setUint32(40, samples.length * 2, true);
    var off = 44;
    for (var i = 0; i < samples.length; i++, off += 2) {
      var s = Math.max(-1, Math.min(1, samples[i]));
      view.setInt16(off, s < 0 ? s * 0x8000 : s * 0x7FFF, true);
    }
    return buffer;
  }

  // --- Atalhos de teclado (uso sob pressão) ---
  document.addEventListener("keydown", function (e) {
    var tag = (e.target.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select" || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === "g") { window._hbG = true; setTimeout(function () { window._hbG = false; }, 700); return; }
    if (window._hbG) {
      if (e.key === "p") location.href = "/";
      else if (e.key === "n") location.href = "/pacientes/novo";
      window._hbG = false;
    }
  });
})();
