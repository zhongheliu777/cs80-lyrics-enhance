#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
CS80 歌词模块 v2：多源择优（网易云 / 酷狗 / QQ 音乐），严格匹配验证（歌名+歌手），
解析 LRC 成按秒索引，缓存到本地。独立可测。
歌词版权归各权利人，本模块仅提供技术工具，不分发歌词文本。
"""
import os, re, json, time, base64, urllib.request, urllib.parse, sys

CACHE_DIR = os.path.expanduser("~/.cs80_panel/lyrics")
os.makedirs(CACHE_DIR, exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0", "Referer": "https://music.163.com"}
TIME_RE = re.compile(r"\[(\d{1,2}):(\d{2})(?:\.(\d{1,2}))?\]")


def _http(url, headers=None, timeout=8):
    h = dict(UA)
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def norm(s):
    """规范化歌名/歌手用于匹配：去空格/括号/符号，小写。"""
    return re.sub(r"[\s\(\)（）\[\]【】\-_'’·、,，]+", "", str(s or "")).lower()


# STRICT_MATCH_PATCH: 现场版/改编版特征（这些 LRC 时间轴和录音室 MP3 对不上）
_LIVE_RE = re.compile(r"(live|现场|演唱会|concert|乐队|乐团|band|伴奏|inst\b|"
                      r"翻唱|cover|dj|remix|改编|串烧|纯音乐)", re.I)


def _strip_variant(name):
    """去掉歌名尾部的版本后缀：(现场版)/(DJ版)/-Live 等。"""
    x = re.sub(r"[\(（\[【][^\)）\]】]*[\)）\]】]\s*$", "", str(name or ""))
    x = re.sub(r"\s*[-－—]\s*(live|remix|dj|伴奏|现场).*$", "", x, flags=re.I)
    return x.strip()


def name_match(title, artist, song, singer):
    """STRICT_MATCH_PATCH 严格匹配：规范化后歌名完全相等，歌手完全相等。
    排除现场版/改编版候选——它们 LRC 时间轴和录音室 MP3 差很远，匹配上了反而害人。
    """
    t, sn = norm(_strip_variant(title)), norm(_strip_variant(song))
    if not t or t != sn:
        return False
    # 现场版特征直接排除（歌名或歌手任一命中）
    if _LIVE_RE.search(str(song or "")) or _LIVE_RE.search(str(singer or "")):
        return False
    a, g = norm(artist), norm(singer)
    if not a:
        return True
    # 多歌手用 / & 、 分隔，逐个比对，全部规范化后完全相等
    parts = [norm(x) for x in re.split(r"[/&、,，]", g) if norm(x)]
    return a in parts


def parse_lrc(lrc):
    """LRC 文本 -> [(秒(float), 文本), ...] 升序，去重，过滤元信息。"""
    out = []
    for line in (lrc or "").splitlines():
        ts = TIME_RE.findall(line)
        if not ts:
            continue
        text = TIME_RE.sub("", line).strip()
        if not text:
            continue
        # 过滤元信息：词/曲/编曲/制作名单/片尾 staff roll。
        # 有的源 LRC 只有片尾制作人员（吉他/录音师/OP/SP…），一句唱词都没有，
        # 不过滤会被 quality() 误判成"正常歌词"而选它。
        if re.match(
            r"^(作词|作曲|编曲|演唱|制作|监制|策划|吉他|贝斯|鼓|二胡|和声|"
            r"录音|混音|母带|录音室|混音室|后期|OP\s*[:：]|SP\s*[:：]|"
            r"小号|萨克斯|吉他|贝斯|鼓|键盘|钢琴|小提琴|大提琴|弦乐|合成器|"
            r"制作人|出品|发行|版权|企划|宣传|统筹|和声编写|"
            r"词\s*[:：]|曲\s*[:：]|lyrics|music|by\s*[:：]|"
            r"[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*\s*[:：]|"
            # STAFF_FILTER_PATCH
            r".*(萨克斯|小号|吉他|贝斯|键盘|鼓|弦乐|钢琴|小提琴|大提琴|合成器)\s*[:：]|"
            r"\w+\s*[:：]\s*$|[A-Z]{2,}\s*[:：])",
            text, re.I):
            continue
        for mm, ss, frac in ts:
            sec = int(mm) * 60 + int(ss)
            if frac:
                sec += int(frac.ljust(2, "0")) / 100.0
            # LRC 头部的「歌名 - 歌手」标题行（通常在开头 5 秒内）
            if sec < 5 and re.search(r"\s[-－—]\s", text):
                continue
            out.append((sec, text))
    out.sort(key=lambda x: x[0])
    dedup = []
    for sec, text in out:
        if dedup and abs(dedup[-1][0] - sec) < 0.01:
            continue
        dedup.append((sec, text))
    return dedup


# ---------- 源1：网易云 ----------
def fetch_netease(title, artist):
    q = (title + (" " + artist if artist else "")).strip()
    url = "https://music.163.com/api/search/get?" + urllib.parse.urlencode(
        {"s": q, "type": 1, "limit": 5, "offset": 0})
    d = json.loads(_http(url))
    songs = (d.get("result") or {}).get("songs") or []
    def score(s):
        nm = s.get("name", "")
        return 0 if re.search(r"(live|现场|翻唱|dj|remix|伴奏|cover)", nm, re.I) else 1
    songs.sort(key=score, reverse=True)   # 优先录音室版
    for s in songs:
        singer = "/".join(a.get("name", "") for a in s.get("artists", []))
        if not name_match(title, artist, s.get("name", ""), singer):
            continue
        sid = s["id"]
        ly = json.loads(_http(
            "https://music.163.com/api/song/lyric?id=%d&lv=1&kv=1&tv=-1" % sid))
        lrc = ((ly.get("lrc") or {}).get("lyric") or "").strip()
        live_lrc = is_live_lrc(lrc)   # QUALITY_LIVE_PATCH
        lines = parse_lrc(lrc)
        if lines:
            return {"source": "netease", "live_lrc": live_lrc, "id": sid, "lines": lines,
                    "song": s.get("name", ""), "singer": singer}
    return None


# ---------- 源2：酷狗 ----------
def fetch_kugou(title, artist):
    q = (title + (" " + artist if artist else "")).strip()
    url = "https://songsearch.kugou.com/song_search_v2?" + urllib.parse.urlencode(
        {"keyword": q, "page": 1, "pagesize": 6})
    d = json.loads(_http(url, {"Referer": "https://www.kugou.com/"}))
    lists = ((d.get("data") or {}).get("lists") or [])
    lists.sort(key=lambda s: 0 if re.search(r"(live|现场|翻唱|dj|remix|伴奏|cover|网友改编)",
                                            str(s.get("SongName") or ""), re.I) else 1,
               reverse=True)
    for s in lists:
        singer = str(s.get("SingerName") or s.get("singer") or "")
        song = str(s.get("SongName") or s.get("songname") or "")
        if not name_match(title, artist, song, singer):
            continue
        h = s.get("FileHash")
        if not h:
            continue
        try:
            sr = json.loads(_http("https://lyrics.kugou.com/search?" + urllib.parse.urlencode(
                {"ver": 1, "man": 1, "hash": h}),
                {"Referer": "https://www.kugou.com/"}))
            cands = sr.get("candidates") or []
            for cd in cands:
                if not name_match(title, artist, cd.get("song", ""), cd.get("singer", "")):
                    continue
                dl = json.loads(_http("https://lyrics.kugou.com/download?" + urllib.parse.urlencode(
                    {"ver": 1, "client": "pc", "id": cd["id"],
                     "accesskey": cd["accesskey"], "fmt": "lrc", "charset": "utf8"}),
                    {"Referer": "https://www.kugou.com/"}))
                content = dl.get("content") or ""
                try:
                    lrc = base64.b64decode(content).decode("utf-8", "ignore")
                except Exception:
                    lrc = content
                live_lrc = is_live_lrc(lrc)   # QUALITY_LIVE_PATCH
                lines = parse_lrc(lrc)
                if lines:
                    return {"source": "kugou", "live_lrc": live_lrc, "id": cd["id"], "lines": lines,
                            "song": cd.get("song", ""), "singer": cd.get("singer", "")}
        except Exception:
            continue
    return None


# ---------- 源3：QQ音乐 ----------
def fetch_qq(title, artist):
    q = (title + (" " + artist if artist else "")).strip()
    url = "https://c.y.qq.com/soso/fcgi-bin/client_search_cp?" + urllib.parse.urlencode(
        {"w": q, "p": 1, "n": 6, "format": "json"})
    d = json.loads(_http(url, {"Referer": "https://y.qq.com/"}))
    songs = (((d.get("data") or {}).get("song") or {}).get("list") or [])
    songs.sort(key=lambda s: 0 if re.search(r"(live|现场|翻唱|dj|remix|伴奏|cover)",
                                            str(s.get("songname") or ""), re.I) else 1,
               reverse=True)
    for s in songs:
        singer = str(s.get("singer") or "")
        if isinstance(s.get("singer"), list):
            singer = "/".join(a.get("name", "") for a in s["singer"])
        if not name_match(title, artist, str(s.get("songname") or ""), singer):
            continue
        mid = s.get("songmid")
        if not mid:
            continue
        try:
            ly = json.loads(_http("https://c.y.qq.com/lyric/fcgi-bin/fcg_query_lyric_new.fcg?" +
                                  urllib.parse.urlencode({"songmid": mid, "format": "json"}),
                                  {"Referer": "https://y.qq.com/"}))
            content = ly.get("lyric") or ""
            try:
                lrc = base64.b64decode(content).decode("utf-8", "ignore")
            except Exception:
                lrc = content
            live_lrc = is_live_lrc(lrc)   # QUALITY_LIVE_PATCH
            lines = parse_lrc(lrc)
            if lines:
                return {"source": "qq", "live_lrc": live_lrc, "id": mid, "lines": lines,
                        "song": str(s.get("songname") or ""), "singer": singer}
        except Exception:
            continue
    return None


def _cache_path(title, artist):
    key = norm(title) + "_" + norm(artist)
    key = re.sub(r"[^\w\u4e00-\u9fff]+", "_", key)[:80]
    return os.path.join(CACHE_DIR, key + ".json")


# QUALITY_LIVE_PATCH: 平台偶尔把现场版 LRC 挂到录音室歌曲（同名串档），
# 时间轴与原版 MP3 差很远。检测原始 LRC 的乐队/现场特征，交 quality() 扣分。
def is_live_lrc(lrc):
    if not lrc:
        return False
    return bool(re.search(r"[@＠][\w\u4e00-\u9fff]*band|zband|乐队总监|音乐总监|现场录音|"
                          r"\blive\b|演唱会|观众掌声", str(lrc), re.I))


def quality(data):
    """歌词质量评分：句数越多、平均间隔越短越好。
    有的源只返回几句残句（如只有副歌），会到不了"句"的效果，必须换源。"""
    if not data:
        return -1
    lines = data.get("lines") or []
    n = len(lines)
    if n < 2:
        return 0
    span = lines[-1][0] - lines[0][0]
    avg_gap = span / (n - 1)
    # 句数权重为主；平均间隔 >15s 视为稀疏，大幅扣分
    score = min(n, 60) - (avg_gap - 12) * 1.5 if avg_gap > 12 else min(n, 60)
    if data.get("live_lrc"):   # QUALITY_LIVE_PATCH: 现场版与原版 MP3 时间轴对不上，重罚
        score -= 100
    return score


def fetch(title, artist=""):
    """试所有源，严格匹配 + 选歌词质量最好的（不早满足于残句）。"""
    best = None
    best_q = -1
    for fn in (fetch_netease, fetch_kugou, fetch_qq):
        try:
            data = fn(title, artist)
        except Exception as e:
            sys.stderr.write("fetch %s error: %s\n" % (fn.__name__, e))
            data = None
        q = quality(data)
        if q > best_q:
            best, best_q = data, q
        # 质量足够好（>=25句且间隔正常）就不用再试了
        if best_q >= 25:
            break
    return best


def get_lyrics(title, artist="", use_cache=True):
    """先查缓存，再联网。缓存存 None 结果避免无歌词歌反复联网。"""
    cp = _cache_path(title, artist)
    if use_cache and os.path.isfile(cp):
        try:
            with open(cp, encoding="utf-8") as f:
                return json.load(f) or None
        except Exception:
            pass
    data = fetch(title, artist)
    try:
        with open(cp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    except Exception:
        pass
    return data


def line_at(lines, sec, tail=8.0):
    """当前秒 -> 歌词文本。最后一句超 tail 秒返回空（尾奏清歌词）。"""
    if not lines:
        return ""
    cur, cur_t = "", 0.0
    for t, text in lines:
        if sec + 0.3 >= t:
            cur, cur_t = text, t
        else:
            break
    if cur and sec - cur_t > tail:
        return ""
    return cur


def parse_filename(name):
    """'爱情一阵风 - 林翠萍.mp3' -> ('爱情一阵风','林翠萍')"""
    base = os.path.splitext(os.path.basename(name))[0]
    base = re.sub(r"\s*\((Remastered|Live|DJ版|翻自.*?)\)\s*", "", base, flags=re.I)
    if " - " in base:
        a, b = base.split(" - ", 1)
        return a.strip(), b.strip()
    return base.strip(), ""


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法: python3 lyrics.py '歌名' ['歌手']")
        sys.exit(0)
    title, artist = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "")
    t0 = time.time()
    data = get_lyrics(title, artist, use_cache=False)
    if not data:
        print("没找到歌词(两源都没有严格匹配)")
        sys.exit(1)
    print("源=%s id=%s %s-%s %d句 耗时%.2fs" % (
        data["source"], data["id"], data["song"], data["singer"],
        len(data["lines"]), time.time() - t0))
    for sec, text in data["lines"][:6]:
        print("  %5.1fs  %s" % (sec, text))
