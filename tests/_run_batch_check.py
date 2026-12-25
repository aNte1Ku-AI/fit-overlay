# -*- coding: utf-8 -*-
"""临时端到端验证脚本：单图层交付（数据挂件 + 进度条合并）。

spawn 子进程会重新导入本文件，所以任务必须放在 if __name__ == "__main__" 里。
"""
import json
from pathlib import Path

from fit_overlay.pipeline import run_batch

HERE = Path(__file__).resolve().parent.parent


def main():
    layout = json.load(open(HERE / "layout.json", encoding="utf-8"))
    D = Path(r"E:\跑步素材\数据")
    V = Path(r"E:\跑步素材\视频")
    tasks = [
        {"number": "93", "video": V / "DJI_20261022190752_0002_D.MP4",
         "fit": D / "653831163_ACTIVITY.fit"},
    ]
    opts = dict(do_subs=False, do_overlay=True, do_progress=True, fps=1.0,
                single_layer=True, write_notes=False, clean_frames=True,
                preview_clip=False)
    res = run_batch(str(HERE), tasks, layout, opts,
                    log=lambda m: print(m, flush=True),
                    prog=lambda f, t: None, should_stop=lambda: False)
    print("\n==== 完成", res["ok"], "/", res["total"], "====")
    for r in res["rows"]:
        print(r["number"], r.get("error") or f"offset={r.get('offset')}")


if __name__ == "__main__":
    main()
