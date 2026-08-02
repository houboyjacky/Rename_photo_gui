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
import re
try:
    from tkinterdnd2 import TkinterDnD, DND_FILES
    HAVE_TKDND = True
except ImportError:
    HAVE_TKDND = False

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

if HAVE_TKDND:
    class BaseApp(ctk.CTk, TkinterDnD.DnDWrapper):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.TkdndVersion = TkinterDnD._require(self)
else:
    class BaseApp(ctk.CTk):
        pass

class App(BaseApp):
    def __init__(self):
        super().__init__()

        # --- Window Configuration ---
        self.title(f"批次照片影片命名工具 (Batch Media Renamer) v{__version__}")
        self.geometry("760x700")


        ctk.set_appearance_mode("Dark")
        ctk.set_default_color_theme("blue")

        # --- Core Logic Init ---
        self.renamer = MediaRenamer()
        self.log_queue = queue.Queue()
        self.is_running = False

        # --- Logger Setup ---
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
        
        self.title_label = ctk.CTkLabel(self.header_frame, text=f"批次照片影片命名與轉檔工具 v{__version__}", font=("Roboto Medium", 20))
        self.title_label.pack(pady=10)
        
        self.subtitle_label = ctk.CTkLabel(self.header_frame, text="Powered by ExifTool & Pillow • 自動命名 (型號_YYYYMMDD_HHMMSS) & 4K/FHD圖片縮圖", text_color="gray")
        self.subtitle_label.pack(pady=(0, 10))

        # 2. Controls Frame
        self.controls_frame = ctk.CTkFrame(self)
        self.controls_frame.grid(row=1, column=0, padx=20, pady=10, sticky="ew")
        self.controls_frame.grid_columnconfigure(0, weight=1)

        # Path Entry & Clear & Browse (Source)
        self.path_entry = ctk.CTkEntry(self.controls_frame, placeholder_text="來源資料夾 (可拖拉至視窗任意處填入；若拖拉檔案則會取其目錄)...")
        self.path_entry.grid(row=0, column=0, padx=(10, 2), pady=(10, 5), sticky="ew")
        self.path_entry.bind("<KeyRelease>", self._on_path_entry_change)
        self.path_entry.bind("<FocusOut>", self._on_path_entry_change)
        self.path_entry.bind("<ButtonRelease-1>", self._on_path_entry_change)
        
        self.clear_path_btn = ctk.CTkButton(self.controls_frame, text="✕", width=32, command=self.clear_source_path, fg_color="#555555", hover_color="#777777")
        self.clear_path_btn.grid(row=0, column=1, padx=(2, 5), pady=(10, 5))

        self.browse_btn = ctk.CTkButton(self.controls_frame, text="瀏覽來源", command=self.browse_folder)
        self.browse_btn.grid(row=0, column=2, padx=(0, 10), pady=(10, 5))

        # Output Folder & Clear & Browse (Optional)
        self.out_entry = ctk.CTkEntry(self.controls_frame, placeholder_text="輸出資料夾 (選填：預設本地更名；轉檔圖片會儲存於目的地 resize 資料夾)")

        self.out_entry.grid(row=1, column=0, padx=(10, 2), pady=(5, 10), sticky="ew")
        self.out_entry.bind("<KeyRelease>", self._on_out_entry_change)
        self.out_entry.bind("<FocusOut>", self._on_out_entry_change)
        self.out_entry.bind("<ButtonRelease-1>", self._on_out_entry_change)
        
        self.clear_out_btn = ctk.CTkButton(self.controls_frame, text="✕", width=32, command=self.clear_out_path, fg_color="#555555", hover_color="#777777")
        self.clear_out_btn.grid(row=1, column=1, padx=(2, 5), pady=(5, 10))

        self.browse_out_btn = ctk.CTkButton(self.controls_frame, text="瀏覽輸出", command=self.browse_out_folder)
        self.browse_out_btn.grid(row=1, column=2, padx=(0, 10), pady=(5, 10))

        # Options Variables - Default OFF (False)
        self.recursive_var = ctk.BooleanVar(value=False)
        self.dryrun_var = ctk.BooleanVar(value=False)
        self.convert_var = ctk.BooleanVar(value=False)

        # 2.1 Rename Options Frame
        self.rename_options_frame = ctk.CTkFrame(self.controls_frame)
        self.rename_options_frame.grid(row=2, column=0, columnspan=3, padx=10, pady=5, sticky="ew")

        self.rename_section_label = ctk.CTkLabel(self.rename_options_frame, text="【更名與搜尋設定】", font=("Roboto Medium", 13), text_color="gray70")
        self.rename_section_label.grid(row=0, column=0, columnspan=2, padx=10, pady=(5, 2), sticky="w")

        self.recursive_switch = ctk.CTkSwitch(self.rename_options_frame, text="包含子資料夾", variable=self.recursive_var)
        self.recursive_switch.grid(row=1, column=0, padx=10, pady=(0, 8), sticky="w")
        
        self.dryrun_switch = ctk.CTkSwitch(self.rename_options_frame, text="模擬執行 (Dry Run)", variable=self.dryrun_var)
        self.dryrun_switch.grid(row=1, column=1, padx=20, pady=(0, 8), sticky="w")

        # 2.2 Image Resizing & Conversion Frame
        self.conv_options_frame = ctk.CTkFrame(self.controls_frame)
        self.conv_options_frame.grid(row=3, column=0, columnspan=3, padx=10, pady=(5, 10), sticky="ew")

        self.conv_section_label = ctk.CTkLabel(self.conv_options_frame, text="【圖片轉檔與縮圖設定】", font=("Roboto Medium", 13), text_color="gray70")
        self.conv_section_label.grid(row=0, column=0, columnspan=3, padx=10, pady=(5, 2), sticky="w")

        self.convert_switch = ctk.CTkSwitch(self.conv_options_frame, text="啟用圖片轉檔/縮圖", variable=self.convert_var, command=self._toggle_convert_options)
        self.convert_switch.grid(row=1, column=0, columnspan=3, padx=10, pady=5, sticky="w")

        self.conv_params_frame = ctk.CTkFrame(self.conv_options_frame, fg_color="transparent")
        self.conv_params_frame.grid(row=2, column=0, columnspan=3, padx=10, pady=(0, 8), sticky="w")

        self.res_label = ctk.CTkLabel(self.conv_params_frame, text="解析度:")
        self.res_label.pack(side="left", padx=(0, 5))

        self.res_option = ctk.CTkOptionMenu(
            self.conv_params_frame, 
            values=["4K (長邊 3840px)", "Full HD (長邊 1920px)", "原始解析度"],
            state="disabled"
        )
        self.res_option.set("4K (長邊 3840px)")
        self.res_option.pack(side="left", padx=(0, 20))

        self.quality_label = ctk.CTkLabel(self.conv_params_frame, text="JPG 壓縮品質:")
        self.quality_label.pack(side="left", padx=(0, 5))

        self.quality_option = ctk.CTkOptionMenu(
            self.conv_params_frame, 
            values=["95 (超高畫質)", "90 (推薦)", "85 (標準)", "80 (高壓縮)", "75"],
            state="disabled"
        )
        self.quality_option.set("90 (推薦)")
        self.quality_option.pack(side="left", padx=(0, 10))

        # Action Button
        self.start_btn = ctk.CTkButton(self.controls_frame, text="開始執行", command=self.start_thread, fg_color="green", hover_color="darkgreen")
        self.start_btn.grid(row=4, column=0, columnspan=3, padx=10, pady=(5, 10), sticky="ew")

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

        # Register TkinterDnD Drop Targets
        if HAVE_TKDND:
            try:
                # Window-wide drop targets with visual overlay feedback
                for widget in [self, self.header_frame, self.controls_frame, self.log_frame, self.rename_options_frame, self.conv_options_frame]:
                    widget.drop_target_register(DND_FILES)
                    widget.dnd_bind('<<DragEnter>>', self._on_drag_enter)
                    widget.dnd_bind('<<DragLeave>>', self._on_drag_leave)
                    widget.dnd_bind('<<Drop>>', self._on_window_drop)
                
                # Direct entry drop targets
                for target_entry, callback in [(self.path_entry, self._on_path_drop), (self.out_entry, self._on_out_drop)]:
                    target_entry.drop_target_register(DND_FILES)
                    target_entry.dnd_bind('<<DragEnter>>', self._on_drag_enter)
                    target_entry.dnd_bind('<<DragLeave>>', self._on_drag_leave)
                    target_entry.dnd_bind('<<Drop>>', callback)
                    if hasattr(target_entry, '_entry'):
                        target_entry._entry.drop_target_register(DND_FILES)
                        target_entry._entry.dnd_bind('<<DragEnter>>', self._on_drag_enter)
                        target_entry._entry.dnd_bind('<<DragLeave>>', self._on_drag_leave)
                        target_entry._entry.dnd_bind('<<Drop>>', callback)
            except Exception as e:
                logger.warning(f"Failed to register DnD drop target: {e}")

        # Drop Visual Overlay Card (Hidden by default)
        self.drop_overlay = ctk.CTkFrame(
            self, 
            fg_color="#1E293B", 
            corner_radius=16, 
            border_width=3, 
            border_color="#3B82F6"
        )
        self.drop_overlay_label = ctk.CTkLabel(
            self.drop_overlay, 
            text="📂 放開滑鼠：將此路徑設定為【來源資料夾】", 
            font=("Roboto Medium", 22), 
            text_color="#60A5FA"
        )
        self.drop_overlay_label.pack(expand=True)

    def _toggle_convert_options(self):
        state = "normal" if self.convert_var.get() else "disabled"
        self.res_option.configure(state=state)
        self.quality_option.configure(state=state)

    def _clean_path_input(self, raw_str: str) -> str:
        """Sanitize raw path string (handles macOS TkinterDnD braces {}, quotes, file://, spaces, and converts file -> parent dir)."""
        if not raw_str:
            return ""
        raw = raw_str.strip()

        # 1. First check if the entire string (after stripping outer braces/quotes/file://) exists as a path
        cleaned_full = raw.strip("{}'\" ").replace("file://", "").strip()
        if cleaned_full:
            try:
                p_full = Path(cleaned_full)
                if p_full.exists():
                    return str(p_full.parent) if p_full.is_file() else str(p_full)
            except Exception:
                pass

        # 2. Parse multi-item drop strings or items with spaces / braces
        paths = []
        pattern = r'\{([^}]+)\}|(\S+)'
        for match in re.finditer(pattern, raw):
            p_str = match.group(1) or match.group(2)
            if p_str:
                paths.append(p_str)
        
        first_path = paths[0].strip("{}'\" ").replace("file://", "") if paths else cleaned_full
        if not first_path:
            return ""
        try:
            p = Path(first_path)
            if p.is_file():
                return str(p.parent)
            return str(p)
        except Exception:
            return first_path


    def clear_source_path(self):
        self.path_entry.delete(0, 'end')

    def clear_out_path(self):
        self.out_entry.delete(0, 'end')

    def _on_drag_enter(self, event=None):
        curr_source = self.path_entry.get().strip()
        if not curr_source:
            self.drop_overlay_label.configure(text="📂 放開滑鼠：將此路徑設定為【來源資料夾】")
        else:
            self.drop_overlay_label.configure(text="📁 放開滑鼠：將此路徑設定為【輸出資料夾】")
        self.drop_overlay.place(relx=0.03, rely=0.03, relwidth=0.94, relheight=0.94)
        self.drop_overlay.lift()

    def _on_drag_leave(self, event=None):
        self.drop_overlay.place_forget()

    def _on_window_drop(self, event):
        self.drop_overlay.place_forget()
        if not event or not event.data:
            return
        cleaned = self._clean_path_input(event.data)
        if not cleaned:
            return
        
        curr_source = self.path_entry.get().strip()
        if not curr_source:
            self.path_entry.delete(0, 'end')
            self.path_entry.insert(0, cleaned)
            self.log(f"[拖拉自動辨識] 已填入來源資料夾: {cleaned}")
        else:
            self.out_entry.delete(0, 'end')
            self.out_entry.insert(0, cleaned)
            self.log(f"[拖拉自動辨識] 已填入輸出資料夾: {cleaned}")

    def _on_path_drop(self, event):
        self.drop_overlay.place_forget()
        if event and event.data:
            cleaned = self._clean_path_input(event.data)
            if cleaned:
                self.path_entry.delete(0, 'end')
                self.path_entry.insert(0, cleaned)

    def _on_out_drop(self, event):
        self.drop_overlay.place_forget()
        if event and event.data:
            cleaned = self._clean_path_input(event.data)
            if cleaned:
                self.out_entry.delete(0, 'end')
                self.out_entry.insert(0, cleaned)



    def _on_path_entry_change(self, event=None):
        raw = self.path_entry.get()
        cleaned = self._clean_path_input(raw)
        if cleaned and cleaned != raw:
            self.path_entry.delete(0, 'end')
            self.path_entry.insert(0, cleaned)

    def _on_out_entry_change(self, event=None):
        raw = self.out_entry.get()
        cleaned = self._clean_path_input(raw)
        if cleaned and cleaned != raw:
            self.out_entry.delete(0, 'end')
            self.out_entry.insert(0, cleaned)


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

    def request_stop(self):
        if self.is_running:
            self.log("[警告] 正在請求中斷處理流程，請稍候...", "orange")
            self.renamer.stop()
            self.start_btn.configure(state="disabled", text="正在中斷...", fg_color="gray")

    def start_thread(self):
        self._on_path_entry_change()
        self._on_out_entry_change()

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

        # Lock UI & Configure Start Button to Cancel Mode
        self.is_running = True
        self.start_btn.configure(
            state="normal", 
            text="中斷轉檔 / 停止執行", 
            fg_color="#DC2626", 
            hover_color="#991B1B", 
            command=self.request_stop
        )
        self.browse_btn.configure(state="disabled")
        self.browse_out_btn.configure(state="disabled")
        self.clear_path_btn.configure(state="disabled")
        self.clear_out_btn.configure(state="disabled")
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
        convert_image = self.convert_var.get()

        # Parse resolution
        res_selection = self.res_option.get()
        max_long_edge = None
        if "3840" in res_selection:
            max_long_edge = 3840
        elif "1920" in res_selection:
            max_long_edge = 1920

        # Parse quality
        quality_selection = self.quality_option.get()
        try:
            jpeg_quality = int(quality_selection.split()[0])
        except Exception:
            jpeg_quality = 90
        
        self.log(f"開始處理: '{path.name}'...")
        self.log(f"遞迴搜尋: {recursive}, 模擬執行: {dry_run}, 圖片轉檔: {convert_image}")
        if convert_image:
            self.log(f"轉檔設定: 解析度 [{res_selection}], 品質 [{jpeg_quality}]")
        
        if output_path:
             self.log(f"更名目標: 輸出至指定資料夾 ({output_path})")
             if convert_image:
                 self.log(f"轉檔目標: 寫入 {output_path / 'resize'}")
        else:
             self.log(f"更名目標: 原資料夾本地更名 ({path})")
             if convert_image:
                 self.log(f"轉檔目標: 寫入 {path / 'resize'}")
        self.log("-" * 40)

        
        try:
            stats = self.renamer.run_rename(
                path, 
                recursive=recursive, 
                dry_run=dry_run,
                output_dir=output_path,
                convert_image=convert_image,
                max_long_edge=max_long_edge,
                jpeg_quality=jpeg_quality,
                progress_callback=self.update_progress
            )
            
            self.log("-" * 40)
            if self.renamer.stop_requested:
                self.log(f"[警告] 處理流程已被使用者中斷！", "orange")
                self.log(f"已完成更名/搬移: {stats['success']}")
                self.log(f"已完成轉檔: {stats['converted']}")
                self.after(0, lambda: messagebox.showwarning("已中斷", "處理流程已被使用者中斷！\n中斷前完成的檔案已安全保留。"))
            else:
                self.log(f"處理完成！")
                self.log(f"更名成功/產出: {stats['success']}")
                self.log(f"跳過更名: {stats['skipped']}")
                self.log(f"轉檔張數: {stats['converted']}")
                self.log(f"失敗: {stats['failed']}")
                
                result_msg = "模擬執行完成 (Dry Run)" if dry_run else "處理完成"
                conv_info = f"\n轉檔完成: {stats['converted']} 張" if convert_image else ""
                self.after(0, lambda: messagebox.showinfo("完成", f"{result_msg}\n更名/搬移: {stats['success']}{conv_info}"))
            
        except Exception as e:
            logger.error(f"Fatal Error: {e}")
            self.after(0, lambda: messagebox.showerror("錯誤", str(e)))
        
        # Reset UI
        self.after(0, self.reset_ui)

    def reset_ui(self):
        self.is_running = False
        self.start_btn.configure(
            state="normal", 
            text="開始執行", 
            fg_color="green", 
            hover_color="darkgreen", 
            command=self.start_thread
        )
        self.browse_btn.configure(state="normal")
        self.browse_out_btn.configure(state="normal")
        self.clear_path_btn.configure(state="normal")
        self.clear_out_btn.configure(state="normal")
        self.path_entry.configure(state="normal")
        self.out_entry.configure(state="normal")



if __name__ == "__main__":
    app = App()
    app.mainloop()
