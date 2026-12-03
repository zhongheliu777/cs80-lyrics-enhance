# CS80 上位机 · 逐句歌词增强

给 [拉卡拉 CS80 客显屏](https://github.com/xbsheng/lakala-cs80) 上位机增加**相册播放时逐句显示歌词**的能力，并附带若干稳定性改进。

> ⚠️ **本项目是增强补丁包，不是完整上位机。** 请先自行部署上游项目，再按本文集成。

> 配套手机 App：[cs80-remote](https://github.com/zhongheliu777/cs80-remote) —— 手机点歌连播、长按歌曲「重新匹配歌词」（调用本项目的 `/api/lyric` rematch 接口）。

## 运行环境（上位机部署在电视盒子）

本项目的上位机**运行在电视盒子上**，不是普通 PC / macOS / Windows 电脑：

| 项 | 说明 |
|---|---|
| 设备 | 电视盒子（实测 CM311-1 ZG / 移动高清盒子 6A），Amlogic S905L3，2 GB + 16 GB |
| 系统 | **Armbian**（unofficial 26.11.0 Bookworm，arm64），由 [ophub/amlogic-s9xxx-armbian](https://github.com/ophub/amlogic-s9xxx-armbian) 提供 |
| 内核 | 6.18.63-ophub（64 位） |
| 上位机 | 盒子里的 `host.py`（systemd 服务 `cs80-panel`）+ `chrome-headless-shell`（Playwright 无头壳，`cs80-kiosk`） |
| 连接方式 | CS80 屏通过 Type-C 直连盒子 USB 口，走 QDC1 协议 |

**为什么必须用 64 位 Armbian**：盒子原厂 Android 是 32 位内核，usbfs 的接口位图上限为 32，访问不到 CS80 的 **interface 32**；换成 64 位内核后位图扩展到 64，接口 32 直接可用。这是整个方案能跑通的前提。

镜像与刷机步骤见上游项目文档；常见做法是 U 盘启动 Armbian（不动 eMMC、保留原 Android），验证通过后再选择是否写入 eMMC。

## 上游声明（重要）

本项目**基于并依赖**以下上游工作，版权归各自作者所有：

- **主项目**：[xbsheng/lakala-cs80](https://github.com/xbsheng/lakala-cs80) —— CS80 客显屏改造、画布编辑器、QDC1/LZ4 推帧链路、PCM 流式播放、屏保等全部基础能力。
- **固件逆向**：[StevenLang233/lakala-display-re](https://github.com/StevenLang233/lakala-display-re) —— QDisplay 固件与 QDC1 协议逆向。
- **其它资源**：见上游 README 的致谢部分。

上游仓库**未声明开源许可证**，因此本仓库**不复制、不捆绑任何上游源码**。本仓库只包含独立编写的歌词增强模块与集成说明；使用时请自行遵守上游项目的授权条款。

## 本仓库包含

| 文件 | 说明 |
|---|---|
| `lyrics.py` | 多源歌词聚合与 LRC 解析，独立可测 |
| `lyric_overlay.py` | 歌词文字 → tile patch 渲染（透明底） |
| `lyric_live.py` | 后台线程控制器，按播放进度逐句推送 |
| `net-watchdog.sh` | 运行中断网看门狗：自动开热点兜底，外网恢复后自动关闭（可选） |
| `cs80-netboot.sh` | 开机网络决策：有外网全关 WiFi/热点，没外网试 WiFi 再开热点（可选） |
| `INTEGRATION.md` | host.py / web UI 的集成说明（代码片段，含关屏省电、选照片、网络策略） |
| `CHANGES.md` | 完整改动记录与踩坑说明 |


## 功能

- 相册轮播播放音乐时，屏幕底部逐句显示歌词（透明底白字，不挡照片）
- 多源兜底自动择优：从网络公开来源获取，严格匹配歌名+歌手防止错配
- 歌词随照片整帧一起上屏，换照片不消失；句间用小 patch 更新
- 末句唱完 8 秒自动清空（尾奏不挂歌词）
- 运行时开关：API 与面板 UI 均可切换，状态持久化
- 不卡声音：渲染在独立线程，patch 走高优先队列
- **严格匹配**：现场版/翻唱/串档自动排除，避免"同名不同版本"导致时间轴错乱
- **saver 门控**：歌词只在相册播放时显示，关相册回主页不留残影
- **按歌微调**：歌词偏移滑杆（±10 秒），Web 面板与 App 长按歌曲可设

## 相框与网络增强

这些是盒子侧的配套能力，按 `INTEGRATION.md` 的代码片段自行集成；本仓库不提供全量 `host.py`：

- **选照片显示**：指定 1 张定屏、勾几张循环、或显示全部；网页和手机 App 都有缩略图选图界面
- **定时关屏与早上唤醒开相框**：按日期去重、失败重试；修好了唤醒后相框定格不动
- **音乐上传保留原始文件名**：数字名会用 ID3 歌名兜底，不再显示成 `12345.mp3`
- **网络策略**（需同时安装 `cs80-netboot.sh` 与 `net-watchdog.sh`）：
  - 有外网时 WiFi 和热点全关
  - 没外网时先试已保存的 WiFi，连不上自动开热点
  - 运行中断网也会自动开热点（手机可直连 10.42.0.1），外网恢复后自动关掉

> 注意：`net-watchdog.sh` 需要 crontab 定时执行才会生效，安装方法见 `INTEGRATION.md`。

## 前置条件

需要上位机 host.py 已具备：
- **PCM 流式播放**（`pcm_worker`、`sent`、`PCM_BYTES_PER_SEC`）
- **hi 优先队列**（音频走 `device.send(msg, hi=True)`）
- 相册照片轮播（`_slideshow_pump`）

上游 GitHub 早期版本可能没有 PCM 流式播放，请先升级到含该功能的版本。

## 快速验证歌词模块（不依赖上位机）

```bash
python3 lyrics.py "海阔天空" "BEYOND"
# 输出：源=... 句数=...，并打印前几句（具体源与句数由多源择优决定）
```

## 歌词来源与版权

歌词从网络公开来源获取，版权归各歌曲权利人或平台所有。本项目**不分发任何歌词文本**，仅提供本地抓取与显示的技术工具，歌词缓存在使用者本机。使用时应遵守相关服务条款与当地法律，仅用于个人合法用途；如权利人希望移除相关功能，请通过 issue 联系。

## 隐私

本仓库所有示例使用通用数据（城市"北京"、示例股票代码等）。

## 许可

本仓库内独立编写的代码（lyrics.py / lyric_overlay.py / lyric_live.py 及文档）采用 MIT 许可证，版权归 zhongheliu777 所有，见 [LICENSE](LICENSE)。
上游项目的版权与许可状态以其仓库声明为准，本仓库不作任何授权承诺。
如发现版权、来源或许可标注有误，欢迎提 issue 指正。
