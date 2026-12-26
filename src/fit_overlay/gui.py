"""fit-overlay 图形界面（tkinter）。

功能：文件选择 / FIT 摘要 / 时间轴自动对齐 / 实时预览（原帧·数据图层·进度条·总览）
功能勾选（数据图层 / 字幕 / 进度条）/ 一键流水线（后台线程 + 日志 + 进度 + 停止）。
"""
from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from . import __version__
from .aligner import align
from .composite import composite, pick_encoder
from .ffutil import FFmpeg, VIDEO_EXTS as _VIDEO_EXTS
from .fit_reader import RunData, read_run
from .layout_model import sport_label
from .overlay_renderer import OverlayRenderer
from .progressbar import ProgressBarRenderer
from .subtitles import transcribe

_DATA_EXTS = (".fit", ".gpx")
_PREVIEW_W = 600          # 预览图最大宽度
_PREVIEW_H = 420          # 预览图最大高度
_DEFAULT_PROJECT = Path(__file__).resolve().parents[2]

_MODELS = ["tiny", "base", "small", "medium", "large-v3"]
_LANGS = ["zh", "en", "ja", "auto"]

# tkinter 在 managed Python 中可能缺失，运行时由 _ensure_tkinter_runtime 注入
tk = None
ttk = None
filedialog = None


@dataclass
class Cfg:
    """一次流水线的全部参数（点击开始时从界面快照）。"""
    video: Path
    fit: Path
    offset: float | None
    fps: float
    codec: str
    clean_frames: bool
    do_overlay: bool
    do_subs: bool
    subs_model: str
    subs_lang: str
    subs_shift: float
    initial_prompt: str
    do_progress: bool
    prog_mode: str
    prog_label: str
    out_name: str
    encoder: str
    cq: int
    burn_subs: bool
    layer_only: bool


