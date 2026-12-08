from __future__ import annotations

import os
import shutil
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError, field_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.formparsers import MultiPartException

from .core import FORMATS, ROOT, TERMINAL, VIDEO_EXTENSIONS, JobError, JobManager, executable, normalize_url

STATIC = Path(__file__).parent / "static"


class UploadLimitMiddleware:
    """Bound the multipart parser too, before it spools the whole upload to disk."""

    def __init__(self, app, limit: int):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] != "/api/jobs/upload":
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers", []))
        try:
            length = int(headers.get(b"content-length", b"0"))
        except ValueError:
            return await JSONResponse({"detail": "上传长度无效。"}, status_code=400)(scope, receive, send)
        if length > self.limit:
            return await JSONResponse({"detail": "视频超过大小限制（默认 2 GB）。"}, status_code=413)(scope, receive, send)
        consumed = 0
        exceeded = False

        async def limited_receive():
            nonlocal consumed, exceeded
            message = await receive()
            if message["type"] == "http.request":
                consumed += len(message.get("body", b""))
                if consumed > self.limit:
                    exceeded = True
                    # Starlette closes all already-spooled files for this exception.
                    raise MultiPartException("视频超过大小限制（默认 2 GB）。")
            return message

        async def limited_send(message):
            if exceeded and message["type"] == "http.response.start":
                message["status"] = 413
            await send(message)

        await self.app(scope, limited_receive, limited_send)


class Options(BaseModel):
    formats: list[Literal["original", "mp3", "m4a", "wav", "flac", "opus"]] = Field(default_factory=lambda: ["mp3"], min_length=1, max_length=6)
    quality: Literal["standard", "high"] = "high"
    audio_track: int = Field(default=0, ge=0, le=31)

    @field_validator("formats")
    @classmethod
    def unique_formats(cls, values):
        return list(dict.fromkeys(values))


class LinkRequest(Options):
    url: str = Field(min_length=1, max_length=2048)

    @field_validator("url")
    @classmethod
    def valid_url(cls, value):
        return normalize_url(value)


def create_app(data_dir: Path | None = None, *, start_worker=True, max_upload_bytes=2 * 1024**3):
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        manager = JobManager(data_dir or Path(os.environ.get("SOUND_EXTRACT_DATA", ROOT / "data")))
        app.state.manager = manager
        if start_worker:
            manager.start()
        yield
        manager.close()

    app = FastAPI(title="声屿 · Sound Extract", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.add_middleware(UploadLimitMiddleware, limit=max_upload_bytes + 1024**2)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])

    @app.middleware("http")
    async def local_request_guard(request: Request, call_next):
        if request.url.path.startswith("/api/") and request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            if request.headers.get("x-sound-extract") != "1":
                return JSONResponse({"detail": "请求缺少本地应用标识，请从程序页面操作。"}, status_code=403)
            if origin:
                parsed = urlsplit(origin)
                if parsed.scheme != request.url.scheme or parsed.netloc != request.headers.get("host"):
                    return JSONResponse({"detail": "不允许来自其他网站的操作。"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; media-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(JobError)
    async def job_error(request, error):
        return JSONResponse({"detail": str(error)}, status_code=400)

    @app.get("/api/health")
    def health():
        try:
            executable("ffmpeg")
            executable("ffprobe")
            ready, message = True, "处理引擎已就绪"
        except JobError as error:
            ready, message = False, str(error)
        return {"app": "sound-extract", "ready": ready, "message": message, "formats": FORMATS,
                "max_upload_bytes": max_upload_bytes, "retention_days": app.state.manager.retention_days}

    @app.get("/api/jobs")
    def jobs():
        app.state.manager.cleanup()
        return app.state.manager.list()

    @app.get("/api/jobs/{identifier}")
    def job(identifier: str):
        result = app.state.manager.get(identifier)
        if result is None:
            raise HTTPException(404, "任务不存在或已过期。")
        return result

    @app.post("/api/jobs/link", status_code=201)
    def add_link(payload: LinkRequest):
        executable("ffmpeg")
        executable("ffprobe")
        return app.state.manager.create(source="url", title=urlsplit(payload.url).path.rsplit("/", 1)[-1], **payload.model_dump())

    @app.post("/api/jobs/upload", status_code=201)
    async def add_upload(file: UploadFile = File(...), options: str = Form(...)):
        manager = app.state.manager
        identifier = uuid.uuid4().hex
        folder = manager.work / identifier
        try:
            executable("ffmpeg")
            executable("ffprobe")
            try:
                config = Options.model_validate_json(options)
            except ValidationError:
                raise HTTPException(422, "输出设置无效，请重新选择格式和音质。") from None
            filename = Path((file.filename or "video").replace("\\", "/")).name
            if Path(filename).suffix.lower() not in VIDEO_EXTENSIONS:
                raise HTTPException(400, "请选择 MP4、MKV、MOV、AVI、WebM 等常见视频文件。")
            if sum(j["status"] not in TERMINAL for j in manager.list()) >= 8:
                raise HTTPException(429, "任务队列已满，请稍后再试。")
            folder.mkdir(parents=True)
            size = 0
            # Streaming disk writes keep memory bounded even for large videos.
            with (folder / "input.bin").open("wb") as output:
                while chunk := await file.read(1024 * 1024):
                    size += len(chunk)
                    if size > max_upload_bytes:
                        raise HTTPException(413, "视频超过大小限制（默认 2 GB）。")
                    if shutil.disk_usage(folder).free < len(chunk) + 100 * 1024**2:
                        raise HTTPException(507, "磁盘空间不足，请清理后重试。")
                    output.write(chunk)
            if not size:
                raise HTTPException(400, "文件是空的，请重新选择。")
            return manager.create(source="upload", title=Path(filename).stem,
                                  job_id=identifier, **config.model_dump())
        except BaseException:
            manager._remove_dir(folder)
            raise
        finally:
            await file.close()

    @app.post("/api/jobs/{identifier}/cancel")
    def cancel(identifier: str):
        try:
            app.state.manager.cancel(identifier)
        except KeyError:
            raise HTTPException(404, "任务不存在。") from None
        return {"ok": True}

    @app.get("/api/jobs/{identifier}/files/{fmt}")
    def download(identifier: str, fmt: str, preview: bool = False):
        manager = app.state.manager
        result = manager.get(identifier)
        if not result or result["status"] != "completed":
            raise HTTPException(404, "音频尚未完成或已过期。")
        output = next((item for item in result["outputs"] if item["format"] == fmt), None)
        if not output:
            raise HTTPException(404, "未找到该格式的文件。")
        path = manager.outputs / identifier / output["filename"]
        if not path.is_file():
            raise HTTPException(404, "文件已被移除，请重新提取。")
        mime = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".wav": "audio/wav",
                ".flac": "audio/flac", ".opus": "audio/ogg", ".ogg": "audio/ogg"}.get(path.suffix, "application/octet-stream")
        return FileResponse(path, filename=output["filename"], media_type=mime,
                            content_disposition_type="inline" if preview else "attachment")

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html", media_type="text/html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


app = create_app()
