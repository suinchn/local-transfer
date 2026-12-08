"""
文本文件传输助手

功能：
  1. 双向文字传输（带时间戳）
  2. 每条消息带「复制」按钮
  3. 「清空全部记录」按钮（仅清当前页面）
  4. 文件互传：HTTP POST 上传 + SocketIO 通知对方
  5. ★重名文件自动改名防覆盖：同名上传自动保存为 名称(1).ext、名称(2).ext…
  6. 「已接收文件」列表页，实时刷新，可直接下载
架构：
  文本：SocketIO 广播（msg_pc / msg_phone）
  文件：HTTP POST /upload → 服务端保存并广播 file_notify（携带真实文件名）
  手机端「保存文本为 txt」：手机把接收的文本保存为 txt 文件（仅手机页）。

端口固定 5000；防火墙需放行 TCP 5000（专用网络）。
（由原版 EXE 的 main.pyc 反汇编重建，行为与 F 盘 USB开关/local.exe 一致）
"""

import io
import os
import re
import shutil
import socket
import sys
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime

from flask import Flask, render_template_string, send_from_directory, request, jsonify
from flask_socketio import SocketIO, emit

# 控制台常是 GBK，emoji print 会 UnicodeEncodeError——强制 UTF-8 + 容错
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# ------------------------------------------------------------------ 基础配置
if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_FOLDER = os.path.join(BASE_DIR, "received_files")
STATIC_FOLDER = os.path.dirname(os.path.abspath(__file__))

MAX_CONTENT_MB = 4096


app = Flask(__name__)
app.config["SECRET_KEY"] = "offline-text-file-2026"
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = MAX_CONTENT_MB * 1024 * 1024

socketio = SocketIO(app, cors_allowed_origins="*", logger=False, engineio_logger=False)

os.makedirs(UPLOAD_FOLDER, exist_ok=True)


# ------------------------------------------------------------------ 文件名处理
_ILLEGAL = re.compile(r'[\/:*?"<>|\x00-\x1f]')


def safe_filename(name):
    """清理上传文件名：去掉路径成分和 Windows 非法字符。"""
    if not name:
        return "unnamed"
    name = os.path.basename(name.replace("\\", "/").strip())
    name = _ILLEGAL.sub("_", name).strip(" .")
    if not name:
        return "unnamed"
    return name[:180]


def unique_path(folder, filename):
    """重名自动加序号：a.txt -> a(1).txt -> a(2).txt ... 绝不覆盖已有文件。"""
    stem, ext = os.path.splitext(filename)
    candidate = os.path.join(folder, filename)
    idx = 1
    while os.path.exists(candidate):
        candidate = os.path.join(folder, "%s(%d)%s" % (stem, idx, ext))
        idx += 1
    return candidate


# ------------------------------------------------------------------ 路由
@app.route("/static/<filename>")
def static_file(filename):
    return send_from_directory(STATIC_FOLDER, filename)


@app.route("/download/<filename>")
def download_file(filename):
    return send_from_directory(UPLOAD_FOLDER, filename, as_attachment=True)


# ------------------------------------------------------------------ 二维码
@app.route("/api/qr")
def api_qr():
    """生成手机端地址的二维码（SVG，前端内嵌显示）。"""
    import qrcode
    import qrcode.image.svg

    ip = get_local_ip()
    url = "http://" + ip + ":5000/m"

    def _svg(u):
        img = qrcode.make(u, image_factory=qrcode.image.svg.SvgPathImage, box_size=20)
        import io as _io
        buf = _io.BytesIO()
        img.save(buf)
        return buf.getvalue().decode("utf-8")

    return jsonify(url=url, svg=_svg(url))


@app.route("/api/files")
def api_files():
    """已接收文件列表（供页面展示）。"""
    items = []
    try:
        for fn in sorted(os.listdir(UPLOAD_FOLDER)):
            p = os.path.join(UPLOAD_FOLDER, fn)
            if os.path.isfile(p):
                items.append({"name": fn, "size": os.path.getsize(p)})
    except OSError:
        pass
    return jsonify({"files": items})


@app.route("/api/clear_files", methods=["POST"])
def api_clear_files():
    """清空已接收文件（received_files 全部删除）。"""
    cnt = 0
    for fn in os.listdir(UPLOAD_FOLDER):
        try:
            os.remove(os.path.join(UPLOAD_FOLDER, fn))
            cnt += 1
        except OSError:
            pass
    print("🗑 已清空接收目录：" + str(cnt) + " 个文件")
    return jsonify({"ok": True, "removed": cnt})