class App:
    def __init__(self, root: tk.Tk, project: Path | None = None):
        _ensure_tkinter_runtime()
        self.root = root
        self.root.title(f"fit-overlay 跑步数据叠加工具 v{__version__}")
        self.root.geometry("1240x880")
        self.root.minsize(1080, 780)

        self.project = Path(project or _DEFAULT_PROJECT).resolve()
        self.ff = FFmpeg()
        self.layout = self._load_layout()
        self.run: RunData | None = None
        self.meta = None

        self.msg_q: queue.Queue = queue.Queue()
        self.stop_event = threading.Event()
        self.worker: threading.Thread | None = None

        self._build_vars()
        self._build_ui()
        self._refresh_file_lists()
        self.root.after(120, self._poll_queue)
        self.log(f"项目目录: {self.project}")
        self.log(f"ffmpeg: {self.ff.exe}")

    # ---------------------------------------------------------------- 基础
    def _load_layout(self) -> dict:
        import json
        p = self.project / "layout.json"
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception as e:
                self._pending_err = e
        return {}

    def log(self, msg: str):
        self.log_box.configure(state="normal")
        self.log_box.insert("end", msg + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    # ---------------------------------------------------------------- 变量
    def _build_vars(self):
        sub_cfg = self.layout.get("subtitles") or {}
        out_cfg = self.layout.get("output") or {}

        self.project_var = tk.StringVar(value=str(self.project))
        self.video_var = tk.StringVar()
        self.fit_var = tk.StringVar()
        self.fit_summary = tk.StringVar(value="（选择数据文件后显示摘要）")
        self.offset_var = tk.StringVar(value="")
        self.align_var = tk.StringVar(value="（点击「自动对齐」计算偏移）")
        self.preview_var = tk.DoubleVar(value=0.0)

        self.do_overlay = tk.BooleanVar(value=True)
        self.fps_var = tk.DoubleVar(value=float(self.layout.get("fps", 1)))
        self.codec_var = tk.StringVar(value="qtrle")
        self.clean_frames = tk.BooleanVar(value=False)

        self.do_subs = tk.BooleanVar(value=False)
        self.subs_model = tk.StringVar(value=sub_cfg.get("model", "medium"))
        self.subs_lang = tk.StringVar(value=sub_cfg.get("language", "zh"))
        self.subs_shift = tk.DoubleVar(value=0.0)
        self.initial_prompt = tk.StringVar(
            value=sub_cfg.get("initial_prompt", ""))

        self.do_progress = tk.BooleanVar(value=True)
        self.prog_mode = tk.StringVar(
            value=(self.layout.get("progress") or {}).get("mode", "distance"))
        self.prog_label = tk.StringVar(
            value=(self.layout.get("progress") or {}).get("label", "distance"))

        self.out_name = tk.StringVar(value="")
        self.encoder = tk.StringVar(value=out_cfg.get("encoder", "auto"))
        self.cq_var = tk.IntVar(value=int(out_cfg.get("cq", 23)))
        self.burn_subs = tk.BooleanVar(value=True)
        self.layer_only = tk.BooleanVar(value=False)

        # 预览叠加选项
        self.prev_overlay = tk.BooleanVar(value=True)
        self.prev_progress = tk.BooleanVar(value=True)

        self.progress_var = tk.IntVar(value=0)
        self.status_var = tk.StringVar(value="就绪")

    # ---------------------------------------------------------------- 界面
    def _build_ui(self):
        # 顶部：项目目录
        top = ttk.Frame(self.root, padding=(10, 8))
        top.pack(fill="x")
        ttk.Label(top, text="项目目录:").pack(side="left")
        ttk.Entry(top, textvariable=self.project_var, width=70).pack(
            side="left", padx=4)
        ttk.Button(top, text="浏览…", command=self.on_browse_project).pack(
            side="left")
        ttk.Button(top, text="打开文件夹", command=self.on_open_project).pack(
            side="left", padx=(6, 0))

        # 中部：左参数面板 | 右预览
        paned = ttk.PanedWindow(self.root, orient="horizontal")
        paned.pack(fill="both", expand=True, padx=10, pady=4)

        left = ttk.Frame(paned, padding=6)
        paned.add(left, weight=3)
        self._build_left(left)

        right = ttk.Frame(paned, padding=6)
        paned.add(right, weight=4)
        self._build_right(right)

        # 底部：日志 + 进度
        bottom = ttk.Frame(self.root, padding=(10, 4))
        bottom.pack(fill="x")
        self.log_box = tk.Text(bottom, height=9, wrap="word",
                               state="disabled", font=("Consolas", 9))
        sb = ttk.Scrollbar(bottom, command=self.log_box.yview)
        self.log_box.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log_box.pack(fill="x")
        prog_row = ttk.Frame(bottom)
        prog_row.pack(fill="x", pady=(4, 0))
        ttk.Progressbar(prog_row, variable=self.progress_var, maximum=100,
                        length=500).pack(side="left")
        ttk.Label(prog_row, textvariable=self.status_var).pack(
            side="left", padx=8)

    # ---------------------------------------------------------------- 左面板
    def _build_left(self, parent: ttk.Frame):
        # --- 输入
        f_in = ttk.LabelFrame(parent, text=" ① 输入 ", padding=8)
        f_in.pack(fill="x", pady=(0, 8))
        ttk.Label(f_in, text="视频文件").grid(row=0, column=0, sticky="w")
        self.video_cb = ttk.Combobox(f_in, textvariable=self.video_var,
                                     width=26)
        self.video_cb.grid(row=0, column=1, padx=4, sticky="ew")
        self.video_cb.bind("<<ComboboxSelected>>", lambda e: self.on_pick_video())
        ttk.Button(f_in, text="浏览…", width=8,
                   command=lambda: self._browse_file("video")).grid(
            row=0, column=2)

        ttk.Label(f_in, text="数据文件").grid(row=1, column=0, sticky="w",
                                              pady=(4, 0))
        self.fit_cb = ttk.Combobox(f_in, textvariable=self.fit_var, width=26)
        self.fit_cb.grid(row=1, column=1, padx=4, pady=(4, 0), sticky="ew")
        self.fit_cb.bind("<<ComboboxSelected>>", lambda e: self.on_pick_fit())
        ttk.Button(f_in, text="浏览…", width=8,
                   command=lambda: self._browse_file("data")).grid(
            row=1, column=2, pady=(4, 0))

        ttk.Label(f_in, textvariable=self.fit_summary, wraplength=330,
                  foreground="#666").grid(row=2, column=0, columnspan=3,
                                          sticky="w", pady=(4, 0))

        r = ttk.Frame(f_in)
        r.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        ttk.Button(r, text="自动对齐", command=self.on_align).pack(side="left")
        ttk.Label(r, text="偏移(s)").pack(side="left", padx=(8, 2))
        ttk.Entry(r, textvariable=self.offset_var, width=8).pack(side="left")
        ttk.Label(f_in, textvariable=self.align_var, wraplength=330,
                  foreground="#0a7").grid(row=4, column=0, columnspan=3,
                                          sticky="w", pady=(2, 0))

        r2 = ttk.Frame(f_in)
        r2.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        ttk.Label(r2, text="预览秒").pack(side="left")
        ttk.Spinbox(r2, from_=0, to=99999, width=7,
                    textvariable=self.preview_var).pack(side="left", padx=4)
        ttk.Button(r2, text="刷新预览", command=self.refresh_preview).pack(
            side="left")
        f_in.columnconfigure(1, weight=1)

        # --- 功能选择
        f_fn = ttk.LabelFrame(parent, text=" ② 功能选择 ", padding=8)
        f_fn.pack(fill="x", pady=(0, 8))
        ttk.Checkbutton(f_fn, text="数据图层（地图+曲线+大字）",
                        variable=self.do_overlay,
                        command=self._sync_fn_state).pack(anchor="w")
        row = ttk.Frame(f_fn)
        row.pack(fill="x", padx=(18, 0))
        ttk.Label(row, text="帧率").pack(side="left")
        ttk.Spinbox(row, from_=0.5, to=10, increment=0.5, width=5,
                    textvariable=self.fps_var).pack(side="left", padx=4)
        ttk.Label(row, text="编码").pack(side="left", padx=(8, 0))
        ttk.Combobox(row, textvariable=self.codec_var, width=6,
                     values=["qtrle", "png"], state="readonly").pack(
            side="left", padx=4)
        ttk.Checkbutton(row, text="清理中间帧",
                        variable=self.clean_frames).pack(side="left", padx=8)

        ttk.Checkbutton(f_fn, text="语音字幕（Whisper）",
                        variable=self.do_subs,
                        command=self._sync_fn_state).pack(anchor="w",
                                                          pady=(6, 0))
        row = ttk.Frame(f_fn)
        row.pack(fill="x", padx=(18, 0))
        ttk.Label(row, text="模型").pack(side="left")
        ttk.Combobox(row, textvariable=self.subs_model, width=10,
                     values=_MODELS, state="readonly").pack(side="left",
                                                            padx=4)
        ttk.Label(row, text="语言").pack(side="left", padx=(8, 0))
        ttk.Combobox(row, textvariable=self.subs_lang, width=5,
                     values=_LANGS, state="readonly").pack(side="left",
                                                           padx=4)
        ttk.Label(row, text="平移(s)").pack(side="left", padx=(8, 0))
        ttk.Spinbox(row, from_=-120, to=120, width=6,
                    textvariable=self.subs_shift).pack(side="left", padx=4)
        self.subs_row = row
        row2 = ttk.Frame(f_fn)
        row2.pack(fill="x", padx=(18, 0), pady=(2, 0))
        ttk.Label(row2, text="提示词").pack(side="left")
        ttk.Entry(row2, textvariable=self.initial_prompt,
                  width=30).pack(side="left", padx=4, fill="x", expand=True)
        self.subs_row2 = row2

        ttk.Checkbutton(f_fn, text="自定义进度条",
                        variable=self.do_progress,
                        command=self._sync_fn_state).pack(anchor="w",
                                                          pady=(6, 0))
        row = ttk.Frame(f_fn)
        row.pack(fill="x", padx=(18, 0))
        ttk.Label(row, text="模式").pack(side="left")
        ttk.Combobox(row, textvariable=self.prog_mode, width=9,
                     values=["time", "distance", "percent"],
                     state="readonly").pack(side="left", padx=4)
        ttk.Label(row, text="标签").pack(side="left", padx=(8, 0))
        ttk.Combobox(row, textvariable=self.prog_label, width=9,
                     values=["distance", "time", "percent", "pace", "none"],
                     state="readonly").pack(side="left", padx=4)
        self.prog_row = row

        # --- 输出
        f_out = ttk.LabelFrame(parent, text=" ③ 输出与合成 ", padding=8)
        f_out.pack(fill="x", pady=(0, 8))
        ttk.Label(f_out, text="输出名").pack(side="left")
        ttk.Entry(f_out, textvariable=self.out_name,
                  width=30).pack(side="left", padx=4, fill="x", expand=True)
        row = ttk.Frame(f_out)
        row.pack(fill="x", pady=(4, 0))
        ttk.Label(row, text="编码").pack(side="left")
        ttk.Combobox(row, textvariable=self.encoder, width=11,
                     values=["auto", "h264_nvenc", "h264_amf", "h264_qsv",
                             "libx264", "av1_nvenc"],
                     state="readonly").pack(side="left", padx=4)
        ttk.Label(row, text="CQ").pack(side="left", padx=(8, 0))
        ttk.Spinbox(row, from_=14, to=30, width=5,
                    textvariable=self.cq_var).pack(side="left", padx=4)
        ttk.Checkbutton(row, text="烧录字幕",
                        variable=self.burn_subs).pack(side="left", padx=8)
        ttk.Checkbutton(f_out, text="只生成图层不合成",
                        variable=self.layer_only).pack(anchor="w", pady=(2, 0))

        # --- 执行
        f_run = ttk.Frame(parent, padding=(0, 4))
        f_run.pack(fill="x")
        self.btn_start = ttk.Button(f_run, text="▶ 开始处理",
                                    command=self.on_start)
        self.btn_start.pack(side="left", fill="x", expand=True)
        self.btn_stop = ttk.Button(f_run, text="■ 停止", command=self.on_stop,
                                   state="disabled")
        self.btn_stop.pack(side="left", padx=(6, 0))
        self._sync_fn_state()

    # ---------------------------------------------------------------- 右预览
    def _build_right(self, parent: ttk.Frame):
        bar = ttk.Frame(parent)
        bar.pack(fill="x", pady=(0, 4))
        ttk.Label(bar, text="预览叠加:").pack(side="left")
        ttk.Checkbutton(bar, text="数据图层", variable=self.prev_overlay,
                        command=self.refresh_preview).pack(side="left")
        ttk.Checkbutton(bar, text="进度条", variable=self.prev_progress,
                        command=self.refresh_preview).pack(side="left")
        ttk.Label(bar, text="（点「刷新预览」或改选项后自动更新）",
                  foreground="#999").pack(side="left", padx=8)

        self.nb = ttk.Notebook(parent)
        self.nb.pack(fill="both", expand=True)
        self.tab_labels: dict[str, ttk.Label] = {}
        for key, title in [("overview", "总览（叠加效果）"),
                           ("base", "原始帧"),
                           ("layer", "数据图层"),
                           ("progress", "进度条")]:
            frame = ttk.Frame(self.nb)
            self.nb.add(frame, text=title)
            lbl = ttk.Label(frame, anchor="center")
            lbl.pack(fill="both", expand=True)
            self.tab_labels[key] = lbl

    # ---------------------------------------------------------------- 工具
    def _resolve_video(self, name: str) -> Path:
        p = Path(name)
        if p.is_absolute():
            return p
        for c in (self.project / "视频" / name, self.project / name):
            if c.exists():
                return c
        return self.project / "视频" / name

    def _resolve_data(self, name: str) -> Path:
        p = Path(name)
        if p.is_absolute():
            return p
        for c in (self.project / "数据" / name, self.project / name):
            if c.exists():
                return c
        return self.project / "数据" / name

    def _scan(self, sub: str, exts: tuple) -> list[str]:
        d = self.project / sub
        if not d.is_dir():
            return []
        return sorted(f.name for f in d.iterdir()
                      if f.suffix.lower() in exts)

    def _refresh_file_lists(self):
        self.video_cb.configure(values=self._scan("视频", _VIDEO_EXTS))
        self.fit_cb.configure(values=self._scan("数据", _DATA_EXTS))
        if not self.video_var.get():
            vs = self._scan("视频", _VIDEO_EXTS)
            if vs:
                self.video_var.set(vs[0])
                self.on_pick_video(auto=True)
        if not self.fit_var.get():
            fs = self._scan("数据", _DATA_EXTS)
            if fs:
                self.fit_var.set(fs[0])
                self.on_pick_fit(auto=True)

    def _browse_file(self, kind: str):
        if kind == "video":
            p = filedialog.askopenfilename(
                title="选择视频", initialdir=str(self.project / "视频"),
                filetypes=[("视频", "*" + " *".join(_VIDEO_EXTS))])
            if p:
                self.video_var.set(p)
                self.on_pick_video()
        else:
            p = filedialog.askopenfilename(
                title="选择 FIT/GPX", initialdir=str(self.project / "数据"),
                filetypes=[("数据", "*" + " *".join(_DATA_EXTS))])
            if p:
                self.fit_var.set(p)
                self.on_pick_fit()

    def on_browse_project(self):
        p = filedialog.askdirectory(title="选择项目目录",
                                    initialdir=str(self.project))
        if p:
            self.project_var.set(p)
            self.project = Path(p).resolve()
            self.layout = self._load_layout()
            self.log(f"切换项目目录: {self.project}")
            self._refresh_file_lists()

    def on_open_project(self):
        import subprocess
        subprocess.Popen(f'explorer "{self.project}"')

    # ---------------------------------------------------------------- 选择联动
    def on_pick_video(self, auto: bool = False):
        name = self.video_var.get()
        if not name:
            return
        try:
            self.meta = self.ff.probe(self._resolve_video(name))
            self.log(f"[视频] {name}  {self.meta.width}x{self.meta.height}  "
                     f"{self.meta.duration:.1f}s  {self.meta.fps:g}fps")
            if not self.out_name.get():
                self.out_name.set(f"{Path(name).stem}_final.mp4")
            self.preview_var.set(round(self.meta.duration / 2, 1))
            if not auto:
                self.on_align()
        except Exception as e:
            self.log(f"[错误] {e}")

    def on_pick_fit(self, auto: bool = False):
        name = self.fit_var.get()
        if not name:
            return
        try:
            self.run = read_run(self._resolve_data(name))
            self._update_fit_summary(self.run)
            self.log(f"[数据] {name}  {self.run.total_distance / 1000:.2f}km  "
                     f"{RunData.fmt_time(self.run.total_time)}  "
                     f"平均心率 {self.run.avg_hr:.0f}bpm")
        except Exception as e:
            self.log(f"[错误] {e}")

    def _update_fit_summary(self, run: RunData):
        sport = getattr(run, "sport", "running")
        metric = (f"均速 {run.avg_speed_kmh:.1f}km/h" if sport == "cycling"
                  else f"均配 {RunData.fmt_pace(run.avg_speed)}")
        self.fit_summary.set(
            f"{sport_label(sport)} · {run.total_distance / 1000:.2f}km · "
            f"{RunData.fmt_time(run.total_time)} · {metric} · "
            f"均心率 {run.avg_hr:.0f}bpm · {len(run.samples)} 点")

    def on_align(self):
        if not self.video_var.get() or not self.fit_var.get():
            self.log("[提示] 先选择视频和数据文件")
            return
        try:
            if self.run is None:
                self.run = read_run(self._resolve_data(self.fit_var.get()))
            if self.meta is None:
                self.meta = self.ff.probe(self._resolve_video(
                    self.video_var.get()))
            al = align(str(self._resolve_video(self.video_var.get())),
                       self.run, offset=None, meta=self.meta)
            self.offset_var.set(f"{al.offset:+.1f}")
            self.align_var.set(al.describe())
            self.log(f"[对齐] {al.describe()}")
            self.refresh_preview()
        except Exception as e:
            self.log(f"[错误] {e}")

    def _sync_fn_state(self):
        st = "normal" if self.do_subs.get() else "disabled"
        for w in self.subs_row.winfo_children():
            w.configure(state=st)
        for w in self.subs_row2.winfo_children():
            w.configure(state=st)
        self.burn_subs_state = self.do_subs.get()
        st = "normal" if self.do_progress.get() else "disabled"
        for w in self.prog_row.winfo_children():
            w.configure(state=st)

    # ---------------------------------------------------------------- 预览
    def refresh_preview(self):
        name = self.video_var.get()
        if not name:
            return
        self.log("[预览] 渲染中…")
        self.root.update_idletasks()
        try:
            vpath = self._resolve_video(name)
            if self.meta is None or self.meta.path != str(vpath):
                self.meta = self.ff.probe(vpath)
            if self.run is None and self.fit_var.get():
                self.run = read_run(self._resolve_data(self.fit_var.get()))
        except Exception as e:
            self.log(f"[预览] 失败: {e}")
            return

        try:
            offset_txt = self.offset_var.get().strip()
            offset = float(offset_txt) if offset_txt else 0.0
            t_video = min(max(0.0, float(self.preview_var.get())),
                          self.meta.duration)

            tmp = self.project / "图层" / "_preview_base.png"
            tmp.parent.mkdir(parents=True, exist_ok=True)
            self.ff.extract_frame(vpath, t_video, tmp)
            base = Image.open(tmp).convert("RGBA")

            # 进度条配置（界面值覆盖 layout）
            layout2 = dict(self.layout)
            prog_cfg = dict(layout2.get("progress") or {})
            prog_cfg["mode"] = self.prog_mode.get()
            prog_cfg["label"] = self.prog_label.get()
            layout2["progress"] = prog_cfg

            layer_ov = layer_pb = None
            if self.run is not None:
                r = OverlayRenderer(self.run, self.layout, canvas=base.size)
                layer_ov = r.render_frame(t_video - offset)
                pr = ProgressBarRenderer(self.meta.duration, layout2,
                                         canvas=base.size, run=self.run,
                                         offset=offset)
                layer_pb = pr.render_frame(t_video)

            def with_layers(*ls):
                img = base.copy()
                for l in ls:
                    if l is not None:
                        img.alpha_composite(l)
                return img

            self._show_image(self.tab_labels["base"], base.copy())
            self._show_image(self.tab_labels["layer"],
                             with_layers(layer_ov))
            self._show_image(self.tab_labels["progress"],
                             with_layers(layer_pb))
            self._show_image(self.tab_labels["overview"],
                             with_layers(layer_ov if self.prev_overlay.get()
                                         else None,
                                         layer_pb if self.prev_progress.get()
                                         else None))
            self.log(f"[预览] t={t_video:.1f}s  offset={offset:+.1f}s  "
                     f"跑步 {t_video - offset:.0f}s")
        except Exception as e:
            self.log(f"[预览] 失败: {e}")

    def _show_image(self, label: ttk.Label, img: Image.Image):
        from PIL import ImageTk
        w, h = img.size
        scale = min(_PREVIEW_W / w, _PREVIEW_H / h, 1.0)
        if scale < 1.0:
            img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))),
                             Image.LANCZOS)
        photo = ImageTk.PhotoImage(img)
        label.configure(image=photo)
        label.image = photo  # 防 GC

    # ---------------------------------------------------------------- 流水线
    def _collect_cfg(self) -> Cfg:
        off_txt = self.offset_var.get().strip()
        return Cfg(
            video=self._resolve_video(self.video_var.get()),
            fit=self._resolve_data(self.fit_var.get()),
            offset=float(off_txt) if off_txt else None,
            fps=float(self.fps_var.get()),
            codec=self.codec_var.get(),
            clean_frames=self.clean_frames.get(),
            do_overlay=self.do_overlay.get(),
            do_subs=self.do_subs.get(),
            subs_model=self.subs_model.get(),
            subs_lang=self.subs_lang.get(),
            subs_shift=float(self.subs_shift.get()),
            initial_prompt=self.initial_prompt.get().strip() or None,
            do_progress=self.do_progress.get(),
            prog_mode=self.prog_mode.get(),
            prog_label=self.prog_label.get(),
            out_name=self.out_name.get().strip(),
            encoder=self.encoder.get(),
            cq=int(self.cq_var.get()),
            burn_subs=self.burn_subs.get() and self.do_subs.get(),
            layer_only=self.layer_only.get(),
        )

    def on_start(self):
        if self.worker and self.worker.is_alive():
            return
        cfg = self._collect_cfg()
        if not cfg.video.exists():
            self.log(f"[错误] 视频不存在: {cfg.video}")
            return
        if not cfg.fit.exists():
            self.log(f"[错误] 数据文件不存在: {cfg.fit}")
            return
        if cfg.layer_only is False and not cfg.out_name:
            self.log("[错误] 请填写输出文件名")
            return
        self.stop_event.clear()
        self.progress_var.set(0)
        self.btn_start.configure(state="disabled")
        self.btn_stop.configure(state="normal")
        self.status_var.set("处理中…")
        self.worker = threading.Thread(target=self._run_pipeline,
                                       args=(cfg,), daemon=True)
        self.worker.start()

    def on_stop(self):
        self.stop_event.set()
        self.status_var.set("正在停止…")
        self.log("[停止] 已请求停止（当前步骤完成后退出）")

    def _check_stop(self):
        if self.stop_event.is_set():
            raise RuntimeError("已被用户停止")

    def _run_pipeline(self, cfg: Cfg):
        q = self.msg_q

        def log(m):
            q.put(("log", m))

        def prog(frac, text=""):
            q.put(("prog", min(1.0, max(0.0, frac)), text))

        def stage_prog(base, span, desc):
            def cb(done, total):
                self._check_stop()
                prog(base + span * done / max(1, total),
                     f"{desc} {done}/{total}")
            return cb

        t0 = time.time()
        try:
            run = read_run(cfg.fit)
            meta = self.ff.probe(cfg.video)
            al = align(str(cfg.video), run, offset=cfg.offset, meta=meta)
            log(f"[对齐] {al.describe()}")
            log(f"[信息] {meta.width}x{meta.height} {meta.duration:.0f}s  "
                f"FIT {run.total_distance / 1000:.2f}km/"
                f"{RunData.fmt_time(run.total_time)}")
            stem = cfg.video.stem
            layers: list[Path] = []

            # 1) 数据图层
            if cfg.do_overlay:
                frames = self.project / "图层" / f"{stem}_frames"
                mov = self.project / "图层" / f"{stem}_overlay.mov"
                renderer = OverlayRenderer(run, self.layout,
                                           canvas=(meta.width, meta.height))
                t1 = time.time()
                n = renderer.render_sequence(0.0, meta.duration, cfg.fps,
                                             frames,
                                             progress_cb=stage_prog(
                                                 0.0, 0.45, "渲染数据图层"),
                                             t_offset=al.offset)
                self._check_stop()
                self.ff.encode_alpha(frames, n, mov, fps=cfg.fps,
                                     codec=cfg.codec)
                if cfg.clean_frames:
                    for f in sorted(frames.glob("*.png")):
                        f.unlink()
                    frames.rmdir()
                layers.append(mov)
                log(f"[图层] {n} 帧 ({time.time() - t1:.1f}s) → {mov}")
                prog(0.48)

            # 2) 字幕
            ass_path = None
            if cfg.do_subs:
                prefix = self.project / "图层" / stem
                srt, ass, segs = transcribe(
                    cfg.video, prefix, model=cfg.subs_model,
                    language=cfg.subs_lang, shift=cfg.subs_shift, ff=self.ff,
                    initial_prompt=cfg.initial_prompt,
                    need_ass=bool(cfg.burn_subs),
                    progress_cb=lambda m: log(f"[字幕] {m}"))
                self._check_stop()
                ass_path = ass
                log(f"[字幕] {len(segs)} 条 → {srt}" if srt is not None
                    else "[字幕] 未识别到语音，未生成字幕文件")
                prog(0.72)

            # 3) 进度条
            if cfg.do_progress:
                layout2 = dict(self.layout)
                prog_cfg = dict(layout2.get("progress") or {})
                prog_cfg["mode"] = cfg.prog_mode
                prog_cfg["label"] = cfg.prog_label
                layout2["progress"] = prog_cfg
                pframes = self.project / "图层" / f"{stem}_progress_frames"
                pmov = self.project / "图层" / f"{stem}_progress.mov"
                pr = ProgressBarRenderer(meta.duration, layout2,
                                         canvas=(meta.width, meta.height),
                                         run=run, offset=al.offset)
                t1 = time.time()
                pn = pr.render_sequence(cfg.fps, pframes,
                                        progress_cb=stage_prog(
                                            0.72, 0.18, "渲染进度条"))
                self._check_stop()
                self.ff.encode_alpha(pframes, pn, pmov, fps=cfg.fps)
                if cfg.clean_frames:
                    for f in sorted(pframes.glob("*.png")):
                        f.unlink()
                    pframes.rmdir()
                layers.append(pmov)
                log(f"[进度条] {pn} 帧 ({cfg.prog_mode}) "
                    f"({time.time() - t1:.1f}s) → {pmov}")
                prog(0.92)

            if cfg.layer_only:
                q.put(("done", True, "图层生成完成（未合成）"))
                return

            # 4) 合成
            out = self.project / "素材" / cfg.out_name
            out.parent.mkdir(parents=True, exist_ok=True)
            enc = pick_encoder(self.ff, cfg.encoder)
            burn = ass_path if cfg.burn_subs else None
            log(f"[合成] 编码器 {enc}  图层 {len(layers)} 层  "
                f"{'烧录字幕' if burn else '不烧录字幕'}")
            composite(cfg.video, layers, out, burn_ass=burn,
                      encoder=cfg.encoder, cq=cfg.cq, ff=self.ff)
            prog(1.0)
            q.put(("done", True,
                   f"全部完成 → {out}（{time.time() - t0:.0f}s）"))
        except Exception as e:
            q.put(("log", f"[错误] {e}"))
            q.put(("done", False, f"失败: {e}"))

    # ---------------------------------------------------------------- 队列轮询
    def _poll_queue(self):
        try:
            while True:
                msg = self.msg_q.get_nowait()
                kind = msg[0]
                if kind == "log":
                    self.log(msg[1])
                elif kind == "prog":
                    self.progress_var.set(int(msg[1] * 100))
                    self.status_var.set(msg[2] or "处理中…")
                elif kind == "done":
                    self._on_done(msg[1], msg[2])
        except queue.Empty:
            pass
        self.root.after(120, self._poll_queue)

    def _on_done(self, ok: bool, text: str):
        self.btn_start.configure(state="normal")
        self.btn_stop.configure(state="disabled")
        self.status_var.set(text)
        self.log(f"[完成] {text}" if ok else f"[失败] {text}")
        if ok:
            self.root.bell()
            if not self.layer_only.get() and self.out_name.get():
                out = self.project / "素材" / self.out_name.get()
                if out.exists():
                    self.log(f"输出文件: {out}")


