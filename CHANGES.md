# CS80 上位机本地改造记录

> 基于上游 lakala-cs80 项目，在 Armbian（S905L3 盒子）上的本地增强。
> 本文记录所有相对上游的改动，供发布到 GitHub 时作为 CHANGELOG / README 补充。

## 一、歌词功能（全新）

相册轮播播放音乐时，在屏幕底部逐句显示歌词，透明底、白字、不挡照片。

### 新增文件
| 文件 | 作用 |
|---|---|
| `panel/lyrics.py` | 三源歌词聚合：网易云 → 酷狗 → QQ 音乐。严格匹配歌名+歌手（防错配），优先录音室版，LRC 解析过滤元信息行，缓存到本地。65/65 首歌曲覆盖，0 错配。 |
| `panel/lyric_overlay.py` | 歌词渲染：文字 → tile patch（32×16 BGR565）。numpy 向量化（0.26s→0.026s），透明底融合（取照片像素），支持擦除上一句包围盒防残影。 |
| `panel/lyric_live.py` | 歌词控制器：独立后台线程（绝不阻塞 PCM 音频线程），按播放秒数取当前句，渲染+推送。支持运行时开关。 |

### host.py 改动
- `CS80_LYRIC_LIVE` 开关（默认开）
- 切歌时加载歌词（`load_for`）
- PCM 循环只 `tick(now - t0)` 更新进度（用实时时间轴，不用 `sent/字节率`，因 lag 校准会重设 t0 导致脱节、歌词对不上）
- 相册推照片前 `burn_into_frame()` 把歌词烧进照片帧（换照片时歌词不消失）
- 句间变化用 hi 优先队列推小 patch（几 KB，不抢音频带宽）
- `GET /api/lyric`、`POST /api/lyric {enabled}` 运行时开关，存 `config.json`
- `/api/status` 带 `lyric` 状态（开关、歌名、句数、源）

### API
```
GET  /api/lyric                  → {"ok":true,"enabled":true,"source":"netease","title":"海阔天空",...}
POST /api/lyric {"enabled":false} → 关闭歌词并擦除屏上残留
```

### 关键技术点（踩坑记录）
- **BGR565 字节序**：屏幕是 bgr565le，红=1f00/绿=e007/蓝=00f8。解码照片做底时 R/B 写反会导致红衣服变蓝色块。
- **卡顿根因**：歌词渲染（PIL 逐像素）曾跑在 PCM 音频线程里，渲染期间音频没人推 → 卡。修复：渲染+推送放独立后台线程。
- **残影**：只推新文字覆盖的 tile，旧句残留在别处。修复：`erase_text` 参数把上一句包围盒纳入擦除范围。
- **patch_gap**：`CS80_PCM_PATCH_GAP` 从 0.3 调到 0.65（上游默认），播歌时画面让路更多，彻底消除卡顿。
- **尾奏**：最后一句超过 8 秒自动清空歌词，不一直挂着末句。

## 二、歌词开关 UI

`panel/web/index.html`、`panel/web/main.js`：
- 音频面板「听歌时相框」下新增歌词开关 checkbox + 状态文字
- 勾选即时切换（POST /api/lyric），显示当前歌名/句数/歌词源

## 三、资讯源 4 → 10

`~/.cs80_panel/layout.json`（用户配置）：
- 数据源：头条/百度/微博/贴吧/IT之家/36氪/少数派/掘金/华尔街/Hacker News
- 中文短标签
- 经验：改布局必须走 API `PUT /api/layout`（同步 host 内存 + 文件），直接改文件会被前端旧内存覆盖回滚。

## 四、UI 字形错误修复（"日"→"E"）

`panel/web/main.js`：
- `boot()` 开头 `await document.fonts.ready`（最多 3s），避免首帧用 fallback 字形
- 启动后 `pusher.markFull()` 强制整帧，清掉 tile 差分残留的错误字形

根因：kiosk 重载后字体未加载，canvas 用 fallback 把"日"画成"E"状；日期字符串没变导致该区域不在 dirty tile 里，错误字形永久残留。

## 五、USB 卡死防护

`host.py`：
- 新增 `_stuck_sidecar()`：扫描 `/proc` 找 D（不可中断）状态的 qdc1 进程
- `_spawn()` 前检测：有 D 状态残留则跳过 spawn，避免多个进程抢 USB 接口导致彻底锁死

背景：CS80 屏的 USB 接口 32 与 4G 模组（usb0/6×ttyUSB）在同一复合设备上。模组重枚举 → 接口消失 → qdc1 卡 D 状态（kill -9 无效）→ 反复 spawn 叠加 → 必须重启系统。补丁把"必须重启"降级为"拔插一次 Type-C 即可恢复"。

## 六、环境/配置变更（盒子侧，非代码）

- `/etc/systemd/system/cs80-panel.service.d/audio-priority.conf`：`CS80_PCM_PATCH_GAP=0.65`
- 固件 pclk200（面板闪烁修复，已验证生效）
- 亮度 100（避免软件 PWM 微闪）

## 附：验证状态
- 歌词：65/65 首有歌词、0 错配、逐句滚动、不卡声音、无残影 ✅
- 开关：API + UI 双通道，状态持久化 ✅
- 资讯：10 源持久化 ✅
- 字形："日"显示正常 ✅
- USB：防叠加补丁生效，不误触发 ✅
