# 集成说明

以下所有改动都在**你自己的 host.py / web 文件**上操作。本仓库不提供全量替换文件。

> 建议：改动前先备份 `host.py`。每段代码都标注了插入位置和作用。

## 0. 放置模块

把三个 .py 文件放到 `panel/` 目录（与 host.py 同级）：

```
panel/
├── host.py
├── lyrics.py          ← 本仓库
├── lyric_overlay.py   ← 本仓库
└── lyric_live.py      ← 本仓库
```

依赖：`Pillow`、`numpy`（`pip install pillow numpy`）。歌词拉取走标准库 urllib，无需额外依赖。

**运行环境**：上位机部署在电视盒子（Amlogic S905L3 等）的 **64 位 Armbian**（ophub 镜像，Bookworm / arm64）上，CS80 屏经 Type-C 直连盒子 USB。32 位 Android 内核无法访问 CS80 的 interface 32，必须先换 64 位 Armbian。

## 1. host.py 顶部：导入与开关

在 `import struct` 之后插入：

```python
# === LYRIC LIVE ===
LYRIC_LIVE = bool(int(os.environ.get("CS80_LYRIC_LIVE") or "1"))
if LYRIC_LIVE:
    try:
        import lyric_live as _LYRIC_LIVE
    except Exception as _e:
        LYRIC_LIVE = False
        print("lyric_live load failed:", _e)
```

## 2. 切歌时加载歌词

在 `pcm_worker` 里 `self.pcm_state.update(playing=True, ...)` 之后：

```python
if LYRIC_LIVE:
    try:
        _ok = _LYRIC_LIVE.load_for(path)
        print("lyric loaded:", os.path.basename(path), bool(_ok))
    except Exception as _e:
        print("lyric load failed:", _e)
```

## 3. PCM 循环：只更新进度（关键）

在 `sent += len(chunk)` 之后。注意要**先算 now，再用 now - t0**：

```python
sent += len(chunk)
now = time.time()
if LYRIC_LIVE and SAVER and SAVER.playing:
    try:
        # 用实时时间轴，不用 sent/字节率：lag 校准会重设 t0 但 sent 不变，
        # 两者脱节会导致歌词和歌曲对不上。
        _LYRIC_LIVE.tick(now - t0, True)
    except Exception:
        pass
```

⚠️ 如果你的 PCM 循环没有 lag 校准（没有 t0 重设），用 `sent / PCM_BYTES_PER_SEC` 也可以。有校准就必须用 `now - t0`。

## 4. 停止播放时暂停歌词

在 `self.pcm_state.update(playing=False, ...)` 之后：

```python
if LYRIC_LIVE:
    _LYRIC_LIVE.tick(0, False)
```

## 5. 相册推照片前：把歌词烧进照片帧

在 `_slideshow_pump` 里 `self.device.send(b"\x04" + buf)` **之前**：

```python
if LYRIC_LIVE:
    try:
        buf = _LYRIC_LIVE.burn_into_frame(buf)
    except Exception:
        pass
self.device.send(b"\x04" + buf)
LAST_FRAME.update(bgr=buf, at=time.time())
```

作用：歌词随照片整帧一起上屏，换照片时不会消失。

## 6. 启动后台线程

在 `SAVER = Saver(device)` 之后（main 函数里）：

```python
if LYRIC_LIVE:
    try:
        _LYRIC_LIVE.set_enabled(load_config().get("lyricEnabled", True))
        _LYRIC_LIVE.start(device, lambda: (LAST_FRAME.get("bgr") or b""))
        print("lyric background thread started")
    except Exception as _e:
        print("lyric start failed:", _e)
```

## 7. API：运行时开关与状态

**GET `/api/lyric`**（放在 `do_GET` 路由里）：

```python
if path == "/api/lyric":
    return self._send(200, {"ok": True, **_LYRIC_LIVE.status()} if LYRIC_LIVE
                       else {"ok": False, "enabled": False})
```

**POST `/api/lyric`**（放在 `do_POST` 路由开头）：

```python
if url.path == "/api/lyric":
    body = json.loads(self.rfile.read(n) or b"{}")
    if not LYRIC_LIVE:
        return self._send(400, {"ok": False, "error": "no lyric module"})
    on = bool(body.get("enabled", True))
    _LYRIC_LIVE.set_enabled(on)
    cfg = load_config()
    cfg["lyricEnabled"] = on
    save_config(cfg)
    if not on:
        _LYRIC_LIVE.clear_overlay(self.device, LAST_FRAME.get("bgr"))
    return self._send(200, {"ok": True, **_LYRIC_LIVE.status()})
```

