// The typing probe: how long a keystroke takes to reach the screen in this
// browser, and how long a round trip to the seat takes. Timings only: no key,
// no text, nothing typed leaves the page. It asks the desk first and does
// nothing unless the exam's seats.yml says `probe: true`, the desk then
// answering 204 to the seat's own cookie (README section 6, "The typing probe").
(function () {
  "use strict";
  var m = location.pathname.match(/^\/(s\d+)\//);
  if (!m || !window.PerformanceObserver || !navigator.sendBeacon || !window.fetch) return;
  var seat = m[1], DESK = "/desk/probe", EVERY = 30000, PING = 15000, MOST = 120;

  function on() {
    var keys = 0, slow = {}, frames = [], rtt = [], hidden = 0, since = Date.now();
    // Every key pressed, counted; Chrome reports only the slow ones below, so
    // a key it does not report took under 16 ms from press to paint.
    window.addEventListener("keydown", function () { keys++; }, {capture: true, passive: true});
    document.addEventListener("visibilitychange", function () { if (document.hidden) hidden++; });
    // Event Timing: each keystroke's press to its next paint, split into the
    // wait before the page handled it (the main thread busy), the handling,
    // and the drawing after (layout, paint, the compositor, the GPU or its
    // absence). One keystroke is one interactionId; its slowest event counts.
    new PerformanceObserver(function (list) {
      list.getEntries().forEach(function (e) {
        if (!e.interactionId || !/^key|input$/.test(e.name)) return;
        var d = Math.round(e.duration), was = slow[e.interactionId];
        if (was && was[0] >= d) return;
        slow[e.interactionId] = [d, Math.round(e.processingStart - e.startTime),
          Math.round(e.processingEnd - e.processingStart),
          Math.max(0, Math.round(e.startTime + e.duration - e.processingEnd)), Math.round(e.startTime)];
      });
    }).observe({type: "event", buffered: true, durationThreshold: 16});
    // Frames that took 50 ms or more, whatever the cause: the page could not
    // answer a key during them.
    try {
      new PerformanceObserver(function (list) {
        list.getEntries().forEach(function (e) {
          frames.push([Math.round(e.duration), Math.round(e.blockingDuration || 0)]);
        });
      }).observe({type: "long-animation-frame", buffered: true});
    } catch (err) {}
    // The round trip to the desk (the browser, Cloudflare, the tunnel, the
    // proxy) and to the seat's own code-server, which also waits when the
    // seat's CPU quota is spent.
    function ping(url, slot) {
      var t = performance.now();
      return fetch(url, {cache: "no-store", credentials: "same-origin"}).then(function (r) {
        return r.text().then(function () { slot.push(Math.round(performance.now() - t)); });
      }).catch(function () { slot.push(-1); });
    }
    var rttSeat = [];
    setInterval(function () {
      if (document.hidden) return;
      ping(DESK + "?ping", rtt).then(function () { return ping("/" + seat + "/healthz", rttSeat); });
    }, PING);
    function machine() {
      var gpu = "";
      try {
        var gl = document.createElement("canvas").getContext("webgl");
        var x = gl && gl.getExtension("WEBGL_debug_renderer_info");
        gpu = x ? gl.getParameter(x.UNMASKED_RENDERER_WEBGL) : (gl ? "webgl, renderer hidden" : "no webgl");
      } catch (err) { gpu = "error"; }
      return {cores: navigator.hardwareConcurrency || 0, memory: navigator.deviceMemory || 0,
              screen: screen.width + "x" + screen.height, dpr: window.devicePixelRatio,
              window: innerWidth + "x" + innerHeight, gpu: String(gpu).slice(0, 160)};
    }
    var first = true;
    function send(last) {
      var ids = Object.keys(slow), list = ids.map(function (k) { return slow[k]; });
      list.sort(function (a, b) { return b[0] - a[0]; });
      var body = {v: 1, seat: seat, ms: Date.now() - since, keys: keys, slow: list.length,
                  worst: list.slice(0, MOST), frames: frames.slice(0, MOST), nframes: frames.length,
                  rtt: rtt, rtt_seat: rttSeat, hidden: hidden, last: !!last};
      if (first) { body.machine = machine(); first = false; }
      keys = 0; slow = {}; frames = []; rtt = []; rttSeat = []; hidden = 0; since = Date.now();
      try { navigator.sendBeacon(DESK, new Blob([JSON.stringify(body)], {type: "text/plain"})); } catch (err) {}
    }
    setInterval(send, EVERY);
    window.addEventListener("pagehide", function () { send(true); });
  }

  // Five seconds in, so the page's own start is not held up; one question.
  setTimeout(function () {
    fetch(DESK, {cache: "no-store", credentials: "same-origin"}).then(function (r) {
      if (r.status === 204) on();
    }).catch(function () {});
  }, 5000);
})();
