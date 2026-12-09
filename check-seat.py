#!/usr/bin/env python3
"""Open the instructor's seat in a headless browser and do what a student does:
open the exam's file, run it, screenshot.

    nix-shell -p chromium python3Packages.websocket-client --run \
        'python3 check-seat.py <dir> <link> <file> <java|junit|c>'    # screenshots land in <dir>

`exam.py <seats.yml> check` runs it with the instructor's link, token and
all, and the file seats.yml names under `check:`. Java waits for the Run link
over main, clicks it and reads the Debug Console; junit, for a `check:` that is
a JUnit test class (`check_runs: tests`), runs every test from the palette's
Test: Run All Tests and reads the Testing view's count; C opens a terminal and types
`make test`, the C image's Run path (images/c/README.md), and reads the
terminal, which that image draws in the page rather than on a canvas.

It prints what it found at each step: whether the workbench opened trusted,
which tab opened first, whether an AI chat panel is visible, the codelens over
main, the status bar, the Problems panel, and how the checks were run. What it
taught, so that it is not learnt again: the README preview is an out-of-process
iframe that takes the browser's keyboard focus when it finishes loading, so
keys sent before that go nowhere; a synthetic mouse click in the workbench
moves the focus back but the Explorer's tree ignores such clicks, so the file
is opened with Ctrl+P instead; and the terminal's text is drawn on a canvas,
so the screenshot is the record of what Run printed. Written 2026-10-07.
"""
import json, subprocess, time, urllib.request, sys, os, base64, socket, signal, atexit
import websocket

S, URL, FILE, LANG = sys.argv[1:5]
STEM = FILE.rsplit(".", 1)[0]
# A free port, not a fixed one, and Chromium in a process group of its own that
# goes on every way out, a crash included: a fixed 9333 and a Chromium left
# running by a crash once had two checks driving one browser (2026-10-27).
with socket.socket() as probe:
    probe.bind(("127.0.0.1", 0))
    PORT = probe.getsockname()[1]
chrome = subprocess.Popen(["chromium", "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
                           f"--remote-debugging-port={PORT}", "--window-size=1440,900",
                           f"--user-data-dir={S}/chrome-profile", "about:blank"], start_new_session=True,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
def stop_chrome():
    try:
        os.killpg(chrome.pid, signal.SIGTERM)
        chrome.wait(timeout=5)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        try:
            os.killpg(chrome.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
atexit.register(stop_chrome)
signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))   # so a kill runs it too
targets = None
for _ in range(100):
    try:
        targets = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json")); break
    except Exception:
        time.sleep(0.3)
page = next(t for t in targets if t["type"] == "page")
ws = websocket.create_connection(page["webSocketDebuggerUrl"], suppress_origin=True)
seq = 0
def send(method, **params):
    global seq
    seq += 1
    ws.send(json.dumps({"id": seq, "method": method, "params": params}))
    while True:
        msg = json.loads(ws.recv())
        if msg.get("id") == seq:
            if "error" in msg: raise RuntimeError(msg["error"])
            return msg.get("result", {})