**（可选）`/api/status` 带歌词状态**：在 `dict(self.device.status, ...)` 里加：

```python
lyric=(_LYRIC_LIVE.status() if LYRIC_LIVE else {"enabled": False}),
```

## 8. Web UI 开关（可选）

在音频面板加一个 checkbox：

```html
<div class="row" style="margin-top:8px">
  <span class="hint" style="width:56px">歌词</span>
  <label class="hint"><input type="checkbox" id="pcm-lyric" checked> 相册播放时显示逐句歌词</label>
  <span class="hint" id="lyric-state">—</span>
</div>
```

对应 JS（放在音频面板初始化区）：

```js
const lyricEl = el('#pcm-lyric');
const lyricState = el('#lyric-state');
async function refreshLyric() {
  const j = await (await fetch('/api/lyric', {cache:'no-store'})).json();
  if (!j.ok) { if (lyricEl) lyricEl.disabled = true; return; }
  if (lyricEl && document.activeElement !== lyricEl) lyricEl.checked = !!j.enabled;
  if (lyricState) lyricState.textContent = j.lines
    ? `${j.title || ''} · ${j.lines} 句${j.source ? ' · ' + j.source : ''}`
    : (j.enabled ? '等待播放' : '已关闭');
}
if (lyricEl) lyricEl.onchange = async () => {
  const on = lyricEl.checked;
  try {
    const j = await (await fetch('/api/lyric', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({enabled:on})})).json();
    if (!j.ok) throw new Error('保存失败');
    toast(on ? '歌词已开启' : '歌词已关闭');
    refreshLyric();
  } catch (e) { lyricEl.checked = !on; toast('失败：'+e.message, 'warn'); }
};
refreshLyric();
setInterval(() => { if (!audioModal.hidden) refreshLyric(); }, 3000);
```

## 9. 卡顿优化（强烈建议）

在 systemd 配置里把播歌时的 patch 间隔调到 0.65（上游默认）：

```ini
# /etc/systemd/system/cs80-panel.service.d/audio-priority.conf
[Service]
Environment=CS80_PCM_FRAME_GAP=1.2
Environment=CS80_PCM_PATCH_GAP=0.65
```

`systemctl daemon-reload && systemctl restart cs80-panel`。

实测：0.3 时换句偶尔卡顿，0.65 后不卡。

## 10. 稳定性补丁（可选，强烈建议）

### 10a. ffmpeg 孤儿清理（host.py）

host 被 SIGTERM 重启时，PCM worker 的 `finally: ff.kill()` 来不及跑，ffmpeg 卡在 `anon_pipe_write` 成孤儿，每次重启泄漏一个。在 `main()` 里 `args = ap.parse_args()` 之后插入：

```python
try:
    if os.name != "nt":
        _me = os.getpid()
        _killed = 0
        for _name in os.listdir("/proc"):
            if not _name.isdigit() or int(_name) == _me:
                continue
            try:
                with open("/proc/%s/cmdline" % _name, "rb") as _f:
                    _cmd = _f.read().decode("utf-8", "ignore")
                if ("ffmpeg" in _cmd and "-f" in _cmd and "s16le" in _cmd
                        and "16000" in _cmd):
                    os.kill(int(_name), 9)
                    _killed += 1
            except Exception:
                pass
        if _killed:
            print("cleaned %d orphan PCM ffmpeg" % _killed)
except Exception:
    pass
```

### 10b. host 重启后拖影（main.js）

session 检测去掉 `!== null` 条件，让首次读到 session 也整帧重推：

```js
// 原：if (pusher.session !== null && st.session !== pusher.session) {
if (st.session !== pusher.session) {
  pusher.markFull();
  toastDevice('设备重连，已整帧重推');
}
pusher.session = st.session;
```

否则 kiosk 启动后首次读 session 时不整帧，host 重启后设备 framebuffer 是旧画面，前端直接用 patch 叠加会导致表针/小猫拖影。

## 验证清单

```bash
# 1. 模块独立可用
python3 lyrics.py "海阔天空" "BEYOND"

# 2. 启动相册 + 播放音乐
curl -X POST http://127.0.0.1:8787/api/slideshow -H 'Content-Type: application/json' -d '{"action":"start"}'
curl -X POST http://127.0.0.1:8787/api/pcm -H 'Content-Type: application/json' -d '{"path":"/path/to/music"}'

# 3. 查歌词状态
curl http://127.0.0.1:8787/api/lyric
# 期望：{"ok":true,"enabled":true,"source":"...","title":"...","lines":N}

# 4. 开关测试
curl -X POST http://127.0.0.1:8787/api/lyric -H 'Content-Type: application/json' -d '{"enabled":false}'
```

