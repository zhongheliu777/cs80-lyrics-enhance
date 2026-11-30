#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把一行歌词渲染成 CS80 的 tile patch（\x02 命令体），只覆盖屏幕底部一小条。
独立模块，不依赖 host.py。奶牛座 800x1280，tile 32x16，BGR565。
"""
import struct, os
from PIL import Image, ImageDraw, ImageFont

W, H = 800, 1280
TW, TH, TB = 32, 16, 32 * 16 * 2
FONT_PATH = "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc"
FONT_SIZE = 30

# 歌词条：底部往上 96px，整宽。tile 必须对齐 32x16。
BAND_Y = H - 96          # 1184, 是 16 的倍数
BAND_H = 96              # 6 行 tile
BAND_X = 0
BAND_W = W               # 25 列 tile
TILE_COUNT = (BAND_W // TW) * (BAND_H // TH)   # 25*6 = 150

_FONT_CACHE = {}
def _font(size=FONT_SIZE):
    if size not in _FONT_CACHE:
        _FONT_CACHE[size] = ImageFont.truetype(FONT_PATH, size)
    return _FONT_CACHE[size]


import numpy as np

def _rgb565_bytes(img):
    """RGB PIL 图 -> BGR565 little-endian bytes（numpy 向量化）。"""
    a = np.asarray(img, dtype=np.uint16)          # (H, W, 3)
    r, g, b = a[:, :, 0], a[:, :, 1], a[:, :, 2]
    v = ((b >> 3) << 11) | ((g >> 2) << 5) | (r >> 3)
    le = np.empty((BAND_H, BAND_W, 2), dtype=np.uint8)
    le[:, :, 0] = v & 0xFF
    le[:, :, 1] = (v >> 8) & 0xFF
    return le.tobytes()


def _text_layer(text, sub=""):
    """返回 RGBA 图：文字笔画不透明(白)，其余全透明。带细描边提升可读性。"""
    layer = Image.new("RGBA", (BAND_W, BAND_H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    text = text or ""
    fnt = _font()
    bbox = d.textbbox((0, 0), text, font=fnt)
    if bbox[2] - bbox[0] > BAND_W - 24:
        fnt = _font(FONT_SIZE - 8)
        bbox = d.textbbox((0, 0), text, font=fnt)
    tw = bbox[2] - bbox[0]
    x = (BAND_W - tw) // 2
    y = (BAND_H - (bbox[3] - bbox[1])) // 2 - bbox[1]
    # 纯白字，无描边（透明底）；亮照片上可读性由用户视觉确认
    d.text((x, y), text, font=fnt, fill=(255, 255, 255, 255))
    if sub:
        sf = _font(18)
        d.text((8, BAND_H - 22), sub, font=sf, fill=(180, 180, 180, 255))
    return layer, (x, y, fnt)


def render_line(text, sub="", photo_band=None):
    """渲染歌词条 -> BGR565 bytes。
    photo_band: 该区域当前照片的 BGR565 bytes（W*96*2）；给了就透明底融合，
    不给则用黑底（兼容旧测试）。"""
    layer, _ = _text_layer(text, sub)
    if photo_band is None:
        base = Image.new("RGBA", (BAND_W, BAND_H), (0, 0, 0, 255))
    else:
        # BGR565 bytes -> RGB PIL（numpy 向量化）
        raw = np.frombuffer(photo_band, dtype=np.uint8).reshape(BAND_H, BAND_W, 2)
        v = raw[:, :, 0].astype(np.uint16) | (raw[:, :, 1].astype(np.uint16) << 8)
        # BGR565 小端：低位5=R，中6=G，高位5=B
        r = ((v & 0x1F) << 3).astype(np.uint8)
        g = (((v >> 5) & 0x3F) << 2).astype(np.uint8)
        b = (((v >> 11) & 0x1F) << 3).astype(np.uint8)
        rgb = np.dstack((r, g, b))
        base = Image.fromarray(rgb, "RGB").convert("RGBA")
    base.alpha_composite(layer)
    return _rgb565_bytes(base.convert("RGB"))


def make_patch(text, sub="", photo_band=None):
    """-> bytes: b'\\x02' + count(4) + tiles。可直接 device.send()。"""
    band = render_line(text, sub, photo_band)
    parts = []
    stride = BAND_W * 2
    for ty in range(0, BAND_H, TH):
        for tx in range(0, BAND_W, TW):
            off = ty * stride + tx * 2
            parts.append(struct.pack("<HH", BAND_X + tx, BAND_Y + ty))
            # 每个 tile 是 32x16，逐行取
            tile = bytearray(TB)
            p = 0
            for ry in range(TH):
                row_off = (ty + ry) * stride + tx * 2
                tile[p:p + TW * 2] = band[row_off:row_off + TW * 2]
                p += TW * 2
            parts.append(bytes(tile))
    return b"\x02" + struct.pack("<I", len(parts) // 2) + b"".join(parts)


def make_patch_batched(text, sub="", per=48, photo_band=None):
    """分批版：每批 <=48 tile (<50KB)，返回 list of patch bytes。"""
    band = render_line(text, sub, photo_band)
    stride = BAND_W * 2
    tiles = []
    for ty in range(0, BAND_H, TH):
        for tx in range(0, BAND_W, TW):
            tile = bytearray(TB)
            p = 0
            for ry in range(TH):
                row_off = (ty + ry) * stride + tx * 2
                tile[p:p + TW * 2] = band[row_off:row_off + TW * 2]
                p += TW * 2
            tiles.append((struct.pack("<HH", BAND_X + tx, BAND_Y + ty), bytes(tile)))
    out = []
    for i in range(0, len(tiles), per):
        batch = tiles[i:i + per]
        body = b"".join(h + d for h, d in batch)
        out.append(b"\x02" + struct.pack("<I", len(batch)) + body)
    return out


def make_text_tiles(text, sub="", photo_band=None, per=48, erase_text=None):
    """只推文字实际覆盖的 tile（含1 tile 边距），不推整条。
    大幅缩小 patch 面积，消除「整条色带」观感。
   erase_text: 上一句歌词，其包围盒一并纳入擦除范围（防止旧句残影）。"""
    layer, (tx0, ty0, fnt) = _text_layer(text, sub)
    alpha = layer.getchannel("A")
    bbox = alpha.getbbox()
    if erase_text:
        old_layer, _ = _text_layer(erase_text, "")
        ob = old_layer.getchannel("A").getbbox()
        if ob:
            bbox = (min(bbox[0], ob[0]), min(bbox[1], ob[1]),
                    max(bbox[2], ob[2]), max(bbox[3], ob[3])) if bbox else ob
    if not bbox:
        return []
    ax0, ay0, ax1, ay1 = bbox
    # 对齐到 tile 网格，加 1 tile 边距
    gx0 = max(0, (ax0 // TW) - 1) * TW
    gy0 = max(0, (ay0 // TH) - 1) * TH
    gx1 = min(BAND_W, ((ax1 // TW) + 2) * TW)
    gy1 = min(BAND_H, ((ay1 // TH) + 2) * TH)

    # 融合后的完整条带
    band = render_line(text, sub, photo_band)
    stride = BAND_W * 2
    tiles = []
    for ty in range(gy0, gy1, TH):
        for tx in range(gx0, gx1, TW):
            tile = bytearray(TB)
            p = 0
            for ry in range(TH):
                row_off = (ty + ry) * stride + tx * 2
                tile[p:p + TW * 2] = band[row_off:row_off + TW * 2]
                p += TW * 2
            tiles.append((struct.pack("<HH", BAND_X + tx, BAND_Y + ty), bytes(tile)))
    out = []
    for i in range(0, len(tiles), per):
        batch = tiles[i:i + per]
        body = b"".join(h + d for h, d in batch)
        out.append(b"\x02" + struct.pack("<I", len(batch)) + body)
    return out


if __name__ == "__main__":
    import sys, time
    txt = sys.argv[1] if len(sys.argv) > 1 else "测试歌词 12:34"
    t0 = time.time()
    full = make_patch_batched(txt, "lyric test")
    small = make_text_tiles(txt, "lyric test")
    print("full: %d batches %d bytes | text-only: %d batches %d bytes | %.3fs" % (
        len(full), sum(len(x) for x in full),
        len(small), sum(len(x) for x in small), time.time() - t0))
