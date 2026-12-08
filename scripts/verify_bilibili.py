"""Opt-in integration check against a running local server and real Bilibili video."""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx
from sound_extract.core import FORMATS, TERMINAL, executable


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--server", default="http://127.0.0.1:8765")
    parser.add_argument("--url", default="https://www.bilibili.com/video/BV12axe6zEHG")
    parser.add_argument("--job-id", help="Verify an existing completed task without downloading again")
    args = parser.parse_args()
    started = time.monotonic()
    with httpx.Client(base_url=args.server, timeout=30, trust_env=False) as client:
        if args.job_id:
            identifier = args.job_id
        else:
            response = client.post("/api/jobs/link", headers={"X-Sound-Extract": "1"},
                                   json={"url": args.url, "formats": list(FORMATS), "quality": "high"})
            response.raise_for_status()
            identifier = response.json()["id"]
        deadline = time.monotonic() + 300
        previous = ""
        while time.monotonic() < deadline:
            response = client.get(f"/api/jobs/{identifier}")
            response.raise_for_status()
            job = response.json()
            if job["stage"] != previous:
                print(job["stage"], flush=True)
                previous = job["stage"]
            if job["status"] in TERMINAL:
                break
            time.sleep(0.5)
        else:
            raise RuntimeError("Live test exceeded 5 minutes")
        if job["status"] != "completed":
            raise RuntimeError(job.get("error") or job["status"])
        checks = []
        expected = {"original": "aac", "mp3": "mp3", "m4a": "aac", "wav": "pcm_s16le", "flac": "flac", "opus": "opus"}
        for output in job["outputs"]:
            path = ROOT / "data" / "outputs" / identifier / output["filename"]
            response = client.get(output["url"], headers={"Range": "bytes=0-99"})
            assert response.status_code == 206 and len(response.content) == 100
            info = json.loads(subprocess.check_output([executable("ffprobe"), "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)]))
            audio = [s for s in info["streams"] if s["codec_type"] == "audio"]
            assert len(audio) == 1
            assert audio[0]["codec_name"] == expected[output["format"]]
            assert abs(float(info["format"]["duration"]) - 262.72) < 0.25
            subprocess.run([executable("ffmpeg"), "-v", "error", "-xerror", "-i", str(path), "-f", "null", "-"], check=True, capture_output=True)
            checks.append({**output, "path": str(path), "codec": audio[0]["codec_name"], "full_decode_passed": True})
        report = {"job_id": identifier, "title": job["title"], "source_url": args.url,
                  "duration": job["duration"], "extraction_seconds": round(job["updated_at"] - job["created_at"], 2),
                  "verification_seconds": round(time.monotonic() - started, 2), "outputs": checks}
        report_path = ROOT / ".tmp" / "verification" / "bilibili.json"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
