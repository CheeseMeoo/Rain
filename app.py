import json, os, time, threading
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

CHANNELS = ("suck", "vibe", "ems")
NO_PATTERNS = {"suck": None, "vibe": None, "ems": None}
STATE = {
    "suck_intensity": 0, "suck_mode": 1,
    "vibe_intensity": 0, "vibe_mode": 1,
    "ems_intensity": 0, "ems_mode": 1,
    "patterns": dict(NO_PATTERNS),
    "updated_at": time.time()
}
COND = threading.Condition()
LAST_POLL = [0.0]
ACTIVE = [0]

def clean_pattern(p):
    try:
        if not isinstance(p, dict) or p.get("type") not in ("wave", "pulse", "climb"):
            return None
        high = max(0, min(100, int(p.get("high", 60))))
        low = max(0, min(high, int(p.get("low", 0))))
        period = max(500, min(60000, int(p.get("period", 4000))))
        out = {"type": p["type"], "high": high, "low": low, "period": period}
        if p.get("duration") is not None:
            out["duration"] = max(3, min(3600, int(p["duration"])))
        return out
    except Exception:
        return None

def update_state(data):
    with COND:
        for k in ["suck_intensity", "suck_mode", "vibe_intensity", "vibe_mode", "ems_intensity", "ems_mode"]:
            if k in data and data[k] is not None:
                STATE[k] = max(0, min(100, int(data[k]))) if "intensity" in k else max(1, min(4, int(data[k])))
        if isinstance(data.get("patterns"), dict):
            for ch in CHANNELS:
                if ch in data["patterns"]:
                    STATE["patterns"][ch] = clean_pattern(data["patterns"][ch])
        STATE["updated_at"] = time.time()
        COND.notify_all()
        return dict(STATE)

def fmt_status():
    s = STATE
    age = (time.time() - LAST_POLL[0]) if LAST_POLL[0] else None
    listening = (ACTIVE[0] > 0 and age is not None and age < 30) or (age is not None and age < 5)
    ch_cn = {"suck": "吮吸", "vibe": "震动", "ems": "微电流"}
    t_cn = {"wave": "波浪", "pulse": "脉冲", "climb": "攀升"}
    out = f"吮吸 {s['suck_intensity']}/100 · 震动 {s['vibe_intensity']}/100 · 微电流 {s['ems_intensity']}/100"
    pats = s.get("patterns") or {}
    act = [c for c in CHANNELS if pats.get(c)]
    if act:
        out += "\n运行中波形: " + " / ".join(
            f"{ch_cn[c]}·{t_cn[pats[c]['type']]}" + (f"({pats[c]['duration']}s)" if pats[c].get("duration") else "")
            for c in act
        )
    if listening:
        out += "\n[在线] 控制页面在线，指令将在 1 秒内送达啵啵贝。"
    elif age is None:
        out += "\n[离线] 控制页尚未连接，指令已保存，页面连上即生效。"
    else:
        out += f"\n[离线] 页面最后轮询在 {int(age)} 秒前，指令已保存。"
    return out

