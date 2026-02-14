#!/usr/bin/env python3
"""
Batch Media Renamer - GUI
Uses CustomTkinter for a modern macOS-like interface.
"""

import customtkinter as ctk
from tkinter import filedialog, messagebox
import threading
import logging
import queue
from pathlib import Path
from rename_media import MediaRenamer, logger
try:
    from version import __version__
except ImportError:
    __version__ = "0.0.0"

class QueueHandler(logging.Handler):
    """Redirects logging records to a thread-safe queue for UI display."""
    def __init__(self, log_queue):
        super().__init__()
        self.log_queue = log_queue

    def emit(self, record):
        msg = self.format(record)
        self.log_queue.put(msg)

class App(ctk.CTk):
    def __init__(self):
        super().__init__()

        # --- Window Configuration ---
        self.title(f"批次照片影片命名工具 (Batch Media Renamer) v{__version__}")
        self.geometry("700x550")
        ctk.set_appearance_mode("Dark")
        ctk.set_default_color_theme("blue")

        # --- Core Logic Init ---
        self.renamer = MediaRenamer()
        self.log_queue = queue.Queue()
        self.is_running = False

        # --- Logger Setup ---
        # Route logic logs to our queue
        q_handler = QueueHandler(self.log_queue)
        q_handler.setFormatter(logging.Formatter('%(asctime)s - %(message)s', datefmt='%H:%M:%S'))
        logger.addHandler(q_handler)
        logger.setLevel(logging.INFO)

        # --- UI Layout ---
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1) # Log/Progress area expands

        self._init_ui()
        
        # Check ExifTool immediately
        if not self.renamer.check_exiftool():
            self.log("[錯誤] 找不到 ExifTool！請檢查安裝。", "red")
            self.start_btn.configure(state="disabled")

        # Start listening for log messages
        self.after(100, self.poll_log_queue)

    def _init_ui(self):
        # 1. Header Frame
        self.header_frame = ctk.CTkFrame(self)
        self.header_frame.grid(row=0, column=0, padx=20, pady=(20, 10), sticky="ew")
        
        self.title_label = ctk.CTkLabel(self.header_frame, text=f"批次照片影片命名工具 v{__version__}", font=("Roboto Medium", 20))
        self.title_label.pack(pady=10)
        
        self.subtitle_label = ctk.CTkLabel(self.header_frame, text="Powered by ExifTool • 自動重新命名為 型號_YYYYMMDD_HHMMSS", text_color="gray")
        self.subtitle_label.pack(pady=(0, 10))

        # 2. Controls Frame
        self.controls_frame = ctk.CTkFrame(self)
        self.controls_frame.grid(row=1, column=0, padx=20, pady=10, sticky="ew")
        self.controls_frame.grid_columnconfigure(1, weight=1)

        # Path Entry & Browse (Source)
        self.path_entry = ctk.CTkEntry(self.controls_frame, placeholder_text="來源資料夾 (選擇要處理的照片/影片)...")
        self.path_entry.grid(row=0, column=0, columnspan=2, padx=10, pady=(10, 5), sticky="ew")
        
        self.browse_btn = ctk.CTkButton(self.controls_frame, text="瀏覽來源", command=self.browse_folder)
        self.browse_btn.grid(row=0, column=2, padx=10, pady=(10, 5))

        # Output Folder (Optional)
        self.out_entry = ctk.CTkEntry(self.controls_frame, placeholder_text="輸出資料夾 (選填：將改名後的檔案移動至此)")
        self.out_entry.grid(row=1, column=0, columnspan=2, padx=10, pady=(5, 10), sticky="ew")
        
        self.browse_out_btn = ctk.CTkButton(self.controls_frame, text="瀏覽輸出", command=self.browse_out_folder)
        self.browse_out_btn.grid(row=1, column=2, padx=10, pady=(5, 10))

        # Options
        self.recursive_var = ctk.BooleanVar(value=True)
        self.dryrun_var = ctk.BooleanVar(value=True)

        self.recursive_switch = ctk.CTkSwitch(self.controls_frame, text="包含子資料夾 (Recursive)", variable=self.recursive_var)
        self.recursive_switch.grid(row=2, column=0, padx=10, pady=10, sticky="w")
        
        self.dryrun_switch = ctk.CTkSwitch(self.controls_frame, text="模擬執行 (Dry Run - 僅預覽)", variable=self.dryrun_var)
        self.dryrun_switch.grid(row=2, column=1, padx=10, pady=10, sticky="w")
        
        # Action Button
        self.start_btn = ctk.CTkButton(self.controls_frame, text="開始執行", command=self.start_thread, fg_color="green", hover_color="darkgreen")
        self.start_btn.grid(row=2, column=2, padx=10, pady=10)

        # 3. Log & Progress Frame
        self.log_frame = ctk.CTkFrame(self)
        self.log_frame.grid(row=2, column=0, padx=20, pady=(10, 20), sticky="nsew")
        self.log_frame.grid_columnconfigure(0, weight=1)
        self.log_frame.grid_rowconfigure(1, weight=1)

        self.progress_bar = ctk.CTkProgressBar(self.log_frame)
        self.progress_bar.grid(row=0, column=0, padx=10, pady=10, sticky="ew")
        self.progress_bar.set(0)

        self.log_text = ctk.CTkTextbox(self.log_frame, state="disabled", font=("Consolas", 12))
        self.log_text.grid(row=1, column=0, padx=10, pady=(0, 10), sticky="nsew")

    def browse_folder(self):
        folder = filedialog.askdirectory(title="選擇來源資料夾")
        if folder:
            self.path_entry.delete(0, 'end')
            self.path_entry.insert(0, folder)

    def browse_out_folder(self):
        folder = filedialog.askdirectory(title="選擇輸出資料夾 (選填)")
        if folder:
            self.out_entry.delete(0, 'end')
            self.out_entry.insert(0, folder)

    def log(self, message, color=None):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", message + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def poll_log_queue(self):
        """Check for new log messages from worker thread."""
        try:
            while True:
                msg = self.log_queue.get_nowait()
                self.log(msg)
        except queue.Empty:
            pass
        self.after(100, self.poll_log_queue)

    def update_progress(self, current, total, message):
        """Callback from renamer core."""
        val = 0
        if total > 0:
            val = current / total
        self.after(0, lambda: self._ui_update_progress(val, message))

    def _ui_update_progress(self, val, msg):
        self.progress_bar.set(val)

    def start_thread(self):
        path_str = self.path_entry.get()
        out_str = self.out_entry.get()

        if not path_str:
            messagebox.showwarning("警告", "請先選擇來源資料夾！")
            return
        
        path = Path(path_str)
        if not path.exists():
            messagebox.showerror("錯誤", "選擇的來源路徑不存在。")
            return
        
        output_path = None
        if out_str.strip():
            output_path = Path(out_str)

        # Lock UI
        self.is_running = True
        self.start_btn.configure(state="disabled", text="執行中...")
        self.browse_btn.configure(state="disabled")
        self.browse_out_btn.configure(state="disabled")
        self.path_entry.configure(state="disabled")
        self.out_entry.configure(state="disabled")
        
        self.progress_bar.set(0)
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")
        
        thread = threading.Thread(target=self.run_process, args=(path, output_path), daemon=True)
        thread.start()

    def run_process(self, path, output_path):
        recursive = self.recursive_var.get()
        dry_run = self.dryrun_var.get()
        
        self.log(f"開始處理: '{path.name}'...")
        self.log(f"遞迴搜尋: {recursive}, 模擬執行: {dry_run}")
        if output_path:
             self.log(f"輸出目標: {output_path}")
        else:
             self.log("輸出模式: 原地更名 (In-Place)")
        self.log("-" * 40)
        
        try:
            stats = self.renamer.run_rename(
                path, 
                recursive=recursive, 
                dry_run=dry_run,
                output_dir=output_path,
                progress_callback=self.update_progress
            )
            
            self.log("-" * 40)
            self.log(f"處理完成！")
            self.log(f"成功: {stats['success']}")
            self.log(f"跳過: {stats['skipped']}")
            self.log(f"失敗: {stats['failed']}")
            
            result_msg = "模擬執行完成 (Dry Run)" if dry_run else "重新命名完成"
            self.after(0, lambda: messagebox.showinfo("完成", f"{result_msg}\n成功: {stats['success']}"))
            
        except Exception as e:
            logger.error(f"Fatal Error: {e}")
            self.after(0, lambda: messagebox.showerror("錯誤", str(e)))
        
        # Reset UI
        self.after(0, self.reset_ui)

    def reset_ui(self):
        self.is_running = False
        self.start_btn.configure(state="normal", text="開始執行")
        self.browse_btn.configure(state="normal")
        self.browse_out_btn.configure(state="normal")
        self.path_entry.configure(state="normal")
        self.out_entry.configure(state="normal")

if __name__ == "__main__":
    app = App()
    app.mainloop()
