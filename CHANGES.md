# CS80 上位机本地改造记录

> 基于上游 lakala-cs80 项目，在 Armbian（S905L3 盒子）上的本地增强。
> 本文记录所有相对上游的改动，供发布到 GitHub 时作为 CHANGELOG / README 补充。

## 一、歌词功能（全新）

相册轮播播放音乐时，在屏幕底部逐句显示歌词，透明底、白字、不挡照片。

### 新增文件
| 文件 | 作用 |
|---|---|
| `panel/lyrics.py` | 多源歌词聚合（从网络公开来源获取）。严格匹配歌名+歌手（防错配），优先录音室版，LRC 解析过滤元信息行，缓存到本地。 |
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
GET  /api/lyric                  → {"ok":true,"enabled":true,"source":"...","title":"...",...}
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

## 六、ffmpeg 孤儿进程清理（host.py）

- `main()` 里 `args = ap.parse_args()` 后扫描 `/proc`，kill 掉上次 host 异常退出遗留的 PCM ffmpeg（cmdline 含 `ffmpeg` + `s16le` + `16000`，跳过自己）
- 根因：host 被 SIGTERM 重启时 `pcm_worker` 的 `finally: ff.kill()` 来不及跑，ffmpeg 卡在 `anon_pipe_write`（stdout 管道没人读）成孤儿。每重启一次泄漏一个，几小时后积十几个，load 从 1 涨到 4+
- 效果：启动时自动清理，load 稳定在 1 左右

## 七、host 重启后拖影修复（main.js）

- session 检测去掉 `pusher.session !== null` 条件：首次读到 session 也 `markFull()` 整帧重推
- 根因：kiosk 启动后首次读 session 时 `pusher.session` 是 null，原条件不成立 → 不整帧；host 重启后设备 framebuffer 是旧画面，前端直接用 patch 叠加 → 表针/小猫拖影
- 诊断方法：临时在 tick 里强制 `markFull()`，拖影消失即确认是差分基准错位（prev ≠ 设备 framebuffer）
- 顺带修正过时注释：实际运行的是 `chrome-headless-shell`（Playwright 无头壳），非完整版 Chromium

## 八、歌词质量与稳定性（进阶）

- **多源择优**：原本"第一个源有歌词就返回"，遇到只返回 4 句残句/片尾制作名单的来源就早停。改为 `quality()` 评分（句数为主，平均间隔 >12s 扣分），试完全部源选最好的（>=25 句提前结束）。
- **LRC 元信息过滤**：`parse_lrc` 扩展过滤词/曲/吉他/二胡/和声/录音/混音/母带/OP/SP 等片尾 staff roll，以及开头 5 秒内的「歌名 - 歌手」标题行。避免"11 句全是制作名单却看似正常"被误选。
- **ffmpeg 运行时泄漏**：启动清理只覆盖 host 重启，运行中切歌仍泄漏（worker 卡在 `stdout.read()` 到不了 finally）。改为每首歌 Popen 前主动 kill 同类残留。
- **周期整帧自愈**：patch 基准偶发错位（拖影），把兜底整帧从 60 分钟缩短到 30 秒，播歌/相册时跳过（避免抢带宽）。

## 九、手机点歌连播 + 歌词重匹配

- 手机 App 点单曲时，后端把它展开为所在目录的播放列表，从该曲开始顺序播完后面所有歌（不再停在单曲）
- `POST /api/lyric {"action":"rematch"}`：删缓存强制重抓当前歌曲歌词，用于歌词匹配不佳时手动重试

## 十、环境/配置变更（盒子侧，非代码）

- `/etc/systemd/system/cs80-panel.service.d/audio-priority.conf`：`CS80_PCM_PATCH_GAP=0.65`
- 固件 pclk200（面板闪烁修复，已验证生效）
- 亮度 100（避免软件 PWM 微闪）

## 十一、关屏时降低 CPU / 内存占用（web/main.js + core.js）

- **现象**：关屏后屏幕灭了，但 CPU 忽高忽低、内存持续上涨，后台仍有网络流量
- **根因**：关屏只挡住了"推帧",没挡住渲染和数据拉取。`tick()` 每 400 ms 仍 `renderAll()` 重画整块画布，`startDataLoop()` 按 TTL 继续拉资讯/天气/行情
- **修复**：
  - `main.js` 的 tick 开头加 `if (sleepPaused) return;`（sleepPaused 在待机或相册轮播时为 true），跳过渲染与推帧；心跳与状态轮询保留，看门狗仍可判断浏览器存活
  - `core.js` 的 dataLoop tick 开头判断 `state.device.power.asleep || state.device.saverPlaying` 则 return，恢复后时间戳保留、下一轮立即补拉
- 部署见 `INTEGRATION.md` 第 13 节

## 十二、网络掉线自动恢复（net-watchdog.sh）

