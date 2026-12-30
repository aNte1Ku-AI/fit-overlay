"""佳明（Garmin Connect）账号绑定 + 按视频时间自动下载 FIT。

工作方式：
  · 绑定：用邮箱 + 密码经 garminconnect 换登录令牌；令牌存 runtime/garmin_token.json，
    账号信息（邮箱 / 中国区 / 昵称 / 自动开关）存 runtime/garmin_account.json，
    **不保存密码**。支持两步验证（MFA）：先 start_login() 返回 needs_mfa，
    再 finish_login() 提交验证码。
  · 下载：按视频拍摄时间区间（[拍摄开始, 拍摄开始+时长]）查询佳明活动，
    活动区段与任一视频区段有重合（含 60s 时钟容差）就下载其原始 FIT 到
    runtime/garmin_cache/，由调用方交给现有 pairing.plan_tasks 按区段配对。
  · 清理：clear_cache() 只删除 runtime/garmin_cache/ 内的下载文件，
    绝不碰用户自己放到「数据」目录里的 FIT/GPX。
  · garminconnect 延迟导入：没安装时只影响佳明相关功能，其余功能照常可用。
"""
from __future__ import annotations

import gzip
import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from .pairing import TOL, overlap_seconds

TOKEN_NAME = "garmin_token.json"
ACCOUNT_NAME = "garmin_account.json"
CACHE_DIRNAME = "garmin_cache"


class GarminUnavailable(RuntimeError):
    """未安装 garminconnect 或依赖不可用。"""


class GarminAuthError(RuntimeError):
    """佳明登录失败 / 登录已失效。"""


# ---------------------------------------------------------------- 路径与状态
def runtime_dir(project: str | Path) -> Path:
    return Path(project) / "runtime"


def token_path(project: str | Path) -> Path:
    return runtime_dir(project) / TOKEN_NAME


def account_path(project: str | Path) -> Path:
    return runtime_dir(project) / ACCOUNT_NAME


def cache_dir(project: str | Path) -> Path:
    """自动下载的 FIT 临时目录（生成完成后整个清空）。"""
    return runtime_dir(project) / CACHE_DIRNAME


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def load_account(project: str | Path) -> dict:
    """读取本机绑定的佳明账号信息；永远不会包含密码。"""
    data = _read_json(account_path(project))
    acc = {
        "email": str(data.get("email") or ""),
        "is_cn": bool(data.get("is_cn", False)),
        "display_name": str(data.get("display_name") or ""),
        "auto_download": bool(data.get("auto_download", True)),
        "bound": False,
    }
    acc["bound"] = bool(token_path(project).exists() and
                        (acc["email"] or data.get("display_name")))
    return acc


def save_account(project: str | Path, **fields) -> dict:
    """合并保存账号信息（保留已有的 auto_download / 昵称等字段）。"""
    raw = _read_json(account_path(project))
    if "auto_download" not in raw:
        raw["auto_download"] = True
    for k in ("email", "is_cn", "display_name", "auto_download"):
        if k in fields and fields[k] is not None:
            raw[k] = fields[k]
    # 防御：任何意外混入的密码字段都不落盘
    raw.pop("password", None)
    _write_json(account_path(project), raw)
    return load_account(project)


def set_auto_download(project: str | Path, on: bool) -> dict:
    return save_account(project, auto_download=bool(on))


def logout(project: str | Path, remove_account: bool = True) -> None:
    """解绑：删除登录令牌与账号信息（下载缓存由 clear_cache 负责）。"""
    for p in [token_path(project)] + ([account_path(project)] if remove_account else []):
        try:
            p.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass


# ---------------------------------------------------------------- 佳明库封装
def _import_garmin():
    try:
        import garminconnect  # noqa: PLC0415
    except Exception as e:  # noqa: BLE001
        raise GarminUnavailable(
            "未安装佳明登录依赖 garminconnect。请在 fit-overlay 的 Python 环境执行：\n"
            "  pip install garminconnect\n"
            f"（{e}）") from e
    return garminconnect


def available() -> tuple[bool, str]:
    """佳明功能是否可用（garminconnect 是否已安装）。"""
    try:
        _import_garmin()
        return True, ""
    except GarminUnavailable as e:
        return False, str(e)


