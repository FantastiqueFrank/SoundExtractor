from __future__ import annotations

import json
import os
import queue
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
FORMATS = ("original", "mp3", "m4a", "wav", "flac", "opus")
TERMINAL = {"completed", "failed", "cancelled"}
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".flv",
                    ".ts", ".mts", ".m2ts", ".mpeg", ".mpg", ".wmv", ".3gp"}


class JobError(Exception):
    pass


class Cancelled(Exception):
    pass


def normalize_url(value: str) -> str:
    value = value.strip()
    if re.fullmatch(r"BV[0-9A-Za-z]{10}", value):
        return "https://www.bilibili.com/video/" + value
    try:
        url = urlsplit(value)
        if (url.scheme not in {"http", "https"} or url.hostname not in
                {"www.bilibili.com", "bilibili.com", "m.bilibili.com"} or
                url.username or url.password or url.port not in {None, 80, 443}):
            raise ValueError()
        # Bilibili also shares video URLs with a language prefix.
        match = re.fullmatch(r"/(?:(?:zh-Hans|zh-Hant|en)/)?video/(BV[0-9A-Za-z]{10})/?", url.path)
        if not match:
            raise ValueError()
        part = parse_qs(url.query).get("p", ["1"])[0]
        if not part.isdigit() or not 1 <= int(part) <= 10000:
            raise ValueError()
        suffix = f"?p={int(part)}" if int(part) != 1 else ""
        return "https://www.bilibili.com/video/" + match[1] + suffix
    except ValueError:
        raise ValueError("请输入完整的 B 站 BV 视频链接或 BV 号；短链接请先在浏览器中打开。") from None


def safe_name(value: str) -> str:
    result = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value).strip(" .")[:100].rstrip(" .")
    if not result or result.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(1, 10)], *[f"LPT{i}" for i in range(1, 10)]}:
        result = "audio_" + result
    return result


def executable(name: str) -> str:
    override = os.environ.get(name.upper() + "_PATH")
    local = ROOT / "tools" / "ffmpeg" / (name + (".exe" if os.name == "nt" else ""))
    found = override or (str(local) if local.is_file() else shutil.which(name))
    if not found or not Path(found).is_file():
        raise JobError("缺少 FFmpeg / ffprobe，请先运行 setup.ps1。")
    return found


def friendly_error(text: str) -> str:
    if any(x in text.lower() for x in ("403", "412", "429", "risk control")):
        return "B 站暂时拒绝访问或触发风控，请稍后重试，或下载视频后从本地上传。"
    if any(x in text.lower() for x in ("login", "premium", "permission", "会员", "登录")):
        return "该视频当前需要登录或相应权限，首版支持公开可访问的视频。"
    if any(x in text.lower() for x in ("timed out", "timeout", "unable to download")):
        return "网络连接失败或超时，请检查网络后重试。"
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    detail = " ".join(lines[-3:])
    detail = re.sub(r"https?://\S+", "[链接]", detail)
    return ("处理失败：" + detail[-450:]) if detail else "处理失败，请检查视频是否完整、可访问。"


