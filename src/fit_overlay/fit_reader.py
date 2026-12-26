"""FIT / GPX 运动数据解析与时间序列查询。

支持跑步 / 徒步 / 骑行（FIT 的 sport/sub_sport、GPX 的 <type> 自动识别；
没有类型信息时按平均速度保守推断），RunData 以「秒」为统一时间轴
（t=0 为第一条记录），对外提供线性插值查询：
位置 / 心率 / 速度 / 距离 / 海拔 / 步频(踏频) / 功率。
"""
from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import datetime, timezone
from statistics import median

# FIT 纪元: 1989-12-31 00:00:00 UTC 与 Unix 纪元之差（秒）
_FIT_EPOCH_DELTA = 631065600

#: 归一化后的运动类别（决定图层标签/单位/默认模板）
SPORT_RUNNING = "running"
SPORT_HIKING = "hiking"
SPORT_CYCLING = "cycling"
SPORT_IDS = (SPORT_RUNNING, SPORT_HIKING, SPORT_CYCLING)


@dataclass
class Sample:
    t: float
    lat: float | None = None
    lon: float | None = None
    hr: float | None = None          # bpm
    speed: float | None = None       # m/s
    cadence: float | None = None     # 跑步/徒步 spm；骑行 rpm
    dist: float | None = None        # m（累计）
    alt: float | None = None         # m
    power: float | None = None       # W

    def clone(self) -> "Sample":
        return Sample(**self.__dict__)


_ZERO = Sample(t=0.0, hr=0.0, speed=0.0, cadence=0.0, dist=0.0, alt=0.0,
               power=0.0)


# ------------------------------------------------------------------ 运动类别
# FIT sport / sub_sport 或 GPX <type> 里的关键字 → 归一化类别。
# 跑步类（含越野跑/操场跑/室内跑）→ running，步行/登山/徒步 → hiking，
# 各类骑行（公路/山地/砾石/室内/电助力…）→ cycling。
_CYCLING_KEYS = ("cycl", "bik", "ebike", "e-bike", "mtb", "bmx", "velomobile")
_HIKING_KEYS = ("hik", "walk", "mountaineer", "snowshoe", "trek", "登山",
                "徒步", "步行")
_RUNNING_KEYS = ("run", "jog", "treadmill", "越野跑", "跑步")


def sport_from_text(*values) -> str | None:
    """把 FIT/GPX 的 sport、sub_sport、type 文本归一到 running/hiking/cycling。"""
    text = " ".join(str(v).strip().lower() for v in values if v)
    if not text:
        return None
    # 骑行关键字优先（track_cycling 含 track、trail_running 含 run，
    # 都不会互相误判），其次徒步，最后跑步。
    if any(k in text for k in _CYCLING_KEYS):
        return SPORT_CYCLING
    if any(k in text for k in _HIKING_KEYS):
        return SPORT_HIKING
    if any(k in text for k in _RUNNING_KEYS):
        return SPORT_RUNNING
    return None


def infer_sport(samples: list[Sample]) -> str:
    """无类型信息时按移动平均速度保守推断（常见运动速度区间）。

    骑行通常 > 18.7 km/h，跑步 5.6~16 km/h，徒步/步行 < 5.6 km/h。
    有 FIT sport / GPX type 元数据时不会走到这里。
    """
    sp = [s.speed for s in samples
          if s.speed is not None and s.speed > 0.15]
    if not sp:
        return SPORT_RUNNING
    avg = sum(sp) / len(sp)
    if avg > 5.2:
        return SPORT_CYCLING
    if avg < 1.55:
        return SPORT_HIKING
    return SPORT_RUNNING