def _friendly_login_error(e: Exception) -> str:
    msg = str(e)
    low = msg.lower()
    if "too many" in low or "429" in low or "427" in low:
        return "佳明登录尝试过于频繁，请等几分钟后再试"
    if "401" in low or "unauthorized" in low or "invalid" in low or "credential" in low:
        return "佳明邮箱或密码不正确（若账号开了两步验证，请在弹出验证码输入框后填写）"
    if "connect" in low or "timeout" in low or "network" in low or "proxy" in low:
        return f"无法连接佳明服务器（请检查网络）：{msg}"[:300]
    return f"佳明登录失败：{msg}"[:300]


def _profile_info(g, email: str, is_cn: bool) -> dict:
    name = ""
    for attr in ("full_name", "display_name"):
        v = getattr(g, attr, None)
        if v and str(v).strip():
            name = str(v).strip()
            break
    return {"email": email, "is_cn": bool(is_cn), "display_name": name,
            "bound": True}


def start_login(project: str | Path, email: str, password: str,
                is_cn: bool = False) -> dict:
    """用邮箱 + 密码登录并保存令牌。

    返回 {"status": "ok", "account": {...}} 或
        {"status": "mfa", "state": <client_state>}（需要两步验证码，
    接着调 finish_login(project, state, code, email, is_cn)）。
    失败抛 GarminAuthError。
    """
    email = (email or "").strip()
    password = password or ""
    if not email or not password:
        raise GarminAuthError("请填写佳明账号的邮箱和密码")
    gc = _import_garmin()
    tok = token_path(project)
    tok.parent.mkdir(parents=True, exist_ok=True)
    try:
        g = gc.Garmin(email, password, is_cn=bool(is_cn), return_on_mfa=True)
        status, state = g.login(tokenstore=str(tok))
    except GarminAuthError:
        raise
    except Exception as e:  # noqa: BLE001
        raise GarminAuthError(_friendly_login_error(e)) from e
    if status:
        return {"status": "mfa", "state": state}
    _dump_tokens(g, tok)
    info = _profile_info(g, email, is_cn)
    save_account(project, email=email, is_cn=bool(is_cn),
                 display_name=info.get("display_name", ""))
    return {"status": "ok", "account": info}


def finish_login(project: str | Path, state, code: str,
                 email: str = "", is_cn: bool = False) -> dict:
    """提交两步验证码，完成登录并保存令牌。失败抛 GarminAuthError。"""
    code = str(code or "").strip()
    if not code:
        raise GarminAuthError("请输入两步验证码")
    gc = _import_garmin()
    tok = token_path(project)
    try:
        g = gc.Garmin(None, None, is_cn=bool(is_cn), return_on_mfa=True)
        g.resume_login(state, code)
    except GarminAuthError:
        raise
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        low = msg.lower()
        if "code" in low or "mfa" in low or "401" in low or "invalid" in low:
            raise GarminAuthError("验证码不正确或已过期，请重新获取") from e
        raise GarminAuthError(_friendly_login_error(e)) from e
    _dump_tokens(g, tok)
    old = _read_json(account_path(project))
    email = email or str(old.get("email") or "")
    if not is_cn and old.get("is_cn"):
        is_cn = True
    info = _profile_info(g, email, is_cn)
    save_account(project, email=email, is_cn=bool(is_cn),
                 display_name=info.get("display_name", ""))
    return {"status": "ok", "account": info}


def _dump_tokens(g, tok: Path) -> None:
    """把登录令牌写到 token 文件。

    garminconnect 的 return_on_mfa=True 登录路径不会自动落盘令牌，
    这里统一在成功（含验证码后）主动 dump；写不成功视为绑定失败。
    """
    try:
        g.client.dump(str(tok))
    except Exception as e:  # noqa: BLE001
        raise GarminAuthError(f"登录成功但保存登录令牌失败：{e}") from e
    if not tok.exists():
        raise GarminAuthError("登录成功但登录令牌未写入磁盘，请重试")


def _connect(project: str | Path):
    """用已保存的令牌建立佳明连接（不重新输入密码）。"""
    gc = _import_garmin()
    acc = load_account(project)
    tok = token_path(project)
    if not tok.exists():
        raise GarminAuthError("尚未绑定佳明账号，请先在「佳明账号」里绑定")
    try:
        g = gc.Garmin(None, None, is_cn=bool(acc.get("is_cn")),
                      return_on_mfa=True)
        status, _state = g.login(tokenstore=str(tok))
    except Exception as e:  # noqa: BLE001
        raise GarminAuthError(
            "佳明登录已失效，请打开「佳明账号」重新绑定 / 重新登录") from e
    if status:
        raise GarminAuthError("佳明登录需要两步验证，请打开「佳明账号」重新登录")
    return g


