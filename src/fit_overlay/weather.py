"""真实事件日期 + 当时当地天气。

数据来源（按可信度排序）：
  1. 事件时刻：FIT/GPX 的 start_time（Garmin 由 GPS 授时，最准），
     视频 creation_time 只作交叉校验 / 兜底。二者相差过大时会写进
     time_note，供 GUI 任务表提示「配对或时钟可能有问题」。
  2. 天气：Open-Meteo 历史天气（archive-api，免费、无需 key、无需第三方
     HTTP 库，用标准库 urllib）。按 FIT 起点 GPS + 事件当天查询整天的
     逐小时数据，渲染器按帧对应的小时取用，跨小时长跑也会跟着变。
  3. 离线：磁盘缓存 → 手动覆盖 → 只显示日期（不编造天气）。

所有网络请求只在 pipeline / GUI 显式调用 resolve_event() 时发生一次；
结果以纯 dict 注入 layout["event"]，随后随 layout 序列化进多进程渲染，
渲染子进程绝不联网。
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

WMO = {
    0: ("晴", "sun"), 1: ("晴间多云", "partly"), 2: ("多云", "partly"),
    3: ("阴", "cloud"), 45: ("有雾", "fog"), 48: ("雾凇", "fog"),
    51: ("小毛毛雨", "drizzle"), 53: ("毛毛雨", "drizzle"),
    55: ("大毛毛雨", "drizzle"), 56: ("冻毛毛雨", "drizzle"),
    57: ("冻毛毛雨", "drizzle"),
    61: ("小雨", "rain"), 63: ("中雨", "rain"), 65: ("大雨", "rain"),
    66: ("冻雨", "rain"), 67: ("冻雨", "rain"),
    71: ("小雪", "snow"), 73: ("中雪", "snow"), 75: ("大雪", "snow"),
    77: ("米雪", "snow"),
    80: ("阵雨", "shower"), 81: ("强阵雨", "shower"), 82: ("暴雨", "shower"),
    85: ("阵雪", "snow"), 86: ("强阵雪", "snow"),
    95: ("雷阵雨", "thunder"), 96: ("雷暴伴冰雹", "thunder"),
    99: ("强雷暴伴冰雹", "thunder"),
}

#: 手动覆盖时也允许直接选的天气图标 / 文字
ICON_CHOICES = [
    ("自动（按天气码）", ""), ("晴", "sun"), ("晴间多云", "partly"),
    ("多云", "cloud"), ("阴", "cloud"), ("雾", "fog"),
    ("小雨", "rain"), ("中雨", "rain"), ("大雨", "rain"),
    ("阵雨", "shower"), ("雷阵雨", "thunder"), ("雪", "snow"),
]

DEFAULT_WEATHER = {
    "auto": True,               # 自动查 Open-Meteo
    "timeout": 8.0,
    "time_source": "fit",       # fit（GPS 授时优先） / video / auto
    "manual": {                 # 手动覆盖：填了哪个就用哪个，其余仍用查询结果
        "desc": "", "icon": "", "temp": "", "apparent": "",
        "wind": "", "humidity": "", "place": "",
    },
}

CACHE_VERSION = 1
_API = "https://archive-api.open-meteo.com/v1/archive"
_FIELDS = ("temperature_2m", "apparent_temperature", "relative_humidity_2m",
           "weather_code", "wind_speed_10m", "precipitation")


def wmo_desc(code) -> tuple[str, str]:
    """WMO 天气码 → (中文描述, 图标名)。"""
    try:
        return WMO.get(int(code), ("未知", "cloud"))
    except (TypeError, ValueError):
        return ("未知", "cloud")


def _aware_utc(dt):
    """任意 datetime → UTC aware；naive 一律按 UTC 解释（FIT/MP4 都是 UTC）。"""
    if dt is None:
        return None
    try:
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (ValueError, OSError, TypeError):
        return None


def _as_local(dt):
    """UTC → 本机时区（中国用户即 UTC+8），失败则原样返回。"""
    try:
        return dt.astimezone()
    except (ValueError, OSError, TypeError):
        return dt


def event_moments(run, video_time, offset: float = 0.0):
    """返回 (事件时刻 UTC, 视频起点 UTC, 来源, 两者差秒 / None)。

    事件时刻取 FIT 起点（跑步真正开始的 GPS 时刻）；视频起点由
    offset = FIT起点 − 视频拍摄起点 直接得出（= creation_time），
    供逐帧墙钟（run_time = video_time − offset）核对使用。
    """
    fit_dt = _aware_utc(getattr(run, "start_time", None)) if run is not None else None
    vid_dt = _aware_utc(video_time)
    diff = None
    if fit_dt is not None and vid_dt is not None:
        # 由 FIT 推出的视频起点与 MP4 元数据时刻的差
        diff = (fit_dt - timedelta(seconds=float(offset or 0.0)) - vid_dt).total_seconds()
    if fit_dt is not None:
        return fit_dt, fit_dt - timedelta(seconds=float(offset or 0.0)), "fit", diff
    if vid_dt is not None:
        return vid_dt, vid_dt, "video", diff
    return None, None, "none", diff


def _start_position(run):
    """FIT 起点 GPS：取前若干条里第一个有效坐标。"""
    if run is None:
        return None
    for s in list(getattr(run, "samples", []) or [])[:200]:
        lat, lon = getattr(s, "lat", None), getattr(s, "lon", None)
        if lat is None or lon is None:
            continue
        if -90 <= float(lat) <= 90 and -180 <= float(lon) <= 180 \
                and (abs(float(lat)) + abs(float(lon))) > 0.01:
            return float(lat), float(lon)
    return None


def _cache_dir(project) -> Path:
    root = Path(project) if project else Path(__file__).resolve().parents[2]
    return root / ".cache" / "weather"


def _cache_path(project, lat: float, lon: float, day: str) -> Path:
    key = f"{lat:.2f}_{lon:.2f}_{day}".replace("-", "m").replace(".", "p")
    return _cache_dir(project) / f"{key}.json"


def _fetch_hourly(lat: float, lon: float, day: str, timeout: float) -> dict:
    q = urllib.parse.urlencode({
        "latitude": f"{lat:.4f}", "longitude": f"{lon:.4f}",
        "start_date": day, "end_date": day,
        "hourly": ",".join(_FIELDS),
        "timezone": "UTC",          # 用 UTC 小时，渲染时把帧时间转 UTC 再对齐
    })
    req = urllib.request.Request(
        f"{_API}?{q}", headers={"User-Agent": "fit-overlay/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    h = data.get("hourly") or {}
    if not h.get("time"):
        raise RuntimeError("天气接口没有返回逐小时数据")
    return {k: h.get(k, []) for k in ("time",) + _FIELDS}


def load_hourly(project, lat: float, lon: float, day: str,
                allow_network: bool = True, timeout: float = 8.0,
                force: bool = False) -> tuple[dict | None, str]:
    """整天逐小时天气。返回 (hourly, 来源: network / cache / none)。"""
    p = _cache_path(project, lat, lon, day)
    if not force and p.exists():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if d.get("v") == CACHE_VERSION and d.get("hourly", {}).get("time"):
                return d["hourly"], "cache"
        except (OSError, ValueError):
            pass
    if not allow_network:
        return None, "none"
    try:
        hourly = _fetch_hourly(lat, lon, day, timeout)
    except Exception:
        return None, "none"
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"v": CACHE_VERSION, "hourly": hourly},
                                ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return hourly, "network"


def hourly_at(hourly: dict | None, dt_utc: datetime | None):
    """按 UTC 时刻从整天数据里取一组值（无数据返回空 dict）。"""
    if not hourly or dt_utc is None:
        return {}
    utc = _aware_utc(dt_utc)
    stamp = utc.strftime("%Y-%m-%dT%H:00")
    times = hourly.get("time") or []
    try:
        i = times.index(stamp)
    except ValueError:
        # 跨日长跑时可能落到另一天：取最接近的一条
        if not times:
            return {}
        try:
            i = min(range(len(times)),
                    key=lambda j: abs((datetime.strptime(times[j], "%Y-%m-%dT%H:%M")
                                       .replace(tzinfo=timezone.utc) - utc)
                                      .total_seconds()))
        except (ValueError, TypeError):
            return {}
    out = {}
    for k in _FIELDS:
        v = (hourly.get(k) or [])
        if i < len(v) and v[i] is not None:
            out[k] = v[i]
    return out


def apply_manual(values: dict, manual: dict) -> dict:
    """手动覆盖：非空字段优先；temp/wind/humidity 允许字符串数字。"""
    out = dict(values)
    m = manual or {}
    for key, src in (("desc", "desc"), ("icon", "icon"), ("place", "place")):
        v = str(m.get(src) or "").strip()
        if v:
            out[key] = v
    for key, src, cast in (("temp", "temp", float), ("apparent", "apparent", float),
                           ("wind", "wind", float), ("humidity", "humidity", float)):
        v = str(m.get(src) or "").strip()
        if v:
            try:
                out[key] = cast(v)
            except ValueError:
                pass
    return out


def resolve_event(project, layout: dict, run=None, video_time=None,
                  offset: float = 0.0, allow_network: bool = True,
                  force: bool = False, log=None) -> dict:
    """解析一次真实事件信息，返回可直接写进 layout["event"] 的纯 dict。

    不抛异常：任何一步失败都降级为「只有日期、没有天气」，保证渲染不中断。
    """
    cfg = {**DEFAULT_WEATHER, **(layout.get("weather") or {})}
    cfg["manual"] = {**DEFAULT_WEATHER["manual"], **(cfg.get("manual") or {})}
    event_dt, video_start_dt, src, diff = event_moments(run, video_time, offset)
    pref = str(cfg.get("time_source") or "fit")
    if pref == "video" and video_time is not None:
        v = _aware_utc(video_time)
        if v is not None:
            event_dt, video_start_dt, src = v, v, "video"

    ev: dict = {
        "ok": event_dt is not None,
        "event_time": event_dt.isoformat() if event_dt else "",
        "event_local": _as_local(event_dt).isoformat() if event_dt else "",
        "video_start": video_start_dt.isoformat() if video_start_dt else "",
        "video_meta": _aware_utc(video_time).isoformat() if _aware_utc(video_time) else "",
        "time_source": src,
        "time_diff": diff,
        "time_note": "",
        "lat": None, "lon": None,
        "provider": "none",
        "place": str(cfg["manual"].get("place") or "").strip(),
        "hourly": {},
        "error": "",
    }
    if diff is not None:
        if abs(diff) > 3600:
            ev["time_note"] = (f"视频时刻与 FIT 相差 {diff / 3600:+.1f}h，"
                               "请检查配对 / 相机时钟")
        elif abs(diff) > 600:
            ev["time_note"] = f"视频时刻与 FIT 相差 {diff:+.0f}s（相机时钟偏差）"
    def _report():
        """所有返回路径统一打一行摘要（手动覆盖/离线早返回时也要打）。"""
        if not log:
            return
        if event_dt is None:
            log(f"[事件] 无法确定真实事件日期：{ev['error']}")
            return
        cur = apply_manual(hourly_at(ev.get("hourly"), event_dt), cfg["manual"])
        code = cur.get("weather_code")
        desc = cur.get("desc") or (
            wmo_desc(code)[0] if code is not None else "")
        temp = cur.get("temp")
        if temp is None:
            temp = cur.get("temperature_2m")
        when = _as_local(event_dt).strftime("%Y-%m-%d %H:%M")
        if desc or temp is not None:
            log(f"[事件] {when} · {desc}"
                + (f" {float(temp):.0f}°C" if temp is not None else "")
                + f"（时刻来自 {'FIT GPS' if src == 'fit' else '视频'}，"
                  f"天气来自 {ev['provider']}）")
        else:
            log(f"[事件] {when} · 天气不可用：{ev['error'] or '未查询'}")

    if event_dt is None:
        ev["error"] = "没有可用的事件时刻（FIT 与视频都缺时间信息）"
        _report()
        return ev

    pos = _start_position(run)
    if pos:
        ev["lat"], ev["lon"] = pos
    manual = cfg["manual"]
    # 手动覆盖已足够完整时无需联网
    has_manual = any(str(manual.get(k) or "").strip()
                     for k in ("desc", "temp", "wind", "humidity"))
    if has_manual and not cfg.get("auto", True):
        ev["provider"] = "manual"
        _report()
        return ev
    if not cfg.get("auto", True) or pos is None:
        if has_manual:
            ev["provider"] = "manual"
        elif pos is None:
            ev["error"] = "数据里没有 GPS 起点，无法自动查天气（可在设置页手填）"
        _report()
        return ev

    day = event_dt.strftime("%Y-%m-%d")
    hourly, how = load_hourly(project, pos[0], pos[1], day,
                              allow_network=allow_network,
                              timeout=float(cfg.get("timeout", 8.0)),
                              force=force)
    if hourly:
        ev["hourly"] = hourly
        ev["provider"] = how if not has_manual else "manual+api"
    elif has_manual:
        ev["provider"] = "manual"
    else:
        ev["error"] = "天气查询失败（离线或接口不可用），可在设置页手填"
    _report()
    return ev


def event_values(event: dict, dt_utc: datetime | None, manual: dict | None = None) -> dict:
    """渲染器用：取某一帧（UTC 墙钟）对应的天气数值，应用手动覆盖。

    返回字段：desc / icon / temp / apparent / wind / humidity / precip / code。
    """
    ev = event or {}
    cur = hourly_at(ev.get("hourly"), dt_utc)
    code = cur.get("weather_code")
    desc, icon = wmo_desc(code) if cur else ("", "cloud")
    out = {
        "desc": desc, "icon": icon, "code": code,
        "temp": cur.get("temperature_2m"),
        "apparent": cur.get("apparent_temperature"),
        "wind": cur.get("wind_speed_10m"),
        "humidity": cur.get("relative_humidity_2m"),
        "precip": cur.get("precipitation"),
    }
    out = apply_manual(out, manual or {})
    if out.get("desc") and not out.get("icon"):
        out["icon"] = wmo_desc(code)[1] if code is not None else "cloud"
    return out


def clear_cache(project) -> int:
    """清空天气缓存，返回删除文件数。"""
    d = _cache_dir(project)
    n = 0
    if not d.exists():
        return 0
    for p in d.glob("*.json"):
        try:
            p.unlink()
            n += 1
        except OSError:
            pass
    return n


def describe(event: dict, manual: dict | None = None) -> str:
    """给 GUI 用的一行摘要。"""
    ev = event or {}
    if not ev.get("ok"):
        return "未解析到真实事件日期（需要 FIT 或带 creation_time 的视频）"
    dt = None
    try:
        dt = _as_local(datetime.fromisoformat(ev["event_local"]))
        when = dt.strftime("%Y-%m-%d %H:%M")
    except (ValueError, KeyError, TypeError):
        when = str(ev.get("event_local") or "")
    wd = "一二三四五六日"[dt.weekday()] if dt is not None else ""
    v = event_values(ev, _aware_utc(datetime.fromisoformat(ev["event_time"]))
                     if ev.get("event_time") else None, manual)
    bits = []
    if v.get("desc"):
        bits.append(v["desc"])
    if v.get("temp") is not None:
        bits.append(f"{v['temp']:.0f}°C")
    if v.get("wind") is not None:
        bits.append(f"风 {v['wind']:.0f}km/h")
    return (f"{when} 周{wd} · " + (" ".join(bits) if bits else "天气不可用")
            + f" · 时刻={'FIT GPS' if ev.get('time_source') == 'fit' else '视频'}"
            + (f" · {ev['provider']}" if ev.get("provider") != "none" else ""))