def normalize_cadence(samples: list[Sample], sport: str) -> None:
    """把跑步/徒步的步频统一成 spm（双脚合计）。

    FIT 与 Garmin GPX 对跑步/徒步记录的 cadence 是「单侧周期/分钟」，
    真实步频要 ×2（骑行踏频是 rpm，保持原值）。部分品牌直接写 spm；
    用「按当前 cadence 算出的步幅是否大得离谱」来判别，避免二次翻倍：
    跑步步幅 > 1.8m / 徒步 > 1.15m 基本只能是单侧口径。
    """
    if sport == SPORT_CYCLING:
        return
    moving = [(s.speed, s.cadence) for s in samples
              if s.speed and s.speed > 0.2 and s.cadence and s.cadence > 0]
    if not moving:
        return
    med_cad = median([c for _, c in moving])
    med_spd = median([v for v, _ in moving])
    if med_cad <= 0:
        return
    stride = med_spd * 60.0 / med_cad
    limit = 1.8 if sport == SPORT_RUNNING else 1.15
    if stride > limit:
        for s in samples:
            if s.cadence is not None:
                s.cadence *= 2.0


@dataclass
class Lap:
    """FIT 中的一圈/一组（间歇跑时就是「单组」）。

    start_t/end_t 是相对第一条 record 的秒；timer/elapsed 是 lap 消息记录的
    秒数；dist 是 FIT 给这一组记的距离(m)（操场跑是 400/200 这种整值）。
    """
    index: int = 0
    start_t: float = 0.0      # 相对 FIT 起点的秒
    end_t: float = 0.0
    start_dist: float = 0.0   # 该圈起点累计距离(m，record.distance)
    dist: float = 0.0         # 该圈 FIT 记录距离(m)（lap.total_distance）
    timer: float = 0.0        # 该圈计时时长(s)（total_timer_time）
    elapsed: float = 0.0      # 该圈墙钟时长(s)（total_elapsed_time，含暂停）

    @property
    def duration(self) -> float:
        return max(0.0, self.end_t - self.start_t)


