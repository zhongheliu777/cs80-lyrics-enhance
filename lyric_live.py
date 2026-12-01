#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""逐句歌词控制器：按播放秒数取 LRC 当前句，句子变化才推 patch。
渲染+推送在独立后台线程，绝不阻塞 PCM 音频线程。"""
import os, time, threading
import lyrics, lyric_overlay as OVL

STATE = {}                                       # 当前曲目的歌词状态
_PROGRESS = {"sec": 0.0, "playing": False}       # PCM worker 只更新这个
_DEVICE = None
_STOP = threading.Event()
_PUSHED = {"text": None}
_LAST_BGR = {"buf": None}
_ENABLED = {"on": True}                          # 运行时开关（API 可切）

# LYRIC_OFFSET_PATCH: 按歌曲的歌词偏移（秒）。负值=歌词延后，正值=歌词提前。
# 解决「有的歌准、有的歌提前」：不同 LRC 源/音频起始静音不同，统一偏移会害了准的歌。
_OFFSET_FILE = os.path.expanduser("~/.cs80_panel/lyric_offset.json")
_OFFSETS = {}   # 规范化歌名 -> 秒(float)


def _norm_key(title):
    import re as _re
    return _re.sub(r"[\s\-_()（）]+", "", str(title or "")).lower()


def _load_offsets():
    global _OFFSETS
    try:
        import json as _json
        _OFFSETS = _json.load(open(_OFFSET_FILE, encoding="utf-8")) or {}
    except Exception:
        _OFFSETS = {}


_load_offsets()


def set_offset(title, sec):
    """设置某首歌的歌词偏移（秒），并持久化；若为当前曲则立即生效。"""
    import json as _json
    key = _norm_key(title)
    _OFFSETS[key] = float(sec)
    try:
        os.makedirs(os.path.dirname(_OFFSET_FILE), exist_ok=True)
        _json.dump(_OFFSETS, open(_OFFSET_FILE, "w", encoding="utf-8"),
                   ensure_ascii=False, indent=1)
    except Exception:
        pass
    # 当前曲立即生效：同步更新 STATE，并强制重推当前句
    if STATE and _norm_key(STATE.get("title")) == key:
        STATE["offset"] = float(sec)
        _PUSHED["text"] = None


def get_offset(title):
    return float(_OFFSETS.get(_norm_key(title), 0.0))


def set_enabled(on):
    """运行时开关歌词。关闭时后台线程不推 patch、不烧进照片帧。"""
    _ENABLED["on"] = bool(on)
    if not _ENABLED["on"]:
        _PUSHED["text"] = None


def is_enabled():
    return _ENABLED["on"]


def status():
    """给 /api/status 用的状态摘要。"""
    return {"enabled": _ENABLED["on"],
            "source": STATE.get("source"),
            "id": STATE.get("id"),
            "title": STATE.get("title"),
            "artist": STATE.get("artist"),
            "lines": len(STATE.get("lines") or []),
            "offset": STATE.get("offset", 0.0),   # LYRIC_OFFSET_PATCH
            "current": _PUSHED.get("text") or ""}


def clear_overlay(device=None, bgr=None):
    """关闭歌词时用纯照片重画一次，擦掉屏上残留歌词。"""
    dev = device or _DEVICE
    buf = bgr or _LAST_BGR["buf"]
    if not dev or not buf:
        return
    stride = 800 * 2
    band = buf[OVL.BAND_Y * stride:(OVL.BAND_Y + OVL.BAND_H) * stride]
    try:
        for pkt in OVL.make_text_tiles("", photo_band=band):
            dev.send(pkt)
    except Exception:
        pass


_CURRENT = {"path": ""}   # 当前曲目路径，供 rematch 用


def load_for(path):
    """切歌时调用：从文件名解析歌名/歌手，抓/读 LRC。"""
    _CURRENT["path"] = path
    title, artist = lyrics.parse_filename(path)
    data = lyrics.get_lyrics(title, artist, use_cache=True)
    STATE.clear()
    STATE.update({
        "lines": data["lines"] if data else [],
        "title": title,
        "artist": artist,
        "id": data.get("id") if data else None,
        "source": data.get("source") if data else None,
    })
    _PUSHED["text"] = None
    _PROGRESS["sec"] = 0.0
    STATE["offset"] = get_offset(title)   # LYRIC_OFFSET_PATCH
    return bool(data)


def rematch():
    """重新匹配当前歌曲歌词：删掉缓存，强制重新选源抓取。"""
    path = _CURRENT.get("path")
    if not path:
        return False
    title, artist = lyrics.parse_filename(path)
    cp = lyrics._cache_path(title, artist)
    try:
        if os.path.exists(cp):
            os.remove(cp)
    except Exception:
        pass
    ok = load_for(path)
    return ok


def tick(sec, playing=True, saver_on=True):
    """PCM worker 每块调用：只更新进度数字，不做任何渲染（极快）。
    LYRIC_SAVER_GATE_PATCH: saver_on = 相册是否在播。歌词只在相册播放时显示，
    相册停了就别再往设备推歌词 patch（否则画到时钟主页、和指针抢区域造成拖影）。
    """
    _PROGRESS["sec"] = sec
    _PROGRESS["playing"] = playing
    _PROGRESS["saver_on"] = bool(saver_on)


def repaint(new_bgr=None):
    """相册换了新照片（整帧覆盖了歌词）后调用：强制下一轮重推当前句。
    new_bgr: 新照片的完整帧，同步更新底色，避免用旧照片做底。"""
    _PUSHED["text"] = None
    if new_bgr:
        _LAST_BGR["buf"] = new_bgr


_LAST_PHOTO = {"buf": None}   # 纯照片帧（不含歌词），供句间 patch 做底


def burn_into_frame(frame):
    """把当前歌词直接画进完整照片帧（推送前调用），返回新帧。
    这样歌词随照片整帧一起上屏，换照片时不会消失，也无需额外 patch。"""
    _LAST_PHOTO["buf"] = frame   # 记住纯照片底
    if not _ENABLED["on"]:
        return frame
    lines = STATE.get("lines") or []
    if not frame or not lines or not _PROGRESS.get("playing"):
        return frame
    if not _PROGRESS.get("saver_on", True):   # LYRIC_SAVER_GATE_PATCH
        return frame
    txt = lyrics.line_at(lines, _PROGRESS["sec"] + STATE.get("offset", 0.0))  # LYRIC_OFFSET_PATCH
    if not txt:
        return frame
    stride = 800 * 2
    band = frame[OVL.BAND_Y * stride:(OVL.BAND_Y + OVL.BAND_H) * stride]
    merged = OVL.render_line(txt, photo_band=band)
    _PUSHED["text"] = txt   # 同步，避免 patch 线程重复推同一句
    return frame[:OVL.BAND_Y * stride] + merged + frame[(OVL.BAND_Y + OVL.BAND_H) * stride:]


def _pump():
    """后台线程：检测句子变化 -> 渲染 -> 推 patch。不占音频线程。"""
    stride = 800 * 2
    while not _STOP.is_set():
        time.sleep(0.2)
        if not _ENABLED["on"]:
            continue
        buf = _LAST_PHOTO["buf"]   # 纯照片底，不含歌词，避免重影
        if not _PROGRESS.get("playing") or not _DEVICE or not buf:
            continue
        # LYRIC_SAVER_GATE_PATCH: 相册没播就别推歌词；句子缓存清掉，
        # 等相册重新播放时 _LAST_PHOTO 会换成照片帧、这里自然重新推。
        if not _PROGRESS.get("saver_on", True):
            if _PUSHED.get("text"):
                _PUSHED["text"] = None
            continue
        lines = STATE.get("lines") or []
        if not lines:
            continue
        txt = lyrics.line_at(lines, _PROGRESS["sec"] + STATE.get("offset", 0.0))  # LYRIC_OFFSET_PATCH
        if not txt or txt == _PUSHED["text"]:
            continue
        band = buf[OVL.BAND_Y * stride:(OVL.BAND_Y + OVL.BAND_H) * stride]
        old = _PUSHED["text"]   # 上一句：纳入擦除范围，防止残影
        try:
            for pkt in OVL.make_text_tiles(txt, photo_band=band, erase_text=old):
                # hi 队列：patch 很小（几KB），与音频同优先级，避免排在整帧后面
                if not _DEVICE.send(pkt, hi=True):
                    break
        except Exception:
            pass
        _PUSHED["text"] = txt


def start(device, get_bgr):
    """启动后台歌词线程。get_bgr: 无参函数，返回设备当前帧 bytes。"""
    global _DEVICE
    _DEVICE = device
    _STOP.clear()

    def grab():
        while not _STOP.is_set():
            _LAST_BGR["buf"] = get_bgr()
            time.sleep(0.3)

    threading.Thread(target=grab, daemon=True).start()
    threading.Thread(target=_pump, daemon=True).start()