## 11. 歌词质量（lyrics.py）

本仓库的 `lyrics.py` 已包含多源择优与元信息过滤（直接用最新版即可）：
- `quality(data)`：句数为主、平均间隔 >12s 扣分，`fetch()` 选所有源中评分最高的
- `parse_lrc()` 过滤片尾 staff roll（吉他/录音师/OP/SP…）与开头 5 秒的标题行

效果：某个来源返回 4 句残句时会自动改用其它来源的完整版。

## 12. 手机点歌连播 + 重匹配（host.py）

**点单曲连播**：在 `/api/pcm` 的 `action=play` 分支，当 path 是单个文件时展开为所在目录列表并从该曲开始：

```python
exts = (".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".wma")
start_idx = 0
if os.path.isdir(path):
    files = [os.path.join(path, f) for f in sorted(os.listdir(path))
             if f.lower().endswith(exts)]
else:
    files = [path]
    _dir = os.path.dirname(path)
    if _dir and os.path.isdir(_dir):
        _all = [os.path.join(_dir, f) for f in sorted(os.listdir(_dir))
                if f.lower().endswith(exts)]
        if _all:
            files = _all
            try:
                start_idx = files.index(os.path.abspath(path))
            except ValueError:
                start_idx = 0
...
r = self.device.start_pcm(files, loop=loop, volume=vol, start_index=start_idx)
```

**歌词重匹配**：`lyric_live.py` 加 `rematch()`（删缓存重抓当前曲），host 的 `POST /api/lyric` 里处理：

```python
if str(body.get("action") or "") == "rematch":
    ok = _LYRIC_LIVE.rematch()
    return self._send(200, {"ok": bool(ok), **_LYRIC_LIVE.status()})
```

调用：`curl -X POST http://127.0.0.1:8787/api/lyric -H 'Content-Type: application/json' -d '{"action":"rematch"}'`

## 13. 关屏时降低 CPU / 内存占用

关屏只挡推帧、不挡渲染，后台仍在重画画布和拉资讯，造成 CPU 波动、内存上涨。两处改动：

**`web/main.js`** — tick 开头加：

```js
if (sleepPaused) return;   // 关屏/相册期间不渲染不推帧；心跳与状态轮询保留
```

**`web/core.js`** — `startDataLoop` 的 tick 开头加：

```js
const dev = state.device || {};
if ((dev.power && dev.power.asleep) || dev.saverPlaying) return;   // 关屏/相册不拉外网数据
```

改完重启 kiosk：`systemctl restart cs80-kiosk`。恢复后数据会在下一轮立即补拉，不会落后。

## 14. 网络看门狗（net-watchdog.sh）

盒子长时间运行后可能掉线（路由器找不到，但相册仍在换图说明盒子活着）。拔插网线无效时，本脚本按"内存耗尽拖垮网络"的假设做兜底。

**安装**：

```bash
cp net-watchdog.sh /usr/local/bin/net-watchdog.sh
chmod +x /usr/local/bin/net-watchdog.sh
echo '*/2 * * * * root /usr/local/bin/net-watchdog.sh >> /var/log/net-watchdog.log 2>&1' >> /etc/crontab
systemctl restart cron
```

注意 Debian 系用 `/etc/crontab`（条目需带 `root` 用户名），OpenWrt 才是 `/etc/crontabs/root`。

**行为**：每 2 分钟 ping 网关；通则退出；连续 2 次不通则记录现场（MemAvailable / Shmem / 网卡 / load）到 `/var/log/net-watchdog.log`，试一次网络服务重启，仍不通则 reboot。网关和网卡自动从路由表探测，开机 180 秒宽限避免误判。

**默认只记录不重启**（脚本内 `ENABLE_REBOOT=${ENABLE_REBOOT:-0}`）。先让掉线事件记下现场，确认是内存问题后再改成 `1` 开启自动重启。

**建议配合**：在路由器后台把盒子 MAC 绑定静态 IP，从根上消除 DHCP 续租问题。

## 15. 歌词模块 v2 集成（严格匹配 + saver 门控）

本仓库的 `lyrics.py` / `lyric_live.py` 已更新，直接覆盖盒子 panel 目录同名文件即可。对应的 host.py / web 改动：

**host.py — 歌词进度带 saver 状态**（PCM worker 推块循环内）：

