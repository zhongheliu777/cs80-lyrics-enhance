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


def tick(sec, playing=True):
    """PCM worker 每块调用：只更新进度数字，不做任何渲染（极快）。"""
    _PROGRESS["sec"] = sec
    _PROGRESS["playing"] = playing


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
    txt = lyrics.line_at(lines, _PROGRESS["sec"])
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
        lines = STATE.get("lines") or []
        if not lines:
            continue
        txt = lyrics.line_at(lines, _PROGRESS["sec"])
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