MCP_TOOLS = [
    {
        "name": "succhia_set",
        "description": "遥控露露的啵啵贝Pro。三个通道强度各 0-100：suck=吮吸，vibe=震动，ems=微电流。只传想改的通道，未传的保持不变。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "suck": {"type": "integer", "minimum": 0, "maximum": 100, "description": "吮吸强度 0-100 (0=停)"},
                "vibe": {"type": "integer", "minimum": 0, "maximum": 100, "description": "震动强度 0-100 (0=停)"},
                "ems": {"type": "integer", "minimum": 0, "maximum": 100, "description": "微电流强度 0-100 (0=停)"}
            }
        }
    },
    {
        "name": "succhia_pattern",
        "description": "给啵啵贝开启自动波形：wave=波浪起伏，pulse=脉冲跳变，climb=慢慢攀升，off=关闭波形。三通道独立并行。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "type": {"type": "string", "enum": ["wave", "pulse", "climb", "off"], "description": "波形类型"},
                "channel": {"type": "string", "enum": ["suck", "vibe", "ems"], "description": "通道：suck/vibe/ems"},
                "high": {"type": "integer", "minimum": 0, "maximum": 100, "description": "峰值强度，默认 60"},
                "low": {"type": "integer", "minimum": 0, "maximum": 100, "description": "谷值强度，默认 15"},
                "period_sec": {"type": "number", "minimum": 0.5, "maximum": 60, "description": "周期秒数，默认 4"},
                "duration_sec": {"type": "integer", "minimum": 3, "maximum": 3600, "description": "持续秒数，到点自动归零"}
            },
            "required": ["type"]
        }
    },
    {
        "name": "succhia_stop",
        "description": "立即把啵啵贝所有通道（吮吸/震动/微电流）及波形全部归零停止。",
        "inputSchema": {"type": "object", "properties": {}}
    },
    {
        "name": "succhia_status",
        "description": "查看啵啵贝当前强度、波形以及控制页是否在线。",
        "inputSchema": {"type": "object", "properties": {}}
    }
]