```python
_LYRIC_LIVE.tick(now - t0, True, bool(SAVER and SAVER.playing))
```

这样歌词模块知道相册是否在播；相册停了就不再推歌词 patch，避免歌词画到时钟主页、和指针抢区域造成拖影。

**host.py — PCM 块大小可配**（可选，缓解换图卡顿）：

```python
PCM_CHUNK = int(os.environ.get("CS80_PCM_CHUNK") or 0) or max(2048, min(16384, (PCM_BYTES_PER_SEC // 6) & ~1))
```

在 systemd drop-in 里加 `Environment=CS80_PCM_CHUNK=16384`（默认 5332，上限 16384）。实测 16384 后换图偶发卡顿明显减少；代价是停止延迟最多增加约 0.5 秒。需同时重启 host 和 kiosk。

**web/main.js — 预览渲染与推帧分离**（相册时 App 预览要动，但不推设备）：

```js
let _ASLEEP = false;                      // paintDevice 里同步 _ASLEEP = asleep
let _pendingExitFull = false;
// tick 内：
if (_ASLEEP) return;                       // 真关屏：全停
renderAll();                               // 相册：canvas 继续更新（App 预览）
if (sleepPaused) return;                   // 相册：不推设备
if (_pendingExitFull) { _pendingExitFull = false; pusher.markFull(); lastFullPush = Date.now(); }
// 相册退出分支：设 _pendingExitFull = true（不要直接 markFull——那时 tiles 还是旧的）
```

**web/main.js — 播歌时基准自愈**（避免拖影不愈）：

```js
const healGap = _PCM_BUSY ? 90000 : 30000;
if (!saver.active && Date.now() - lastFullPush > healGap) {
  pusher.markFull();   // markFull 带 force=1，host 对 force 整帧放行
  lastFullPush = Date.now();
}
```

## 16. 选照片显示（host.py + web）

配置文件 `~/.cs80_panel/photosel.json`（独立文件，不动 `config.json` / `screensaver.json` / `photos.txt`）：

```json
{"mode": "all", "names": []}
```

host.py 增加：

```python
PHOTO_SEL_CFG = os.path.join(CONF_DIR, "photosel.json")

def load_photo_sel():
    try:
        with open(PHOTO_SEL_CFG, encoding="utf-8") as f:
            cfg = json.load(f)
        if not isinstance(cfg, dict): cfg = {}
    except Exception:
        cfg = {}
    mode = str(cfg.get("mode") or "all")
    return {"mode": mode if mode in ("all", "pick") else "all",
            "names": [str(n) for n in (cfg.get("names") or []) if str(n).strip()]}

def save_photo_sel(cfg):
    os.makedirs(CONF_DIR, exist_ok=True)
    tmp = PHOTO_SEL_CFG + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"mode": cfg.get("mode", "all"), "names": cfg.get("names", [])},
                  f, ensure_ascii=False, indent=1)
    os.replace(tmp, PHOTO_SEL_CFG)

def selected_photo_files():
    all_files = photo_files()
    sel = load_photo_sel()
    if sel["mode"] != "pick" or not sel["names"]:
        return all_files
    by_name = {os.path.basename(p): p for p in all_files}
    picked = [by_name[n] for n in sel["names"] if n in by_name]
    return picked or all_files

def start_photo_saver(hold=None):
    if not SAVER: return False
    h = int(hold or load_config().get("saverInterval") or 30)
    sel = load_photo_sel()
    freeze = sel["mode"] == "pick" and len(sel["names"]) == 1
    return SAVER.start_photos(hold=h, freeze=freeze)
```

`Saver.start_photos(..., freeze=False)` 内把 `files = photo_files()` 换成 `selected_photo_files()`，
并传给 pump：`args=(files, hold, tok, freeze)`。
`_slideshow_pump(self, files, hold, tok, freeze=False)` 里推帧条件改为：

```python
if (not painted or not freeze) and self._push_due(painted):
```

预取那行加 `not freeze and`。这样 1 张时只推首帧，多张按间隔轮换。

新增接口：

```python
# GET /api/photosel  → {"ok":True,"mode":...,"names":[...],"photos":[文件名...]}
# POST /api/photosel：
#   {"action":"all"}                        全部循环
#   {"action":"pick","names":[...]}         只循环选中项
#   {"action":"freeze","name":"xxx.jpg"}    单张定屏
#   都可选 "apply":true —— 正在播相册时立即按新配置重启
```

把所有「开相册」入口（定时唤醒、网页幻灯片、App 相册按钮）统一改成调用 `start_photo_saver()`。
Web 侧栏加「选照片显示」按钮与缩略图多选弹窗（见 `cs80-remote` 1.8.1）。

