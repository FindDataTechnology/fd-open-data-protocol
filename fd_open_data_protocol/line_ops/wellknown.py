"""线自描述端点 `/.well-known/line-manifest.json`（公开、免鉴权、零网络）。

为什么在鉴权门**之前**应答：平台/客户在未持有本线凭据时，也要能读到「这条线认哪些
钥匙」。放在门后会让未开通的客户连自描述都拿不到。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

WELL_KNOWN_PATH = "/.well-known/line-manifest.json"
LINE_MANIFEST_ENV = "LINE_MANIFEST_PATH"
#: 清单是运行期契约：改一次要生效，但不能让边缘缓存长期撒谎。
MANIFEST_CACHE_CONTROL = "public, max-age=300"


def manifest_candidates(anchor: Path | str | None = None, *, up: tuple[int, ...] = (1,)) -> list[Path]:
    """按优先级列出可能放清单的位置（`LINE_MANIFEST_PATH` 一项即封顶）。

    为什么要链而不是一条：**pip 装进去的包与源码树的 `__file__` 不同**。镜像是
    console script 起的，`__file__` 落在 site-packages，`parents[1]` 根本不是仓根——
    清单就在 `/app/line-manifest.json` 却读不到（lex 线 2026-11-11 真机 404，
    源码运行验不出来）。所以源码树、CWD（镜像 WORKDIR）、与包同级三处依次找。

    :param anchor: 用来推导「仓根」的文件路径。**消费仓必须传自己的**
        （通常是该仓 `server.py` 的 `__file__`）：不传就用本模块的 `__file__`，
        那会指向 protocol 包自己的目录，算出来的仓根是错的（2026-11-25 实测：
        五个消费仓的 `manifest_path()` 全部指到 protocol 包里）。
    """
    override = os.environ.get(LINE_MANIFEST_ENV)
    if override:
        return [Path(override)]
    here = Path(anchor).resolve() if anchor is not None else Path(__file__).resolve()
    return [
        # Flat layout uses parents[1]; a src/ layout (e.g. paper-trading) needs
        # parents[2] because parents[1] is `src/`. Consumers name their depth.
        *(here.parents[n] / "line-manifest.json" for n in up),
        Path.cwd() / "line-manifest.json",       # pip 装的包：CWD 才是仓根
        here.parent / "line-manifest.json",      # 清单与包同级（兜底）
    ]


def manifest_path(anchor: Path | str | None = None, *, up: tuple[int, ...] = (1,)) -> Path:
    """实际取用的清单路径；都不存在时返回首选位置（让 404 能点名期望路径）。"""
    candidates = manifest_candidates(anchor, up=up)
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


def manifest_response(anchor: Path | str | None = None, *, up: tuple[int, ...] = (1,)) -> tuple[int, bytes, list[tuple[bytes, bytes]]]:
    """(status, body, extra_headers) —— 不读网络、不建会话。

    缺失=404（该线未发布清单，属配置事实）；存在但不可解析=500（属缺陷，不能
    伪装成 404 让调用方以为「本来就没有」）。
    """
    json_headers = [(b"content-type", b"application/json; charset=utf-8")]
    path = manifest_path(anchor, up=up)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return 404, b'{"detail":"line-manifest not published"}', json_headers
    except OSError as exc:
        return 500, json.dumps(
            {"detail": f"line-manifest unreadable: {type(exc).__name__}"}).encode(), json_headers
    try:
        json.loads(raw)
    except ValueError:
        return 500, b'{"detail":"line-manifest is not valid JSON"}', json_headers
    return 200, raw, json_headers + [
        (b"cache-control", MANIFEST_CACHE_CONTROL.encode()),
    ]


def register(mcp, anchor: Path | str | None = None, *, up: tuple[int, ...] = (1,)) -> None:
    """Mount the endpoint on a FastMCP instance (stdio has no HTTP face, so skip).

    ``custom_route`` is used rather than wrapping ASGI so the route exists in
    both HTTP branches (bearer gate on or off). The auth gate's exempt-path list
    must include ``WELL_KNOWN_PATH`` too, otherwise a line with a token returns
    401 to anonymous discovery.

    :param anchor: pass the consuming repo's own ``__file__`` (usually from its
        ``wellknown.py`` adapter) so the manifest candidate chain resolves
        against that repo, not against this shared package.
    """
    from starlette.responses import Response  # only the HTTP branch needs it

    def _response() -> "Response":
        status, body, extra = manifest_response(anchor, up=up)
        headers = {k.decode(): v.decode() for k, v in extra}
        return Response(
            content=body,
            status_code=status,
            media_type="application/json; charset=utf-8",
            headers=headers,
        )

    if hasattr(mcp, "custom_route"):
        @mcp.custom_route(WELL_KNOWN_PATH, methods=["GET"])
        async def line_manifest(_request):  # noqa: ANN001 - ASGI boundary
            return _response()

        return

    if hasattr(mcp, "get"):
        @mcp.get(WELL_KNOWN_PATH, include_in_schema=False)
        async def line_manifest_route():
            return _response()

        return

    raise RuntimeError(
        "应用既没有 custom_route 也没有 get：无法挂 " + WELL_KNOWN_PATH + "（别静默跳过）"
    )