@dataclass
class RunData:
    samples: list[Sample] = field(default_factory=list)
    start_time: datetime | None = None   # UTC
    source: str = ""
    sport: str = SPORT_RUNNING           # running / hiking / cycling
    sub_sport: str = ""                  # 原始 sub_sport（如 road_biking）
    sport_source: str = "default"        # meta（文件标注）/ inferred（速度推断）
    laps: list[Lap] = field(default_factory=list)

    # ------------------------------------------------------------ 内部索引
    def __post_init__(self):
        self._ts = [s.t for s in self.samples]
        self._compute_summary()

    def _compute_summary(self):
        ss = [s for s in self.samples if s.speed is not None]
        hrs = [s.hr for s in self.samples if s.hr is not None]
        pws = [s.power for s in self.samples if s.power is not None]
        self.total_time = self.samples[-1].t if self.samples else 0.0
        self.total_distance = max((s.dist or 0.0) for s in self.samples) if self.samples else 0.0
        self.avg_speed = (sum(s.speed for s in ss) / len(ss)) if ss else 0.0
        self.max_speed = max((s.speed for s in ss), default=0.0)
        self.avg_hr = (sum(hrs) / len(hrs)) if hrs else 0.0
        self.max_hr = max(hrs) if hrs else 0.0
        self.avg_pace = (1000.0 / self.avg_speed) if self.avg_speed > 0.1 else 0.0
        self.avg_speed_kmh = self.avg_speed * 3.6
        self.has_power = bool(pws)
        self.avg_power = (sum(pws) / len(pws)) if pws else 0.0
        self.max_power = max(pws) if pws else 0.0
        gps = [s for s in self.samples if s.lat is not None and s.lon is not None]
        if gps:
            lats = [s.lat for s in gps]
            lons = [s.lon for s in gps]
            self.bounds = (min(lats), max(lats), min(lons), max(lons))
        else:
            self.bounds = None

    # ------------------------------------------------------------ 查询
    def sample_at(self, t: float) -> Sample:
        """t 为相对 FIT 起点的秒数；超出范围时钳制到首/末样本。"""
        if not self.samples:
            return Sample(t=t)
        if t <= self._ts[0]:
            s = self.samples[0].clone()
            s.t = t
            return s
        if t >= self._ts[-1]:
            s = self.samples[-1].clone()
            s.t = t
            return s
        i = bisect_right(self._ts, t) - 1
        a, b = self.samples[i], self.samples[i + 1]
        span = (b.t - a.t) or 1e-9
        f = (t - a.t) / span

        def mix(x, y):
            if x is None and y is None:
                return None
            if x is None:
                return y
            if y is None:
                return x
            return x + (y - x) * f

        return Sample(
            t=t,
            lat=mix(a.lat, b.lat), lon=mix(a.lon, b.lon),
            hr=mix(a.hr, b.hr), speed=mix(a.speed, b.speed),
            cadence=mix(a.cadence, b.cadence), dist=mix(a.dist, b.dist),
            alt=mix(a.alt, b.alt), power=mix(a.power, b.power),
        )

    def speed_at(self, t: float) -> float:
        return self.sample_at(t).speed or 0.0

    def hr_at(self, t: float) -> float:
        return self.sample_at(t).hr or 0.0

    def dist_at(self, t: float) -> float:
        return self.sample_at(t).dist or 0.0

    def km_points(self) -> list[tuple[float, float, float]]:
        """每整公里处的 (t, lat, lon)，用于地图公里刻度。"""
        pts: list[tuple[float, float, float]] = []
        if not self.samples or not self.total_distance:
            return pts
        next_km = 1000.0
        for i in range(1, len(self.samples)):
            a, b = self.samples[i - 1], self.samples[i]
            if a.dist is None or b.dist is None:
                continue
            while next_km <= b.dist and b.dist > a.dist:
                f = (next_km - a.dist) / (b.dist - a.dist)
                t = a.t + (b.t - a.t) * f
                lat = lon = None
                if a.lat is not None and b.lat is not None:
                    lat = a.lat + (b.lat - a.lat) * f
                    lon = a.lon + (b.lon - a.lon) * f
                pts.append((t, lat, lon))
                next_km += 1000.0
            if next_km > self.total_distance:
                break
        return pts

    def lap_at(self, t: float) -> Lap:
        """返回 t 时刻所属圈（无圈信息时返回覆盖全程的单一圈）。"""
        if not self.laps:
            return Lap(0, 0.0, self.total_time, 0.0)
        prev = self.laps[0]
        for lp in self.laps:
            if t < lp.start_t:
                return prev          # 两圈之间的记录间隙（取整误差）仍算上一组
            if t < lp.end_t:
                return lp
            prev = lp
        return self.laps[-1]

    def lap_distance(self, t: float) -> float:
        """当前圈内已跑距离（m）。

        FIT lap 带 total_distance（尤其操场跑，每圈 400/200m 的整值）时，
        按组内 record 距离的进度映射到该组的 FIT 距离——结束时正好是该组
        距离；没有 lap 距离时退回累计记录距离的差值。
        """
        lp = self.lap_at(t)
        cur = max(0.0, self.dist_at(t) - self.dist_at(lp.start_t))
        if lp.dist and lp.dist > 0:
            # 该组按 FIT 计时真正结束的时刻（end_t 可能为对齐下一圈起点多出
            # 零点几秒，不能拿它当距离分母，否则组末只到 39x m 不满 400）
            end_rec = lp.start_t + (lp.elapsed or lp.timer or 0.0)
            if end_rec <= lp.start_t or end_rec > lp.end_t + 1e-6:
                end_rec = lp.end_t
            span = self.dist_at(end_rec) - self.dist_at(lp.start_t)
            if span > 1.0:
                return min(lp.dist, lp.dist * cur / span)
            dur = lp.end_t - lp.start_t
            if dur > 0:
                return min(lp.dist, lp.dist * max(0.0, (t - lp.start_t) / dur))
            return lp.dist
        return cur

    def ascent_at(self, t: float) -> float:
        """累计爬升（m）。首次调用时按样本预算。"""
        if getattr(self, "_ascent", None) is None:
            cum, prev, last = [], 0.0, None
            for s in self.samples:
                a = s.alt
                if a is None:
                    a = last
                if a is not None and last is not None:
                    d = a - last
                    if d > 0.05:          # 忽略抖动噪声
                        prev += d
                if a is not None:
                    last = a
                cum.append(prev)
            self._ascent = cum
        arr = self._ascent
        if not arr:
            return 0.0
        if t <= 0:
            return arr[0]
        if t >= self._ts[-1]:
            return arr[-1]
        i = bisect_right(self._ts, t) - 1
        return arr[min(i, len(arr) - 1)]

    # ------------------------------------------------------------ 格式化
    @staticmethod
    def fmt_time(sec: float) -> str:
        sec = int(max(0, sec))
        h, rem = divmod(sec, 3600)
        m, s = divmod(rem, 60)
        return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"

    @staticmethod
    def fmt_pace(speed_mps: float) -> str:
        if not speed_mps or speed_mps < 0.15:
            return "--'--\""
        p = 1000.0 / speed_mps  # 秒/公里
        return f"{int(p // 60)}'{int(p % 60):02d}\""

    @staticmethod
    def fmt_dist(m: float) -> str:
        return f"{(m or 0.0) / 1000.0:.2f}"