## 17. 定时关屏与唤醒相框修复

```python
SCHEDULE_STATE = {"last": "", "last_action": "", "last_at": 0.0, "error": "",
                  "ran": {}, "last_result": "", "running": ""}

# _schedule_watch 内（每 20 秒）：
key = day + " " + kind
if key in SCHEDULE_STATE.setdefault("ran", {}):
    continue
schedule_run(kind, device)     # 成功才在 ran 里记账
```

`schedule_run()` 末尾：成功写 `ran[key]=now`，失败留空并在 15 分钟窗口内重试。
`wake` 分支把 `SAVER.start(cfg["file"])` 换成 `start_photo_saver()`。

`Saver._pump` 里的 `if busy and SAVER_TILE > 0 and painted:` 改为
`if pcm_busy(self.device) and SAVER_TILE > 0 and painted:`（原 `busy` 未定义会抛 NameError）。

`wake_now()` ACK 超时不要直接回滚 `POWER`：

```python
ok = bool(ev and ev.get("ok"))
if not ok:
    real = self.device_awake(timeout=2.0)
    if real is True:
        ok = True
    elif real is None:
        ok = bool(pushed)   # 帧已推就保持唤醒态，别把画面冻死
    else:
        POWER.update(prev_power)
```

## 18. 音乐上传数字名兜底（host.py）

```python
def _id3_tags(data):
    # 极简 ID3v2：读 TIT2 / TPE1 / TALB 文本帧，ver==4 用 syncsafe 帧长
    ...

def _music_display_name(name, data):
    base, ext = os.path.splitext(name)
    if not base.isdigit():
        return name
    tags = _id3_tags(data)
    stem = tags.get("artist", "") + " - " + tags.get("title", "") if tags.get("title") else ""
    if not stem:
        stem = "music_" + time.strftime("%Y%m%d_%H%M%S")
    return stem + (ext or ".mp3")
```

在 `POST /api/music` 写完转码后调用 `name = _music_display_name(name, data)`。
手机 App 侧同时改用 `OpenableColumns.DISPLAY_NAME` 取原名。

## 19. 关闭热点不再误报 + 开机网络决策

`netctl.stop()` 的四个步骤中，`nmcli connection down cs80-sta` 返回 `rc=10`
或中文「不是活动的连接 / 未提供活动连接」时视为**正常**，不要计入失败：
热点其实已经关掉了。返回 `ok/was_ap/hotspot_stopped/saved_wifi_kept/msg`，配置保留不删。

开机脚本用本仓库的 `cs80-netboot.sh`（systemd oneshot，脚本内自等 wlan0）：

```sh
cp cs80-netboot.sh /usr/local/bin/cs80-netboot.sh && chmod +x /usr/local/bin/cs80-netboot.sh
systemctl daemon-reload && systemctl restart cs80-netboot.service
```

决策顺序：默认路由走非 wlan0 且能 ping 通公网 → 关 WiFi/热点；否则试 `cs80-sta`；
再不行 `systemctl start cs80-ap.service` 开热点。

## 20. 运行中断网自动开热点（net-watchdog.sh）

用本仓库新版 `net-watchdog.sh` 覆盖 `/usr/local/bin/net-watchdog.sh` 并 `chmod +x`。
关键逻辑：`AUTO_AP=1`，连续 2 次 ping 网关不通 → 先开热点，成功就跳过 networking 重启 / reboot；
外网恢复后自动关热点。内存告警（mem_guard）逻辑保持不变。

**必须安装 cron 才会运行**（盒子上原本 root crontab 是空的）：

```sh
( crontab -l 2>/dev/null | grep -v 'net-watchdog.sh'; \
  echo '*/2 * * * * /usr/local/bin/net-watchdog.sh >/dev/null 2>&1' ) | crontab -
systemctl is-active cron    # 应为 active
```

调试时可设 `AUTO_AP=0` 只记录不切热点，`ENABLE_REBOOT=0` 只记录不重启。

## 常见问题

**歌词不显示？** 必须在相册轮播播放时才有歌词（歌词画在照片帧上）。只放音乐不开相册没有歌词画布。

**歌词对不上？** 检查第 3 步：PCM 有 lag 校准时必须用 `now - t0`，不能用 `sent/字节率`。

**换句卡顿？** 确认 patch_gap=0.65，且渲染在独立线程（lyric_live 已做到）。

**换句有残影？** 确认用的是本仓库的 `make_text_tiles(..., erase_text=old)` 版本。