class JobManager:
    """One background worker; durable job records; subprocesses are cancellable."""

    def __init__(self, data_dir: Path, retention_days: int = 7):
        self.data = data_dir.resolve()
        self.work = self.data / "work"
        self.outputs = self.data / "outputs"
        self.work.mkdir(parents=True, exist_ok=True)
        self.outputs.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.data / "history.sqlite3", check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, document TEXT NOT NULL)")
        self.db.commit()
        self.retention_days = retention_days
        self.events: dict[str, threading.Event] = {}
        self.pending: queue.Queue[str | None] = queue.Queue()
        self.stopping = threading.Event()
        self.thread = None
        for job in self.list():
            if job["status"] not in TERMINAL:
                self.update(job["id"], status="failed", stage="任务中断", error="程序上次退出时任务尚未完成，请重新提交。")
                self._remove_dir(self.outputs / job["id"])
        # Workspace paths are derived only from generated IDs, never uploaded filenames.
        for folder in self.work.iterdir():
            if folder.is_dir() and re.fullmatch(r"[a-f0-9]{32}", folder.name):
                self._remove_dir(folder)
        self.cleanup()

    def start(self):
        self.thread = threading.Thread(target=self._worker, name="audio-worker", daemon=True)
        self.thread.start()

    def close(self):
        self.stopping.set()
        with self.lock:
            for event in self.events.values():
                event.set()
        self.pending.put(None)
        if self.thread:
            self.thread.join(timeout=10)
        if not self.thread or not self.thread.is_alive():
            self.db.close()

    def get(self, job_id: str) -> dict | None:
        with self.lock:
            row = self.db.execute("SELECT document FROM jobs WHERE id=?", (job_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def list(self) -> list[dict]:
        with self.lock:
            rows = self.db.execute("SELECT document FROM jobs").fetchall()
        return sorted((json.loads(row[0]) for row in rows), key=lambda j: j["created_at"], reverse=True)

    def update(self, job_id: str, **changes):
        with self.lock:
            job = self.get(job_id)
            if job is None:
                return
            job.update(changes, updated_at=time.time())
            self.db.execute("UPDATE jobs SET document=? WHERE id=?", (json.dumps(job, ensure_ascii=False), job_id))
            self.db.commit()

    def create(self, *, source: str, title: str, formats: list[str], quality: str,
               audio_track: int = 0, url: str | None = None, job_id: str | None = None) -> dict:
        self.cleanup()
        with self.lock:
            if sum(j["status"] not in TERMINAL for j in self.list()) >= 8:
                raise JobError("最多同时排队 8 个任务，请等待现有任务完成。")
            identifier = job_id or uuid.uuid4().hex
            job = dict(id=identifier, title=title, source=source, url=url,
                       formats=formats, quality=quality, audio_track=audio_track,
                       status="queued", stage="等待处理", progress=0, duration=None,
                       created_at=time.time(), updated_at=time.time(), outputs=[], error=None,
                       audio_streams=[])
            self.db.execute("INSERT INTO jobs VALUES (?, ?)", (identifier, json.dumps(job, ensure_ascii=False)))
            self.db.commit()
            self.events[identifier] = threading.Event()
            self.pending.put(identifier)
        return job

    def cancel(self, identifier: str):
        with self.lock:
            job = self.get(identifier)
            if not job:
                raise KeyError(identifier)
            if job["status"] in TERMINAL:
                return
            self.events[identifier].set()
            if job["status"] == "queued":
                self.update(identifier, status="cancelled", stage="已取消")
            else:
                self.update(identifier, stage="正在取消…")

    def cleanup(self):
        cutoff = time.time() - self.retention_days * 86400
        with self.lock:
            for job in self.list():
                if job["status"] in TERMINAL and job["updated_at"] < cutoff:
                    self._remove_dir(self.outputs / job["id"])
                    self.db.execute("DELETE FROM jobs WHERE id=?", (job["id"],))
            self.db.commit()

    def _remove_dir(self, path: Path):
        # Check the absolute boundary before any recursive deletion (Windows too).
        resolved = path.resolve()
        if resolved.parent not in {self.work.resolve(), self.outputs.resolve()} or not re.fullmatch(r"[a-f0-9]{32}", resolved.name):
            raise ValueError("Unsafe cleanup path")
        if resolved.is_dir():
            shutil.rmtree(resolved)

    def _check(self, identifier: str):
        if self.stopping.is_set() or self.events[identifier].is_set():
            raise Cancelled()

    def _run(self, identifier: str, args: list[str], timeout: float = 120, progress=None) -> str:
        self._check(identifier)
        folder = self.work / identifier
        folder.mkdir(parents=True, exist_ok=True)
        tag = uuid.uuid4().hex
        stdout_path, stderr_path = folder / f"{tag}.out", folder / f"{tag}.err"
        started = time.monotonic()
        position = 0
        pending_text = ""
        with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
            process = subprocess.Popen(args, stdout=stdout, stderr=stderr, stdin=subprocess.DEVNULL,
                                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            try:
                while process.poll() is None:
                    self._check(identifier)
                    if time.monotonic() - started > timeout:
                        raise JobError("处理超时，请检查网络或改用较短的视频。")
                    if progress:
                        with stdout_path.open("r", encoding="utf-8", errors="replace") as current:
                            current.seek(position)
                            pending_text += current.read()
                            position = current.tell()
                        lines = pending_text.split("\n")
                        pending_text = lines.pop()
                        for line in lines:
                            progress(line.strip())
                    time.sleep(0.15)
                self._check(identifier)
                if process.returncode:
                    raise JobError(friendly_error(stderr_path.read_text(encoding="utf-8", errors="replace")))
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=10)
        return stdout_path.read_text(encoding="utf-8", errors="replace")

    def _worker(self):
        while not self.stopping.is_set():
            identifier = self.pending.get()
            if identifier is None:
                break
            try:
                self._check(identifier)
                self._process(identifier)
            except Cancelled:
                self._remove_dir(self.outputs / identifier)
                self.update(identifier, status="cancelled", stage="已取消", outputs=[])
            except Exception as error:
                self._remove_dir(self.outputs / identifier)
                message = str(error) if isinstance(error, JobError) else "处理发生异常，请检查依赖并重新提交。"
                self.update(identifier, status="failed", stage="处理失败", error=message, outputs=[])
            finally:
                self._remove_dir(self.work / identifier)
                with self.lock:
                    self.events.pop(identifier, None)
                self.pending.task_done()

    def _probe(self, identifier: str, path: Path) -> dict:
        output = self._run(identifier, [executable("ffprobe"), "-v", "error", "-protocol_whitelist", "file,pipe",
                           "-show_format", "-show_streams", "-of", "json", str(path)])
        try:
            return json.loads(output)
        except ValueError:
            raise JobError("无法读取媒体信息，文件可能已损坏。") from None

    def _process(self, identifier: str):
        job = self.get(identifier)
        executable("ffmpeg")
        executable("ffprobe")
        workspace = self.work / identifier
        workspace.mkdir(parents=True, exist_ok=True)
        if job["source"] == "url":
            source = self._download(identifier, job, workspace)
            job = self.get(identifier)
        else:
            source = workspace / "input.bin"
        self.update(identifier, status="analyzing", stage="检查音轨", progress=35)
        metadata = self._probe(identifier, source)
        streams = [s for s in metadata.get("streams", []) if s.get("codec_type") == "audio"]
        if not streams:
            raise JobError("这个视频没有可提取的音轨。")
        if job["audio_track"] >= len(streams):
            raise JobError(f"视频共有 {len(streams)} 条音轨，所选音轨不存在，请重新选择。")
        stream = streams[job["audio_track"]]
        duration = float(metadata.get("format", {}).get("duration") or stream.get("duration") or 0)
        if duration <= 0:
            raise JobError("无法确定音频时长，请检查文件是否完整。")
        summary = [{"track": n + 1, "codec": s.get("codec_name"), "channels": s.get("channels"),
                    "language": s.get("tags", {}).get("language", "und")} for n, s in enumerate(streams)]
        self.update(identifier, duration=duration, audio_streams=summary)
        output_dir = self.outputs / identifier
        output_dir.mkdir(parents=True, exist_ok=True)
        results = []
        quality = job["quality"]
        bitrates = {"standard": ("192k", "160k", "128k"), "high": ("320k", "256k", "192k")}[quality]
        for n, fmt in enumerate(job["formats"]):
            self._check(identifier)
            extension, encoder = self._encoder(fmt, stream["codec_name"], bitrates)
            filename = f"{safe_name(job['title'])}{'_原始音轨' if fmt == 'original' else ''}.{extension}"
            target = output_dir / filename
            temporary = output_dir / ("partial-" + filename)
            stage = "保留原始音轨" if fmt == "original" else f"导出 {fmt.upper()}"
            self.update(identifier, status="converting", stage=stage, progress=40 + n / len(job["formats"]) * 55)

            def progress(line):
                if line.startswith("out_time_us="):
                    try:
                        fraction = min(float(line.split("=", 1)[1]) / 1e6 / duration, 1)
                        self.update(identifier, progress=round(40 + (n + fraction) / len(job["formats"]) * 55, 1))
                    except ValueError:
                        pass

            args = [executable("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                    "-protocol_whitelist", "file,pipe", "-i", str(source), "-map", f"0:{stream['index']}",
                    "-vn", "-sn", "-dn", "-map_metadata", "-1", *encoder,
                    "-metadata", "title=" + job["title"], "-progress", "pipe:1", "-nostats", str(temporary)]
            self._run(identifier, args, timeout=max(600, duration * 2), progress=progress)
            verified = self._probe(identifier, temporary)
            actual_duration = float(verified.get("format", {}).get("duration") or 0)
            if temporary.stat().st_size == 0 or not any(s.get("codec_type") == "audio" for s in verified.get("streams", [])) or abs(actual_duration - duration) > max(1, duration * 0.01):
                raise JobError("输出音频未通过完整性检查，请重试。")
            temporary.rename(target)
            results.append(dict(format=fmt, filename=filename, size=target.stat().st_size,
                                duration=actual_duration, url=f"/api/jobs/{identifier}/files/{fmt}"))
        with self.lock:
            self._check(identifier)
            self.update(identifier, status="completed", stage="提取完成", progress=100, outputs=results)

    @staticmethod
    def _encoder(fmt: str, codec: str, bitrates: tuple[str, str, str]) -> tuple[str, list[str]]:
        if fmt == "original":
            ext = {"aac": "m4a", "alac": "m4a", "mp3": "mp3", "opus": "opus", "vorbis": "ogg",
                   "flac": "flac", "pcm_s16le": "wav", "pcm_s24le": "wav", "ac3": "ac3", "eac3": "eac3"}.get(codec, "mka")
            return ext, ["-c:a", "copy"]
        options = {"mp3": ["-c:a", "libmp3lame", "-b:a", bitrates[0], "-ac", "2"],
                   "m4a": ["-c:a", "aac", "-b:a", bitrates[1], "-ac", "2", "-movflags", "+faststart"],
                   "wav": ["-c:a", "pcm_s16le"],
                   "flac": ["-c:a", "flac"],
                   "opus": ["-c:a", "libopus", "-b:a", bitrates[2], "-ac", "2"]}
        return fmt, options[fmt]

    def _download(self, identifier: str, job: dict, workspace: Path) -> Path:
        self.update(identifier, status="analyzing", stage="解析 B 站视频", progress=2)
        base = [sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-playlist", "--no-warnings",
                "--socket-timeout", "20", "--retries", "2", "--extractor-retries", "1"]
        info = json.loads(self._run(identifier, [*base, "--dump-single-json", "--skip-download", "--", job["url"]], timeout=120))
        if info.get("is_live"):
            raise JobError("首版暂不支持直播，请使用已发布的视频。")
        title = info.get("title") or job["title"]
        self.update(identifier, title=title, duration=info.get("duration"), status="downloading", stage="下载独立音轨", progress=5)

        def progress(line):
            if line.startswith("SE_PROGRESS:"):
                parts = line.split(":")
                try:
                    fraction = min(float(parts[1]) / float(parts[2]), 1)
                    self.update(identifier, progress=round(5 + fraction * 29, 1))
                except (ValueError, ZeroDivisionError, IndexError):
                    pass

        # Fetch source once, then encode every output from that same source.
        args = [*base, "--no-simulate", "-f", "bestaudio/best", "--max-filesize", "2G", "--newline",
                "--progress", "--progress-template", "download:SE_PROGRESS:%(progress.downloaded_bytes)s:%(progress.total_bytes,progress.total_bytes_estimate)s",
                "--no-part", "-o", str(workspace / "source.%(ext)s"), "--", job["url"]]
        self._run(identifier, args, timeout=1800, progress=progress)
        files = list(workspace.glob("source.*"))
        if len(files) != 1 or not files[0].is_file():
            raise JobError("未获得音频文件，视频可能超过 2 GB 或暂不可访问。")
        return files[0]
