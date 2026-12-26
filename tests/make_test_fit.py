# -*- coding: utf-8 -*-
"""生成合成测试数据：一段 45 分钟 / 10.4km 的跑步 FIT（重庆大学虎溪校区周边环路）。

用法: python tests/make_test_fit.py [输出.fit]
"""
import math
import struct
import sys
from datetime import datetime, timedelta, timezone

# ------------------------------------------------------------------ FIT CRC
# FIT SDK 官方 CRC-16：16 项表，按半字节处理（非标准 CCITT）
_CRC_TABLE16 = (
    0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
    0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400,
)

def fit_crc(data: bytes) -> int:
    crc = 0
    for byte in data:
        tmp = _CRC_TABLE16[crc & 0xF]
        crc = (crc >> 4) & 0x0FFF
        crc = crc ^ tmp ^ _CRC_TABLE16[byte & 0xF]
        tmp = _CRC_TABLE16[crc & 0xF]
        crc = (crc >> 4) & 0x0FFF
        crc = crc ^ tmp ^ _CRC_TABLE16[(byte >> 4) & 0xF]
    return crc

# ------------------------------------------------------------------ 路线
# 虎溪校区附近一个不规则环路（经纬度微扰），周长约 2.6km
def _route(total_dist: float):
    """返回 [(dist, lat, lon)]，按弧长参数化的闭环。"""
    base_lat, base_lon = 29.5630, 106.3080
    n = 240
    pts = []
    for i in range(n + 1):
        a = 2 * math.pi * i / n
        r = 1.0 + 0.18 * math.sin(3 * a) + 0.08 * math.cos(5 * a)
        lat = base_lat + 0.0062 * r * math.sin(a)
        lon = base_lon + 0.0078 * r * math.cos(a)
        pts.append((lat, lon))
    # 弧长参数化
    cum = [0.0]
    for i in range(1, len(pts)):
        la0, lo0 = pts[i - 1]
        la1, lo1 = pts[i]
        d = math.hypot((la1 - la0) * 111320, (lo1 - lo0) * 111320 * math.cos(math.radians(la0)))
        cum.append(cum[-1] + d)
    lap = cum[-1]
    out = []
    for i in range(n + 1):
        out.append((cum[i], pts[i][0], pts[i][1]))
    return out, lap

def _pos_at(pts, cum, lap, d):
    d = d % lap
    lo, hi = 0, len(cum) - 1
    while lo < hi:
        mid = (lo + hi) // 2
        if cum[mid] < d:
            lo = mid + 1
        else:
            hi = mid
    i = max(1, lo)
    f = (d - cum[i - 1]) / max(cum[i] - cum[i - 1], 1e-9)
    a = pts[i - 1]
    b = pts[i]
    return a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f

# ------------------------------------------------------------------ 记录生成
# FIT base type: 0x00 enum / 0x02 uint8 / 0x84 uint16 / 0x85 sint32 / 0x86 uint32 / 0x8C uint32z
#: FIT 官方 sport 枚举值
SPORT_ENUM = {"running": 1, "cycling": 2, "walking": 11, "hiking": 17}
#: FIT 官方 sub_sport 枚举值（部分）
SUB_SPORT_ENUM = {"generic": 0, "track": 4, "indoor_cycling": 6,
                  "road_biking": 7, "mountain_biking": 8}


def gen_records(duration_s: int, start_dt: datetime, sport: str = "running",
                power: bool = False):
    route, lap = _route(0)
    cum = [p[0] for p in route]
    pts = [(p[1], p[2]) for p in route]

    if sport == "cycling":
        # 骑行：约 25 km/h，踏频 88 rpm，功率 180W 上下
        def speed_at(t):
            return 7.0 + 1.1 * math.sin(t / 240.0) + 0.35 * math.sin(t / 31.0)
        cad_at = lambda t: int(88 + 6 * math.sin(t / 90.0))
        pwr_at = lambda t: 180 + 40 * math.sin(t / 120.0) + 18 * math.sin(t / 23.0)
        hr_base, hr_v = 128.0, 7.0
    elif sport == "hiking":
        # 徒步：约 4.5 km/h，FIT 单侧步频约 54（真实步频 108 spm）
        def speed_at(t):
            return 1.25 + 0.16 * math.sin(t / 180.0)
        cad_at = lambda t: int(54 + 4 * math.sin(t / 90.0))
        pwr_at = lambda t: 95 + 12 * math.sin(t / 100.0)
        hr_base, hr_v = 104.0, 4.0
    else:
        # 配速曲线：起步 2.2 → 稳定 3.3~3.6，中段掉速 2.9，末段冲刺 4.0
        def speed_at(t):
            base = 3.35
            if t < 180:
                base = 2.2 + (3.4 - 2.2) * t / 180
            if 1200 < t < 1500:      # 中段补水/掉速
                base = 2.9
            if t > duration_s - 420:  # 末段冲刺
                base = 4.0
            return base + 0.12 * math.sin(t / 47.0)
        cad_at = lambda t: int(176 + 6 * math.sin(t / 90.0))
        pwr_at = lambda t: 260 + 30 * math.sin(t / 80.0)
        hr_base, hr_v = 118.0, 14.0

    # 心率：随配速变化 + 缓慢漂移
    hr = 96.0
    records = []
    dist = 0.0
    alt = 245.0
    for t in range(duration_s):
        v = speed_at(t)
        dist += v
        hr_target = hr_base + v * hr_v + (8 if t > duration_s - 600 else 0)
        hr += (hr_target - hr) * 0.06
        hr = min(hr, 186)
        if sport == "hiking":
            alt += 0.25 + 0.05 * math.sin(t / 300.0)   # 徒步缓坡爬升
        else:
            alt += 0.02 * math.sin(t / 300.0)
        lat, lon = _pos_at(pts, cum, lap, dist)
        records.append({
            "t": t, "lat": lat, "lon": lon, "hr": int(hr),
            "speed": v, "cadence": cad_at(t),
            "dist": dist, "alt": alt,
            "power": int(max(0, pwr_at(t))) if power else 0,
        })
    return records