@app.route("/upload", methods=["POST"])
def upload():
    if "file" not in request.files:
        return jsonify({"ok": False, "error": "no file"}), 400
    f = request.files["file"]
    if not f.filename:
        return jsonify({"ok": False, "error": "empty name"}), 400

    final_name = safe_filename(f.filename)
    save_path = unique_path(UPLOAD_FOLDER, final_name)
    f.save(save_path)
    stored_name = os.path.basename(save_path)
    renamed = stored_name != final_name
    print("📂 收到文件：" + f.filename + " -> " + stored_name + ("（重名自动改名）" if renamed else ""))
    return jsonify({"ok": True, "name": stored_name, "renamed": renamed})


# ------------------------------------------------------------------ SocketIO 事件
@socketio.on("msg_pc")
def from_pc(msg):
    emit("msg_pc", msg, broadcast=True)
    print("📤 发送给手机：" + str(msg))


@socketio.on("msg_phone")
def from_phone(msg):
    emit("msg_phone", msg, broadcast=True)
    print("✅ 收到手机消息：" + str(msg))


@socketio.on("file_send")
def file_send_event(data):
    """文件通知广播：data.name 必须是服务端返回的真实落盘文件名。"""
    name = (data or {}).get("name", "")
    if not name:
        return
    emit("file_notify", {"name": name}, broadcast=True)
    print("📂 文件传输通知：" + name)


# ------------------------------------------------------------------ 页面

