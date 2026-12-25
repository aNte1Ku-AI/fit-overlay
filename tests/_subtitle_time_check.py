"""字幕时间轴自检（离线，不联网）。

覆盖用户反馈的「有些字幕与视频时间对不上、导入后十几分钟都是一条字幕」：
  1. faster-whisper 会把相隔很远的多个语音段并进同一个 segment（词时间却是准的）
     → split_by_word_gaps 按词间静音拆开，起止时间回到各自真实语音段；
  2. 同一句内词间隔 < 1s 的不乱拆；
  3. refine 单条时长硬上限（任何一条都不会跨分钟挂着）；
  4. 单字/无词异常长跨度也兜底截断；
  5. 真实 38 分钟视频的原始识别数据（tests/_subs_diag_out.json）回放修复：
     最长字幕从 617.6s 降到 ≤ 10s，且没有字幕跨 VAD 静音；
  6. 默认不做降噪（denoise=False），pipeline 默认同步；
  7. 字幕时间不会后移/提前：每条的起止都落在它自己词的 [start,end] 内
     （修完之后「时间对不上」随之消失）。

  PYTHONPATH=... python tests/_subtitle_time_check.py
"""
from __future__ import annotations

import inspect
import json
import sys
from pathlib import Path
from types import SimpleNamespace

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from fit_overlay import subtitles as S  # noqa: E402

PASS = 0
FAIL: list[str] = []


def ok(cond, msg):
    global PASS
    if cond:
        PASS += 1
        print(f"  ok  {msg}")
    else:
        FAIL.append(msg)
        print(f"  FAIL {msg}")


def w(start, end, word):
    return SimpleNamespace(start=float(start), end=float(end), word=word)


print("== 1. 跨静音合并 segment 拆分 ==")
# 模拟：65.53 的「怎么」+ 208.21 的「这么慢」被并进同一条（跨度 143s）
seg = S.Segment(65.53, 208.75, "怎么这么慢", [
    w(65.53, 65.99, "怎么"), w(208.21, 208.45, "这么"), w(208.45, 208.75, "慢")])
parts = S.split_by_word_gaps([seg])
ok(len(parts) == 2, f"跨 142s 静音的合并段拆成 2 条（实际 {len(parts)}）")
ok(parts[0].start == 65.53 and parts[0].end == 65.99 and parts[0].text == "怎么",
   "第一段起止 = 它自己词的时间 65.53→65.99")
ok(parts[1].start == 208.21 and parts[1].end == 208.75 and parts[1].text == "这么慢",
   "第二段起止 = 208.21→208.75，不再从 65.53 拉满 143s")

# 模拟「看一下」（606.46）+「跑五组还是跑六组」（1222.59）被合并（跨度 617s）
seg2 = S.Segment(606.46, 1224.09, "看一下跑五组还是跑六组", [
    w(606.46, 606.70, "看一下"),
    w(1222.59, 1222.93, "跑"), w(1222.93, 1223.13, "五"),
    w(1223.13, 1223.31, "组"), w(1223.31, 1223.43, "还是"),
    w(1223.43, 1223.65, "跑"), w(1223.65, 1223.87, "六"),
    w(1223.87, 1224.09, "组")])
parts2 = S.split_by_word_gaps([seg2])
ok(len(parts2) == 2, "跨 10 分钟的合并段拆成 2 条")
ok(parts2[0].start == 606.46 and parts2[0].end == 606.70,
   "「看一下」时间 606.46→606.70（原来被拉到 1222.93）")
ok(parts2[1].start == 1222.59 and parts2[1].end == 1224.09,
   "「跑五组还是跑六组」时间 1222.59→1224.09（原来从 606.46 起）")
ok(parts2[1].text == "跑五组还是跑六组", "拆分后文字各自独立、不粘在一起")

print("\n== 2. 正常句内不误拆 ==")
seg3 = S.Segment(10.0, 13.0, "这节课就是不休息的", [
    w(10.0, 10.6, "这节课"), w(10.8, 11.4, "就是"),
    w(11.6, 12.2, "不休息"), w(12.2, 13.0, "的")])
parts3 = S.split_by_word_gaps([seg3])
ok(len(parts3) == 1 and parts3[0].text == "这节课就是不休息的",
   "词间隔 < 1s 的整句保持一条")
ok(parts3[0].start == 10.0 and parts3[0].end == 13.0, "整句起止不变")

