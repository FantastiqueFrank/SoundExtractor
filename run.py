import threading
import webbrowser
import json
import urllib.error
import urllib.request

import uvicorn

if __name__ == "__main__":
    # Reopening the launcher reuses the running app instead of starting a second worker.
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open("http://127.0.0.1:8765/api/health", timeout=1) as response:
            running = json.load(response).get("app") == "sound-extract"
    except (OSError, ValueError, urllib.error.URLError):
        running = False
    if running:
        webbrowser.open("http://127.0.0.1:8765")
        raise SystemExit(0)
    threading.Timer(1.5, lambda: webbrowser.open("http://127.0.0.1:8765")).start()
    uvicorn.run("sound_extract.app:app", host="127.0.0.1", port=8765, access_log=False)