PC_HTML = '\n<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n<meta charset="UTF-8">\n<title>Local Transfer - 电脑端</title>\n<style>\n:root { --blue:#3b82f6; --blue-d:#2563eb; --bg:#f1f5f9; --card:#ffffff; --ink:#0f172a; --mut:#64748b; --ok:#16a34a; --bad:#dc2626; }\n* { box-sizing:border-box; font-family:"Segoe UI",system-ui,sans-serif; margin:0; }\nbody { background:var(--bg); color:var(--ink); padding:20px; }\n.wrap { max-width:1100px; margin:0 auto; }\nheader { display:flex; align-items:center; gap:12px; margin-bottom:16px; }\nheader .logo { width:40px; height:40px; border-radius:10px; background:var(--blue); color:#fff; display:flex; align-items:center; justify-content:center; font-size:22px; }\nheader h1 { font-size:20px; }\nheader .sub { color:var(--mut); font-size:13px; }\n.grid { display:grid; grid-template-columns:1fr 340px; gap:16px; align-items:start; }\n.card { background:var(--card); border-radius:14px; padding:16px; box-shadow:0 1px 3px rgba(0,0,0,.08); }\n.card h2 { font-size:15px; margin-bottom:10px; display:flex; align-items:center; gap:8px; }\n.conn { display:flex; align-items:center; gap:8px; font-size:13px; padding:8px 12px; border-radius:10px; margin-bottom:12px; }\n.conn-ok { background:#dcfce7; color:var(--ok); }\n.conn-bad { background:#fee2e2; color:var(--bad); }\n#logBox { height:300px; overflow:auto; display:flex; flex-direction:column; gap:10px; }\n.msg { background:#fff; border:1px solid #e2e8f0; border-radius:14px; padding:12px 14px; font-size:16px; line-height:1.6; word-break:break-all; box-shadow:0 1px 3px rgba(0,0,0,0.06); }\n.msg.me { background:#eff6ff; border-color:#bfdbfe; }\n.msg .t { font-size:11px; color:#94a3b8; display:block; margin-top:6px; }\n.msg .cp { margin-top:8px; width:100%; padding:8px 0; border:none; border-radius:8px; background:#eef2ff; color:#4338ca; font-size:14px; cursor:pointer; }\n.msg .cp:active { background:#4338ca; color:#fff; }\n.msg .cp.ok { background:#16a34a; color:#fff; }\n.msg .dl { display:block; margin-top:8px; padding:8px 0; text-align:center; border-radius:8px; background:#dcfce7; color:#15803d; text-decoration:none; font-size:14px; }\n.inputbar { display:flex; gap:8px; margin-top:12px; }\n.inputbar textarea { flex:1; padding:12px 14px; font-size:16px; border:2px solid #e2e8f0; border-radius:14px; resize:none; height:120px; line-height:1.5}\n.inputbar textarea:focus { border-color:var(--blue); }\n.btn { border:none; border-radius:12px; padding:10px 18px; font-size:14px; font-weight:600; cursor:pointer; }\n.btn-p { background:var(--blue); color:#fff; }\n.btn-p:hover { background:var(--blue-d); }\n.btn-g { background:#e2e8f0; color:var(--ink); }\n.btn-g:hover { background:#cbd5e1; }\n.qrbox { text-align:center; }\n.qrbox svg { width:200px; height:200px; }\n.qrbox .u { font-size:13px; color:var(--blue-d); word-break:break-all; margin:6px 0; }\n.flist { display:flex; flex-direction:column; gap:6px; max-height:300px; overflow:auto; }\n.fitem { display:flex; align-items:center; gap:8px; padding:8px; border-radius:10px; background:#f8fafc; font-size:13px; }\n.fitem:hover { background:#eef2ff; }\n.fitem .ic { font-size:18px; }\n.fitem a { flex:1; color:var(--ink); text-decoration:none; word-break:break-all; }\n.fitem a:hover { color:var(--blue-d); }\n.fitem .sz { color:var(--mut); font-size:12px; flex-shrink:0; }\n.fitem input { flex-shrink:0; }\n.empty { color:var(--mut); text-align:center; padding:30px 0; font-size:13px; }\n</style>\n</head>\n<body>\n<div class="wrap">\n<header>\n  <div class="logo">⇅</div>\n  <div><h1>Local Transfer</h1><div class="sub">电脑端 · 文件助手</div></div>\n</header>\n<div id="connBar" class="conn conn-bad">⚠ 检查连接中…</div>\n<div class="grid">\n  <div>\n    <div class="card">\n      <div id="logBox"></div>\n      <div class="inputbar">\n        <textarea id="txtInput" placeholder="输入要发送给手机的文字…（Ctrl+Enter 发送）"></textarea>\n        <div style="display:flex; flex-direction:column; gap:6px;">\n          <button class="btn btn-p" onclick="sendMsg()">发送</button>\n          <button class="btn btn-g" onclick="clearAll()">清空记录</button>\n          <button class="btn btn-g" onclick="clearInput()">清空输入</button>\n        </div>\n      </div>\n    </div>\n  </div>\n  <div style="display:flex; flex-direction:column; gap:16px;">\n        <div class="card">\n      <h2>📤 发送文件</h2>\n      <button class="btn btn-p" style="width:100%;" onclick="document.getElementById(\'fileInput\').click()">选择文件发送给手机</button>\n      <input id="fileInput" type="file" hidden>\n    </div>\n    <div class="card">\n      <h2>📥 已接收文件</h2>\n    <button class="btn btn-g" style="width:100%; margin-bottom:10px;" onclick="clearFiles()">🗑 清空已接收文件</button>\n      <div class="flist" id="fileList">加载中…</div>\n    </div>\n  </div>\n</div>\n</div>\n<script src="/static/socketio.min.js">\n</script>\n<script>\nconst socket = io();\nconst logDiv = document.getElementById("logBox");\nconst fileInput = document.getElementById("fileInput");\n\nfunction showConn(ok){\n  const el = document.getElementById("connBar");\n  el.className = "conn " + (ok ? "conn-ok" : "conn-bad");\n  el.textContent = ok ? "● 已连接 — 手机在同一网络即可互传" : "● 未连接 — 等待手机接入…";\n}\nsocket.on("connect", ()=>showConn(true));\nsocket.on("disconnect", ()=>showConn(false));\nsetTimeout(()=>{ if(!socket.connected) showConn(false); }, 4000);\n\nfunction fmtSize(n){ return n>=1048576 ? (n/1048576).toFixed(2)+" MB" : (n/1024).toFixed(1)+" KB"; }\nfunction now(){ return new Date().toLocaleTimeString("zh-CN",{hour:"2-digit",minute:"2-digit"}); }\n\nfunction addMsg(text, mine, dl){\n  const w = document.createElement("div");\n  w.className = "msg " + (mine ? "me" : "them");\n  const body = document.createElement("div");\n  body.textContent = text;\n  w.appendChild(body);\n  if(dl){\n    const a = document.createElement("a");\n    a.className = "dl"; a.href = dl; a.download = "";\n    a.textContent = "⬇ 下载文件";\n    w.appendChild(a);\n  }\n  const t = document.createElement("span"); t.className = "t"; t.textContent = now();\n  w.appendChild(t);\n  const cp = document.createElement("button"); cp.className = "cp"; cp.textContent = "📋 复制全文";\n  cp.onclick = async ()=>{\n    let done = false;\n    try { await navigator.clipboard.writeText(text); done = true; } catch(e) {\n      try {\n        const ta = document.createElement("textarea");\n        ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";\n        document.body.appendChild(ta); ta.select();\n        done = document.execCommand("copy");\n        document.body.removeChild(ta);\n      } catch(e2) {}\n    }\n    if(done){\n      cp.textContent = "✓ 已复制"; cp.classList.add("ok");\n      setTimeout(()=>{ cp.textContent = "📋 复制全文"; cp.classList.remove("ok"); }, 1500);\n    } else {\n      cp.textContent = "✗ 复制失败";\n      setTimeout(()=>{ cp.textContent = "📋 复制全文"; }, 1500);\n    }\n  };\n  w.appendChild(cp);\n  logDiv.appendChild(w);\n  logDiv.scrollTop = logDiv.scrollHeight;\n}\n\nsocket.on("msg_phone", t => addMsg(t, false));\nsocket.on("file_notify", d => { addMsg("收到文件：" + d.name, false, "/download/" + encodeURIComponent(d.name)); refreshFiles(); });\n\n\nfunction sendMsg(){\n  const inp = document.getElementById("txtInput");\n  const v = inp.value.trim();\n  if(!v) return;\n  if(!socket.connected){ showConn(false); alert("未连接到电脑，请刷新本页重试"); return; }\n  socket.emit("msg_pc", v);\n  addMsg(v, true);\n  inp.value = "";\n}\n\nfileInput.onchange = async function(){\n  const f = this.files[0]; if(!f) return;\n  const fd = new FormData(); fd.append("file", f);\n  try{\n    const res = await fetch("/upload", {method:"POST", body:fd});\n    const d = await res.json().catch(()=>({}));\n    if(res.ok && d.ok){\n      addMsg("已发送文件：" + d.name + (d.renamed ? "（重名已自动改名）" : ""), true);\n      socket.emit("file_send", {name: d.name});\n      refreshFiles();\n    }else{ alert("上传失败：" + (d.error || res.status)); }\n  }catch(e){ alert("上传异常：" + e.message); }\n  this.value = "";\n};\nfunction clearAll(){ logDiv.innerHTML = ""; }\nfunction clearInput(){ document.getElementById("txtInput").value = ""; }\n\n\nasync function clearFiles(){\n  if(!confirm("确定清空全部已接收文件？此操作不可恢复")) return;\n  try{\n    const r = await fetch("/api/clear_files", {method:"POST"});\n    const d = await r.json();\n    if(r.ok && d.ok){ alert("已清空 " + d.removed + " 个文件"); refreshFiles(); }\n    else{ alert("清空失败：" + (d.error || r.status)); }\n  }catch(e){ alert("清空异常：" + e.message); }\n}\n\nasync function refreshFiles(){\n  const box = document.getElementById("fileList");\n  try{\n    const r = await fetch("/api/files"); const j = await r.json();\n    if(!j.files.length){ box.innerHTML = \'<div class="empty">暂无文件</div>\'; return; }\n    box.innerHTML = "";\n    j.files.forEach(f=>{\n      const it = document.createElement("div"); it.className = "fitem";\n      const ic = document.createElement("span"); ic.className="ic"; ic.textContent = "📄";\n      const a = document.createElement("a"); a.href="/download/"+encodeURIComponent(f.name); a.download=f.name; a.textContent=f.name;\n      const sz = document.createElement("span"); sz.className="sz"; sz.textContent=fmtSize(f.size);\n      it.appendChild(ic); it.appendChild(a); it.appendChild(sz);\n      box.appendChild(it);\n    });\n  }catch(e){ box.innerHTML = \'<div class="empty">读取失败</div>\'; }\n}\nrefreshFiles(); setInterval(refreshFiles, 5000);\n</script>\n</body>\n</html>\n'