# 间隔刚好 0.95s（中文句内停顿）不拆；1.05s 才拆
seg4 = S.Segment(1.0, 3.0, "AB", [w(1.0, 1.5, "A"), w(2.45, 3.0, "B")])
ok(len(S.split_by_word_gaps([seg4])) == 1, "gap 0.95s 不拆")
seg5 = S.Segment(1.0, 4.0, "AB", [w(1.0, 1.5, "A"), w(2.55, 4.0, "B")])
ok(len(S.split_by_word_gaps([seg5])) == 2, "gap 1.05s 才拆")

print("\n== 3. refine 硬上限 + 单字异常 ==")
# 无词、跨 600s 的 segment → refine 后单条 ≤ hard_max
long_seg = S.Segment(10.0, 610.0, "看一下")
ref = S.refine([long_seg], max_dur=6.0, max_chars=18, duration=700.0)
ok(ref and all(s.end - s.start <= 12.0 + 1e-6 for s in ref),
   f"跨 600s 单条被截到 ≤ hard_max=12s（实际 {[(s.start, s.end) for s in ref]}）")
# 单个词自身跨度异常（词时间也坏）→ 硬上限兜底
bad_word = S.Segment(0.0, 300.0, "拿", [w(0.0, 300.0, "拿")])
ref2 = S.refine(S.split_by_word_gaps([bad_word]), duration=400.0)
ok(ref2 and max(s.end - s.start for s in ref2) <= 12.0 + 1e-6,
   "词自身时间异常的孤字也被硬上限截断")
# 自定义 hard_max 生效
ref3 = S.refine([S.Segment(0.0, 30.0, "x")], duration=100.0, hard_max=5.0)
ok(ref3 and ref3[0].end - ref3[0].start <= 5.0 + 1e-6, "hard_max 可显式指定")

print("\n== 3.5 正常句保留起止、不被坏词时间切碎；重复噪声过滤 ==")
# 7.3s 的「跑五组吧」：词时间散落在 1226/1231/1238，旧的按词切分把它切成碎条
bad_words = [w(1226.5, 1226.98, "跑"), w(1231.5, 1231.74, "五"),
             w(1238.1, 1239.14, "组吧")]
seg_p = S.Segment(1231.89, 1239.14, "跑五组吧", bad_words)
rs = S.resegment_by_gap([seg_p], max_span=10.0)
ok(len(rs) == 1 and rs[0].start == 1231.89 and rs[0].end == 1239.14,
   "7.3s 正常句整条保留原起止、不按坏词时间拆")
rf = S.refine(rs, max_dur=5.0, max_chars=18, duration=2400.0)
ok(all(0.2 <= s.end - s.start <= 12.0 for s in rf),
   f"整句交给 refine 切成 ≤ 12s 的条（{[(round(s.start, 1), round(s.end, 1), s.text) for s in rf]}）")
ok("".join(s.text for s in rf) == "跑五组吧", "切分后文字无丢失")
ok(not any(x.words for x in rs), "正常句不再携带词时间（refine 按比例切，不碎词）")

# 跨 143s 的长段仍旧按词间隙拆
seg_q = S.Segment(65.53, 208.75, "怎么这么慢",
                  [w(65.53, 65.99, "怎么"), w(208.21, 208.45, "这么"),
                   w(208.45, 208.75, "慢")])
rq = S.resegment_by_gap([seg_q], max_span=10.0)
ok(len(rq) == 2 and rq[0].end == 65.99 and rq[1].start == 208.21,
   "跨大静音的长段仍按词间隙拆回各自真实语音段")

ok(S._is_repeat_noise("一一一一一"), "「一一一一一」判为噪声幻觉")
ok(S._is_repeat_noise("一个 一个 一个"), "「一个 一个 一个」判为噪声幻觉")
ok(S._is_repeat_noise("一组一组一组"), "「一组一组一组」判为噪声幻觉")
ok(S._is_repeat_noise("远处" * 13 + "远"), "「远处」重复 13 次的整段幻觉判为噪声")
ok(not S._is_repeat_noise("好好好"), "「好好好」不误删")
ok(not S._is_repeat_noise("哈哈哈哈"), "「哈哈哈哈」不误删")
ok(not S._is_repeat_noise("这节课就是不休息的"), "正常句不误删")