# ---------------------------------------------------------------- 纯逻辑
def parse_garmin_time(value) -> float | None:
    """佳明活动时间 → 本地 epoch 秒。

    优先用 startTimeGMT（UTC，无时区后缀按 UTC 解析）；没有时退回
    startTimeLocal（按本机本地时区解析）。
    """
    if not value:
        return None
    s = str(value).strip().replace("T", " ")
    if s.endswith("Z"):
        s = s[:-1]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f"):
        try:
            dt = datetime.strptime(s[:26], fmt)
            return dt.replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(str(value).strip())
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def _local_ts(value) -> float | None:
    """startTimeLocal（本机钟面时间，无时区）→ epoch。"""
    if not value:
        return None
    s = str(value).strip().replace("T", " ")[:19]
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        return None


def activity_span(act: dict) -> tuple[float | None, float | None, float]:
    """佳明活动 → (开始 epoch, 结束 epoch, 时长秒)。"""
    start = parse_garmin_time(act.get("startTimeGMT"))
    if start is None:
        start = _local_ts(act.get("startTimeLocal"))
    dur = act.get("duration")
    if dur is None:
        dur = act.get("elapsedDuration")
    try:
        dur = float(dur or 0.0)
    except (TypeError, ValueError):
        dur = 0.0
    if start is None:
        return None, None, 0.0
    return start, start + max(dur, 0.0), dur


def _sport_key(act: dict) -> str:
    at = act.get("activityType")
    if isinstance(at, dict):
        return str(at.get("typeKey") or at.get("typeId") or "")
    return str(at or "")


def select_activities(activities, spans, tol: float = TOL) -> list[dict]:
    """挑出与任一视频区段有重合的佳明活动，按开始时间升序。

    spans: [{"start": epoch, "duration": 秒, ...}]（可带 "video"）。
    返回标准化后的记录列表（activity_id / start / end / duration /
    name / sport / activity）。
    """
    valid = []
    for sp in spans or []:
        st = sp.get("start")
        if st is None:
            continue
        valid.append((float(st), float(sp.get("duration") or 0.0)))
    if not valid:
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for a in activities or []:
        if not isinstance(a, dict):
            continue
        aid = str(a.get("activityId") or a.get("activity_id") or "").strip()
        if not aid or aid in seen:
            continue
        st, en, dur = activity_span(a)
        if st is None:
            continue
        if not any(overlap_seconds(vst, vdur, st, en, tol=tol) > 0
                   for vst, vdur in valid):
            continue
        seen.add(aid)
        name = str(a.get("activityName") or "").strip()
        out.append({
            "activity_id": aid,
            "start": st,
            "end": en,
            "duration": dur,
            "name": name or _sport_key(a) or aid,
            "sport": _sport_key(a),
            "activity": a,
        })
    out.sort(key=lambda r: (r["start"], r["activity_id"]))
    return out