# ------------------------------------------------------------------ FIT
def _semicircles_to_deg(v: float) -> float:
    return v * (180.0 / 2 ** 31)


def _fix_latlon(v: float) -> float:
    """fitparse 部分版本已转度数，未转时是 semicircles；按量级判断。"""
    if v is None:
        return None
    return v if abs(v) <= 180.0 else _semicircles_to_deg(v)


def read_fit(path: str) -> RunData:
    import fitparse

    fit = fitparse.FitFile(str(path))
    samples: list[Sample] = []
    start_dt: datetime | None = None
    first_ts: float | None = None

    for msg in fit.get_messages("record"):
        ts = msg.get_value("timestamp")
        if ts is None:
            continue
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        t = ts.timestamp() - _FIT_EPOCH_DELTA
        if first_ts is None:
            first_ts = t
            start_dt = ts
        rel = t - first_ts

        lat = msg.get_value("position_lat")
        lon = msg.get_value("position_long")
        lat = _fix_latlon(lat)
        lon = _fix_latlon(lon)

        speed = msg.get_value("enhanced_speed")
        if speed is None:
            speed = msg.get_value("speed")
        hr = msg.get_value("heart_rate")
        cad = msg.get_value("cadence")
        if cad is None:
            cad = msg.get_value("running_cadence")
        pwr = msg.get_value("power")
        dist = msg.get_value("distance")
        # 较新的 Garmin 表只写 enhanced_altitude（精度更高），老的 altitude
        # 字段可能缺失或恒为 0；优先取前者，否则海拔剖面会变成一条平线。
        alt = msg.get_value("enhanced_altitude")
        if alt is None:
            alt = msg.get_value("altitude")
        if alt is not None:
            alt = float(alt)

        samples.append(Sample(
            t=rel,
            lat=lat, lon=lon,
            hr=float(hr) if hr is not None else None,
            speed=float(speed) if speed is not None else None,
            cadence=float(cad) if cad is not None else None,
            dist=float(dist) if dist is not None else None,
            alt=alt,
            power=float(pwr) if pwr is not None else None,
        ))

    # file_id 里的创建时间兜底
    if start_dt is None:
        for msg in fit.get_messages("file_id"):
            tc = msg.get_value("time_created")
            if tc is not None:
                if tc.tzinfo is None:
                    tc = tc.replace(tzinfo=timezone.utc)
                start_dt = tc
            break

    if not samples:
        raise ValueError(f"FIT 文件中没有 record 数据: {path}")
    samples.sort(key=lambda s: s.t)

    # 运动类型：sport 消息 → session → lap（消息里的 sport/sub_sport 枚举名）。
    # 例：running/track 跑步、hiking 徒步、cycling/road_biking/mountain_biking 骑行。
    raw_sport = raw_sub = ""
    for mname in ("sport", "session", "lap"):
        try:
            msgs = list(fit.get_messages(mname))
        except Exception:
            msgs = []
        for msg in msgs:
            sp = msg.get_value("sport")
            ss = msg.get_value("sub_sport")
            if sp or ss:
                raw_sport = str(sp or "")
                raw_sub = str(ss or "")
                break
        if raw_sport or raw_sub:
            break
    sport = sport_from_text(raw_sport, raw_sub)
    sport_source = "meta" if sport else "inferred"
    if sport is None:
        sport = infer_sport(samples)
    normalize_cadence(samples, sport)

    # 圈/组信息（间歇跑 / 操场跑的「单组」）
    # 注意：Garmin 操场跑步（sub_sport=track）的 lap.timestamp 全部等于活动
    # 开始时刻（不是每圈结束时间）。旧代码拿 timestamp 当 end_t，会得到
    # end <= start → 所有圈被丢掉 → 0 组。现在按 message_index 排序，
    # 起点用 start_time，圈长用 total_elapsed_time（缺省 total_timer_time），
    # timestamp 只在两者都没有时兜底。两种模式的 FIT 都走同一套逻辑。
    total_t = samples[-1].t
    laps: list[Lap] = []
    raw: list[dict] = []

    def _rel(v):
        if not isinstance(v, datetime):
            return None
        if v.tzinfo is None:
            v = v.replace(tzinfo=timezone.utc)
        return v.timestamp() - _FIT_EPOCH_DELTA - first_ts

    try:
        lap_msgs = list(fit.get_messages("lap"))
    except Exception:
        lap_msgs = []
    for pos, msg in enumerate(lap_msgs):
        try:
            raw.append({
                "pos": pos,
                "mi": msg.get_value("message_index"),
                "st": _rel(msg.get_value("start_time")),
                "ts": _rel(msg.get_value("timestamp")),
                "tmr": float(msg.get_value("total_timer_time") or 0.0),
                "elp": float(msg.get_value("total_elapsed_time") or 0.0),
                "dist": float(msg.get_value("total_distance") or 0.0),
            })
        except Exception:
            continue
    if raw:
        # 按 FIT 的 message_index 排序（没有 index 时保持消息顺序）
        if all(r["mi"] is not None for r in raw):
            raw.sort(key=lambda r: (int(r["mi"]), r["pos"]))
        # 缺 start_time 的圈：从上一圈的结束时间顺延
        for i, r in enumerate(raw):
            if r["st"] is None:
                prev_end = None
                if i > 0 and raw[i - 1]["st"] is not None:
                    rp = raw[i - 1]
                    prev_end = rp["st"] + (rp["elp"] or rp["tmr"])
                r["st"] = prev_end if prev_end is not None else 0.0
        for i, r in enumerate(raw):
            s = max(0.0, float(r["st"]))
            e: float | None = None
            if r["elp"] > 0:
                e = s + r["elp"]
            elif r["tmr"] > 0:
                e = s + r["tmr"]
            elif r["ts"] is not None and r["ts"] > s:
                e = float(r["ts"])
            if (e is None or e <= s) and i + 1 < len(raw) and raw[i + 1]["st"] is not None:
                nxt = float(raw[i + 1]["st"])
                if nxt > s:
                    e = nxt                 # 没时长字段时用下一圈起点
            if e is None or e <= s:
                continue
            # 时钟按秒取整，圈与圈常差 <1s；把尾端贴齐下一圈起点，组连续
            if i + 1 < len(raw) and raw[i + 1]["st"] is not None:
                nxt = float(raw[i + 1]["st"])
                if 0.0 < nxt - e <= 1.5:
                    e = nxt
            if e > total_t + 1.5:           # 异常超长（损坏圈）裁到记录末尾
                e = max(s + 0.1, total_t)
            d0 = samples[min(range(len(samples)),
                             key=lambda k: abs(samples[k].t - s))].dist or 0.0
            laps.append(Lap(index=len(laps), start_t=s, end_t=e,
                            start_dist=d0,
                            dist=max(0.0, r["dist"]),
                            timer=max(0.0, r["tmr"]),
                            elapsed=max(0.0, r["elp"])))

    return RunData(samples=samples, start_time=start_dt, source=str(path),
                   sport=sport, sub_sport=raw_sub, sport_source=sport_source,
                   laps=laps)