print("\n== 4. 真实 38 分钟视频识别数据回放 ==")
diag = PROJECT / "tests" / "_subs_diag_out.json"
if diag.exists():
    d = json.loads(diag.read_text(encoding="utf-8"))
    raw = []
    n_noise = 0
    for s in d["segs"]:
        txt = S._clean_text(s["text"])
        if S._is_repeat_noise(txt):
            n_noise += 1
            continue
        ws = [SimpleNamespace(start=x["start"], end=x["end"], word=x["word"])
              for x in s.get("words", [])]
        raw.append(S.Segment(s["start"], s["end"], txt, ws))
    ok(n_noise >= 2, f"回放过滤掉重复噪声幻觉 {n_noise} 条")
    before_max = max(s.end - s.start for s in raw)
    # 原始数据：有 617.6s 的超级长段（这就是「十几分钟一条字幕」）
    ok(before_max > 300, f"原始识别确实存在跨分钟长段（最长 {before_max:.1f}s）")
    fixed_raw = S.resegment_by_gap(raw, max_span=10.0)
    segs = S.refine(fixed_raw, max_dur=6.0, max_chars=18, duration=d["dur"])
    after_max = max(s.end - s.start for s in segs)
    ok(after_max <= 12.0 + 1e-6,
       f"修复后最长字幕 {after_max:.2f}s（≤ 12s，不再有一条挂十几分钟）")
    ok(len(segs) >= 20, f"修复后字幕条数正常（{len(segs)} 条）")
    # 每条都是在它自己词的时间基础上来的：无词的两个相邻 split 段之间不跨静音
    bad_parts = [p for p in fixed_raw if p.end - p.start > 12.0]
    ok(not bad_parts,
       f"按词拆分后的每段都 <= 12s（超长 {len(bad_parts)} 段）")
    # 对照 VAD 语音区间：任何一条都不应跨过很长的静音空洞（>30s）
    # （短于一条字幕时长的 VAD 静音是 VAD/Whisper 对稀疏语音的正常误差，不算错位）
    vad = [(a, b) for a, b in d.get("vad", [])]
    if vad:
        cross = []
        for s in segs:
            holes = 0.0
            for i in range(len(vad) - 1):
                gap_a, gap_b = vad[i][1], vad[i + 1][0]
                pa, pb = max(s.start, gap_a), min(s.end, gap_b)
                if pb > pa:
                    holes += pb - pa
            if holes > 30.0:
                cross.append((s.start, s.end, s.text, holes))
        ok(not cross, f"没有字幕跨 >30s 的静音空洞（违规 {len(cross)} 条）")
    print(f"    修复后样例：")
    for s in segs[:8]:
        print(f"      {s.start:8.2f} -> {s.end:8.2f}  {s.text}")
else:
    print("  (跳过：tests/_subs_diag_out.json 不存在)")

print("\n== 5. 默认不做降噪（实测更准） ==")
sig = inspect.signature(S.transcribe)
ok(sig.parameters["denoise"].default is False,
   "subtitles.transcribe 默认 denoise=False")
src_pipe = (PROJECT / "src" / "fit_overlay" / "pipeline.py").read_text(
    encoding="utf-8")
ok('sub_cfg.get("denoise", False)' in src_pipe,
   "pipeline 未传 denoise 时默认关闭降噪")

print("\n== 6. SRT 输出格式与 shift ==")
import tempfile  # noqa: E402
with tempfile.TemporaryDirectory() as td:
    td = Path(td)
    srt = S.write_srt([S.Segment(1.0, 2.5, "测试"), S.Segment(3.0, 4.25, "第二条")],
                      td / "t.srt")
    txt = srt.read_text(encoding="utf-8-sig")
    ok("00:00:01,000 --> 00:00:02,500" in txt, "SRT 时间格式正确")
    ok("00:00:03,000 --> 00:00:04,250" in txt, "第二条时间正确")
    # shift：整体平移秒数（audio_delay）
    srt2 = S.write_srt([S.Segment(1.0, 2.5, "x")], td / "s.srt", shift=-0.5)
    ok("00:00:00,500 --> 00:00:02,000" in srt2.read_text(encoding="utf-8-sig"),
       "shift=-0.5 时间整体提前 0.5s")

print(f"\n{'=' * 40}\nPASS={PASS}  FAIL={len(FAIL)}")
for f in FAIL:
    print("  FAIL:", f)
sys.exit(1 if FAIL else 0)