- **现象**：盒子放一晚后网络掉线，路由器找不到，但相册仍在换图（host.py 本机 USB 推帧不走网络，盒子其实活着），拔插网线无效、必须重启
- **判断**：拔插网线 = 链路 down/up + 重新 DHCP，这都没用说明不是 DHCP/链路问题；怀疑内存泄漏拖垮网络子系统，重启清空内存才恢复
- **脚本**：`net-watchdog.sh`，每 2 分钟 ping 网关，通则零开销退出；连续 2 次不通则先记录现场（可用内存/Shmem/网卡/load）到日志，轻量试一次网络服务重启，仍不通则 reboot
- **默认不自动重启**（`ENABLE_REBOOT=0`），先记录日志确认根因，确认后再开
- **安装**：`cp net-watchdog.sh /usr/local/bin/ && chmod +x`，cron 加 `*/2 * * * * root /usr/local/bin/net-watchdog.sh >> /var/log/net-watchdog.log 2>&1`
- 网关/网卡自动从路由表探测，开机 180 秒宽限避免误判

## 十三、歌词严格匹配：修复"现场版串档"

**现象**：听「心太软」（原版 MP3）时歌词提前十几秒、怎么调偏移都对不上。

**根因**：平台把**现场乐队版**的 LRC 挂到了录音室歌曲的 id 上（同名串档）。证据：抓到的歌词末尾是"高音萨克斯 : 刘晓光 ＠11zband"。原 `name_match` 用"包含匹配"（`t in s or s in t`）+ 歌手包含匹配，放过了这种候选；`quality()` 只看句数，现场版 48 句压过了 QQ 原版 60 句（但择优逻辑 >=25 句就提前 break，根本没试到 QQ）。

**修复（lyrics.py）**：
- `name_match` 改为规范化后**完全相等**；歌手多名字逐个比对；排除 Live/现场/演唱会/band/乐团/伴奏/翻唱/DJ/Remix 候选
- `_strip_variant()` 去掉歌尾部版本后缀，兼容「忘情水 (98新编重唱版)」这类
- `parse_lrc` 过滤乐器/工作人员行（小号/萨克斯/吉他/键盘/制作人…），兼容"高音萨克斯 : xxx"这种带前缀的
- `is_live_lrc()` 检测原始 LRC 的 `@xxband` / `乐队总监` / 现场特征；`quality()` 对现场版 **-100 分**，让正确的原版源胜出

**效果**：「心太软」从网易云现场版（48 句、首句 14.38s）切换到 QQ 原版（60 句、首句 26.27s、纯唱词）。

## 十四、歌词只在相册播放时显示（修复歌词残留主页 + 指针拖影）

**现象**：开着相册放几小时歌，关相册回主页后——歌词出现在主页下边，指针有拖影。

**根因**：歌词模块最初设计是"仅 `SAVER.playing` 时推 patch"，重构为后台线程架构时**丢了 saver 判断**——`_pump` 只看 `_PROGRESS.playing`（在播歌）。相册关了歌还在放，歌词 patch 继续推到设备，画在主页上并和指针抢区域 → 拖影。

**修复（lyric_live.py + host.py）**：
- `tick(sec, playing, saver_on)` 新增第三参数，host 传 `bool(SAVER and SAVER.playing)`
- `_pump` / `burn_into_frame` 检查 `saver_on`，相册没播就不推歌词并清缓存，相册重新播放时自动恢复

**配套（web/main.js）**：相册模式下前端预览的 canvas 要继续渲染（否则 App 里表针小猫停住），但 `pusher.paused` 保证不碰设备；真关屏则全部停（省电）。相册退出时先 `renderAll()` 再用标志 `_pendingExitFull` 延后整帧重推——直接 markFull 推的是相册期间旧 tiles，会残留照片+歌词。

## 十五、稳定性与音画优化（盒子侧配置）

- **基准自愈（web/main.js）**：原逻辑播歌时完全不发整帧，基准长期靠 patch 累积，一旦错位拖影就不愈。改为播歌时每 90 秒发一次带 `force=1` 的整帧（host 对 force 帧放行），平时 30 秒一次。
- **PCM 块大小（host.py + systemd）**：`CS80_PCM_CHUNK` 环境变量覆盖，默认 5332（1/6 秒），实测设 16384（0.5 秒，固件上限）后换图偶发卡顿明显减少。代价是停止延迟最多增加约 0.5 秒。
- 这两个都是可回退开关，不改核心逻辑。

## 附：验证状态
- 歌词：65/65 首有歌词、0 错配、逐句滚动、不卡声音、无残影 ✅
- 开关：API + UI 双通道，状态持久化 ✅
- 资讯：10 源持久化 ✅
- 字形："日"显示正常 ✅
- USB：防叠加补丁生效，不误触发 ✅
- ffmpeg：启动自动清理孤儿，load 稳定 1 左右 ✅
- 拖影：host 重启后首次整帧 + 30 秒自愈，表针/小猫无拖影 ✅
- 歌词质量：多源择优 + 元信息过滤，残句/制作名单不再被误选 ✅
- 手机连播：点单曲顺序播完整个目录 ✅
- 歌词重匹配：rematch API 清缓存重抓 ✅
- 关屏省电：关屏期间停止渲染/拉数据，CPU 平稳内存不涨 ✅
- 网络看门狗：每 2 分钟检查，掉线记录现场/兜底重启（默认只记录）✅
- 歌词严格匹配：现场版串档被拒，心太软切到 QQ 原版 60 句 ✅
- 歌词 saver 门控：相册停后不再推歌词，主页无残留 ✅
- 音画：PCM 块 16384 后换图卡顿明显减少 ✅
