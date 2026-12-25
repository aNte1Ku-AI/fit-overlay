"""预下载 faster-whisper 模型到项目 models/ 目录（走 HF 国内镜像）。

用法：
    python tests/fetch_model.py large-v3
    python tests/fetch_model.py large-v3 distil-large-v3

下载位置与运行时一致：models/models--Systran--faster-whisper-<name>/
（等价于 WhisperModel(name, download_root="models") 的缓存布局）。
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

# 国内网络：优先走镜像，并禁用 Xet 传输（兼容性更好）
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

_ALLOW = ["config.json", "preprocessor_config.json", "model.bin",
          "tokenizer.json", "vocabulary.*"]


def repo_for(name: str) -> str:
    if "/" in name:
        return name
    return f"Systran/faster-whisper-{name}"


def main(names: list[str]):
    if not names:
        print(__doc__)
        return 1
    models_dir = Path(__file__).resolve().parents[1] / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    print(f"模型目录: {models_dir}")
    print(f"镜像端点: {os.environ['HF_ENDPOINT']}")

    from huggingface_hub import snapshot_download

    for name in names:
        repo = repo_for(name)
        t0 = time.time()
        print(f"\n=== {name}  <-  {repo}")
        try:
            path = snapshot_download(repo, cache_dir=str(models_dir),
                                     allow_patterns=_ALLOW)
        except Exception as e:  # noqa: BLE001
            print(f"[失败] {name}: {type(e).__name__}: {e}")
            print("  可重试；或改用官方源：set HF_ENDPOINT=https://huggingface.co")
            continue
        size = sum(f.stat().st_size for f in Path(path).rglob("*") if f.is_file())
        print(f"[完成] {name}  {size / 2**30:.2f} GB  用时 {time.time() - t0:.0f}s")
        print(f"       {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
