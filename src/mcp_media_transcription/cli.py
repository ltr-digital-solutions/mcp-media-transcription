"""Command line: serve (stdio/http), doctor, setup, models, update."""

from __future__ import annotations

import argparse
import hmac
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .config import load_settings

INSTALL_URL = (
    "https://github.com/ltr-digital-solutions/mcp-media-transcription/archive/refs/tags/v{version}.zip"
)


def _server_cmd() -> list[str]:
    uvx = shutil.which("uvx") or "uvx"
    return [
        uvx,
        "--from",
        INSTALL_URL.format(version=__version__),
        "mcp-media-transcription",
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mcp-media-transcription")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command")

    serve = sub.add_parser("serve", help="Run the MCP server")
    serve.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)

    doctor = sub.add_parser("doctor", help="Check the environment")
    doctor.add_argument("--json", action="store_true")

    models = sub.add_parser("models", help="Model management")
    msub = models.add_subparsers(dest="models_command")
    dl = msub.add_parser("download")
    dl.add_argument("--quality", choices=["fast", "balanced", "accurate"], default="balanced")
    dl.add_argument("--diarization", action="store_true")
    dl.add_argument("--translation", choices=["m2m100", "madlad400"])

    setup = sub.add_parser("setup", help="Configure an MCP client")
    setup.add_argument(
        "--client",
        choices=["claude-desktop", "claude-code", "codex", "cursor", "print"],
        default="print",
    )
    setup.add_argument(
        "--prepare",
        action="store_true",
        help="install the engine and download the balanced model for instant first use",
    )
    setup.add_argument(
        "--diarization",
        action="store_true",
        help="with --prepare: also fetch diarization models",
    )

    sub.add_parser("update", help="Update the yt-dlp overlay")

    args = parser.parse_args(argv)
    if args.command is None:
        return cmd_serve("stdio", "127.0.0.1", 8765)
    if args.command == "serve":
        return cmd_serve(args.transport, args.host, args.port)
    if args.command == "doctor":
        return cmd_doctor(args.json)
    if args.command == "models":
        return cmd_models(args)
    if args.command == "setup":
        return cmd_setup(args.client, prepare=args.prepare, diarization=args.diarization)
    if args.command == "update":
        return cmd_update()
    parser.print_help()
    return 1


# --------------------------------------------------------------------- serve


def cmd_serve(transport: str, host: str, port: int) -> int:
    settings = load_settings(for_http=(transport == "http"))
    if transport == "http" and host not in ("127.0.0.1", "localhost", "::1") and not settings.http_token:
        print(
            "Refusing to serve on a non-loopback host without MMT_HTTP_TOKEN",
            file=sys.stderr,
        )
        return 1
    from .app import App
    from .server import create_server

    app = App(settings)
    server = create_server(app)
    if transport == "stdio":
        server.run("stdio")
        app.close()
        return 0
    import uvicorn  # bundled with mcp

    starlette = server.streamable_http_app(host=host)
    if settings.http_token:
        starlette = _bearer_app(starlette, settings.http_token.get_secret_value())
    config = uvicorn.Config(starlette, host=host, port=port, log_level="warning")
    try:
        uvicorn.Server(config).run()
    finally:
        app.close()
    return 0


def _bearer_app(app: Any, token: str) -> Any:
    """ASGI middleware enforcing `Authorization: Bearer <token>`."""

    async def wrapped(scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] in ("http", "websocket"):
            headers = dict(scope.get("headers") or [])
            auth = headers.get(b"authorization", b"").decode(errors="replace")
            ok = auth.startswith("Bearer ") and hmac.compare_digest(auth[7:], token)
            if not ok:
                if scope["type"] == "http":
                    resp = {
                        "type": "http.response.start",
                        "status": 401,
                        "headers": [(b"content-type", b"text/plain")],
                    }
                    await send(resp)
                    await send({"type": "http.response.body", "body": b"Unauthorized"})
                    return
                await send({"type": "websocket.close", "code": 4401})
                return
        await app(scope, receive, send)

    return wrapped


# -------------------------------------------------------------------- doctor


def cmd_doctor(as_json: bool) -> int:
    import importlib.util

    settings = load_settings()
    checks: list[dict[str, Any]] = []
    blocking = False

    def check(name: str, ok: bool, detail: str = "", block: bool = False) -> None:
        nonlocal blocking
        checks.append({"check": name, "ok": ok, "detail": detail})
        if not ok and block:
            blocking = True

    check("python>=3.11", sys.version_info >= (3, 11), sys.version.split()[0], block=True)
    check("home writable", _writable(settings.home), str(settings.home), block=True)
    from .components import deno_path, engine_installed, installed_ytdlp_version

    check("yt-dlp", True, installed_ytdlp_version(settings))
    check("deno (YouTube JS runtime)", deno_path() is not None, str(deno_path()))
    check(
        "engine extra installed",
        engine_installed(),
        "installs on first transcription job" if not engine_installed() else "ready",
    )
    check("ffmpeg-free audio decode", importlib.util.find_spec("av") is not None, "PyAV (engine extra)")
    try:
        from .hardware import hardware_info, plan_asr

        hw = hardware_info()
        check(
            "hardware",
            True,
            f"{hw.os} {hw.machine}, {hw.logical_cpus} CPUs, {hw.ram_gb:.0f} GB RAM, "
            f"CUDA: {hw.cuda_devices or 'none'}, Apple Silicon: {hw.is_apple_silicon}",
        )
        for q in ("fast", "balanced", "accurate"):
            p = plan_asr(q, gpu=settings.gpu, hw=hw)
            check(f"plan[{q}]", True, f"{p.engine}/{p.model} on {p.device}")
    except Exception as exc:
        check("hardware", False, str(exc))
    try:
        from .storage import Store

        store = Store(settings.db_path)
        check("sqlite + fts5", store.fts_available, "fts5" if store.fts_available else "LIKE fallback")
    except Exception as exc:
        check("sqlite", False, str(exc), block=True)

    if as_json:
        print(json.dumps({"ok": not blocking, "checks": checks}, indent=2))
    else:
        for c in checks:
            mark = "ok " if c["ok"] else "FAIL"
            print(f"[{mark}] {c['check']}: {c['detail']}")
    return 1 if blocking else 0