MOBILE_HTML = '\n<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n<meta charset="UTF-8">\n<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">\n<title>Local Transfer</title>\n<style>\n:root { --blue:#3b82f6; --blue-d:#2563eb; --bg:#f1f5f9; --card:#ffffff; --ink:#0f172a; --mut:#64748b; --ok:#16a34a; --bad:#dc2626; }\n* { box-sizing:border-box; font-family:system-ui,sans-serif; margin:0; -webkit-tap-highlight-color:transparent; }\nbody { background:var(--bg); color:var(--ink); padding:12px; padding-bottom:90px; }\nheader { display:flex; align-items:center; gap:10px; margin-bottom:12px; }\nheader .logo { width:36px; height:36px; border-radius:10px; background:var(--blue); color:#fff; display:flex; align-items:center; justify-content:center; font-size:20px; }\nheader h1 { font-size:17px; }\nheader .sub { color:var(--mut); font-size:12px; }\n.card { background:var(--card); border-radius:14px; padding:14px; box-shadow:0 1px 3px rgba(0,0,0,.08); margin-bottom:12px; }\n.card h2 { font-size:14px; margin-bottom:8px; display:flex; align-items:center; gap:6px; }\n.conn { display:flex; align-items:center; gap:6px; font-size:12px; padding:7px 10px; border-radius:10px; margin-bottom:10px; }\n.conn-ok { background:#dcfce7; color:var(--ok); }\n.conn-bad { background:#fee2e2; color:var(--bad); }\n#logBox { height:260px; overflow:auto; display:flex; flex-direction:column; gap:6px; }\n.msg { max-width:82%; padding:8px 12px; border-radius:14px; font-size:14px; line-height:1.5; word-break:break-all; position:relative; }\n.msg .t { font-size:10px; opacity:.6; display:block; }\n.msg .cp { margin-top:8px; width:100%; padding:8px 0; border:none; border-radius:8px; background:#eef2ff; color:#4338ca; font-size:14px; cursor:pointer; }\n.msg .cp:active { background:#4338ca; color:#fff; }\n.msg .cp.ok { background:#16a34a; color:#fff; }\n.me { align-self:flex-end; background:var(--blue); color:#fff; border-bottom-right-radius:4px; }\n.them { align-self:flex-start; background:#e2e8f0; border-bottom-left-radius:4px; }\n.them .dl { color:var(--blue-d); text-decoration:none; font-weight:600; font-size:13px; }\n.inputbar { display:flex; gap:6px; margin-top:10px; }\n.inputbar textarea { flex:1; padding:10px 12px; font-size:16px; border:2px solid #e2e8f0; border-radius:12px; resize:none; height:88px; outline:none; line-height:1.5; }\n.inputbar textarea:focus { border-color:var(--blue); }\n.btn { border:none; border-radius:12px; padding:10px 16px; font-size:14px; font-weight:600; cursor:pointer; }\n.btn-p { background:var(--blue); color:#fff; }\n.btn-p:active { background:var(--blue-d); }\n.btn-g { background:#e2e8f0; color:var(--ink); }\n.sendbtn { width:76px; font-size:16px; }\n.flist { display:flex; flex-direction:column; gap:6px; max-height:220px; overflow:auto; }\n.fitem { display:flex; align-items:center; gap:8px; padding:8px; border-radius:10px; background:#f8fafc; font-size:13px; }\n.fitem .ic { font-size:17px; }\n.fitem a { flex:1; color:var(--ink); text-decoration:none; word-break:break-all; }\n.fitem .sz { color:var(--mut); font-size:11px; flex-shrink:0; }\n.fitem input { flex-shrink:0; }\n.empty { color:var(--mut); text-align:center; padding:20px 0; font-size:12px; }\n.bigsend { display:flex; gap:8px; margin-top:8px; }\n.bigsend .btn { flex:1; padding:12px 0; font-size:15px; }\n</style>\n</head>\n<body>\n<header>\n  <div class="logo">⇅</div>\n  <div><h1>Local Transfer</h1><div class="sub">手机端 · 文件助手</div></div>\n</header>\n\n<div id="connBar" class="conn conn-bad">⚠ 检查连接中…</div>\n\n<div class="card">\n  <div id="logBox"></div>\n  <div class="inputbar">\n    <textarea id="txtInput" placeholder="输入要发给电脑的文字…"></textarea>\n  </div>\n  <div class="bigsend">\n    <button class="btn btn-p" onclick="sendMsg()">发 送</button>\n    <button class="btn btn-g" onclick="clearAll()">清空记录</button>\n    <button class="btn btn-g" onclick="clearInput()">清空输入</button>\n    <button class="btn btn-g" style="background:#16a34a; color:#fff;" onclick="saveTxtAsFile()">💾 消息存为txt</button>\n  </div>\n</div>\n\n<div class="card">\n  <h2>📤 发送文件到电脑</h2>\n  <button class="btn btn-p" style="width:100%;" onclick="document.getElementById(\'fileInput\').click()">选择文件发送</button>\n  <input id="fileInput" type="file" hidden>\n</div>\n\n<div class="card">\n  <h2>📥 电脑已接收文件</h2>\n  <div class="flist" id="fileList">加载中…</div>\n  </div>\n\n<script src="/static/socketio.min.js">\n</script>\n<script>\nconst socket = io();\nconst logDiv = document.getElementById("logBox");\nconst fileInput = document.getElementById("fileInput");\n\nfunction showConn(ok){\n  const el = document.getElementById("connBar");\n  el.className = "conn " + (ok ? "conn-ok" : "conn-bad");\n  el.textContent = ok ? "● 已连接 — 可以互传了" : "● 未连接电脑，等待接入…";\n}\nsocket.on("connect", ()=>showConn(true));\nsocket.on("disconnect", ()=>showConn(false));\nsetTimeout(()=>{ if(!socket.connected) showConn(false); }, 4000);\n\nfunction fmtSize(n){ return n>=1048576 ? (n/1048576).toFixed(2)+" MB" : (n/1024).toFixed(1)+" KB"; }\nfunction now(){ return new Date().toLocaleTimeString("zh-CN",{hour:"2-digit",minute:"2-digit"}); }\n\nfunction addMsg(text, mine, dl){\n  const w = document.createElement("div");\n  w.className = "msg " + (mine ? "me" : "them");\n  const body = document.createElement("div");\n  body.textContent = text;\n  w.appendChild(body);\n  if(dl){\n    const a = document.createElement("a");\n    a.className = "dl"; a.href = dl; a.download = "";\n    a.textContent = "⬇ 下载";\n    w.appendChild(a);\n  }\n  const t = document.createElement("span"); t.className = "t"; t.textContent = now();\n  w.appendChild(t);\n  const cp = document.createElement("button"); cp.className = "cp"; cp.textContent = "📋 复制全文";\n  cp.onclick = async ()=>{\n    let done = false;\n    try { await navigator.clipboard.writeText(text); done = true; } catch(e) {\n      try {\n        const ta = document.createElement("textarea");\n        ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";\n        document.body.appendChild(ta); ta.select();\n        done = document.execCommand("copy");\n        document.body.removeChild(ta);\n      } catch(e2) {}\n    }\n    if(done){\n      cp.textContent = "✓ 已复制"; cp.classList.add("ok");\n      setTimeout(()=>{ cp.textContent = "📋 复制全文"; cp.classList.remove("ok"); }, 1500);\n    } else {\n      cp.textContent = "✗ 复制失败";\n      setTimeout(()=>{ cp.textContent = "📋 复制全文"; }, 1500);\n    }\n  };\n  w.appendChild(cp);\n  logDiv.appendChild(w);\n  logDiv.scrollTop = logDiv.scrollHeight;\n}\n\nsocket.on("msg_pc", t => addMsg(t, false));\nsocket.on("file_notify", d => { addMsg("收到文件：" + d.name, false, "/download/" + encodeURIComponent(d.name)); refreshFiles(); });\n\nfunction sendMsg(){\n  const inp = document.getElementById("txtInput");\n  const v = inp.value.trim();\n  if(!v) return;\n  if(!socket.connected){ showConn(false); alert("未连接到电脑，请刷新本页重试"); return; }\n  socket.emit("msg_phone", v);\n  addMsg(v, true);\n  inp.value = "";\n}\n\nfileInput.onchange = async function(){\n  const f = this.files[0]; if(!f) return;\n  const fd = new FormData(); fd.append("file", f);\n  try{\n    const res = await fetch("/upload", {method:"POST", body:fd});\n    const d = await res.json().catch(()=>({}));\n    if(res.ok && d.ok){\n      addMsg("已发送文件：" + d.name + (d.renamed ? "（重名已自动改名）" : ""), true);\n      socket.emit("file_send", {name: d.name});\n      refreshFiles();\n    }else{ alert("上传失败：" + (d.error || res.status)); }\n  }catch(e){ alert("上传异常：" + e.message); }\n  this.value = "";\n};\n\nfunction saveTxtAsFile(){\n  // 消息记录导出：一条消息一段，每段间空一行\n  const msgs = document.querySelectorAll("#logBox .msg");\n  if(!msgs.length){ alert("没有消息记录——先收发几条文本再保存"); return; }\n  const paras = [];\n  msgs.forEach(m=>{ const body = m.querySelector("div.body, div:not(.t):not(.dl)");\n    const divs = m.querySelectorAll(":scope > div");\n    // 正文 div 是第一个直接子 div（addMsg 里 body 在时间戳/按钮之前）\n    if(divs.length) paras.push(divs[0].textContent);\n  });\n  const d = new Date();\n  const name = "手机聊天记录_" + d.getFullYear() + ("0"+(d.getMonth()+1)).slice(-2) + ("0"+d.getDate()).slice(-2)\n    + "_" + ("0"+d.getHours()).slice(-2) + ("0"+d.getMinutes()).slice(-2) + ".txt";\n  const text = paras.join("\\n\\n");\n  const blob = new Blob(["\ufeff" + text], {type:"text/plain;charset=utf-8"});\n  const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = name;\n  document.body.appendChild(a); a.click(); document.body.removeChild(a);\n  setTimeout(()=>URL.revokeObjectURL(a.href), 3000);\n}\nfunction clearAll(){ logDiv.innerHTML = ""; }\nfunction clearInput(){ document.getElementById("txtInput").value = ""; }\n\n\nasync function refreshFiles(){\n  const box = document.getElementById("fileList");\n  try{\n    const r = await fetch("/api/files"); const j = await r.json();\n    if(!j.files.length){ box.innerHTML = \'<div class="empty">暂无文件</div>\'; return; }\n    box.innerHTML = "";\n    j.files.forEach(f=>{\n      const it = document.createElement("div"); it.className = "fitem";\n      const ic = document.createElement("span"); ic.className="ic"; ic.textContent = "📄";\n      const a = document.createElement("a"); a.href="/download/"+encodeURIComponent(f.name); a.download=f.name; a.textContent=f.name;\n      const sz = document.createElement("span"); sz.className="sz"; sz.textContent=fmtSize(f.size);\n      it.appendChild(ic); it.appendChild(a); it.appendChild(sz);\n      box.appendChild(it);\n    });\n  }catch(e){ box.innerHTML = \'<div class="empty">读取失败</div>\'; }\n}\nrefreshFiles(); setInterval(refreshFiles, 5000);\n</script>\n</body>\n</html>\n'


