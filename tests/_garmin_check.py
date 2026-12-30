# -*- coding: utf-8 -*-
"""自检：佳明账号绑定 + 按视频时间自动下载 FIT + 生成后自动删除。

覆盖：
  A. 纯函数：佳明时间解析、活动区段、按视频区段筛选、zip/gzip/裸 FIT 提取
  B. 绑定流程（用假 garminconnect）：令牌落盘、密码不落盘、两步验证码、失效提示
  C. 下载流程：按视频时间只下重合的活动、zip 解出 FIT、坏下载跳过、缓存清理只删自己的
  D. GUI：佳明账号组 / 对话框、绑定状态显示、自动下载→配对、清理并清空配对、
     on_start 缺 FIT 时先下载再配对再开始、_on_done 后自动删除下载的 FIT

用法（Git Bash）：
  QT_QPA_PLATFORM=offscreen PYTHONPATH=".../site-packages;.../src" python tests/_garmin_check.py
"""
from __future__ import annotations

import gzip
import io
import json
import os
import shutil
import sys
import tempfile
import time
import types
import zipfile
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))
sys.path.insert(0, str(PROJECT / "tests"))

from make_test_fit import write_fit                    # noqa: E402
from fit_overlay import garmin_sync                    # noqa: E402
from fit_overlay.fit_reader import read_run            # noqa: E402

PASS = 0
FAIL: list[str] = []


def ok(cond, msg, detail=""):
    global PASS
    if cond:
        PASS += 1
        print(f"  ok  {msg}")
    else:
        FAIL.append(msg)
        print(f"  FAIL {msg}  {detail}")


# ---------------------------------------------------------------- 假 garminconnect
def _install_fake_garmin():
    """把假 garminconnect 塞进 sys.modules，返回模块对象（控制用）。"""
    fake = types.ModuleType("garminconnect")

    class _FakeClient:
        def __init__(self, g):
            self.g = g

        def dump(self, path):
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text(json.dumps({
                "di_token": "valid-token", "di_refresh_token": "r",
                "di_client_id": "c",
            }), encoding="utf-8")

    class Garmin:
        class ActivityDownloadFormat:
            class _Enum:
                ORIGINAL = "original"
            ORIGINAL = _Enum.ORIGINAL

        activities: list = []
        downloads: dict = {}
        needs_mfa = False
        mfa_code = "123456"
        login_calls: list = []
        download_calls: list = []

        def __init__(self, email=None, password=None, is_cn=False,
                     prompt_mfa=None, return_on_mfa=False, **kw):
            self.username = email
            self.password = password
            self.is_cn = is_cn
            self.return_on_mfa = return_on_mfa
            self.client = _FakeClient(self)
            self.full_name = ""
            self.display_name = ""

        def login(self, tokenstore=None):
            Garmin.login_calls.append({
                "email": self.username, "is_cn": self.is_cn,
                "tokenstore": tokenstore, "return_on_mfa": self.return_on_mfa})
            if tokenstore and Path(tokenstore).exists() and self.username is None:
                data = json.loads(Path(tokenstore).read_text(encoding="utf-8"))
                if data.get("di_token") == "valid-token":
                    self.full_name = "测试跑者"
                    return (None, None)
                raise RuntimeError("401 Unauthorized")
            if self.username and self.username.startswith("bad"):
                raise RuntimeError("401 Unauthorized: invalid credentials")
            if Garmin.needs_mfa:
                return ("needs_mfa", {"sid": "sess-1"})
            self.full_name = "测试跑者"
            return (None, None)

        def resume_login(self, state, code):
            Garmin.login_calls.append({"resume": code, "state": state,
                                       "is_cn": self.is_cn})
            if str(code) != Garmin.mfa_code:
                raise RuntimeError("401 invalid code")
            self.full_name = "测试跑者"
            return ("ok", None)

        def get_activities_by_date(self, startdate, enddate):
            Garmin.login_calls.append({"range": (startdate, enddate)})
            return Garmin.activities

        def download_activity(self, activity_id, dl_fmt=None):
            Garmin.download_calls.append((str(activity_id), dl_fmt))
            val = Garmin.downloads.get(str(activity_id))
            if isinstance(val, Exception):
                raise val
            return val

    fake.Garmin = Garmin
    sys.modules["garminconnect"] = fake
    return Garmin


