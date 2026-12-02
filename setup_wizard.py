"""Graphical front end for the gateway installer. Run install-astrill.py --wizard."""

import ipaddress
from pathlib import Path
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import webbrowser


class Wizard:
    def __init__(self, root, router):
        self.root = root
        self.installer = Path(__file__).with_name("install-astrill.py")
        self.router = tk.StringVar(value=router)
        self.board = tk.StringVar(value="r5c")
        self.profile = tk.StringVar()
        self.wifi = tk.BooleanVar(value=True)
        self.wifi_details = ""
        self.result = queue.Queue()
        self.busy = False
        root.title("Astrill VPN · Gateway setup")
        root.minsize(560, 360)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        self.page = ttk.Frame(root, padding=24)
        self.page.grid(sticky="nsew")
        self.page.columnconfigure(0, weight=1)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.inputs()

    def close(self):
        if self.busy:
            messagebox.showinfo("Setup in progress", "Wait for this step to finish. Check the terminal for an SSH prompt.")
        else:
            self.root.destroy()

    def clear(self, title):
        for child in self.page.winfo_children():
            child.destroy()
        ttk.Label(self.page, text=title, font=("TkDefaultFont", 18, "bold")).pack(anchor="w", pady=(0, 12))

    def note(self, text):
        ttk.Label(self.page, text=text, wraplength=505, justify="left").pack(anchor="w", pady=(0, 12))

    def button(self, label, callback):
        ttk.Button(self.page, text=label, command=callback).pack(anchor="w", pady=(3, 0), ipady=2)

    def inputs(self):
        self.clear("Connect your gateway")
        self.note("Download a microSD image or continue below if your router is already set up.")
        row = ttk.Frame(self.page)
        row.pack(anchor="w")
        ttk.Combobox(row, state="readonly", width=6, values=("r5c", "r4s"), textvariable=self.board).pack(side="left")
        ttk.Button(row, text="Download verified SD image", command=self.firmware).pack(side="left", padx=8)
        self.button("Open hardware and first-boot guide", lambda: webbrowser.open(self.installer.with_name("README.md").as_uri()))
        ttk.Label(self.page, text="Router LAN address").pack(anchor="w", pady=(12, 2))
        ttk.Entry(self.page, textvariable=self.router, width=24).pack(anchor="w")
        ttk.Label(self.page, text="Astrill WireGuard profile").pack(anchor="w", pady=(12, 2))
        row = ttk.Frame(self.page)
        row.pack(fill="x")
        ttk.Entry(row, textvariable=self.profile).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Browse…", command=self.browse).pack(side="left", padx=(8, 0))
        ttk.Checkbutton(self.page, text="Set up Wi-Fi automatically on an R5C", variable=self.wifi).pack(anchor="w", pady=8)
        self.button("Check profile", self.check)

    def firmware(self):
        directory = filedialog.askdirectory(title="Save the firmware image")
        if directory:
            self.run(["--download-firmware", self.board.get(), "--directory", directory],
                     "Downloading and verifying firmware", self.firmware_ready, self.inputs)

    def firmware_ready(self, result):
        self.clear("Firmware ready")
        self.note(result.strip())
        self.note("Write the image to a blank microSD with an image writer. Insert it into the powered-off NanoPi. Follow the first-boot guide to set the root password and LAN address over Ethernet.")
        self.button("Open first-boot guide", lambda: webbrowser.open(self.installer.with_name("README.md").as_uri()))
        self.button("Continue to router setup", self.inputs)

    def browse(self):
        path = filedialog.askopenfilename(title="Choose your Astrill export", filetypes=[("WireGuard profile", "*.conf"), ("All files", "*")])
        if path:
            self.profile.set(path)

    def check(self):
        try:
            self.router.set(str(ipaddress.IPv4Address(self.router.get().strip())))
        except ValueError:
            messagebox.showerror("Router address", "Enter the IPv4 address of the router's LAN port.")
            return
        if not self.profile.get().strip():
            messagebox.showerror("Profile required", "Choose your Astrill WireGuard export.")
            return
        self.run(["--check", self.profile.get()], "Checking the profile", self.review, self.inputs)

    def review(self, result):
        self.clear("Review installation")
        self.note(f"Router   {self.router.get()}\nProfile   {Path(self.profile.get()).name}\n{result.strip()}")
        self.note("Install saves the current router configuration, installs the Astrill dashboard and ad filter, changes LAN routing and reboots the gateway. Connected clients will briefly disconnect.")
        self.note("Keep the terminal open. OpenSSH may ask you to confirm the router identity or enter its root password there.")
        self.button("Install and reboot router", lambda: self.run(
            ["--profile", self.profile.get(), *([] if self.wifi.get() else ["--wired-only"])], "Installing on the gateway", self.verify_page, self.inputs))
        self.button("Back", self.inputs)

    def verify_page(self, result=None):
        self.clear("Verify the gateway")
        if result:
            self.wifi_details = "\n".join(line for line in result.splitlines() if line.startswith(("Wi-Fi name: ", "Wi-Fi password: ")))
        if self.wifi_details:
            self.note(self.wifi_details)
        self.note("Wait for the router to restart, then reconnect this computer by Ethernet and renew its DHCP lease. Open a website to generate tunnel traffic.")
        self.note("The check reads the handshake age, LAN routing table and forwarding settings. SSH may prompt again in the terminal.")
        self.button("Verify connection", lambda: self.run(
            ["--verify"], "Checking the gateway", self.complete, self.verify_page))

    def complete(self, result):
        self.clear("Gateway checks passed")
        self.note(result.strip())
        self.note("Open the dashboard to control the tunnel. From this wired computer, compare the exit IP with your Astrill server before connecting other devices.")
        self.button("Open router dashboard", lambda: webbrowser.open(f"http://{self.router.get()}/cgi-bin/luci/admin/services/astrill"))
        self.button("Check client exit IP", lambda: webbrowser.open("https://www.astrill.com/what-is-my-ip"))
        self.button("Finish", self.close)

    def run(self, args, title, success, retry):
        if self.busy:
            return
        self.busy = True
        self.clear(title)
        if "--download-firmware" in args:
            self.note("Keep this window open while the image downloads. Its SHA-256 will be checked before the file is saved.")
        else:
            self.note("Check the terminal for any SSH prompts. Keep the gateway powered on.")
        bar = ttk.Progressbar(self.page, mode="indeterminate")
        bar.pack(fill="x")
        bar.start()
        cmd = [sys.executable, str(self.installer), "--router", self.router.get(), *args]

        def worker():
            try:
                process = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
                self.result.put((process.returncode, process.stdout))
            except OSError as error:
                self.result.put((1, str(error)))

        def poll():
            try:
                code, output = self.result.get_nowait()
            except queue.Empty:
                self.root.after(100, poll)
                return
            self.busy = False
            bar.stop()
            if code:
                self.clear("Step needs attention")
                self.note(output.strip()[-1200:] or "Check the terminal and the router connection.")
                self.button("Back and retry", retry)
            else:
                success(output)

        threading.Thread(target=worker, daemon=True).start()
        self.root.after(100, poll)


def launch(router):
    try:
        root = tk.Tk()
    except tk.TclError:
        print("Open the wizard in a desktop terminal with a display, or use --profile.", file=sys.stderr)
        return 2
    Wizard(root, router)
    root.mainloop()
    return 0