def js(expr):
    r = send("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
    return r.get("result", {}).get("value")
def key(k, code, vk, mods=0):
    send("Input.dispatchKeyEvent", type="keyDown", key=k, code=code, windowsVirtualKeyCode=vk, nativeVirtualKeyCode=vk, modifiers=mods)
    send("Input.dispatchKeyEvent", type="keyUp", key=k, code=code, windowsVirtualKeyCode=vk, nativeVirtualKeyCode=vk, modifiers=mods)
def click_at(x, y):
    send("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
    send("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button="left", buttons=1, clickCount=1)
    send("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y, button="left", clickCount=1)
def shot(name):
    data = send("Page.captureScreenshot", format="png")["data"]
    open(os.path.join(S, name), "wb").write(base64.b64decode(data))
def wait_for(expr, timeout, every=2):
    t0 = time.time()
    while time.time() - t0 < timeout:
        v = js(expr)
        if v: return v
        time.sleep(every)
    return None
def flat(s, n=400):
    return (s or "").replace("\n", " | ")[:n]

send("Page.enable"); send("Runtime.enable"); send("DOM.enable")
send("Page.navigate", url=URL)
print("workbench loaded:", bool(wait_for("!!document.querySelector('.monaco-workbench .explorer-folders-view')", 60)))
print("landed on:", js("location.href"))
time.sleep(4)
dialog = js("(document.querySelector('.monaco-dialog-box')||{}).innerText||''")
print("dialog on open:", flat(dialog, 200) or "none")
shot("seat-0-loaded.png")
if "trust" in dialog.lower():
    r = js("(function(){var b=Array.from(document.querySelectorAll('.monaco-dialog-box .monaco-button')).find(b=>/trust/i.test(b.innerText)&&!/don.t/i.test(b.innerText)); if(!b) return null; var q=b.getBoundingClientRect(); return [q.x+q.width/2,q.y+q.height/2]})()")
    if r: click_at(*r); print("clicked:", "trust"); time.sleep(2)
print("tabs open on load:", flat(js("Array.from(document.querySelectorAll('.editor-group-container .tab .label-name')).map(e=>e.innerText).join(', ')"), 200) or "none")
# open the exam's file from the Explorer: the folder, then the file
print("explorer rows:", flat(js("Array.from(document.querySelectorAll('.explorer-folders-view .monaco-list-row')).map(x=>(x.getAttribute('aria-label')||'?')+'='+x.innerText.trim()).join('; ')"), 300))
print("theme:", js("document.querySelector('.monaco-workbench').classList.contains('vs-dark') ? 'dark' : 'light'"))
print("AI chat visible:", js("document.body.innerText.includes('Build with Agent') || !!Array.from(document.querySelectorAll('.part.auxiliarybar')).find(e=>e.offsetWidth>0)"))
# Keys sent while the README preview (an iframe) has focus never reach the
# workbench, so focus the Explorer's list first, expand src, then Quick Open.
# The README preview's webview takes the focus when it finishes loading, so wait
# for it, then put browser-level focus on the Explorer's list.
print("webview ready:", bool(wait_for("!!document.querySelector('iframe.webview.ready')", 40))); time.sleep(3)
r = js("(function(){var e=Array.from(document.querySelectorAll('.explorer-folders-view .monaco-list-row')).find(x=>x.innerText.trim()==='src'); if(!e) return null; var q=e.getBoundingClientRect(); return [q.x+q.width/2,q.y+q.height/2]})()")
if r: click_at(*r); time.sleep(1.5)
print("rows after a click on src:", flat(js("Array.from(document.querySelectorAll('.explorer-folders-view .monaco-list-row')).map(x=>x.innerText.trim()).join('; ')"), 200))
doc = send("DOM.getDocument", depth=1)["root"]["nodeId"]
node = send("DOM.querySelector", nodeId=doc, selector=".explorer-folders-view .monaco-list")["nodeId"]
send("DOM.focus", nodeId=node); time.sleep(1)
print("page focused / list active:", js("document.hasFocus()"), js("document.activeElement && document.activeElement.className.includes('monaco-list')"))
key("Home", "Home", 36); time.sleep(0.5); key("ArrowRight", "ArrowRight", 39); time.sleep(1.5)
print("active element:", js("document.activeElement ? document.activeElement.tagName+'.'+document.activeElement.className.slice(0,40) : 'none'"))
print("rows after Home, Right:", flat(js("Array.from(document.querySelectorAll('.explorer-folders-view .monaco-list-row')).map(x=>x.innerText.trim()).join('; ')"), 200))
key("p", "KeyP", 80, mods=2); time.sleep(1)
send("Input.insertText", text=FILE); time.sleep(1.5)
key("Enter", "Enter", 13)
tab = wait_for("(function(){var t=document.querySelector('.editor-group-container .tab.active .label-name'); return t&&t.innerText.startsWith(%s)?t.innerText:''})()" % json.dumps(STEM), 15)
print("active tab:", tab or js("(function(){var t=document.querySelector('.editor-group-container .tab.active .label-name'); return t?t.innerText:''})()"))
if not tab:
    print("quick open visible:", js("!!Array.from(document.querySelectorAll('.quick-input-widget')).find(e=>e.offsetWidth>0 && getComputedStyle(e).display!=='none')"))
    shot("seat-x-not-opened.png"); ws.close(); chrome.terminate(); sys.exit(0)
terminal = "!!Array.from(document.querySelectorAll('.terminal-wrapper, .xterm, .repl')).find(e=>e.offsetWidth>0 && e.innerText.trim().length>0)"
if LANG == "c":
    # clangd has no "ready" in the status bar; give it the time to parse.
    time.sleep(15)
    print("status bar:", flat(js("(document.querySelector('.statusbar')||{}).innerText||''"), 300))
    print("notifications:", flat(js("Array.from(document.querySelectorAll('.notification-list-item-message')).map(e=>e.innerText).join(' || ')"), 400) or "none")
    shot("seat-1-c.png")
    key("M", "KeyM", 77, mods=10); time.sleep(2)   # Ctrl+Shift+M: the Problems panel
    print("problems:", flat(js("(function(){var e=document.querySelector('.markers-panel'); return e?e.innerText:''})()"), 400) or "none shown")
    # A student opens it from the menu; the palette is the same command.
    key("F1", "F1", 112); time.sleep(1)
    send("Input.insertText", text="Terminal: Create New Terminal"); time.sleep(1.5)
    key("Enter", "Enter", 13)
    print("terminal opened:", bool(wait_for(terminal, 30, every=2)))
    time.sleep(2)
    send("Input.insertText", text="make test"); time.sleep(0.5)
    key("Enter", "Enter", 13)
    time.sleep(12)
    print("output after make test:", flat(js("Array.from(document.querySelectorAll('.xterm-rows')).map(e=>e.innerText).join(' ')"), 600) or "not in the DOM; see the screenshot")
    print("notifications after Run:", flat(js("Array.from(document.querySelectorAll('.notification-list-item-message')).map(e=>e.innerText).join(' || ')"), 400) or "none")
    shot("seat-2-run.png")
    ws.close(); chrome.terminate(); sys.exit(0)
if LANG == "junit":
    # A test class has no main and no Run link: the gutter's arrows and the
    # Testing view run it, and the palette's Test: Run All Tests is the same
    # command. The count, "8/14", is in the Testing view's header.
    ready = wait_for("(function(){var s=(document.querySelector('.statusbar')||{}).innerText||''; return s.includes('Java: Ready')?s:''})()", 240, every=3)
    print("status bar:", flat(ready or js("(document.querySelector('.statusbar')||{}).innerText||''"), 300))
    print("notifications:", flat(js("Array.from(document.querySelectorAll('.notification-list-item-message')).map(e=>e.innerText).join(' || ')"), 400) or "none")
    key("M", "KeyM", 77, mods=10); time.sleep(2)   # Ctrl+Shift+M: the Problems panel
    print("problems:", flat(js("(function(){var e=document.querySelector('.markers-panel'); return e?e.innerText:''})()"), 400) or "none shown")
    shot("seat-1-junit.png")
    key("F1", "F1", 112); time.sleep(1)
    send("Input.insertText", text="Test: Run All Tests"); time.sleep(1.5)
    key("Enter", "Enter", 13)
    time.sleep(40)
    key("F1", "F1", 112); time.sleep(1)
    send("Input.insertText", text="Testing: Focus on Test Explorer View"); time.sleep(1.5)
    key("Enter", "Enter", 13); time.sleep(4)
    print("testing view:", flat(js("(document.querySelector('.part.sidebar')||{}).innerText||''"), 300) or "none")
    print("notifications after the run:", flat(js("Array.from(document.querySelectorAll('.notification-list-item-message')).map(e=>e.innerText).join(' || ')"), 400) or "none")
    shot("seat-2-tests.png")
    ws.close(); chrome.terminate(); sys.exit(0)
lens = wait_for("(function(){var a=Array.from(document.querySelectorAll('.codelens-decoration')).map(e=>e.innerText.trim()).filter(Boolean); return a.length?a.join(' / '):''})()", 180, every=3)
print("codelens over main:", lens or "none within 180 s")
print("status bar:", flat(js("(document.querySelector('.statusbar')||{}).innerText||''"), 300))
print("notifications:", flat(js("Array.from(document.querySelectorAll('.notification-list-item-message')).map(e=>e.innerText).join(' || ')"), 400) or "none")
shot("seat-1-java.png")
key("M", "KeyM", 77, mods=10); time.sleep(2)   # Ctrl+Shift+M: the Problems panel
print("problems:", flat(js("(function(){var e=document.querySelector('.markers-panel'); return e?e.innerText:''})()"), 400) or "none shown")
# The editor draws only the lines on screen, and a file that opens with the
# problem as a long comment has main below them, the more so once the
# Problems panel has taken the bottom of the screen: its Run link is then not
# in the page at all. A starter's main comes last, so Ctrl+1 to the editor and
# Ctrl+End bring it, and its link, into view.
key("1", "Digit1", 49, mods=2); time.sleep(1)
key("End", "End", 35, mods=2); time.sleep(2)
r = js("(function(){var e=Array.from(document.querySelectorAll('.codelens-decoration a')).find(a=>a.innerText.trim()==='Run'); if(!e) return null; var q=e.getBoundingClientRect(); return [q.x+q.width/2,q.y+q.height/2]})()")
print("Run link on screen:", bool(r))
how = None
if r:
    click_at(*r); how = "the Run link"
    if not wait_for(terminal, 15, every=1): how = None; print("the Run link click opened no terminal")
if how is None:
    key("F1", "F1", 112); time.sleep(1)
    send("Input.insertText", text="Java: Run Java"); time.sleep(1.5)
    key("Enter", "Enter", 13); how = "the palette's Java: Run Java"
    print("terminal opened from the palette:", bool(wait_for(terminal, 30, every=2)))
print("ran with:", how)
time.sleep(25)
print("output after Run:", flat(js("(function(){var r=document.querySelector('.repl'); if(r&&r.innerText.trim()) return r.innerText; return Array.from(document.querySelectorAll('.xterm-rows')).map(e=>e.innerText).join(' ')})()"), 500) or "not in the DOM; see the screenshot")
print("notifications after Run:", flat(js("Array.from(document.querySelectorAll('.notification-list-item-message')).map(e=>e.innerText).join(' || ')"), 400) or "none")
shot("seat-2-run.png")
ws.close(); chrome.terminate()