# ------------------------------------------------------------------ GPX
def _gpx_point_extras(point) -> dict:
    """GPX 轨迹点扩展字段：心率 / 步频(踏频) / 功率 / 速度（含嵌套的
    Garmin TrackPointExtension 等命名空间）。"""
    out: dict[str, float] = {}
    for ext in (point.extensions or []):
        for node in ext.iter():
            tag = str(getattr(node, "tag", "") or "").rsplit("}", 1)[-1]
            tag = tag.rsplit(":", 1)[-1].lower()
            txt = (getattr(node, "text", None) or "").strip()
            if not txt:
                continue
            try:
                val = float(txt)
            except ValueError:
                continue
            if tag in ("hr", "heartrate", "heart_rate"):
                out.setdefault("hr", val)
            elif tag in ("cad", "cadence"):
                out.setdefault("cadence", val)
            elif tag in ("power", "watts"):
                out.setdefault("power", val)
            elif tag == "speed":
                out.setdefault("speed", val)
    return out


def read_gpx(path: str) -> RunData:
    import gpxpy

    with open(str(path), "r", encoding="utf-8") as f:
        gpx = gpxpy.parse(f)

    samples: list[Sample] = []
    first_ts: float | None = None
    start_dt: datetime | None = None
    prev: Sample | None = None
    cum = 0.0
    raw_type = ""
    for track in gpx.tracks:
        if not raw_type and getattr(track, "type", None):
            raw_type = str(track.type)
        for seg in track.segments:
            for p in seg.points:
                if p.time is None:
                    continue
                ts = p.time
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                t = ts.timestamp()
                if first_ts is None:
                    first_ts = t
                    start_dt = ts
                rel = t - first_ts

                ex = _gpx_point_extras(p)
                speed = None
                if prev is not None and prev.lat is not None:
                    d = _haversine(prev.lat, prev.lon, p.latitude, p.longitude)
                    dt = rel - prev.t
                    if dt > 0:
                        speed = d / dt
                        cum += d
                if speed is None and "speed" in ex:
                    speed = ex["speed"]

                s = Sample(t=rel, lat=p.latitude, lon=p.longitude,
                           hr=ex.get("hr"), speed=speed,
                           cadence=ex.get("cadence"), dist=cum,
                           alt=p.elevation, power=ex.get("power"))
                samples.append(s)
                prev = s

    if not samples:
        raise ValueError(f"GPX 文件中没有带时间戳的轨迹点: {path}")
    sport = sport_from_text(raw_type)
    sport_source = "meta" if sport else "inferred"
    if sport is None:
        sport = infer_sport(samples)
    normalize_cadence(samples, sport)
    return RunData(samples=samples, start_time=start_dt, source=str(path),
                   sport=sport, sub_sport=raw_type, sport_source=sport_source)


def _haversine(lat1, lon1, lat2, lon2) -> float:
    R = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def read_run(path: str) -> RunData:
    """按扩展名自动选择 FIT / GPX 解析器。"""
    p = str(path).lower()
    if p.endswith(".fit"):
        return read_fit(path)
    if p.endswith(".gpx"):
        return read_gpx(path)
    raise ValueError(f"不支持的数据格式（仅支持 .fit / .gpx）: {path}")