# ------------------------------------------------------------------ FIT 写入
_FIT_EPOCH = datetime(1989, 12, 31, tzinfo=timezone.utc)
FIT_TS = 631065600


def _def_and_data(records, start_dt, sport: str | None = None,
                  sub_sport: str | None = None, power: bool = False):
    """构造 file_id + sport + record 定义与数据帧。"""
    out = bytearray()

    # --- file_id 定义 (local 0, global 0)
    # type(0) enum, manufacturer(1) uint16, product(2) uint16,
    # serial_number(3) uint32z, time_created(4) uint32
    fields = [(0, 1, 0x00), (1, 2, 0x84), (2, 2, 0x84),
              (3, 4, 0x8C), (4, 4, 0x86)]
    out += bytes([0x40, 0, 0]) + struct.pack("<H", 0) + bytes([len(fields)])
    for num, size, btype in fields:
        out += bytes([num, size, btype])
    serial = 123456789
    tc = int((start_dt - _FIT_EPOCH).total_seconds())
    out += bytes([0x00])  # 数据消息头（local 0）
    out += bytes([4]) + struct.pack("<H", 1) + struct.pack("<H", 3121) \
        + struct.pack("<I", serial) + struct.pack("<I", tc)

    # --- sport 定义/数据 (local 2, global 12)：sport(0) / sub_sport(1)
    if sport is not None:
        out += bytes([0x42, 0, 0]) + struct.pack("<H", 12) + bytes([2])
        out += bytes([0, 1, 0x00]) + bytes([1, 1, 0x00])
        out += bytes([0x02]) + bytes([SPORT_ENUM.get(sport, 0),
                                      SUB_SPORT_ENUM.get(sub_sport or "generic", 0)])

    # --- record 定义 (local 1, global 20)
    # timestamp(253) uint32, position_lat(0) sint32, position_long(1) sint32,
    # altitude(2) uint16, heart_rate(3) uint8, cadence(4) uint8,
    # distance(5) uint32, speed(6) uint16, enhanced_speed(73) uint32,
    # power(7) uint16（可选）
    rfields = [
        (253, 4, 0x86), (0, 4, 0x85), (1, 4, 0x85), (2, 2, 0x84),
        (3, 1, 0x02), (4, 1, 0x02), (5, 4, 0x86), (6, 2, 0x84),
        (73, 4, 0x86),
    ]
    if power:
        rfields.append((7, 2, 0x84))
    out += bytes([0x41, 0, 0]) + struct.pack("<H", 20) + bytes([len(rfields)])
    for num, size, btype in rfields:
        out += bytes([num, size, btype])

    # --- record 数据帧
    for r in records:
        ts = int((start_dt + timedelta(seconds=r["t"]) - _FIT_EPOCH).total_seconds())
        out += bytes([0x01])
        out += struct.pack("<I", ts)
        out += struct.pack("<i", int(round(r["lat"] / (180 / 2 ** 31))))
        out += struct.pack("<i", int(round(r["lon"] / (180 / 2 ** 31))))
        out += struct.pack("<H", int(round((r["alt"] + 500) * 5)))
        out += bytes([max(0, min(255, int(r["hr"])))])
        out += bytes([max(0, min(255, int(r["cadence"])))])
        out += struct.pack("<I", int(round(r["dist"] * 100)))
        out += struct.pack("<H", int(round(r["speed"] * 1000)))
        out += struct.pack("<I", int(round(r["speed"] * 1000)))
        if power:
            out += struct.pack("<H", max(0, min(65535, int(r.get("power", 0)))))
    return bytes(out)


def write_fit(path: str, duration_s: int = 2700,
              start_dt: datetime | None = None,
              sport: str | None = None, sub_sport: str | None = None,
              power: bool = False):
    if start_dt is None:
        start_dt = datetime(2026, 10, 18, 6, 28, 0, tzinfo=timezone(timedelta(hours=8)))
    records = gen_records(duration_s, start_dt, sport or "running", power=power)
    body = _def_and_data(records, start_dt, sport=sport,
                         sub_sport=sub_sport, power=power)

    header = bytearray()
    header += bytes([14, 0x10])                    # header_size, protocol 1.0
    header += struct.pack("<H", 2160)              # profile 21.60
    header += struct.pack("<I", len(body))         # data size
    header += b".FIT"
    header += struct.pack("<H", 0)                 # header CRC 占位
    header_crc = fit_crc(bytes(header[:12]))
    header[12:14] = struct.pack("<H", header_crc)

    data = bytes(header) + body
    data += struct.pack("<H", fit_crc(data))
    with open(path, "wb") as f:
        f.write(data)
    total_km = records[-1]["dist"] / 1000
    print(f"已生成 {path}")
    print(f"  时长 {duration_s}s  距离 {total_km:.2f} km  "
          f"均配速 {duration_s / 60 / total_km:.2f} min/km")
    return path


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "test_run.fit"
    dur = int(sys.argv[2]) if len(sys.argv) > 2 else 2700
    write_fit(out, dur)