@app.route("/")
def pc_page():
    return render_template_string(PC_HTML)


@app.route("/m")
def mobile_page():
    return render_template_string(MOBILE_HTML)


@app.after_request
def no_cache(resp):
    # 手机浏览器会缓存旧版页面导致按钮失效——页面强制不缓存
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    return resp


# ------------------------------------------------------------------ 热点
HOTSPOT_SSID = "33"
HOTSPOT_KEY = "987654321"


def ensure_hotspot():
    """配置并启动无线热点（SSID=33 密码=987654321）。返回状态描述。"""
    import subprocess
    try:
        r1 = subprocess.run(["netsh", "wlan", "set", "hostednetwork", "mode=allow",
                             "ssid=" + HOTSPOT_SSID, "key=" + HOTSPOT_KEY,
                             "keyUsage=persistent"], capture_output=True, timeout=15)
        if r1.returncode != 0:
            return "热点设置失败（网卡可能不支持）"
        r2 = subprocess.run(["netsh", "wlan", "start", "hostednetwork"], capture_output=True, timeout=15)
        if r2.returncode == 0:
            return "热点已开启：" + HOTSPOT_SSID
        out = (r2.stdout or b"").decode("gbk", errors="replace")
        if "已经启动" in out or "started" in out.lower():
            return "热点已开启：" + HOTSPOT_SSID
        return "热点启动失败（检查无线网卡/驱动）"
    except Exception as e:
        return "热点异常：%r" % e


