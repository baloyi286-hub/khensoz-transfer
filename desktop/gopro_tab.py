"""GoPro HERO11 control tab for Khensoz Transfer.

The Open GoPro SDK is imported lazily so normal iPhone transfers still work
when the optional GoPro dependencies or a camera are unavailable.
"""
import asyncio
import threading
import time
import platform
import subprocess
import traceback
import importlib.metadata
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk


def mount_gopro_tab(parent, root):
    status = tk.StringVar(value="Not connected")
    connection = tk.StringVar(value="USB")
    seconds = tk.StringVar(value="10")
    output = tk.StringVar(value=str(Path.home() / "Videos" / "GoPro"))
    busy = [False]
    started_at = [0.0]
    active_mode = ['']
    diagnostic_log = []
    def log(message):
        diagnostic_log.append(message)
        diagnostic_log[:] = diagnostic_log[-80:]
        def display():
            details.configure(state="normal")
            details.delete("1.0", "end")
            details.insert("1.0", "\n".join(diagnostic_log))
            details.configure(state="disabled")
        root.after(0, display)
    def diagnose():
        def worker():
            log("Windows: " + platform.platform())
            try:
                log("Open GoPro SDK: " + importlib.metadata.version("open-gopro"))
            except importlib.metadata.PackageNotFoundError:
                log("Open GoPro SDK: not installed")
            for label, cmd in [
                ("Bluetooth adapters", "Get-PnpDevice -Class Bluetooth | Select-Object Status,FriendlyName | Format-Table -AutoSize"),
                ("Detected GoPro/USB devices", "Get-PnpDevice -PresentOnly | Where-Object { $_.FriendlyName -match 'GoPro|HERO|RNDIS' } | Select-Object Status,FriendlyName | Format-Table -AutoSize"),
                ("Network adapters", "Get-NetAdapter | Select-Object Name,Status,InterfaceDescription | Format-Table -AutoSize"),
            ]:
                try:
                    p = subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                                       capture_output=True, text=True, timeout=15,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    log(label + ":\n" + (p.stdout.strip() or p.stderr.strip() or "No matching devices"))
                except (OSError, subprocess.TimeoutExpired) as exc:
                    log(label + ": " + str(exc))
            log("Diagnostics complete. Camera discovery requires Test connection.")
        threading.Thread(target=worker, daemon=True).start()


    ttk.Label(parent, text="GoPro HERO11 Black", style="Dark.TLabel",
              font=("Segoe UI", 20, "bold")).pack(anchor="w", pady=(0, 12))
    ttk.Label(parent, text="Record on the camera and download the original file to Windows. "
              "The camera must have a microSD card for native recording.",
              style="Dark.TLabel", wraplength=780).pack(anchor="w", pady=(0, 12))
    ttk.Label(parent, textvariable=status, style="Dark.TLabel",
              wraplength=780).pack(anchor="w", pady=(0, 14))
    ttk.Label(parent, text="Connection", style="Dark.TLabel").pack(anchor="w")
    ttk.Combobox(parent, textvariable=connection, values=("USB", "Wi-Fi / Bluetooth"),
                 state="readonly", width=28).pack(anchor="w", pady=(3, 12))
    ttk.Label(parent, text="Record duration (seconds)", style="Dark.TLabel").pack(anchor="w")
    ttk.Entry(parent, textvariable=seconds, width=14).pack(anchor="w", pady=(3, 12))
    ttk.Label(parent, text="Save original media to", style="Dark.TLabel").pack(anchor="w")
    ttk.Entry(parent, textvariable=output, width=72).pack(fill="x", pady=(3, 6))
    ttk.Button(parent, text="Choose folder", style="Dark.TButton",
               command=lambda: output.set(filedialog.askdirectory() or output.get())).pack(anchor="w", pady=(0, 15))

    def report(message):
        try:
            root.after(0, lambda: status.set(message))
        except RuntimeError:
            pass

    ttk.Label(parent, text="Connection diagnostics", style="Dark.TLabel").pack(anchor="w", pady=(12, 4))
    details = tk.Text(parent, height=12, bg="#272822", fg="#f8f8f2", font=("Consolas", 9), wrap="word")
    details.pack(fill="x", pady=(0, 8))
    details.configure(state="disabled")
    diagnostics_row = ttk.Frame(parent, style="Dark.TFrame")
    diagnostics_row.pack(anchor="w", pady=(0, 12))
    ttk.Button(diagnostics_row, text="Run diagnostics", style="Dark.TButton",
               command=diagnose).pack(side="left", padx=(0, 8))
    def copy_log():
        root.clipboard_clear()
        root.clipboard_append("\n".join(diagnostic_log))
    ttk.Button(diagnostics_row, text="Copy diagnostics", style="Dark.TButton",
               command=copy_log).pack(side="left")

    def wireless_diagnostic():
        if busy[0]:
            report("An existing GoPro operation is running. Wait for it to finish before testing wireless.")
            return
        busy[0] = True
        started_at[0] = time.monotonic()
        active_mode[0] = "Wireless diagnostic"
        log("=== Wireless diagnostic started (no recording; USB unchanged) ===")
        report("Checking Windows Bluetooth and Wi-Fi...")
        async def probe():
            from open_gopro import WirelessGoPro
            from bleak import BleakScanner
            log("STEP 1: Discovering GoPro 8755 using Bluetooth LE...")
            try:
                devices = await asyncio.wait_for(BleakScanner.discover(timeout=10), timeout=16)
                matches = [d for d in devices if "gopro" in (d.name or "").lower()]
                for device in matches:
                    log("Discovered: " + str(device.name) + " (" + str(device.address) + ")")
                if not matches:
                    raise RuntimeError("No GoPro advertisements detected. Enable camera wireless pairing.")
            except Exception as exc:
                log("STEP 1 FAILED: " + type(exc).__name__ + ": " + str(exc))
                report("Bluetooth discovery failed.")
                return

            # The SDK's BLE-only mode isolates pairing and GATT initialization
            # from Windows Wi-Fi switching. No credentials are printed.
            log("STEP 2: Connecting Bluetooth control channel (BLE only)...")
            report("Connecting GoPro Bluetooth control channel...")
            stage = "Bluetooth GATT connection"
            try:
                ble = WirelessGoPro(target="8755", interfaces={WirelessGoPro.Interface.BLE})
                async with asyncio.timeout(45):
                    async with ble as camera:
                        log("STEP 2 OK: Bluetooth GATT session established.")
                        report("Bluetooth connected. Requesting camera information...")
                        stage = "Bluetooth hardware-info command"
                        log("STEP 3: Reading camera hardware info over Bluetooth...")
                        info = await asyncio.wait_for(camera.ble_command.get_hardware_info(), timeout=12)
                        if not info.ok:
                            raise RuntimeError("Camera rejected hardware-info command: " + str(info))
                        hardware = info.data
                        log("STEP 3 OK: Camera responds to BLE commands.")
                        ssid = getattr(hardware, "ap_ssid", None)
                        if ssid:
                            log("Camera Wi-Fi SSID: " + str(ssid))
                        stage = "Bluetooth Wi-Fi activation command"
                        log("STEP 4: Requesting camera Wi-Fi access point activation...")
                        result = await asyncio.wait_for(camera.ble_command.enable_wifi_ap(enable=True), timeout=12)
                        if not result.ok:
                            raise RuntimeError("Camera rejected Wi-Fi activation: " + str(result))
                        log("STEP 4 OK: Camera accepted Wi-Fi activation command.")
                        report("GoPro Wi-Fi activation accepted. Checking network visibility...")
                        await asyncio.sleep(4)
            except TimeoutError:
                log("TIMEOUT during: " + stage)
                log("BLE discovery succeeded, but this stage did not complete. Check that GoPro is not connected to Quik or another BLE controller.")
                report("Wireless timeout: " + stage)
                return
            except Exception as exc:
                log("FAILED during " + stage + ": " + type(exc).__name__ + ": " + str(exc))
                log(traceback.format_exc()[-1200:])
                report("Bluetooth control failed; see diagnostic log.")
                return

            log("STEP 5: Checking Windows visible Wi-Fi networks...")
            try:
                scan = subprocess.run(["netsh", "wlan", "show", "networks", "mode=bssid"],
                                      capture_output=True, text=True, timeout=15,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                names = [line.strip() for line in scan.stdout.splitlines() if line.strip().startswith("SSID ")]
                matching = [line for line in names if "gopro" in line.lower() or (ssid and str(ssid).lower() in line.lower())]
                log("Visible GoPro SSIDs: " + ("; ".join(matching) if matching else "none found"))
            except Exception as exc:
                log("Wi-Fi scan error: " + str(exc))

            log("STEP 6: Opening full GoPro BLE + Wi-Fi SDK session...")
            report("Connecting Windows Wi-Fi to GoPro using SDK...")
            try:
                wireless = WirelessGoPro(target="8755", host_wifi_interface="Wi-Fi",
                                        interfaces={WirelessGoPro.Interface.BLE, WirelessGoPro.Interface.WIFI_AP})
                async with asyncio.timeout(75):
                    async with wireless as camera:
                        log("STEP 6 OK: SDK connected over Bluetooth and Wi-Fi.")
                        log("STEP 7: Checking camera HTTP command response...")
                        response = await asyncio.wait_for(camera.http_command.get_camera_info(), timeout=15)
                        if not response.ok:
                            raise RuntimeError("Camera HTTP command failed: " + str(response))
                        log("STEP 7 OK: Camera HTTP API responds. Wireless control ready.")
                        report("SUCCESS: Wireless camera control verified.")
            except TimeoutError:
                log("FAILED at STEP 6/7: Full Wi-Fi connection or camera HTTP request timed out.")
                report("Wi-Fi setup timed out. See diagnostic log.")
            except Exception as exc:
                log("FAILED at STEP 6/7: " + type(exc).__name__ + ": " + str(exc))
                log(traceback.format_exc()[-1400:])
                report("Wi-Fi connection failed. See diagnostic log.")
        def worker():
            try:
                for label, command in [
                    ("Windows Wi-Fi adapters", "Get-NetAdapter | Where-Object {$_.InterfaceDescription -match 'Wireless|Wi-Fi|802.11'} | Select-Object Name,Status,InterfaceDescription | Format-Table -AutoSize"),
                    ("Wi-Fi connection", "netsh wlan show interfaces"),
                    ("GoPro paired devices", "Get-PnpDevice -Class Bluetooth | Where-Object {$_.FriendlyName -match 'GoPro|HERO'} | Select-Object Status,FriendlyName | Format-Table -AutoSize"),
                ]:
                    try:
                        result = subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True, timeout=12, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                        log(label + ":\n" + (result.stdout.strip() or result.stderr.strip() or "No matching information"))
                    except Exception as exc:
                        log(label + " failed: " + str(exc))
                asyncio.run(probe())
            except Exception as exc:
                log("Diagnostic error: " + type(exc).__name__ + ": " + str(exc))
                report("Wireless diagnostic failed: " + str(exc))
            finally:
                busy[0] = False
                log("=== Wireless diagnostic finished ===")
        threading.Thread(target=worker, daemon=True).start()

    ttk.Button(diagnostics_row, text="Test wireless SDK", style="Dark.TButton",
               command=wireless_diagnostic).pack(side="left", padx=(0, 8))

    def launch(action):
        if busy[0]:
            elapsed = int(time.monotonic() - started_at[0])
            report(f"{active_mode[0]} connection pending ({elapsed}s). Waiting for SDK timeout.")
            log(f"Connection pending after {elapsed}s. Wait for this attempt to finish before retrying.")
            return
        try:
            duration = int(seconds.get())
            if duration < 1 or duration > 86400:
                raise ValueError()
        except ValueError:
            messagebox.showerror("Invalid duration", "Choose 1 to 86400 seconds.")
            return
        mode = connection.get()
        folder = Path(output.get()).expanduser()
        busy[0] = True
        started_at[0] = time.monotonic()
        active_mode[0] = mode
        log('Starting ' + action + ' via ' + mode)

        async def operate():
            from open_gopro import WiredGoPro, WirelessGoPro
            # Use a fresh connection per operation to avoid sharing an asyncio
            # loop with tkinter. The SDK closes the camera on context exit.
            if mode != "USB": log("Loading wireless GoPro transport (Bluetooth discovery then Wi-Fi control)...")
            camera = WiredGoPro() if mode == "USB" else WirelessGoPro()
            if mode != "USB":
                log("Opening wireless SDK session; camera showing connected does not yet confirm API readiness...")
                report("Discovering GoPro wireless control connection...")
            # Explicit timeout avoids indefinite hangs when Windows recognizes a
            # USB device but the Open GoPro command transport is unavailable.
            from contextlib import nullcontext
            async with (asyncio.timeout(75 if action == 'check' else duration + 75) if mode != 'USB' else nullcontext()):
             async with camera as gopro:
                if mode != "USB":
                    log("Wireless SDK session opened; testing HTTP command channel")
                    report("Wireless transport opened. Checking command channel...")
                if action == "check":
                    if mode != "USB": log("Requesting camera info over wireless GoPro HTTP API...")
                    response = await (asyncio.wait_for(gopro.http_command.get_camera_info(), timeout=15) if mode != "USB" else gopro.http_command.get_camera_info())
                    if not response.ok:
                        raise RuntimeError(str(response))
                    if mode != "USB": log("Wireless camera info received: " + str(response.data))
                    report(("Wireless control verified: " if mode != "USB" else "Connected: ") + str(response.data))
                    return
                folder.mkdir(parents=True, exist_ok=True)
                # Native capture happens on the camera's SD card.
                report("Starting camera recording...")
                from open_gopro import Params
                if mode != "USB": log("Sending shutter ENABLE command...")
                start = await (asyncio.wait_for(gopro.http_command.set_shutter(shutter=Params.Toggle.ENABLE), timeout=15) if mode != "USB" else gopro.http_command.set_shutter(shutter=Params.Toggle.ENABLE))
                if not start.ok:
                    raise RuntimeError(str(start))
                try:
                    report(f"Recording on GoPro for {duration} seconds...")
                    await asyncio.sleep(duration)
                finally:
                    if mode != "USB": log("Sending shutter DISABLE command...")
                    stop = await (asyncio.wait_for(gopro.http_command.set_shutter(shutter=Params.Toggle.DISABLE), timeout=15) if mode != "USB" else gopro.http_command.set_shutter(shutter=Params.Toggle.DISABLE))
                    if not stop.ok:
                        raise RuntimeError("Could not confirm recording stopped: " + str(stop))
                report("Recording stopped. Looking up last video...")
                if mode != "USB": log("Requesting last captured media...")
                last = await (asyncio.wait_for(gopro.http_command.get_last_captured_media(), timeout=20) if mode != "USB" else gopro.http_command.get_last_captured_media())
                if not last.ok:
                    raise RuntimeError(str(last))
                # Last-captured media is modelled as a MediaPath; field names
                # can vary between SDK versions, so report it if not recognized.
                media = last.data
                directory = getattr(media, "folder", None)
                filename = getattr(media, "file", None)
                if not directory or not filename:
                    report("Video saved on GoPro SD card. Media: " + str(media))
                    return
                target = folder / filename
                if target.exists():
                    target = folder / (target.stem + "-gopro" + target.suffix)
                report("Downloading original: " + filename)
                result = await gopro.http_command.download_file(
                    camera_file=media.as_path, local_file=target)
                if not result.ok:
                    raise RuntimeError(str(result))
                report("Downloaded: " + str(target))

        def work():
            try:
                asyncio.run(operate())
            except TimeoutError:
                log("TIMEOUT: GoPro SDK did not complete the requested connection or command within the timeout. Windows USB detection alone does not confirm Open GoPro API access.")
                report("GoPro control timed out. Run diagnostics and copy the log.")
            except ImportError as exc:
                log("ImportError: " + str(exc))
                report("GoPro SDK unavailable: " + str(exc) + ". Install open-gopro.")
            except Exception as exc:
                log(type(exc).__name__ + ": " + str(exc) + "\\n" + traceback.format_exc()[-3000:])
                report("GoPro error: " + str(exc))
            finally:
                busy[0] = False
                if mode != "USB": log("Wireless operation finished; controls available again.")

        threading.Thread(target=work, daemon=True).start()

    row = ttk.Frame(parent, style="Dark.TFrame")
    row.pack(anchor="w", pady=8)
    ttk.Button(row, text="Test connection", style="Dark.TButton",
               command=lambda: launch("check")).pack(side="left", padx=(0, 8))
    ttk.Button(row, text="Record + download", style="Dark.TButton",
               command=lambda: launch("record")).pack(side="left")

    # Direct USB webcam capture is intentionally independent of Open GoPro
    # shutter commands and the existing USB record/download workflow.
    ttk.Separator(parent, orient="horizontal").pack(fill="x", pady=(12, 12))
    ttk.Label(parent, text="GoPro Live to PC (no camera SD recording)",
              style="Dark.TLabel", font=("Segoe UI", 13, "bold")).pack(anchor="w")
    ttk.Label(parent,
              text="Requires GoPro Webcam or another Windows DirectShow camera source. "
                   "Captures video straight to your selected PC folder while recording. "
                   "This mode does not send a GoPro shutter command; audio is not captured.",
              style="Dark.TLabel", wraplength=780).pack(anchor="w", pady=(4, 8))
    live_source = tk.StringVar()
    live_status = tk.StringVar(value="Not recording")
    live_recorder = [None]
    live_busy = [False]
    ttk.Label(parent, text="Live video source", style="Dark.TLabel").pack(anchor="w")
    live_combo = ttk.Combobox(parent, textvariable=live_source, state="readonly", width=62)
    live_combo.pack(anchor="w", pady=(3, 8))
    ttk.Label(parent, textvariable=live_status, style="Dark.TLabel",
              wraplength=780).pack(anchor="w", pady=(4, 8))
    live_buttons = ttk.Frame(parent, style="Dark.TFrame")
    live_buttons.pack(anchor="w", pady=(0, 10))

    def refresh_sources():
        live_status.set("Looking for Windows webcam video sources...")
        def worker():
            try:
                from gopro_live import capture_devices
                devices = capture_devices()
                def update():
                    live_combo.configure(values=devices)
                    preferred = next((name for name in devices if "gopro" in name.lower()), None)
                    if preferred:
                        live_source.set(preferred)
                    elif devices and live_source.get() not in devices:
                        live_source.set(devices[0])
                    live_status.set(
                        str(len(devices)) + " video source(s) found. Select the GoPro webcam source."
                        if devices else
                        "No webcam source found. Install/start GoPro Webcam, connect the camera by USB, then refresh.")
                root.after(0, update)
            except Exception as exc:
                root.after(0, lambda message=str(exc): live_status.set("Camera discovery failed: " + message))
        threading.Thread(target=worker, daemon=True).start()

    def poll_live():
        recorder = live_recorder[0]
        if recorder is None:
            return
        progress = recorder.progress()
        if progress is None:
            return
        if not progress["running"]:
            live_status.set("Capture stopped unexpectedly. Click Stop & save to inspect the result.")
            return
        live_status.set(
            "Recording directly to laptop: " + str(progress["seconds"]) + "s, " +
            f'{progress["bytes"] / 1048576:.1f} MB written')
        root.after(1000, poll_live)

    def start_live():
        if live_busy[0] or live_recorder[0] is not None:
            return
        if not live_source.get():
            live_status.set("Choose a GoPro webcam video source first.")
            return
        live_busy[0] = True
        live_status.set("Starting live capture...")
        def worker():
            try:
                from gopro_live import GoProLiveRecorder
                recorder = GoProLiveRecorder()
                path = recorder.start(live_source.get(), output.get())
                def started():
                    live_recorder[0] = recorder
                    live_status.set("Recording directly to laptop: " + path)
                    poll_live()
                root.after(0, started)
            except Exception as exc:
                root.after(0, lambda message=str(exc): live_status.set("Live capture failed: " + message))
            finally:
                live_busy[0] = False
        threading.Thread(target=worker, daemon=True).start()

    def stop_live():
        recorder = live_recorder[0]
        if recorder is None or live_busy[0]:
            return
        live_busy[0] = True
        live_status.set("Finalizing video on laptop...")
        def worker():
            try:
                saved = recorder.stop()
                root.after(0, lambda: live_status.set("Saved on laptop: " + saved))
            except Exception as exc:
                root.after(0, lambda message=str(exc): live_status.set("Stop/save error: " + message))
            finally:
                live_recorder[0] = None
                live_busy[0] = False
        threading.Thread(target=worker, daemon=True).start()

    ttk.Button(live_buttons, text="Find video sources", style="Dark.TButton",
               command=refresh_sources).pack(side="left", padx=(0, 8))
    ttk.Button(live_buttons, text="Start live to PC", style="Dark.TButton",
               command=start_live).pack(side="left", padx=(0, 8))
    ttk.Button(live_buttons, text="Stop & save", style="Dark.TButton",
               command=stop_live).pack(side="left")
    ttk.Label(parent, text="Advanced controls, live preview, continuous PC capture, "
              "and camera media browser will follow after hardware validation. "
              "Wi-Fi/Bluetooth discovery may temporarily change the PC network connection.",
              style="Dark.TLabel", wraplength=780).pack(anchor="w", pady=(14, 0))
