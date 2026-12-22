"""Desktop notifications through notify-send."""
import html
import shutil
import subprocess


def send(title: str, body: str) -> None:
    if not shutil.which("notify-send"):
        raise OSError("notify-send is missing (package libnotify-bin)")
    subprocess.run(["notify-send", "--app-name=FileItLater", "--icon=fileitlater", "--",
                    title, html.escape(body, quote=False)], check=True, timeout=10, capture_output=True)
