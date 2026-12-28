"""
updater.py — Auto-update module for LogiDesk
===========================================
Handles checking GitHub Releases for new versions, displaying a styled CustomTkinter
update dialog with changelogs, downloading updates with progress tracking, and performing
safe Windows executable replacement and restart.
"""

import os
import sys
import ssl
import json
import tempfile
import threading
import subprocess
import urllib.request
import urllib.error
import customtkinter as ctk
from tkinter import messagebox

# Current local application version
APP_VERSION = "1.0.41"

# Target Public GitHub repository for releases
GITHUB_REPO = "shrey2250/Logi-desk-exe"


def _get_ssl_context():
    """
    Creates an SSL context that works reliably on all Windows machines:
    1. Tries certifi CA bundle if available.
    2. Loads root certificates from the Windows Certificate Store (ROOT & CA).
    3. Falls back to an unverified context so update checks never crash with SSL errors.
    """
    try:
        import certifi
        ca_file = certifi.where()
        if os.path.exists(ca_file):
            return ssl.create_default_context(cafile=ca_file)
    except Exception:
        pass

    try:
        ctx = ssl.create_default_context()
        for store in ("ROOT", "CA"):
            for cert, encoding, trust in ssl.enum_certificates(store):
                if encoding == "x509_asn":
                    try:
                        ctx.load_verify_locations(cadata=cert)
                    except Exception:
                        pass
        return ctx
    except Exception:
        pass

    return ssl._create_unverified_context()


def _safe_urlopen(req, timeout=None):
    """
    Safely opens a URL with automatic SSL certificate fallback so SSL: CERTIFICATE_VERIFY_FAILED
    never crashes or prevents updates on client Windows machines.
    """
    ctx = _get_ssl_context()
    try:
        if timeout:
            return urllib.request.urlopen(req, context=ctx, timeout=timeout)
        return urllib.request.urlopen(req, context=ctx)
    except Exception as e:
        err_msg = str(e).lower()
        if "certificate_verify_failed" in err_msg or "certificate verify failed" in err_msg or "ssl" in err_msg:
            unverified_ctx = ssl._create_unverified_context()
            if timeout:
                return urllib.request.urlopen(req, context=unverified_ctx, timeout=timeout)
            return urllib.request.urlopen(req, context=unverified_ctx)
        raise


def _parse_version(v_str: str):
    """Parses a version string like 'v1.2.3' or '1.2.0' into a tuple of ints."""
    cleaned = v_str.strip().lstrip("vV")
    parts = []
    for part in cleaned.split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def check_for_updates_async(parent_window, repo: str = GITHUB_REPO, silent: bool = True):
    """
    Checks for updates in a background thread.
    - If silent=True: only displays UI if an update is actually available.
    - If silent=False: alerts user even if the app is already up to date.
    """
    def _worker():
        if not repo or "your-username" in repo:
            # Repo placeholder not configured yet
            if not silent:
                parent_window.after(0, lambda: messagebox.showinfo(
                    "Check for Updates",
                    f"LogiDesk is currently v{APP_VERSION}.\n\nPlease configure your GitHub Releases repository in updater.py."
                ))
            return

        try:
            api_url = f"https://api.github.com/repos/{repo}/releases/latest"
            req = urllib.request.Request(
                api_url,
                headers={"User-Agent": "LogiDesk-AppUpdater", "Accept": "application/vnd.github.v3+json"}
            )
            with _safe_urlopen(req, timeout=8) as resp:
                if resp.status != 200:
                    return
                data = json.loads(resp.read().decode("utf-8"))

            tag_name = data.get("tag_name", "")
            remote_ver = _parse_version(tag_name)
            local_ver = _parse_version(APP_VERSION)

            if remote_ver > local_ver:
                # Find the Windows .exe asset in the release
                exe_asset = None
                for asset in data.get("assets", []):
                    name = asset.get("name", "").lower()
                    if name.endswith(".exe"):
                        exe_asset = asset
                        break

                download_url = exe_asset["browser_download_url"] if exe_asset else data.get("html_url")
                changelog = data.get("body", "No release notes provided.")

                # Prompt user on main UI thread
                parent_window.after(
                    0,
                    lambda: UpdateDialog(
                        parent=parent_window,
                        current_version=APP_VERSION,
                        latest_version=tag_name,
                        changelog=changelog,
                        download_url=download_url,
                        asset_name=exe_asset["name"] if exe_asset else "LogiDesk.exe"
                    )
                )
            else:
                if not silent:
                    parent_window.after(
                        0,
                        lambda: messagebox.showinfo(
                            "Up to Date",
                            f"You are using the latest version of Shrey Logistics Suite (v{APP_VERSION})."
                        )
                    )
        except Exception as err:
            if not silent:
                parent_window.after(
                    0,
                    lambda: messagebox.showerror(
                        "Update Check Failed",
                        f"Could not check for updates.\n\nError: {err}"
                    )
                )

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()