def _writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write-test"
        probe.write_text("x")
        probe.unlink()
        return True
    except OSError:
        return False


# -------------------------------------------------------------------- models


def cmd_models(args: argparse.Namespace) -> int:
    if args.models_command != "download":
        print("usage: models download [--quality Q] [--diarization] [--translation M]", file=sys.stderr)
        return 1
    settings = load_settings()
    from .components import ensure_engine
    from .hardware import plan_asr

    ensure_engine(settings)
    plan = plan_asr(args.quality, gpu=settings.gpu)
    print(f"Downloading {plan.engine} model {plan.model}...")
    if plan.engine == "faster-whisper":
        from faster_whisper import WhisperModel

        WhisperModel(
            plan.model,
            device="cpu" if plan.device == "mlx" else plan.device,
            compute_type=plan.compute_type or "int8",
            download_root=str(settings.models_dir) if settings.models_dir else None,
        )
    elif plan.engine == "mlx-whisper":
        from huggingface_hub import snapshot_download

        snapshot_download(plan.model)
    if args.diarization:
        from .diarization import ensure_diarization_models

        seg, emb = ensure_diarization_models(settings)
        print(f"Diarization models: {seg.parent.name}, {emb.name}")
    if args.translation:
        from huggingface_hub import snapshot_download

        from .translation import MODELS

        d = snapshot_download(
            MODELS[args.translation], cache_dir=str(settings.home / "models" / "translation")
        )
        print(f"Translation model: {args.translation} → {d}")
    print("done")
    return 0


# --------------------------------------------------------------------- setup


def cmd_setup(client: str, prepare: bool = False, diarization: bool = False) -> int:
    if prepare:
        rc = _prepare(diarization)
        if rc:
            return rc
    cmd = _server_cmd()
    if client == "print":
        print(json.dumps(_mcp_entry(cmd), indent=2))
        return 0
    if client == "claude-code":
        if shutil.which("claude"):
            import subprocess

            return subprocess.call(
                ["claude", "mcp", "add", "--scope", "user", "media-transcription", "--", *cmd]
            )
        print("claude CLI not found; add this to your client config:")
        print(f"  claude mcp add --scope user media-transcription -- {' '.join(cmd)}")
        return 1
    if client == "codex":
        return _setup_codex(cmd)
    if client in ("claude-desktop", "cursor"):
        return _setup_json_client(client, cmd)
    return 1


def _prepare(diarization: bool) -> int:
    """Install the engine extra and pre-download the balanced ASR model."""
    settings = load_settings()
    from .components import ensure_engine
    from .errors import MediaError

    try:
        ensure_engine(settings)
    except MediaError as exc:
        print(f"engine install failed: {exc}", file=sys.stderr)
        return 1
    ns = argparse.Namespace(
        models_command="download", quality="balanced", diarization=diarization, translation=None
    )
    return cmd_models(ns)


def _mcp_entry(cmd: list[str]) -> dict[str, Any]:
    return {"command": cmd[0], "args": cmd[1:]}


def _claude_desktop_config() -> Path:
    if sys.platform == "win32":
        return Path(os.environ["APPDATA"]) / "Claude" / "claude_desktop_config.json"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    return Path.home() / ".config" / "Claude" / "claude_desktop_config.json"


def _setup_json_client(client: str, cmd: list[str]) -> int:
    cfg = _claude_desktop_config() if client == "claude-desktop" else Path.home() / ".cursor" / "mcp.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any] = {}
    if cfg.is_file():
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(f"Refusing to modify invalid JSON config: {cfg} ({exc})", file=sys.stderr)
            return 1
        shutil.copy2(cfg, cfg.with_suffix(cfg.suffix + ".bak"))
    data.setdefault("mcpServers", {})
    data["mcpServers"]["media-transcription"] = _mcp_entry(cmd)
    cfg.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"Wrote {cfg}")
    return 0


def _setup_codex(cmd: list[str]) -> int:
    cfg = Path.home() / ".codex" / "config.toml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    args_toml = "[" + ", ".join(json.dumps(a) for a in cmd[1:]) + "]"
    block = f"\n[mcp_servers.media-transcription]\ncommand = {json.dumps(cmd[0])}\nargs = {args_toml}\n"
    text = cfg.read_text(encoding="utf-8") if cfg.is_file() else ""
    if cfg.is_file():
        shutil.copy2(cfg, cfg.with_suffix(".toml.bak"))
    if "[mcp_servers.media-transcription]" in text:
        # replace only our table (up to the next [header] or EOF)
        import re

        text = re.sub(
            r"(?ms)^\[mcp_servers\.media-transcription\]\n.*?(?=^\[|\Z)",
            block.lstrip("\n"),
            text,
        )
    else:
        text += block
    cfg.write_text(text, encoding="utf-8")
    print(f"Wrote {cfg}")
    return 0


# -------------------------------------------------------------------- update


def cmd_update() -> int:
    settings = load_settings()
    from .components import update_ytdlp

    v = update_ytdlp(settings)
    print(f"yt-dlp overlay: {v or 'update failed'}")
    return 0 if v else 1


if __name__ == "__main__":
    sys.exit(main())
