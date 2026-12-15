"""Double-click entry shared by the source launcher and Windows release."""

import os
import sys
import traceback
import urllib.request
import webbrowser

from .runtime import application_root, configure_console, prepare_runtime


def main():
    root = application_root()
    os.chdir(root)
    prepare_runtime()
    work = root / ".videocut-work"
    work.mkdir(exist_ok=True)
    log = (work / "server.log").open("a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = log
    configure_console()
    try:
        try:
            with urllib.request.urlopen("http://127.0.0.1:8765/", timeout=2) as response:
                existing = response.read(2048).decode("utf-8", errors="replace")
            if 'name="application-name" content="videocut-local"' in existing:
                webbrowser.open("http://127.0.0.1:8765/")
                return
        except (OSError, ValueError):
            pass
        from .web import serve
        from .updates import check
        import threading
        threading.Thread(target=check, args=(root, work), daemon=True).start()
        serve(workspace=work)
    except Exception:
        traceback.print_exc()
        from tkinter import Tk, messagebox
        window = Tk()
        window.withdraw()
        messagebox.showerror("快剪未能启动", f"请检查处理环境或正在运行的工具。\n详细记录：{work / 'server.log'}")
        window.destroy()


if __name__ == "__main__":
    main()
