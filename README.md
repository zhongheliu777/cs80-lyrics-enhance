# CS80 上位机 · 逐句歌词增强

给 [拉卡拉 CS80 客显屏](https://github.com/xbsheng/lakala-cs80) 上位机增加**相册播放时逐句显示歌词**的能力，并附带若干稳定性改进。

> ⚠️ **本项目是增强补丁包，不是完整上位机。** 请先自行部署上游项目，再按本文集成。

## 上游声明（重要）

本项目**基于并依赖**以下上游工作，版权归各自作者所有：

- **主项目**：[xbsheng/lakala-cs80](https://github.com/xbsheng/lakala-cs80) —— CS80 客显屏改造、画布编辑器、QDC1/LZ4 推帧链路、PCM 流式播放、屏保等全部基础能力。
- **固件逆向**：[StevenLang233/lakala-display-re](https://github.com/StevenLang233/lakala-display-re) —— QDisplay 固件与 QDC1 协议逆向。
- **其它资源**：见上游 README 的致谢部分（RunCat365 / warp / simple-icons / gridstack.js / glance 等）。

上游仓库**未声明开源许可证**，因此本仓库**不复制、不捆绑任何上游源码**。本仓库只包含独立编写的歌词增强模块与集成说明；使用时请自行遵守上游项目的授权条款。

## 本仓库包含

| 文件 | 说明 |
|---|---|
| `lyrics.py` | 三源歌词聚合与 LRC 解析，独立可测 |
| `lyric_overlay.py` | 歌词文字 → tile patch 渲染（透明底） |
| `lyric_live.py` | 后台线程控制器，按播放进度逐句推送 |
| `INTEGRATION.md` | host.py / web UI 的集成说明（代码片段） |
| `CHANGES.md` | 完整改动记录与踩坑说明 |

不包含：上游源码、照片、音乐、固件、任何个人数据。

## 功能

- 相册轮播播放音乐时，屏幕底部逐句显示歌词（透明底白字，不挡照片）
- 三源兜底：网易云 → 酷狗 → QQ 音乐，严格匹配歌名+歌手防止错配
- 歌词随照片整帧一起上屏，换照片不消失；句间用小 patch 更新
- 末句唱完 8 秒自动清空（尾奏不挂歌词）
- 运行时开关：API 与面板 UI 均可切换，状态持久化
- 不卡声音：渲染在独立线程，patch 走高优先队列

## 前置条件

需要上位机 host.py 已具备：
- **PCM 流式播放**（`pcm_worker`、`sent`、`PCM_BYTES_PER_SEC`）
- **hi 优先队列**（音频走 `device.send(msg, hi=True)`）
- 相册照片轮播（`_slideshow_pump`）

上游 GitHub 早期版本可能没有 PCM 流式播放，请先升级到含该功能的版本。

## 快速验证歌词模块（不依赖上位机）

```bash
python3 lyrics.py "海阔天空" "BEYOND"
# 输出：源=netease ... 33句，并打印前几句
```

## 隐私

本仓库所有示例使用通用数据（城市"北京"、示例股票代码等），不含作者个人信息、局域网地址、音乐库路径或账号凭据。

## 许可

本仓库内独立编写的代码（lyrics.py / lyric_overlay.py / lyric_live.py 及文档）采用 MIT 许可证，见 [LICENSE](LICENSE)。
上游项目的版权与许可状态以其仓库声明为准，本仓库不作任何授权承诺。
