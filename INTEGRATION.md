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

## 验证清单

```bash
# 1. 模块独立可用
python3 lyrics.py "海阔天空" "BEYOND"

# 2. 启动相册 + 播放音乐
curl -X POST http://127.0.0.1:8787/api/slideshow -H 'Content-Type: application/json' -d '{"action":"start"}'
curl -X POST http://127.0.0.1:8787/api/pcm -H 'Content-Type: application/json' -d '{"path":"/path/to/music"}'

# 3. 查歌词状态
curl http://127.0.0.1:8787/api/lyric
# 期望：{"ok":true,"enabled":true,"source":"netease","title":"...","lines":N}

# 4. 开关测试
curl -X POST http://127.0.0.1:8787/api/lyric -H 'Content-Type: application/json' -d '{"enabled":false}'
```

## 常见问题

**歌词不显示？** 必须在相册轮播播放时才有歌词（歌词画在照片帧上）。只放音乐不开相册没有歌词画布。

**歌词对不上？** 检查第 3 步：PCM 有 lag 校准时必须用 `now - t0`，不能用 `sent/字节率`。

**换句卡顿？** 确认 patch_gap=0.65，且渲染在独立线程（lyric_live 已做到）。

**换句有残影？** 确认用的是本仓库的 `make_text_tiles(..., erase_text=old)` 版本。