def _fit_bytes(path: Path, **kw) -> bytes:
    write_fit(str(path), **kw)
    return path.read_bytes()


def _zip_fit(fit_bytes: bytes, name: str = "123_ACTIVITY.fit") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(name, fit_bytes)
    return buf.getvalue()


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="garmin_chk_"))
    try:
        proj = tmp / "proj"
        (proj / "视频").mkdir(parents=True)
        (proj / "数据").mkdir(parents=True)
        (proj / "runtime").mkdir(parents=True)

        # ---------------- A. 纯函数 ----------------
        print("\n[A] 佳明时间 / 活动筛选 / FIT 提取")
        t0 = datetime(2026, 12, 25, 7, 0, 0, tzinfo=timezone.utc).timestamp()
        ok(abs(garmin_sync.parse_garmin_time("2026-12-25 07:00:00") - t0) < 1e-6,
           "startTimeGMT 按 UTC 解析")
        ok(abs(garmin_sync.parse_garmin_time("2026-12-25T07:00:00Z") - t0) < 1e-6,
           "ISO Z 时间解析")
        ok(garmin_sync.parse_garmin_time("") is None, "空时间返回 None")
        st, en, dur = garmin_sync.activity_span(
            {"startTimeGMT": "2026-12-25 07:00:00", "duration": 600})
        ok(abs(st - t0) < 1e-6 and abs(dur - 600) < 1e-6 and abs(en - (t0 + 600)) < 1e-6,
           "活动区段 = 起点 + 时长")

        spans = [{"start": t0, "duration": 300}]
        acts = [
            {"activityId": 1, "startTimeGMT": "2026-12-25 07:00:00", "duration": 600,
             "activityName": "晨跑", "activityType": {"typeKey": "running"}},
            {"activityId": 2, "startTimeGMT": "2026-12-24 07:00:00", "duration": 600,
             "activityName": "昨天的", "activityType": {"typeKey": "running"}},
            {"activityId": 3, "startTimeGMT": "2026-12-25 07:05:40", "duration": 600,
             "activityName": "紧邻容差", "activityType": {"typeKey": "cycling"}},
            {"activityId": 4, "startTimeGMT": "2026-12-25 07:20:00", "duration": 600,
             "activityName": "太晚", "activityType": {"typeKey": "running"}},
            {"activityId": 1, "startTimeGMT": "2026-12-25 07:00:00", "duration": 600},
        ]
        sel = garmin_sync.select_activities(acts, spans, tol=0)
        ids = [r["activity_id"] for r in sel]
        ok(ids == ["1"], "严格重合：只选真实有交集的活动（不重合/重复的排除）", str(ids))
        sel_tol = garmin_sync.select_activities(acts, spans)
        ok([r["activity_id"] for r in sel_tol] == ["1", "3"],
           "默认 60s 时钟容差包含紧邻的活动", str([r["activity_id"] for r in sel_tol]))
        sel2 = garmin_sync.select_activities(acts, [{"start": t0, "duration": 300}],
                                             tol=600)
        ok([r["activity_id"] for r in sel2] == ["1", "3"],
           "时钟容差可放宽相邻区段", str([r["activity_id"] for r in sel2]))
        ok(garmin_sync.select_activities(acts, [{"start": None, "duration": 10}]) == [],
           "视频无拍摄时间时不选任何活动")

        fitp = tmp / "gen.fit"
        fbytes = _fit_bytes(fitp, duration_s=120, start_dt=datetime(
            2026, 12, 25, 7, 0, 0, tzinfo=timezone.utc), sport="running")
        ok(garmin_sync.extract_fit_bytes(_zip_fit(fbytes)) == fbytes,
           "zip 里解出 FIT 字节")
        ok(garmin_sync.extract_fit_bytes(gzip.compress(fbytes)) == fbytes,
           "gzip 解出 FIT 字节")
        ok(garmin_sync.extract_fit_bytes(fbytes) == fbytes, "裸 FIT 直接返回")
        try:
            garmin_sync.extract_fit_bytes(b"not a fit")
            ok(False, "非 FIT 内容应报错")
        except ValueError:
            ok(True, "非 FIT 内容报错")
        try:
            garmin_sync.extract_fit_bytes(_zip_fit(fbytes, name="readme.txt"))
            ok(False, "压缩包无 .fit 应报错")
        except ValueError:
            ok(True, "压缩包无 .fit 报错")

        # ---------------- B. 绑定流程 ----------------
        print("\n[B] 佳明账号绑定（假 garminconnect）")
        G = _install_fake_garmin()
        av, _ = garmin_sync.available()
        ok(av, "安装依赖后 available() 为真")
        ok(not garmin_sync.load_account(proj)["bound"], "初始未绑定")
        res = garmin_sync.start_login(proj, "runner@example.com", "secret-pw",
                                      is_cn=False)
        ok(res.get("status") == "ok", "无 MFA 登录成功")
        acc = garmin_sync.load_account(proj)
        ok(acc["bound"] and acc["email"] == "runner@example.com",
           "绑定状态写入账号信息")
        ok(garmin_sync.token_path(proj).exists(), "登录令牌保存到 runtime")
        raw_acc = garmin_sync.account_path(proj).read_text(encoding="utf-8")
        ok("secret-pw" not in raw_acc, "账号信息文件不含明文密码")
        ok(acc["auto_download"] is True, "默认开启自动下载")
        ok(G.login_calls[-1]["return_on_mfa"] is True,
           "登录用 return_on_mfa 模式（支持两步验证）")

        # 中国区 + MFA
        G.needs_mfa = True
        p2 = tmp / "proj2"
        r2 = garmin_sync.start_login(p2, "cn@example.com", "pw", is_cn=True)
        ok(r2.get("status") == "mfa" and r2.get("state") == {"sid": "sess-1"},
           "需要两步验证时返回 mfa 状态")
        ok(not garmin_sync.token_path(p2).exists(), "MFA 未完成时不写令牌")
        try:
            garmin_sync.finish_login(p2, r2["state"], "000000",
                                     email="cn@example.com", is_cn=True)
            ok(False, "错误验证码应报错")
        except garmin_sync.GarminAuthError:
            ok(True, "错误验证码报 GarminAuthError")
        r3 = garmin_sync.finish_login(p2, r2["state"], "123456",
                                      email="cn@example.com", is_cn=True)
        ok(r3.get("status") == "ok", "提交正确验证码后登录成功")
        acc2 = garmin_sync.load_account(p2)
        ok(acc2["bound"] and acc2["is_cn"] and garmin_sync.token_path(p2).exists(),
           "MFA 完成后令牌落盘且保留中国区标记")
        ok(G.login_calls[-1].get("is_cn") is True, "中国区标记已传入")
        G.needs_mfa = False
        try:
            garmin_sync.start_login(tmp / "proj3", "bad@example.com", "x")
            ok(False, "错误账号应报错")
        except garmin_sync.GarminAuthError as e:
            ok("邮箱或密码" in str(e) or "失败" in str(e), "错误账号提示友好", str(e))
        try:
            garmin_sync.start_login(tmp / "proj3", "", "")
            ok(False, "空账号应报错")
        except garmin_sync.GarminAuthError:
            ok(True, "空邮箱/密码被拦截")

        # 令牌失效
        tok = garmin_sync.token_path(proj)
        old_tok = tok.read_text(encoding="utf-8")
        tok.write_text(json.dumps({"di_token": "expired"}), encoding="utf-8")
        try:
            garmin_sync.fetch_fits(proj, [{"start": t0, "duration": 300}])
            ok(False, "令牌失效应报错")
        except garmin_sync.GarminAuthError as e:
            ok("重新绑定" in str(e) or "重新登录" in str(e), "令牌失效提示重新登录", str(e))
        tok.write_text(old_tok, encoding="utf-8")

        # ---------------- C. 下载流程 ----------------
        print("\n[C] 按视频时间下载 FIT")
        G.activities = [
            {"activityId": 111, "startTimeGMT": "2026-12-25 07:00:00",
             "duration": 600, "activityName": "晨跑",
             "activityType": {"typeKey": "running"}},
            {"activityId": 222, "startTimeGMT": "2026-12-24 07:00:00",
             "duration": 600, "activityName": "昨天跑",
             "activityType": {"typeKey": "running"}},
            {"activityId": 333, "startTimeGMT": "2026-12-25 07:01:00",
             "duration": 600, "activityName": "下载失败",
             "activityType": {"typeKey": "cycling"}},
            {"activityId": 444, "startTimeGMT": "2026-12-25 07:10:00",
             "duration": 300, "activityName": "徒步",
             "activityType": {"typeKey": "hiking"}},
        ]
        fit_111 = tmp / "fit111.fit"
        fit_444 = tmp / "fit444.fit"
        b111 = _fit_bytes(fit_111, duration_s=600, start_dt=datetime(
            2026, 12, 25, 7, 0, 0, tzinfo=timezone.utc), sport="running")
        b444 = _fit_bytes(fit_444, duration_s=300, start_dt=datetime(
            2026, 12, 25, 7, 10, 0, tzinfo=timezone.utc), sport="hiking",
            sub_sport="generic")
        G.downloads = {
            "111": _zip_fit(b111),
            "222": _zip_fit(b111),
            "333": RuntimeError("network reset"),
            "444": b444,                       # 模拟裸 FIT 返回
        }
        G.download_calls = []
        logs: list[str] = []
        recs = garmin_sync.fetch_fits(proj, [{"start": t0, "duration": 900}],
                                      log=logs.append)
        ok([r["activity_id"] for r in recs] == ["111", "444"],
           "只下载与视频区段重合的活动，坏下载跳过", str([r["activity_id"] for r in recs]))
        ok(all(Path(r["path"]).exists() and
               garmin_sync.is_cached_file(proj, r["path"]) for r in recs),
           "下载的 FIT 落在 runtime/garmin_cache/")
        ok(not any(Path(r["path"]).parent != garmin_sync.cache_dir(proj)
                   for r in recs), "下载目录正确")
        r111 = read_run(recs[0]["path"])
        ok(r111.sport == "running" and abs(r111.start_time.timestamp() - t0) < 2,
           "解出的 zip FIT 可正常解析且起点正确")
        ok(read_run(recs[1]["path"]).sport == "hiking", "裸 FIT 解析为徒步")
        ok(any("333" in m and "失败" in m for m in logs), "失败活动写入日志")
        # 数据目录里用户自己的文件不受影响
        user_fit = proj / "数据" / "mine.fit"
        user_fit.write_bytes(b111)
        removed = garmin_sync.clear_cache(proj)
        ok(len(removed) == len(recs), "clear_cache 删除全部下载文件", str(removed))
        ok(not garmin_sync.cache_dir(proj).exists(), "清空后缓存目录被移除")
        ok(user_fit.exists(), "用户自己的 FIT 文件不被删除")
        ok(garmin_sync.fetch_fits(proj, [{"start": None, "duration": 10}]) == [],
           "无拍摄时间的视频不联网下载")

        # ---------------- D. GUI ----------------
        print("\n[D] GUI：账号界面 / 自动下载与配对 / 自动删除")
        from PySide6.QtGui import QFont
        from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox
        from fit_overlay.qtui import MainWindow, GarminDialog
        from fit_overlay.themes import build_qss, set_current
        app = QApplication.instance() or QApplication([])
        app.setFont(QFont("Microsoft YaHei UI", 9))
        set_current("graphite")
        app.setStyleSheet(build_qss("graphite"))

        gproj = tmp / "gui_proj"
        (gproj / "视频").mkdir(parents=True)
        (gproj / "数据").mkdir(parents=True)
        w = MainWindow(gproj)
        w._save_layout = lambda: None
        w._scan_files = lambda: None
        w._init_garmin = lambda: None
        w._refresh_model_state = lambda: None
        w.show()
        app.processEvents()
        ok(hasattr(w, "garmin_lbl") and hasattr(w, "btn_garmin"),
           "左栏有佳明账号入口")
        ok("未绑定" in w.garmin_lbl.text(), "未绑定时显示未绑定", w.garmin_lbl.text())
        ok(not w._garmin_auto_enabled(), "未绑定时自动下载关闭")

        dlg = w._open_garmin_dialog()
        app.processEvents()
        ok(isinstance(dlg, GarminDialog) and dlg.ed_email is not None
           and dlg.ed_pwd.echoMode() == QLineEdit.EchoMode.Password,
           "佳明账号对话框有邮箱 / 密码（隐藏输入）")
        ok(dlg.ck_auto.isChecked() and not dlg.btn_unbind.isEnabled(),
           "自动下载默认勾选、未绑定时不可解绑")
        dlg.close()

        # 绑定状态写入 → 界面刷新
        garmin_sync.save_account(gproj, email="me@example.com", is_cn=False,
                                 display_name="阿凯")
        garmin_sync.token_path(gproj).parent.mkdir(parents=True, exist_ok=True)
        garmin_sync.token_path(gproj).write_text(
            json.dumps({"di_token": "valid-token"}), encoding="utf-8")
        w._refresh_garmin_ui()
        app.processEvents()
        ok("已绑定" in w.garmin_lbl.text() and "阿凯" in w.garmin_lbl.text(),
           "绑定后左栏显示账号", w.garmin_lbl.text())
        ok(w._garmin_auto_enabled(), "绑定且自动下载开启")
        ok("已绑定" in w.btn_garmin.text(), "入口按钮文字变化")

        # 自动下载 → 配对 → 清理
        vfile = gproj / "视频" / "clip.mp4"
        vfile.write_bytes(b"fakevideo")
        vkey = str(vfile.resolve())
        vdt = datetime(2026, 12, 25, 7, 0, 0, tzinfo=timezone.utc)
        w._pair_probe_cache[vkey] = (vfile.stat().st_mtime, vdt, 300.0)
        w.task_list = [{"video": vfile, "fit": None, "offset": None, "status": "等待"}]
        w._reload_task_table()
        app.processEvents()
        ok(not w._pair_probe_cache[vkey][1] is None, "测试缓存已注入")

        cdir = garmin_sync.cache_dir(gproj)
        cdir.mkdir(parents=True, exist_ok=True)
        cfit = cdir / "garmin_111_20261225_070000.fit"
        cfit.write_bytes(b111)
        rec = {"activity_id": "111", "start": t0, "duration": 600.0,
               "name": "晨跑", "sport": "running", "path": cfit}
        # 桩：_garmin_auto_fetch 内走 _start_garmin_fetch → 立即回调
        called = {}

        def fake_start(videos, on_done=None):
            called["videos"] = list(videos)
            if on_done:
                w._garmin_cbs.append(on_done)   # 与真实 _start_garmin_fetch 一致
            w._on_garmin_fetched(True, [rec], "")
            return True

        w._start_garmin_fetch = fake_start
        w._garmin_auto_fetch()
        ok(len(called.get("videos", [])) == 1, "自动下载只针对缺 FIT 的任务")
        ok(cfit in w._garmin_files, "下载的 FIT 进入配对池")
        ok(cfit in w._data_pool(), "_data_pool 包含自动下载的 FIT")
        # 等后台配对完成
        deadline = time.time() + 8
        while time.time() < deadline and not w.task_list[0].get("fit"):
            app.processEvents()
            time.sleep(0.03)
        t = w.task_list[0]
        ok(t.get("fit") and str(Path(t["fit"]).resolve()) == str(cfit.resolve()),
           "自动下载的 FIT 被按时间配对到任务", str(t.get("fit")))
        ok(t.get("auto_offset") is not None and abs(t["auto_offset"]) < 1,
           "配对 offset 正确", str(t.get("auto_offset")))
        # 生成完成后的自动删除（_on_done 入口）
        w._worker = None
        w._on_done(True, "批量完成 1/1")
        app.processEvents()
        ok(not cfit.exists(), "生成完成后自动删除下载的 FIT")
        ok(w.task_list[0].get("fit") is None, "删除后清空任务里的临时配对")
        ok("已自动删除下载的 FIT" in w.log_box.toPlainText(),
           "日志记录自动删除")
        ok((gproj / "数据" / "mine.fit").exists() is False and
           (gproj / "数据").is_dir(), "不误删数据目录（原目录保持）")
        # 注意：上一步用户文件在另一个 proj，这里数据目录本来为空

        # on_start：缺 FIT 且绑定 → 先下载 → 配对 → 再启动批量
        print("\n[E] on_start 串联：下载 → 配对 → 开始生成")
        cfit2 = cdir / "garmin_111_20261225_070000.fit"
        cdir.mkdir(parents=True, exist_ok=True)
        cfit2.write_bytes(b111)
        rec2 = dict(rec, path=cfit2)
        launched = []
        w._launch_batch = lambda: launched.append(True)
        fetch_calls = []

        def fake_start2(videos, on_done=None):
            fetch_calls.append(list(videos))
            if on_done:
                w._garmin_cbs.append(on_done)
            w._on_garmin_fetched(True, [rec2], "")
            return True

        w._start_garmin_fetch = fake_start2
        w.task_list = [{"video": vfile, "fit": None, "offset": None, "status": "等待"}]
        w._reload_task_table()
        w.ck_composite.setChecked(False)
        w.on_start()
        ok(len(fetch_calls) == 1, "缺 FIT 时 on_start 先触发佳明下载")
        deadline = time.time() + 8
        while time.time() < deadline and not launched:
            app.processEvents()
            time.sleep(0.03)
        ok(launched == [True], "下载并配对完成后才启动批量渲染")
        ok(w.task_list[0].get("fit") is not None, "开始前任务已配上 FIT")
        w.task_list[0]["fit"] = None

        # 关闭自动下载 / 解绑后不再触发
        dlg = w._open_garmin_dialog()
        app.processEvents()
        dlg.ck_auto.setChecked(False)
        app.processEvents()
        ok(not w._garmin_auto_enabled(), "关闭自动下载开关生效")
        fetch_calls.clear()
        w.task_list = [{"video": vfile, "fit": None, "offset": None, "status": "等待"}]
        w.on_start()
        app.processEvents()
        ok(not fetch_calls, "关闭自动下载后 on_start 不下载")
        ok(launched == [True, True], "关闭自动下载后直接开始渲染", str(launched))
        dlg.ck_auto.setChecked(True)
        app.processEvents()

        # 解绑
        orig_q = QMessageBox.question
        QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
        try:
            dlg._on_unbind()
        finally:
            QMessageBox.question = orig_q
        app.processEvents()
        acc_after = garmin_sync.load_account(gproj)
        ok(not acc_after["bound"] and not garmin_sync.token_path(gproj).exists(),
           "解绑删除令牌与账号信息")
        ok("未绑定" in w.garmin_lbl.text(), "解绑后左栏恢复未绑定")
        if cfit2.exists():
            cfit2.unlink()
        dlg.close()
        w.close()
    finally:
        sys.modules.pop("garminconnect", None)
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n总计：{PASS} 项通过，{len(FAIL)} 项失败")
    if FAIL:
        for f in FAIL:
            print("  -", f)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