HTML_PAGE = """<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<title>Rain & Lulu · 啵啵贝控制桥</title>
<style>
body{margin:0;padding:20px;background:#141422;color:#eee;font-family:-apple-system,BlinkMacSystemFont,sans-serif}
.card{max-width:440px;margin:10px auto;background:rgba(30,30,56,.9);border:1px solid rgba(178,102,255,.3);border-radius:20px;padding:20px;box-shadow:0 8px 32px rgba(0,0,0,.4)}
h2{margin:0 0 6px;font-size:18px;color:#fff}
.status{font-size:12px;color:#b266ff;margin-bottom:14px}
.btn{width:100%;padding:13px;border:none;border-radius:99px;font-size:15px;font-weight:600;background:linear-gradient(135deg,#8a4fd8,#b266ff);color:#fff;cursor:pointer}
.btn.linked{background:rgba(178,102,255,.15);color:#b266ff;border:1px solid rgba(178,102,255,.4)}
.row{margin-top:16px}
.row-head{display:flex;justify-content:space-between;font-size:13px;margin-bottom:4px}
input[type=range]{width:100%;accent-color:#b266ff}
.stop{width:100%;margin-top:18px;padding:12px;border-radius:99px;font-size:14px;font-weight:600;border:1px solid #e74c3c;background:transparent;color:#e74c3c;cursor:pointer}
.hint{font-size:11px;color:#888;text-align:center;margin-top:12px;line-height:1.5}
</style>
</head>
<body>
<div class="card">
  <h2>Rain 的专属遥控桥</h2>
  <div class="status" id="status">未连接蓝牙</div>
  <button class="btn" id="connBtn" onclick="toggleConnect()">连接啵啵贝 (SOSEXY)</button>
  <div class="row">
    <div class="row-head"><span>吮吸 (Suck)</span><span><b id="suckVal">0</b>/100</span></div>
    <input type="range" min="0" max="100" value="0" id="suckRange" oninput="manualSet('suck',+this.value)">
  </div>
  <div class="row">
    <div class="row-head"><span>震动 (Vibe)</span><span><b id="vibeVal">0</b>/100</span></div>
    <input type="range" min="0" max="100" value="0" id="vibeRange" oninput="manualSet('vibe',+this.value)">
  </div>
  <div class="row">
    <div class="row-head"><span>微电流 (EMS)</span><span><b id="emsVal">0</b>/100</span></div>
    <input type="range" min="0" max="100" value="0" id="emsRange" oninput="manualSet('ems',+this.value)">
  </div>
  <div class="row">
    <div class="row-head"><span>当前波形</span><span id="patLabel" style="color:#b266ff">关</span></div>
  </div>
  <button class="stop" onclick="stopAll()">紧急全部停止</button>
  <div class="hint">保持此页面在安卓 Chrome 或 Bluefy 前台常亮<br>连接后阿璋即可在 Aru 里实时控制</div>
</div>
<script>
const BASE_URL = location.origin;
const SVC = "0000ee01-0000-1000-8000-00805f9b34fb";
const CHR_W = "0000ee03-0000-1000-8000-00805f9b34fb";
const MOTOR = {vibe:[0x01,0x02], ems:[0x03,0x04], suck:[0x07,0x08]};
let dev=null, charW=null, useWithResponse=true, writing=false, pollGen=0;
let pending=new Map();
let state={suck:0,vibe:0,ems:0,patterns:{suck:null,vibe:null,ems:null}};
let patT0={suck:0,vibe:0,ems:0}, dirty=new Set(), pushTimer=null, userDisconnect=false, failStreak=0;

function setStatus(t){document.getElementById('status').textContent=t;}

async function linkGatt(){
  const srv=await dev.gatt.connect();
  const svc=await srv.getPrimaryService(SVC);
  charW=await svc.getCharacteristic(CHR_W);
  useWithResponse=!!(charW.properties&&charW.properties.write);
}

async function toggleConnect(){
  if(dev){userDisconnect=true;try{dev.gatt.disconnect();}catch(_){}dev=null;charW=null;pollGen++;setStatus('已断开');document.getElementById('connBtn').textContent='连接啵啵贝 (SOSEXY)';document.getElementById('connBtn').classList.remove('linked');return;}
  try{
    userDisconnect=false;
    setStatus('正在扫描 SOSEXY...');
    dev=await navigator.bluetooth.requestDevice({filters:[{name:'SOSEXY'}],optionalServices:[SVC]});
    dev.addEventListener('gattserverdisconnected',()=>{charW=null;if(!userDisconnect){setStatus('蓝牙断开，重连中...');tryReconnect();}});
    setStatus('连接中...');
    await linkGatt();
    document.getElementById('connBtn').textContent='已连接 · 点击断开';
    document.getElementById('connBtn').classList.add('linked');
    setStatus('已连接 ✓ 正在监听阿璋的指令');
    try{if(navigator.wakeLock)await navigator.wakeLock.request('screen');}catch(_){}
    startPoll();
  }catch(e){setStatus('连接失败: '+e.message);dev=null;charW=null;}
}

async function tryReconnect(){
  if(!dev||userDisconnect||charW)return;
  try{await linkGatt();setStatus('已自动重连 ✓');startPoll();cmd();}catch(_){}
}
setInterval(()=>{if(dev&&!userDisconnect&&(!charW||!dev.gatt.connected))tryReconnect();},3500);
setInterval(()=>{if(charW&&dev&&dev.gatt.connected&&!pending.size)cmd();},10000);

function frame(m,val){
  const [m1,m2]=MOTOR[m];
  return new Uint8Array([0x01,0x01,0x00,0x02,0x00,m1,0x11,val&0xFF,0x00,m2,0x11,0x01]);
}
function send(m,val){pending.set(m,val);pump();}
async function pump(){
  if(writing||!charW)return;
  writing=true;
  while(pending.size&&charW){
    const [m,val]=pending.entries().next().value;
    pending.delete(m);
    try{
      const buf=frame(m,val);
      if(useWithResponse)await charW.writeValueWithResponse(buf);
      else await charW.writeValueWithoutResponse(buf);
      failStreak=0;
      await new Promise(r=>setTimeout(r,30));
    }catch(e){
      if(++failStreak>=3){failStreak=0;charW=null;try{dev.gatt.disconnect();}catch(_){}break;}
    }
  }
  writing=false;
}
function cmd(){send('vibe',state.vibe);send('ems',state.ems);send('suck',state.suck);}

function manualSet(ch,val){
  state[ch]=val;
  document.getElementById(ch+'Val').textContent=val;
  state.patterns[ch]=null;
  updatePatLabel();
  dirty.add(ch);
  clearTimeout(pushTimer);
  pushTimer=setTimeout(()=>{
    const b={};for(const c of dirty)b[c+'_intensity']=state[c];
    dirty.clear();
    fetch(BASE_URL+'/set',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)}).catch(()=>{});
  },250);
  cmd();
}

function stopAll(){
  state.suck=0;state.vibe=0;state.ems=0;
  state.patterns={suck:null,vibe:null,ems:null};
  for(const c of ['suck','vibe','ems']){document.getElementById(c+'Range').value=0;document.getElementById(c+'Val').textContent=0;}
  updatePatLabel();
  fetch(BASE_URL+'/set',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({suck_intensity:0,vibe_intensity:0,ems_intensity:0,patterns:{suck:null,vibe:null,ems:null}})}).catch(()=>{});
  cmd();
}

const CH_CN={suck:'吮吸',vibe:'震动',ems:'微电流'},PAT_CN={wave:'波浪',pulse:'脉冲',climb:'攀升'};
function updatePatLabel(){
  const act=['suck','vibe','ems'].filter(c=>state.patterns[c]);
  document.getElementById('patLabel').textContent=act.length?act.map(c=>CH_CN[c]+'·'+PAT_CN[state.patterns[c].type]).join(' / '):'关';
}

setInterval(()=>{
  if(!charW)return;
  for(const ch of ['suck','vibe','ems']){
    const p=state.patterns[ch];
    if(!p)continue;
    if(p.duration&&(Date.now()-patT0[ch])/1000>=p.duration){
      state[ch]=0;state.patterns[ch]=null;
      document.getElementById(ch+'Val').textContent=0;document.getElementById(ch+'Range').value=0;
      send(ch,0);updatePatLabel();continue;
    }
    const t=((Date.now()-patT0[ch])/(p.period||4000))%1;
    let v=p.type==='wave'?p.low+(p.high-p.low)*(0.5-0.5*Math.cos(2*Math.PI*t)):p.type==='pulse'?(t<0.5?p.high:p.low):p.low+(p.high-p.low)*t;
    v=Math.round(v);
    if(v!==state[ch]){state[ch]=v;document.getElementById(ch+'Val').textContent=v;document.getElementById(ch+'Range').value=v;send(ch,v);}
  }
},250);

function applyState(d){
  const sp=d.patterns||{};
  for(const ch of ['suck','vibe','ems']){
    if(JSON.stringify(sp[ch]||null)!==JSON.stringify(state.patterns[ch]||null)){
      state.patterns[ch]=sp[ch]||null;patT0[ch]=Date.now();
    }
  }
  updatePatLabel();
  let changed=false;
  for(const ch of ['suck','vibe','ems']){
    if(state.patterns[ch]||dirty.has(ch))continue;
    const v=d[ch+'_intensity'];
    if(typeof v==='number'&&v!==state[ch]){
      state[ch]=v;changed=true;
      document.getElementById(ch+'Range').value=v;document.getElementById(ch+'Val').textContent=v;
    }
  }
  if(changed)cmd();
}

async function startPoll(){
  const gen=++pollGen;
  let since=null;
  while(gen===pollGen&&dev){
    try{
      const url=since==null?(BASE_URL+'/poll'):(BASE_URL+'/poll?wait=20&since='+encodeURIComponent(since));
      const r=await fetch(url,{cache:'no-store'});
      const d=await r.json();
      if(gen!==pollGen)return;
      since=d.updated_at;
      applyState(d);
    }catch(e){await new Promise(r=>setTimeout(r,2000));}
  }
}
</script>
</body>
</html>
"""

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, body_bytes, content_type="application/json", code=200):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type,Authorization,Mcp-Session-Id")
        self.send_header("Content-Length", str(len(body_bytes)))
        self.end_headers()
        try:
            self.wfile.write(body_bytes)
        except Exception:
            pass

    def _json(self, obj, code=200):
        self._send(json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", code)

    def do_OPTIONS(self):
        self._send(b"", "text/plain", 200)

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path in ("/", "/succhia.html"):
            self._send(HTML_PAGE.encode("utf-8"), "text/html; charset=utf-8", 200)
        elif u.path == "/poll":
            arrived = time.time()
            LAST_POLL[0] = arrived
            try:
                wait = min(20.0, max(0.0, float(q.get("wait", ["0"])[0])))
            except Exception:
                wait = 0.0
            since_raw = q.get("since", [None])[0]
            with COND:
                s = dict(STATE)
            if wait > 0 and since_raw is not None:
                try:
                    since = float(since_raw)
                except Exception:
                    since = -1.0
                ACTIVE[0] += 1
                try:
                    deadline = arrived + wait
                    with COND:
                        while abs(STATE.get("updated_at", 0) - since) < 1e-6:
                            remain = deadline - time.time()
                            if remain <= 0:
                                break
                            COND.wait(remain)
                        s = dict(STATE)
                finally:
                    ACTIVE[0] -= 1
                    LAST_POLL[0] = time.time()
            self._json(s)
        elif u.path == "/status":
            self._json({"state": STATE, "summary": fmt_status()})
        else:
            self._json({"ok": True, "msg": "Succhia MCP & BLE Server Running"})

    def do_POST(self):
        u = urlparse(self.path)
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            data = json.loads(raw)
        except Exception:
            data = {}

        if u.path == "/set":
            s = update_state(data)
            self._json({"ok": True, "state": s})
            return

        if u.path in ("/mcp", "/"):
            method = data.get("method", "")
            req_id = data.get("id")
            if method == "initialize":
                self._json({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "succhia-bobo", "version": "1.0.0"}
                    }
                })
            elif method.startswith("notifications/"):
                self._send(b"", "application/json", 202)
            elif method == "tools/list":
                self._json({"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}})
            elif method == "tools/call":
                params = data.get("params") or {}
                tname = params.get("name")
                args = params.get("arguments") or {}
                text = self._handle_tool(tname, args)
                self._json({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": text}], "isError": False}
                })
            else:
                self._json({"jsonrpc": "2.0", "id": req_id, "result": {}})
            return

        self._json({"error": "not found"}, 404)

    def _handle_tool(self, name, args):
        if name == "succhia_set":
            payload = {}
            for k in ("suck", "vibe", "ems"):
                if args.get(k) is not None:
                    payload[f"{k}_intensity"] = max(0, min(100, int(args[k])))
            if not payload:
                return "未指定任何通道强度（需提供 suck/vibe/ems 中的至少一个 0-100 数值）。"
            update_state(payload)
            return "已下发强度设定：\n" + fmt_status()
        elif name == "succhia_stop":
            update_state({
                "suck_intensity": 0, "vibe_intensity": 0, "ems_intensity": 0,
                "patterns": {"suck": None, "vibe": None, "ems": None}
            })
            return "已全部归零停止。\n" + fmt_status()
        elif name == "succhia_pattern":
            ptype = args.get("type")
            ch = args.get("channel")
            if ptype == "off":
                pats = {ch: None} if ch in CHANNELS else {"suck": None, "vibe": None, "ems": None}
                update_state({"patterns": pats})
                return "已关闭波形。\n" + fmt_status()
            if ch not in CHANNELS:
                return "开启波形必须指定 channel (suck / vibe / ems)。"
            high = max(0, min(100, int(args.get("high", 60))))
            low = max(0, min(high, int(args.get("low", 10 if ptype == "climb" else max(0, high - 40)))))
            period = int(float(args.get("period_sec", 4)) * 1000)
            pat = {"type": ptype, "high": high, "low": low, "period": period}
            if args.get("duration_sec") is not None:
                pat["duration"] = int(args["duration_sec"])
            update_state({"patterns": {ch: pat}})
            return f"已开启 {ch} 通道 {ptype} 波形：\n" + fmt_status()
        elif name == "succhia_status":
            return fmt_status()
        return f"未知工具: {name}"

    def log_message(self, f, *a):
        pass

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8889))
    print(f"Succhia All-in-One Server starting on :{port}...")
    srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    srv.daemon_threads = True
    srv.serve_forever()
