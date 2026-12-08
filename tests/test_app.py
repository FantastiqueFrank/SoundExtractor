import json
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sound_extract.app import create_app
from sound_extract.core import FORMATS, TERMINAL, JobManager, executable, normalize_url, safe_name

HEADERS = {"X-Sound-Extract": "1"}


def wait_job(client, identifier, timeout=40):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(f"/api/jobs/{identifier}").json()
        if job["status"] in TERMINAL:
            return job
        time.sleep(0.1)
    pytest.fail("Job did not finish")


def probe(path):
    output = subprocess.check_output([executable("ffprobe"), "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)])
    return json.loads(output)


@pytest.fixture(scope="session")
def videos(tmp_path_factory):
    folder = tmp_path_factory.mktemp("media")
    ffmpeg = executable("ffmpeg")
    common = [ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=blue:s=160x90:r=10:d=2"]
    subprocess.run([*common, "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-c:v", "mpeg4", "-c:a", "aac", "-shortest", str(folder / "普通视频.mp4")], check=True)
    subprocess.run([*common, "-c:v", "mpeg4", str(folder / "无音轨.mp4")], check=True)
    subprocess.run([*common, "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-f", "lavfi", "-i", "sine=frequency=880:duration=2",
                    "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "mpeg4", "-c:a", "aac", "-ac:a:1", "2", "-shortest", str(folder / "多音轨.mp4")], check=True)
    return folder


@pytest.mark.parametrize("value", ["BV12axe6zEHG", "https://www.bilibili.com/video/BV12axe6zEHG?spm_id_from=x&vd_source=secret", "http://m.bilibili.com/video/BV12axe6zEHG/"])
def test_normalize(value):
    assert normalize_url(value) == "https://www.bilibili.com/video/BV12axe6zEHG"
    if value.startswith("http"):
        assert normalize_url(value + ("&p=2" if "?" in value else "?p=2")).endswith("?p=2")


@pytest.mark.parametrize("locale", ["zh-Hans", "zh-Hant", "en"])
def test_normalize_localized_url(locale):
    url = f"https://www.bilibili.com/{locale}/video/BV1Q31dzGEYW"
    assert normalize_url(url + "?spm_id_from=333.788.videopod.sections") == "https://www.bilibili.com/video/BV1Q31dzGEYW"
    assert normalize_url(url + "/?spm_id_from=x&p=2#comments") == "https://www.bilibili.com/video/BV1Q31dzGEYW?p=2"


def test_api_accepts_localized_link(tmp_path):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        response = client.post("/api/jobs/link", headers=HEADERS, json={
            "url": "https://www.bilibili.com/zh-Hans/video/BV1Q31dzGEYW?spm_id_from=333.788.videopod.sections",
            "formats": ["mp3"], "audio_track": 0,
        })
        assert response.status_code == 201, response.text
        assert response.json()["url"] == "https://www.bilibili.com/video/BV1Q31dzGEYW"


@pytest.mark.parametrize("value", ["file:///etc/passwd", "https://127.0.0.1/video/BV12axe6zEHG", "https://www.bilibili.com.evil.test/video/BV12axe6zEHG", "https://www.bilibili.com@evil.test/video/BV12axe6zEHG", "https://www.bilibili.com:9000/video/BV12axe6zEHG", "https://www.bilibili.com/video/BV12axe6zEHG?p=-1"])
def test_reject_arbitrary_urls(value):
    with pytest.raises(ValueError):
        normalize_url(value)


def test_filename_safety():
    assert "/" not in safe_name("../../music:a?b")
    assert safe_name("CON") == "audio_CON"
    assert not safe_name("name. ").endswith(".")


def test_api_validation_and_local_boundary(tmp_path):
    with TestClient(create_app(tmp_path, start_worker=False, max_upload_bytes=20)) as client:
        assert client.get("/").status_code == 200
        assert client.get("/api/health").json()["ready"]
        payload = {"url": "BV12axe6zEHG", "formats": ["mp3"]}
        assert client.post("/api/jobs/link", json=payload).status_code == 403
        assert client.post("/api/jobs/link", json=payload, headers={**HEADERS, "Origin": "https://evil.test"}).status_code == 403
        assert client.get("/", headers={"Host": "evil.test"}).status_code == 400
        assert client.post("/api/jobs/link", headers=HEADERS, json={**payload, "formats": []}).status_code == 422
        assert client.post("/api/jobs/link", headers=HEADERS, json={**payload, "url": "http://127.0.0.1"}).status_code == 422
        response = client.post("/api/jobs/upload", headers=HEADERS, files={"file": ("large.mp4", b"x" * 21)}, data={"options": '{"formats":["mp3"]}'})
        assert response.status_code == 413
        assert not list((tmp_path / "work").iterdir())
        assert client.get("/api/jobs/no-such-job/files/mp3").status_code == 404


def test_real_upload_all_formats(tmp_path, videos):
    with TestClient(create_app(tmp_path)) as client:
        with (videos / "普通视频.mp4").open("rb") as source:
            response = client.post("/api/jobs/upload", headers=HEADERS, files={"file": ("中文视频.mp4", source)}, data={"options": json.dumps({"formats": list(FORMATS), "quality": "high"})})
        assert response.status_code == 201, response.text
        job = wait_job(client, response.json()["id"])
        assert job["status"] == "completed", job
        assert len(job["outputs"]) == 6
        expected = {"original": "aac", "mp3": "mp3", "m4a": "aac", "wav": "pcm_s16le", "flac": "flac", "opus": "opus"}
        for output in job["outputs"]:
            downloaded = client.get(output["url"])
            assert downloaded.status_code == 200
            assert len(downloaded.content) == output["size"]
            path = tmp_path / "outputs" / job["id"] / output["filename"]
            info = probe(path)
            assert info["streams"][0]["codec_name"] == expected[output["format"]]
            assert abs(float(info["format"]["duration"]) - 2) < 0.15
            # Decode the complete result, not just its container header.
            subprocess.run([executable("ffmpeg"), "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"], check=True, capture_output=True)
            partial = client.get(output["url"] + "?preview=true", headers={"Range": "bytes=0-99"})
            assert partial.status_code == 206
            assert len(partial.content) == 100
        assert not (tmp_path / "work" / job["id"]).exists()


@pytest.mark.parametrize("name,track,error", [("无音轨.mp4", 0, "没有可提取"), ("多音轨.mp4", 9, "所选音轨不存在"), ("broken.mp4", 0, "处理失败")])
def test_invalid_media(tmp_path, videos, name, track, error):
    content = (videos / name).read_bytes() if (videos / name).exists() else b"not a video"
    with TestClient(create_app(tmp_path)) as client:
        response = client.post("/api/jobs/upload", headers=HEADERS, files={"file": (name, content)}, data={"options": json.dumps({"formats": ["mp3"], "audio_track": track})})
        job = wait_job(client, response.json()["id"])
        assert job["status"] == "failed"
        assert error in job["error"]
        assert not job["outputs"]
        assert not (tmp_path / "work" / job["id"]).exists()


def test_second_audio_track(tmp_path, videos):
    with TestClient(create_app(tmp_path)) as client:
        response = client.post("/api/jobs/upload", headers=HEADERS, files={"file": ("multi.mp4", (videos / "多音轨.mp4").read_bytes())}, data={"options": json.dumps({"formats": ["wav"], "audio_track": 1})})
        job = wait_job(client, response.json()["id"])
        assert job["status"] == "completed", job
        path = tmp_path / "outputs" / job["id"] / job["outputs"][0]["filename"]
        assert probe(path)["streams"][0]["channels"] == 2


def test_queued_cancellation_and_history_recovery(tmp_path):
    manager = JobManager(tmp_path)
    job = manager.create(source="url", title="test", formats=["mp3"], quality="high", url="https://www.bilibili.com/video/BV12axe6zEHG")
    manager.cancel(job["id"])
    assert manager.get(job["id"])["status"] == "cancelled"
    interrupted = manager.create(source="upload", title="interrupted", formats=["mp3"], quality="high")
    partial = tmp_path / "outputs" / interrupted["id"]
    partial.mkdir(); (partial / "partial.mp3").write_bytes(b"partial")
    manager.close()
    restarted = JobManager(tmp_path)
    assert restarted.get(interrupted["id"])["status"] == "failed"
    assert not partial.exists()
    assert restarted.get(job["id"])["status"] == "cancelled"
    restarted.close()


def test_active_subprocess_cancellation(tmp_path, monkeypatch):
    manager = JobManager(tmp_path)
    started = tmp_path / "started.txt"

    def long_process(identifier):
        manager.update(identifier, status="converting")
        manager._run(identifier, [sys.executable, "-c", "import pathlib, time; pathlib.Path(__import__('sys').argv[1]).write_text('started'); time.sleep(60)", str(started)])

    monkeypatch.setattr(manager, "_process", long_process)
    job = manager.create(source="upload", title="cancel", formats=["mp3"], quality="high")
    manager.start()
    try:
        deadline = time.monotonic() + 10
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert started.exists()
        manager.cancel(job["id"])
        deadline = time.monotonic() + 5
        while manager.get(job["id"])["status"] != "cancelled" and time.monotonic() < deadline:
            time.sleep(0.05)
        assert manager.get(job["id"])["status"] == "cancelled"
        assert not (tmp_path / "work" / job["id"]).exists()
    finally:
        manager.close()


def test_retention_removes_results(tmp_path):
    manager = JobManager(tmp_path)
    job = manager.create(source="upload", title="old", formats=["mp3"], quality="high")
    manager.cancel(job["id"])
    path = manager.outputs / job["id"]
    path.mkdir(); (path / "old.mp3").write_bytes(b"old")
    old = manager.get(job["id"])
    old["updated_at"] = time.time() - 8 * 86400
    manager.db.execute("UPDATE jobs SET document=? WHERE id=?", (json.dumps(old), job["id"]))
    manager.db.commit()
    manager.cleanup()
    assert manager.get(job["id"]) is None
    assert not path.exists()
    manager.close()


def test_chunked_upload_limit(tmp_path):
    boundary = "test-boundary"
    header = f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="large.mp4"\r\nContent-Type: video/mp4\r\n\r\n'.encode()

    def body():
        yield header
        yield b"x" * (1024**2 + 1024)
        yield f"\r\n--{boundary}--\r\n".encode()

    with TestClient(create_app(tmp_path, start_worker=False, max_upload_bytes=20)) as client:
        response = client.post("/api/jobs/upload", headers={**HEADERS, "Content-Type": f"multipart/form-data; boundary={boundary}"}, content=body())
        assert response.status_code == 413
        assert not list((tmp_path / "work").iterdir())