def extract_fit_bytes(raw: bytes) -> bytes:
    """从佳明下载内容里取出 FIT 字节：兼容 zip（官方原始下载）、gzip 和裸 FIT。"""
    if not raw:
        raise ValueError("下载内容为空")
    data = bytes(raw)
    if data[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = [n for n in z.namelist()
                         if n.lower().endswith(".fit")
                         and not n.endswith("/")]
                if not names:
                    raise ValueError("佳明下载的压缩包里没有 .fit 文件")
                # 多个 FIT 时优先 *_ACTIVITY.fit / 体积最大的
                names.sort(key=lambda n: (0 if "activity" in n.lower() else 1,
                                          -z.getinfo(n).file_size))
                data = z.read(names[0])
        except zipfile.BadZipFile as e:
            raise ValueError(f"下载的压缩包损坏：{e}") from e
    elif data[:2] == b"\x1f\x8b":
        try:
            data = gzip.decompress(data)
        except OSError as e:
            raise ValueError(f"下载的 gzip 文件损坏：{e}") from e
        if data[:4] == b"PK\x03\x04":
            data = extract_fit_bytes(data)
    if b".FIT" not in data[:64]:
        raise ValueError("下载内容不是 FIT 文件")
    return data


def activity_filename(rec: dict) -> str:
    """下载到缓存的 FIT 文件名（活动编号 + 本地开始时间，便于排查）。"""
    try:
        stamp = datetime.fromtimestamp(float(rec["start"])).strftime("%Y%m%d_%H%M%S")
    except (ValueError, OSError, OverflowError, TypeError):
        stamp = "unknown"
    safe_id = "".join(ch for ch in str(rec["activity_id"]) if ch.isalnum())[:24]
    return f"garmin_{safe_id}_{stamp}.fit"


def _download_format(g):
    """garminconnect 的原始下载枚举；测试桩未提供时返回 None。"""
    gm = type(g)
    fmt = getattr(gm, "ActivityDownloadFormat", None)
    if fmt is None:
        return None
    return getattr(fmt, "ORIGINAL", None)


def fetch_fits(project: str | Path, spans, log=None, client=None,
               tol: float = TOL) -> list[dict]:
    """按视频时间区间从佳明下载 FIT 到缓存目录，返回下载记录。

    spans: [{"video": ..., "start": epoch, "duration": 秒}]。只处理带拍摄
    时间的视频；查询日期范围自动向前后各放 1 天覆盖时区/跨天活动，
    拿到活动列表后再按区段精确筛选。
    """
    def _log(m):
        if log:
            log(m)

    valid_spans = [sp for sp in spans or [] if sp.get("start") is not None]
    if not valid_spans:
        _log("没有读到任何视频的拍摄时间，无法按时间下载（可手动放 FIT 文件）")
        return []
    g = client or _connect(project)
    t_min = min(float(sp["start"]) for sp in valid_spans) - 86400.0
    t_max = max(float(sp["start"]) + float(sp.get("duration") or 0.0)
                for sp in valid_spans) + 86400.0
    startdate = datetime.fromtimestamp(t_min).strftime("%Y-%m-%d")
    enddate = datetime.fromtimestamp(t_max).strftime("%Y-%m-%d")
    _log(f"查询佳明活动：{startdate} ~ {enddate}（{len(valid_spans)} 个视频）")
    acts = g.get_activities_by_date(startdate, enddate)
    if not isinstance(acts, list):
        acts = []
    cands = select_activities(acts, valid_spans, tol=tol)
    _log(f"佳明活动 {len(acts)} 条，其中与视频时间重合 {len(cands)} 条")
    if not cands:
        return []
    cdir = cache_dir(project)
    cdir.mkdir(parents=True, exist_ok=True)
    fmt = _download_format(g)
    records: list[dict] = []
    for rec in cands:
        aid = rec["activity_id"]
        path = cdir / activity_filename(rec)
        try:
            if fmt is not None:
                raw = g.download_activity(aid, dl_fmt=fmt)
            else:
                raw = g.download_activity(aid)
            data = extract_fit_bytes(raw)
            path.write_bytes(data)
        except Exception as e:  # noqa: BLE001  单个活动失败不影响其余
            _log(f"下载活动 {aid} 失败：{e}")
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            continue
        rec = dict(rec)
        rec.pop("activity", None)
        rec["path"] = path
        records.append(rec)
        stamp = datetime.fromtimestamp(rec["start"]).strftime("%m-%d %H:%M")
        _log(f"已下载：{stamp} {rec.get('name') or aid}"
             f"（{rec.get('sport') or '运动'}）→ {path.name}")
    return records


def clear_cache(project: str | Path, log=None) -> list[Path]:
    """删除自动下载缓存目录里的所有文件；返回实际删掉的文件列表。

    只动 runtime/garmin_cache/ 内部，绝不碰用户自己的数据文件。
    """
    d = cache_dir(project)
    removed: list[Path] = []
    if not d.is_dir():
        return removed
    try:
        entries = list(d.iterdir())
    except OSError:
        return removed
    for f in entries:
        if f.is_dir():
            continue
        try:
            f.unlink()
            removed.append(f)
        except OSError:
            pass
    try:
        if not any(d.iterdir()):
            d.rmdir()
    except OSError:
        pass
    if removed and log:
        log(f"已删除自动下载的 FIT {len(removed)} 个")
    return removed


def is_cached_file(project: str | Path, path) -> bool:
    """path 是否位于自动下载缓存目录内（用于只清理/改配对自动下载的文件）。"""
    try:
        p = Path(path).resolve()
        c = cache_dir(project).resolve()
        return p == c or c in p.parents
    except OSError:
        return False
