"""在 Windows 桌面创建 fit-overlay 图形界面快捷方式。

纯 ctypes 调用 Windows 官方 IShellLink COM 接口生成标准 .lnk，
不依赖 PowerShell / 第三方脚本，也不需要管理员权限。
"""
from __future__ import annotations

import ctypes
import os
import sys
from ctypes import POINTER, WINFUNCTYPE, c_int, c_ulong, c_ushort, c_void_p
from ctypes.wintypes import BOOL, DWORD, LPWSTR
from pathlib import Path

__all__ = ["create_shortcut", "desktop_dir"]


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", c_ulong), ("Data2", c_ushort), ("Data3", c_ushort),
                ("Data4", ctypes.c_ubyte * 8)]

    def __init__(self, s: str):
        super().__init__()
        r = ctypes.windll.ole32.IIDFromString(s, ctypes.byref(self))
        if r != 0:
            raise OSError(f"IIDFromString failed: {s} ({r})")


_CLSID_ShellLink = "{00021401-0000-0000-C000-000000000046}"
_IID_IShellLinkW = "{000214F9-0000-0000-C000-000000000046}"
_IID_IPersistFile = "{0000010b-0000-0000-C000-000000000046}"


def _vt(obj: c_void_p, idx: int):
    vt = ctypes.cast(obj, POINTER(POINTER(c_void_p)))[0]
    return vt[idx]


def _check(name: str, hr: int) -> None:
    if hr != 0:
        raise OSError(f"{name} 失败: 0x{hr & 0xFFFFFFFF:08X}")


def _create_lnk(target: str, args: str, workdir: str, icon: str,
                desc: str, lnk_path: str) -> None:
    ole32 = ctypes.windll.ole32
    clsid = _GUID(_CLSID_ShellLink)
    iid_link = _GUID(_IID_IShellLinkW)
    iid_file = _GUID(_IID_IPersistFile)

    ole32.CoInitialize(None)
    obj = c_void_p()
    hr = ole32.CoCreateInstance(ctypes.byref(clsid), None, 1,
                                ctypes.byref(iid_link), ctypes.byref(obj))
    _check("CoCreateInstance", hr)
    try:
        setw = WINFUNCTYPE(ctypes.HRESULT, c_void_p, LPWSTR)
        _check("SetPath", setw(_vt(obj, 20))(obj, target))
        _check("SetArguments", setw(_vt(obj, 11))(obj, args))
        _check("SetWorkingDirectory", setw(_vt(obj, 9))(obj, workdir))
        _check("SetDescription", setw(_vt(obj, 7))(obj, desc))
        set_icon = WINFUNCTYPE(ctypes.HRESULT, c_void_p, LPWSTR, c_int)(
            _vt(obj, 17))
        if icon and os.path.isfile(icon):
            _check("SetIconLocation", set_icon(obj, icon, 0))
        set_show = WINFUNCTYPE(ctypes.HRESULT, c_void_p, c_int)(_vt(obj, 15))
        set_show(obj, 1)

        pf = c_void_p()
        qi = WINFUNCTYPE(ctypes.HRESULT, c_void_p, POINTER(_GUID),
                         POINTER(c_void_p))(_vt(obj, 0))
        _check("QI(IPersistFile)", qi(obj, ctypes.byref(iid_file),
                                      ctypes.byref(pf)))
        try:
            save = WINFUNCTYPE(ctypes.HRESULT, c_void_p, LPWSTR, BOOL)(
                _vt(pf, 6))
            _check("Save", save(pf, lnk_path, True))
        finally:
            WINFUNCTYPE(c_ulong, c_void_p)(_vt(pf, 2))(pf)
    finally:
        WINFUNCTYPE(c_ulong, c_void_p)(_vt(obj, 2))(obj)


def desktop_dir() -> Path:
    """当前用户桌面真实路径（兼容桌面被 OneDrive 重定向）。"""
    if os.name != "nt":
        return Path.home() / "Desktop"
    buf = ctypes.create_unicode_buffer(260)
    # CSIDL_DESKTOPDIRECTORY = 0x0010
    r = ctypes.windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, buf)
    if r == 0 and buf.value:
        return Path(buf.value)
    return Path.home() / "Desktop"


def _gui_exe(project: Path) -> str:
    """优先项目 .venv 的 pythonw（无黑窗口），否则用当前解释器对应的 pythonw。"""
    venv_pyw = project / ".venv" / "Scripts" / "pythonw.exe"
    if venv_pyw.is_file():
        return str(venv_pyw)
    exe = Path(sys.executable)
    if exe.name.lower() == "python.exe":
        pw = exe.with_name("pythonw.exe")
        if pw.is_file():
            return str(pw)
    return str(exe)


def create_shortcut(project: Path | str, lnk: str | None = None,
                    name: str = "fit-overlay") -> Path:
    """在桌面（或指定路径）创建启动图形界面的快捷方式，返回 .lnk 路径。"""
    if os.name != "nt":
        raise RuntimeError("桌面快捷方式仅支持 Windows")
    project = Path(project).resolve()
    if not (project / "src" / "fit_overlay").is_dir():
        raise FileNotFoundError(f"不是 fit-overlay 项目目录：{project}")

    if lnk:
        out = Path(lnk).expanduser()
        if out.suffix.lower() != ".lnk":
            out = out.with_suffix(".lnk")
    else:
        out = desktop_dir() / f"{name}.lnk"
    out.parent.mkdir(parents=True, exist_ok=True)

    target = _gui_exe(project)
    icon = project / "icon.ico"
    args = f'-m fit_overlay --project "{project}" gui'
    _create_lnk(
        target=target,
        args=args,
        workdir=str(project),
        icon=str(icon),
        desc="fit-overlay 跑步视频数据叠加工具（图形界面）",
        lnk_path=str(out),
    )
    if not out.is_file():
        raise OSError(f"快捷方式写入后未找到：{out}")
    return out
