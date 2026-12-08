"""Install the Windows build linked by ffmpeg.org, inside this project only."""
import hashlib
import shutil
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"


def main():
    target = ROOT / "tools" / "ffmpeg"
    if all((target / f"{name}.exe").exists() for name in ("ffmpeg", "ffprobe")):
        print("FFmpeg and ffprobe are already installed.")
        return
    cache = ROOT / ".tmp" / "setup"
    cache.mkdir(parents=True, exist_ok=True)
    archive = cache / "ffmpeg.zip"
    print("Downloading FFmpeg essentials from gyan.dev ...", flush=True)
    with urllib.request.urlopen(BASE, timeout=90) as response, archive.open("wb") as out:
        shutil.copyfileobj(response, out)
    with urllib.request.urlopen(BASE + ".sha256", timeout=30) as response:
        expected = response.read().decode().split()[0].lower()
    with archive.open("rb") as source:
        actual = hashlib.file_digest(source, "sha256").hexdigest()
    if actual != expected:
        raise RuntimeError("FFmpeg SHA256 mismatch; please retry installation.")
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        for filename in ("ffmpeg.exe", "ffprobe.exe", "LICENSE", "README.txt"):
            candidates = [n for n in z.namelist() if n.endswith("/" + filename)]
            if not candidates and filename.endswith(".exe"):
                raise RuntimeError(f"Archive does not contain {filename}")
            if candidates:
                with z.open(candidates[0]) as source, (target / filename).open("wb") as out:
                    shutil.copyfileobj(source, out)
    print(f"Installed and SHA256 verified: {target}")


if __name__ == "__main__":
    main()