def _ensure_tkinter_runtime():
    """managed Python 无 tkinter 时，从项目 runtime/ 注入（自包含，不依赖系统环境）。

    运行时文件来自同 ABI（cp313）的官方 Python：tkinter/ 包、_tkinter.pyd、
    tcl86t.dll / tk86t.dll / zlib1.dll（与 pyd 同目录供 DLL 搜索）、tcl/ 脚本库。
    成功后把 tk / ttk / filedialog 写入模块全局（本模块不在顶部 import tkinter，
    避免注入前导入失败）。
    """
    global tk, ttk, filedialog
    try:
        import tkinter as _tk
        from tkinter import ttk as _ttk, filedialog as _fd
        tk, ttk, filedialog = _tk, _ttk, _fd
        return
    except ImportError:
        pass
    import os
    import sys
    rt = Path(__file__).resolve().parents[2] / "runtime"
    if not (rt / "tkinter" / "__init__.py").exists():
        raise RuntimeError(
            f"当前 Python 无 tkinter，且项目运行时缺失: {rt}\n"
            "请从官方 Python 3.13 拷贝 tkinter/ 包、_tkinter.pyd、"
            "tcl86t.dll、tk86t.dll、zlib1.dll、tcl/ 到该目录")
    os.environ.setdefault("TCL_LIBRARY", str(rt / "tcl" / "tcl8.6"))
    os.environ.setdefault("TK_LIBRARY", str(rt / "tcl" / "tk8.6"))
    if str(rt) not in sys.path:
        sys.path.insert(0, str(rt))
    import tkinter as _tk
    from tkinter import ttk as _ttk, filedialog as _fd
    tk, ttk, filedialog = _tk, _ttk, _fd
    print(f"[GUI] 使用项目自带 tkinter 运行时: {rt}")


def main(project: Path | None = None) -> int:
    _ensure_tkinter_runtime()
    root = tk.Tk()
    App(root, project)
    root.mainloop()
    return 0