def get_local_ip():
    """取热点/局域网本机 IP（优先热点虚拟网卡「本地连接*」）。"""
    if os.environ.get("SERVER_MODE") == "1":
        return "0.0.0.0"  # 公网部署时由环境变量 SERVER_MODE 启用，地址按实际部署填
    candidates = []
    _dbg = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("1.1.1.1", 80))
        candidates.append(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    try:
        host = socket.gethostname()
        for info in socket.getaddrinfo(host, None, socket.AF_INET):
            ip = info[4][0]
            if ip not in candidates and not ip.startswith("127."):
                candidates.append(ip)
    except Exception:
        pass
    try:
        import subprocess
        out = subprocess.run(["netsh", "interface", "ip", "show", "addresses"],
                             capture_output=True, timeout=5)
        try:
            text = out.stdout.decode("gbk")
        except UnicodeDecodeError:
            text = out.stdout.decode("utf-8", errors="replace")
        blocks = re.split(r"(?:Configuration for interface|\n接口\s)", text)
        # 第一轮：优先「本地连接*」块（热点虚拟网卡）
        for block in blocks:
            if "本地连接*" not in block:
                continue
            ipm = re.search(r"(?:IP 地址|IP Address):\s+([0-9.]+)", block)
            if not ipm:
                continue
            ip = ipm.group(1)
            if ip.startswith("192.168."):
                return ip
        # 第二轮：任意块中 静态(DHCP=否) 且无网关 的 192.168.*
        for block in blocks:
            ipm = re.search(r"(?:IP 地址|IP Address):\s+([0-9.]+)", block)
            if not ipm:
                continue
            ip = ipm.group(1)
            if "DHCP 启用" in block:
                static = "否" in block.split("DHCP 启用")[1][:40]
            elif "DHCP enabled:" in block:
                static = "No" in block.split("DHCP enabled:")[1][:40]
            else:
                static = False
            no_gw = "默认网关" not in block and "Default Gateway" not in block
            if ip.startswith("192.168.") and static and no_gw:
                return ip
    except Exception as e:
        _dbg.append("netsh err: %r" % e)
    try:
        with open(os.path.join(BASE_DIR, "ip_debug.log"), "a", encoding="utf-8") as f:
            import time as _t
            f.write("[" + _t.strftime("%H:%M:%S") + "] candidates=" + repr(candidates) + " dbg=" + repr(_dbg) + "\n")
    except Exception:
        pass
    for ip in candidates:
        if ip.startswith("192.168.") or ip.startswith("10."):
            return ip
    return candidates[0] if candidates else "127.0.0.1"


def run_status_window(pc_url, phone_url, folder):
    """正式版状态窗：显示两端地址 + 打开接收目录 + 退出。关窗即退出服务。"""
    import tkinter as tk
    from tkinter import messagebox

    root = tk.Tk()
    root.title("local")
    root.resizable(False, False)
    try:
        root.attributes("-topmost", True)
    except Exception:
        pass

    pad = {"padx": 14, "pady": 4}

    # ---- 启动密码验证（输对 333 才进入主界面；错 3 次退出）----
    PASSWORD = "333"
    tries = {"n": 0}

    def ask_password():
        for w in root.winfo_children():
            w.destroy()
        pad0 = {"padx": 20, "pady": 6}
        tk.Label(root, text="local", font=("Microsoft YaHei UI", 13, "bold")).grid(row=0, column=0, columnspan=2, **pad0)
        tk.Label(root, text="请输入启动密码：").grid(row=1, column=0, columnspan=2, **pad0)
        ent = tk.Entry(root, show="*", width=14, justify="center")
        ent.grid(row=2, column=0, columnspan=2, **pad0)
        ent.focus_set()
        msg = tk.Label(root, text="", fg="#c00")
        msg.grid(row=3, column=0, columnspan=2)

        def check(ev=None):
            if ent.get() == PASSWORD:
                build_main()
                return
            tries["n"] += 1
            if tries["n"] >= 3:
                root.destroy()
                os._exit(0)
            msg.config(text="密码错误，还可尝试 " + str(3 - tries["n"]) + " 次")
            ent.delete(0, "end")

        ent.bind("<Return>", check)
        tk.Button(root, text="确定", width=8, command=check).grid(row=4, column=0, columnspan=2, pady=4)

    def build_main():
        for w in root.winfo_children():
            w.destroy()
        tk.Label(root, text="local", font=("Microsoft YaHei UI", 13, "bold")).grid(row=0, column=0, columnspan=2, **pad)
        tk.Label(root, text="服务运行中", fg="#666").grid(row=1, column=0, columnspan=2, **pad)

        addr_msg = tk.Label(root, text="", fg="#0a58ca")
        addr_msg.grid(row=2, column=0, columnspan=2)

        def open_hotspot():
            addr_msg.config(text="正在开启热点…")
            def _work():
                msg = ensure_hotspot()
                root.after(0, lambda: addr_msg.config(text=msg))
            import threading as _t
            _t.Thread(target=_work, daemon=True).start()

        def open_web():
            import webbrowser
            webbrowser.open(pc_url)

        btns = tk.Frame(root)
        btns.grid(row=3, column=0, columnspan=2, pady=10)
        tk.Button(btns, text="开启热点", width=12, command=open_hotspot).pack(side="left", padx=5)
        tk.Button(btns, text="打开网页", width=12, command=open_web).pack(side="left", padx=5)
        tk.Button(btns, text="退出", width=8, command=root.destroy).pack(side="left", padx=5)

    def on_close():
        if messagebox.askokcancel("退出", "退出后将停止传输服务，确定退出？", parent=root):
            root.destroy()
            os._exit(0)

    root.protocol("WM_DELETE_WINDOW", on_close)
    ask_password()

    hidden = {"v": False}

    def toggle_hide():
        hidden["v"] = not hidden["v"]
        if hidden["v"]:
            root.withdraw()
        else:
            root.deiconify()

    root.bind_all("<Control-F11>", lambda e: toggle_hide())
    root.mainloop()


if __name__ == "__main__":
    GUI_MODE = sys.stdout is None  # console=False 冻结版无控制台
    if GUI_MODE:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    else:
        for _stream in (sys.stdout, sys.stderr):
            try:
                _stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    def _crash_log(tb_text):
        try:
            with open(os.path.join(BASE_DIR, "传输工具_错误.log"), "a", encoding="utf-8") as f:
                import datetime
                f.write("\n[" + datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S") + "]\n" + tb_text + "\n")
        except Exception:
            pass

    ip = get_local_ip()
    pc_url = "http://" + ip + ":5000"
    phone_url = "http://" + ip + ":5000/m"

    if sys.stdout is not None:
        print("=============================================")
        print("💻 电脑页面：" + pc_url)
        print("📱 手机页面：" + phone_url)
        print("📂 收到的文件保存目录：" + UPLOAD_FOLDER)
        print("=============================================")

    import threading
    import traceback

    def _serve():
        try:
            socketio.run(app, host="0.0.0.0", port=5000, allow_unsafe_werkzeug=True)
        except Exception:
            _crash_log("服务线程崩溃：\n" + traceback.format_exc())

    threading.Thread(target=_serve, daemon=True).start()

    def _auto_hotspot():
        try:
            msg = ensure_hotspot()
            print("📶 " + msg)
        except Exception:
            pass

    threading.Thread(target=_auto_hotspot, daemon=True).start()

    try:
        run_status_window(pc_url, phone_url, UPLOAD_FOLDER)
    except Exception:
        _crash_log("状态窗口崩溃：\n" + traceback.format_exc())
        raise