def apply_update_and_restart(new_exe_path):
    """Creates a batch script to replace the current running executable and restart."""
    current_exe = sys.executable
    if not getattr(sys, "frozen", False):
        messagebox.showinfo(
            "Development Mode",
            f"Update downloaded successfully to:\n{new_exe_path}\n\n(File swap is skipped in script dev mode)."
        )
        return

    batch_path = os.path.join(tempfile.gettempdir(), "logidesk_update.bat")
    batch_script = f"""@echo off
timeout /t 2 /nobreak > NUL
:retry
move /y "{new_exe_path}" "{current_exe}" > NUL 2>&1
if errorlevel 1 (
    timeout /t 1 /nobreak > NUL
    goto retry
)
start "" "{current_exe}"
del "%~f0"
"""
    with open(batch_path, "w") as f:
        f.write(batch_script)

    subprocess.Popen(
        ["cmd.exe", "/c", batch_path],
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        close_fds=True
    )
    sys.exit(0)


class UpdateDialog(ctk.CTkToplevel):
    """A modal dialog styled with Apple HIG aesthetics to download & install updates."""

    def __init__(self, parent, current_version, latest_version, changelog, download_url, asset_name):
        super().__init__(parent)
        self.parent = parent
        self.current_version = current_version
        self.latest_version = latest_version
        self.changelog = changelog
        self.download_url = download_url
        self.asset_name = asset_name
        self.is_downloading = False
        self.target_file = None

        self.title("Software Update Available")
        self.geometry("500x440")
        self.resizable(False, False)
        self.attributes("-topmost", False)
        self.transient(parent)

        # Center on parent window
        self.update_idletasks()
        try:
            px = parent.winfo_x() + (parent.winfo_width() // 2) - 250
            py = parent.winfo_y() + (parent.winfo_height() // 2) - 220
            self.geometry(f"+{max(0, px)}+{max(0, py)}")
        except Exception:
            pass

        self._build_ui(current_version, latest_version, changelog)

    def _build_ui(self, current_ver, new_ver, changelog):
        # Header Badge
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=24, pady=(20, 10))

        title_lbl = ctk.CTkLabel(
            header,
            text=f"A new version of Shrey Logistics Suite is available!",
            font=ctk.CTkFont(family="Segoe UI", size=16, weight="bold"),
            anchor="w"
        )
        title_lbl.pack(anchor="w")

        sub_lbl = ctk.CTkLabel(
            header,
            text=f"Shrey Logistics Suite {new_ver} is now available (you have v{current_ver}).",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=("#3C3C43", "#8E8E93"),
            anchor="w"
        )
        sub_lbl.pack(anchor="w", pady=(2, 0))

        # Changelog preview
        cl_box = ctk.CTkTextbox(
            self,
            height=180,
            corner_radius=8,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            wrap="word",
            border_width=1,
            border_color=("#D1D1D6", "#38383A")
        )
        cl_box.pack(fill="both", expand=True, padx=24, pady=10)
        cl_box.insert("1.0", f"Release Notes for {new_ver}:\n\n{changelog.strip()}")
        cl_box.configure(state="disabled")

        # Progress bar (hidden initially)
        self.prog_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.prog_frame.pack(fill="x", padx=24, pady=(0, 10))

        self.status_lbl = ctk.CTkLabel(
            self.prog_frame,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=("#3C3C43", "#8E8E93")
        )
        self.status_lbl.pack(anchor="w")

        self.progress_bar = ctk.CTkProgressBar(self.prog_frame)
        self.progress_bar.set(0)

        # Buttons
        self.btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.btn_frame.pack(fill="x", padx=24, pady=(0, 20))

        self.skip_btn = ctk.CTkButton(
            self.btn_frame,
            text="Remind Me Later",
            fg_color="transparent",
            text_color=("#71717A", "#A1A1AA"),
            hover_color=("#E5E5EA", "#1E1E22"),
            command=self.destroy
        )
        self.skip_btn.pack(side="left")

        self.bg_btn = ctk.CTkButton(
            self.btn_frame,
            text="Download in Background",
            fg_color="transparent",
            text_color=("#71717A", "#A1A1AA"),
            hover_color=("#E5E5EA", "#1E1E22"),
            command=self._start_background_download
        )
        self.bg_btn.pack(side="left", padx=8)

        self.update_btn = ctk.CTkButton(
            self.btn_frame,
            text="Update Now",
            fg_color=("#D90429", "#EF233C"),
            hover_color=("#BA0020", "#D90429"),
            text_color="#FFFFFF",
            command=self._start_foreground_download
        )
        self.update_btn.pack(side="right")

    def _start_background_download(self):
        """Starts the download thread and dismisses this dialog so the user can continue working."""
        if self.is_downloading:
            self.destroy()
            return
        self.is_downloading = True
        threading.Thread(target=self._download_worker, args=(True,), daemon=True).start()
        self.destroy()

    def _start_foreground_download(self):
        """Starts downloading with visible progress in the dialog, but with option to hide to background."""
        if self.is_downloading:
            return
        self.is_downloading = True
        self.bg_btn.configure(text="Hide to Background", command=self.destroy)
        self.update_btn.configure(state="disabled", text="Downloading...")
        self.progress_bar.pack(fill="x", pady=(4, 0))
        threading.Thread(target=self._download_worker, args=(False,), daemon=True).start()

    def _download_worker(self, is_bg_mode):
        try:
            temp_dir = tempfile.gettempdir()
            target_file = os.path.join(temp_dir, f"update_{self.asset_name}")
            self.target_file = target_file

            req = urllib.request.Request(
                self.download_url,
                headers={"User-Agent": "LogiDesk-AppUpdater"}
            )

            with _safe_urlopen(req) as resp, open(target_file, "wb") as out:
                total_size = int(resp.info().get("Content-Length", 0))
                downloaded = 0
                block_size = 65536

                while True:
                    buffer = resp.read(block_size)
                    if not buffer:
                        break
                    downloaded += len(buffer)
                    out.write(buffer)

                    if total_size > 0:
                        pct = downloaded / total_size
                        mb_done = downloaded / (1024 * 1024)
                        mb_total = total_size / (1024 * 1024)
                        status_str = f"Downloading: {mb_done:.1f} MB / {mb_total:.1f} MB ({int(pct*100)}%)"

                        # Update dialog if still open
                        try:
                            if self.winfo_exists():
                                self.after(0, lambda p=pct, s=status_str: self._update_dialog_progress(p, s))
                        except Exception:
                            pass

                        # Always update main window sidebar status
                        try:
                            if hasattr(self.parent, "show_update_progress"):
                                self.parent.after(0, lambda p=pct, s=f"{int(p*100)}%": self.parent.show_update_progress(p, s))
                        except Exception:
                            pass

            # Download complete!
            try:
                self.after(0, lambda: self._on_download_success(target_file, is_bg_mode))
            except Exception:
                pass

        except Exception as e:
            try:
                self.after(0, lambda err=e: self._handle_download_error(err))
            except Exception:
                pass

    def _update_dialog_progress(self, pct, status_text):
        try:
            if self.winfo_exists():
                self.progress_bar.set(pct)
                self.status_lbl.configure(text=status_text)
        except Exception:
            pass

    def _on_download_success(self, target_file, is_bg_mode):
        # Update main window with ready button
        if hasattr(self.parent, "show_update_ready"):
            try:
                self.parent.show_update_ready(target_file, self.latest_version)
            except Exception:
                pass

        # If dialog is still open, prompt user to restart now
        if self.winfo_exists():
            self.progress_bar.set(1.0)
            self.status_lbl.configure(text="Download complete! Ready to restart.")
            self.bg_btn.destroy()
            self.skip_btn.configure(text="Restart Later", state="normal", command=self.destroy)
            self.update_btn.configure(
                text="Restart Now",
                state="normal",
                fg_color="#34C759",
                hover_color="#28CD41",
                command=lambda: apply_update_and_restart(target_file)
            )
        else:
            # If downloaded completely in background, notify user gently with a non-blocking prompt
            try:
                ans = messagebox.askyesno(
                    "Update Ready",
                    f"LogiDesk {self.latest_version} has been downloaded in the background.\n\n"
                    "Would you like to restart now to apply the update?"
                )
                if ans:
                    apply_update_and_restart(target_file)
            except Exception:
                pass

    def _handle_download_error(self, err):
        self.is_downloading = False
        try:
            if self.winfo_exists():
                self.skip_btn.configure(state="normal")
                self.update_btn.configure(state="normal", text="Retry Update")
                self.status_lbl.configure(text="Download failed.")
                messagebox.showerror("Update Error", f"Failed to download the update:\n\n{err}")
            else:
                messagebox.showerror("Update Error", f"Background update download failed:\n\n{err}")
        except Exception:
            pass
