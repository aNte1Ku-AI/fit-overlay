"""视频 ↔ FIT/GPX 时间轴配对核心逻辑（纯函数）。

配对的**唯一判据**是「两个时间区段有没有重合」：

    视频区段 = [拍摄开始, 拍摄开始 + 视频时长]
    数据区段 = [FIT 起点,  FIT 起点  + 记录时长]

绝不拿「FIT 开始时间」和「视频开始时间」这两个点去比相差多少：
分段录像第二段可能比开表晚几十分钟才开始，但整段都落在这一次跑步里，
必须配上；反过来两个起点看着接近、区段却完全错开，也不能配。
早期版本用「两个起点相差 > 1 天判错配」当门槛，会把长记录/分段录像
误杀，现已废弃 —— 跨天的错配本来就不会有区段重合，无需再看起点差。

对外主要接口：
  overlap_window() 两个时间区段的重合详情（含容差 / 真实重合 / 重合段）
  overlap_seconds() 重合秒数（旧接口，供别处复用）
  match_by_time()   按最大重合给视频找数据（旧接口，保留兼容）
  plan_tasks()      把「视频区段 / 数据区段 / 当前任务表」合成一份按真实时间
                    对齐后的任务方案，同时算出每行的自动 offset。
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

#: 时钟偏差容差（秒）：两个区段紧贴、只差这么点时仍视为可配（会在日志/界面标明）
TOL = 60.0

#: 兼容保留：早期用「FIT 起点 - 视频起点」超过 1 天拒绝配对，现已**废弃**。
#: 配对资格只由区段重合决定；保留常量只是避免旧调用方 import 报错。
MAX_OFFSET = 86400.0

#: 微信保存的视频命名（mmexport<毫秒时间戳>.mp4 / wx_camera_<毫秒时间戳>.mp4）；
#: 这类文件被微信重新封装、清掉了拍摄时间，名字里的数字只是保存时刻。
_WX_EXPORT_RE = re.compile(r"^(?:mmexport|wx_camera_)(\d{10,13})\b", re.IGNORECASE)


def window(v_start: float, v_dur: float) -> tuple[float, float]:
    """拍摄起点 + 时长 → 时间区段 (start, end)。时长缺失按 1 秒兜底。"""
    return float(v_start), float(v_start) + max(float(v_dur or 0.0), 1.0)


def overlap_window(v_start: float, v_dur: float,
                   f_start: float, f_end: float,
                   tol: float = 0.0) -> tuple[float, float, float, float]:
    """两个时间区段的重合详情 → (含容差重合秒, 真实重合秒, 重合起点, 重合终点)。

    「真实重合秒」<= 0 表示两个区段本来没有交集；tol 只用于吸收相机/手表
    的时钟偏差，会把紧贴但不重合的区段算作可配，调用方需明确标注这一点。
    """
    vs, ve = window(v_start, v_dur)
    fs, fe = float(f_start), float(f_end)
    if fe < fs:
        fs, fe = fe, fs
    raw = min(ve, fe) - max(vs, fs)
    lo, hi = max(vs, fs), min(ve, fe)
    return raw + tol, raw, lo, hi


def overlap_seconds(v_start: float, v_dur: float,
                    f_start: float, f_end: float, tol: float = 0.0) -> float:
    """视频区段与数据区段的重合秒数（含容差）；<= 0 表示不可配。"""
    return overlap_window(v_start, v_dur, f_start, f_end, tol=tol)[0]


def match_by_time(spans: list, runs: list, tol: float = TOL) -> dict:
    """按最大区段重合给每个视频找一个数据文件。

    spans: [(key, v_start|None, v_dur)]   视频列表（key 任意可哈希对象）
    runs:  [(key, f_start|None, f_end)]   数据列表
    返回 {video_key: data_key}，只包含区段有重合的匹配；
    无时间信息或区段完全不重合的视频不在结果里（宁缺勿错，交给人工指定）。
    一个数据文件可以匹配多个视频（分段录像同一次跑步）。
    """
    valid_runs = [(k, s, e) for k, s, e in runs if s is not None and e is not None]
    out: dict = {}
    for vk, vst, vdur in spans:
        if vst is None:
            continue
        best, best_ov = None, 0.0
        for rk, fst, fend in valid_runs:
            ov = overlap_seconds(vst, vdur or 0.0, fst, fend, tol=tol)
            if ov > best_ov:
                best, best_ov = rk, ov
        if best is not None:
            out[vk] = best
    return out


# ---------------------------------------------------------------- 时间轴对齐
def _name_score(v, f) -> int:
    """文件名编号相似度（只在「无法判断区段」时兜底，绝不按目录顺序）。"""
    kv = re.findall(r"\d{3,}", Path(v).stem)
    kd = re.findall(r"\d{3,}", Path(f).stem)
    best = 0
    for a in kv:
        for b in kd:
            n = 0
            for x, y in zip(a, b):
                if x != y:
                    break
                n += 1
            s = n + (100 if len(a) >= 4 and len(b) >= 4
                     and a[-4:] == b[-4:] else 0)
            best = max(best, s)
    return best


def fmt_ts(ts) -> str:
    """时间戳 → 本地时间 mm-dd HH:MM（日志/界面用）。"""
    if ts is None:
        return "—"
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%m-%d %H:%M")
    except (ValueError, OSError, OverflowError, TypeError):
        return "—"


def fmt_window(start, end) -> str:
    """时间区段 → '11-15 08:01~09:42'（跨天时两段都带日期）。"""
    if start is None or end is None:
        return "—"
    try:
        a = datetime.fromtimestamp(float(start))
        b = datetime.fromtimestamp(float(end))
        s = a.strftime("%m-%d %H:%M")
        e = b.strftime("%m-%d %H:%M") if a.date() != b.date() else b.strftime("%H:%M")
        return f"{s}~{e}"
    except (ValueError, OSError, OverflowError, TypeError):
        return "—"


def plan_tasks(spans: list, runs: list, tasks: list, *, selected=None,
               new_datas=None, tol: float = TOL,
               max_offset: float | None = None, fallback: bool = True):
    """按「两个时间区段是否重合」把数据分配到任务行（纯函数，GUI 只负责读写）。

    spans: [(vk, v_start|None, v_dur)]       视频拍摄区段
    runs:  [(fk, f_start|None, f_end)]       数据记录区段
    tasks: [{"video": vk, "fit": fk|None, "manual": bool}]  当前任务表快照
    selected:   用户选中的行号集合。给了就只在这些行之间分配本次新加的数据
                （视为人工定向指定，结果标记为 manual，不再被自动重排覆盖）
    new_datas:  本次新添加的数据 key（selected 场景限定候选数据）
    fallback:   无法判断区段（缺拍摄时间/数据无时间）时，是否允许按文件名
                编号兜底（会明确写日志警告）。**时间齐全且区段不重合时
                绝不兜底**，避免再出现「按编号把别的日期的 FIT 硬套上来」。
    max_offset: 兼容旧签名的占位参数，已废弃，不参与任何判定。

    返回 (rows, logs)。rows 与 tasks 一一对应，每行：
      video / fit / manual / auto_offset / overlap / overlap_raw /
      video_start / video_end / fit_start / fit_end / note / changed
    auto_offset 与 aligner.align 一致：offset = FIT起点 − 视频拍摄起点，
    帧数据时刻 = video_time − offset。

    规则：一个数据可配多个视频（分段录像同一次跑步），一个视频只取区段
    重合最大的那份数据；手动指定过的行不会被自动重排；**只有区段有重合
    才配**，与两个起点相差多少无关。
    """
    span_map = {k: (st, dur) for k, st, dur in spans}
    run_map = {k: (st, end) for k, st, end in runs}
    valid_runs = [(k, st, end) for k, st, end in runs
                  if st is not None and end is not None]
    sel = {int(i) for i in (selected or []) if 0 <= int(i) < len(tasks)}
    cand = set(new_datas) if new_datas else None
    logs: list[str] = []

    rows = []
    for t in tasks:
        vk = t.get("video")
        sp = span_map.get(vk, (None, None))
        st = sp[0]
        rows.append({
            "video": vk,
            "fit": t.get("fit"),
            "manual": bool(t.get("manual")),
            "auto_offset": None,
            "overlap": None,
            "overlap_raw": None,
            "video_start": st,
            "video_end": window(st, sp[1])[1] if st is not None else None,
            "fit_start": None,
            "fit_end": None,
            "note": "",
            "changed": False,
        })

    def score(vk, fk):
        """(含容差重合秒, offset, 真实重合秒)；两区段无重合 → None。"""
        sp, rp = span_map.get(vk), run_map.get(fk)
        if not sp or not rp:
            return None
        vst, vdur = sp
        fst, fend = rp
        if vst is None or fst is None or fend is None:
            return None
        ov, raw, _, _ = overlap_window(vst, vdur or 0.0, fst, fend, tol=tol)
        if ov <= 0:
            return None
        return ov, fst - vst, raw

    assigned: dict[int, tuple] = {}
    if sel:
        # 定向：只把本次新加的数据按区段重合大小分给选中行（一数据可配多行）
        cands = []
        for i in sorted(sel):
            vk = rows[i]["video"]
            for fk, _, _ in valid_runs:
                if cand is not None and fk not in cand:
                    continue
                s = score(vk, fk)
                if s:
                    cands.append((s[0], i, fk, s[1]))
        cands.sort(key=lambda x: (-x[0], x[1], str(x[2])))
        for ov, i, fk, off in cands:
            if i in assigned:
                continue
            assigned[i] = (fk, ov, off)
    else:
        # 全表按区段重合对齐（自动配对 / 补配）；manual 行保留用户指定
        for i, r in enumerate(rows):
            if r["manual"]:
                continue
            best = None
            for fk, _, _ in valid_runs:
                s = score(r["video"], fk)
                if s and (best is None or s[0] > best[1]):
                    best = (fk, s[0], s[1])
            if best:
                assigned[i] = best       # 只看区段重合，不看两个起点差多少

    def can_judge(r):
        """能不能完整拼出两个时间区段（缺拍摄时间或视频时长就不能下结论）。"""
        sp = span_map.get(r["video"])
        return bool(r["video_start"] is not None and valid_runs
                    and sp and sp[1] and sp[1] > 0)

    if any(st is not None and not dur for _, st, dur in spans):
        logs.append("[配对] 有视频读不到时长，无法组成完整拍摄区段，"
                    "这类片段不会按区段判错配（可双击数据列手动指定）")

    if fallback:
        for i, r in enumerate(rows):
            if i in assigned or (sel and i not in sel) or (not sel and r["manual"]):
                continue
            # 时间信息齐全 → 已经能判断区段；不重合就是不该配，绝不按编号硬套
            if can_judge(r):
                continue
            best, bs = None, 0
            for fk, _, _ in runs:
                if cand is not None and fk not in cand:
                    continue
                s = _name_score(r["video"], fk)
                if s > bs:
                    best, bs = fk, s
            if best and bs >= 4:
                assigned[i] = (best, 0.0, None)
                logs.append(
                    f"[配对] ⚠ 读不到时间区段，按文件名编号兜底："
                    f"{Path(r['video']).name} ← {Path(best).name}"
                    "（请核对任务表里的事件时间区段）")

    for i, r in enumerate(rows):
        if (i not in assigned and not sel and not r["manual"]
                and can_judge(r)):
            # 时间区段齐全却与所有数据都不重合：旧配对多半是错配（历史事故），
            # 清掉，让该片段输出全透明图层，而不是硬套一份不相干的数据。
            r["fit"] = None
            r["note"] = "与所有数据的时间区段都不重合，已清空旧配对"
            logs.append(
                f"[配对] ⚠ {Path(r['video']).name} 与所有数据的时间区段都不重合，"
                "已清空旧配对（可双击数据列手动指定）")

    if not valid_runs:
        logs.append("[配对] 数据文件都没有时间信息，无法按区段对齐，请手动指定")
    if any(st is None for st, _ in span_map.values()):
        wx = [Path(v).name for v, st, _ in spans
              if st is None and _WX_EXPORT_RE.search(Path(v).name)]
        if wx:
            logs.append(
                f"[配对] {wx[0]} 是微信导出视频：微信保存「原图/原视频」时会清除"
                "拍摄时间（文件名里是保存时刻，不是拍摄时刻），无法自动对齐；"
                "请双击数据列手动指定 FIT，再双击偏移列填偏移秒数")
        else:
            logs.append("[配对] 有视频读不到拍摄时间，无法按区段对齐，"
                        "可双击数据列手动指定")

    for i, r in enumerate(rows):
        old = r["fit"]
        if i in assigned:
            fk, ov, off = assigned[i]
            r["fit"] = fk
            r["overlap"] = ov or None
            if sel and i in sel:
                # 定向指定视为人工决定，之后的自动对齐不再覆盖
                r["manual"] = True
        fk = r["fit"]
        if fk:
            rp = run_map.get(fk)
            r["fit_start"] = rp[0] if rp else None
            r["fit_end"] = rp[1] if rp else None
            s = score(r["video"], fk)
            if s:
                r["auto_offset"] = s[1]
                r["overlap"] = r["overlap"] or s[0]
                r["overlap_raw"] = s[2]
                if s[2] <= 0 and not r["note"]:
                    r["note"] = f"区段仅靠 {tol:.0f}s 时钟容差相邻"
            elif not r["note"]:
                r["note"] = "时间区段无重合，按同步起点处理"
            if i in assigned and assigned[i][1] == 0.0:
                r["note"] = "按文件名编号兜底（无法判断时间区段）"
        r["changed"] = (r["fit"] != old)
        if r["changed"]:
            off = r["auto_offset"]
            ovs = r["overlap"]
            logs.append(
                f"[对齐] {Path(r['video']).name} ← "
                f"{Path(fk).name if fk else '无数据'}"
                f" · 视频区段 {fmt_window(r['video_start'], r['video_end'])}"
                f" / 数据区段 {fmt_window(r['fit_start'], r['fit_end'])}"
                + (f" · 重合 {ovs / 60:.1f} min" if ovs else "")
                + (f" · offset {off:+.0f}s" if off is not None else " · offset 自动")
                + ("（仅时钟容差相邻）" if r["overlap_raw"] is not None
                   and r["overlap_raw"] <= 0 else ""))

    if sel and cand:
        for i in sorted(sel):
            if i not in assigned:
                logs.append(
                    f"[对齐] ⚠ {Path(rows[i]['video']).name} 与本次添加的数据"
                    "在时间区段上没有重合，未改动（可双击数据列手动指定）")
    return rows, logs
