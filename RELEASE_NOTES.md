# Release Notes v1.1.0

### 🚀 新功能與優化 (New Features & Improvements)

#### 1. 預設開關值優化 (Default Option Adjustments)
- **子資料夾功能 (Recursive)**：預設改為關閉 (False)。
- **模擬執行 (Dry Run)**：預設改為關閉 (False)。

#### 2. macOS 拖拉路徑智慧處理 (macOS Drag & Drop & Space-Path Fix)
- **含空格路徑相容性修復**：完全支援帶有空白字元的外接硬碟與資料夾路徑（例如 `/Volumes/M.2 SSD/Photo`）。
- **全視窗智能拖拉**：拖拉檔案/資料夾至視窗任意處，第 1 次自動填入來源資料夾，第 2 次自動填入輸出資料夾。
- **即時視覺化拖拉浮層 (Visual Overlay)**：拖拉懸停於視窗時，顯示優雅提示卡片，放開滑鼠即填入。
- **一鍵清除路徑按鈕 (`✕`)**：來源與輸出輸入框旁新增獨立清除按鈕。
- **檔案自動提取父資料夾**：拖拉目標為單一檔案時，自動選取該檔案所在的父目錄。


#### 3. 圖片轉檔與 LANCZOS 高畫質縮圖 (Image Resizing & Conversion)
- **智慧 Skip 重複命名**：自動檢查檔案是否已符合 `型號_YYYYMMDD_HHMMSS` 規則，若已命名則自動跳過 Rename 步驟。
- **自動建立 `rename` 目錄**：更名與轉檔產出預設儲存於 `rename` 資料夾，保護原始檔案不被覆蓋。
- **4K / Full HD 下拉選單**：支援 4K (長邊 3840px)、Full HD (長邊 1920px) 與原始解析度。
- **JPG 壓縮品質選單**：提供 95 (超高畫質)、90 (推薦)、85、80、75 等選單。
- **LANCZOS 高品質濾鏡**：採用 PIL Lanczos 重取樣演算法與 EXIF 方向自動旋轉 / 元數據保留。

#### 4. 中斷轉檔與隨時停止執行 (Process Cancellation)
- **即時中斷按鈕**：執行中時，主按鈕自動切換為紅色 `[中斷轉檔 / 停止執行]`。
- **即時安全停止**：點擊中斷後，後端工作執行緒會在處理完當前單一檔案後安全停止，避免損壞檔案。
- **紀錄安全保留**：彈出提示告知已處理張數，已產出/更名的檔案安全保留在目標資料夾中。

#### 5. 多核心平行轉檔與詳細 Log 紀錄 (Multi-Core Parallel Resizing & Logging)
- **CPU 核心數 + 1 執行緒多核心平行處理**：自動偵測系統 CPU 核心數，使用 `ThreadPoolExecutor` (Worker = Core Count + 1) 多執行緒同時平行進行圖片縮圖與轉檔，極速完成大容量相片轉檔。
- **詳細轉檔 Log 紀錄**：即時輸出每一張照片的轉檔狀態與路徑（例如 `[轉檔成功] Photo.NEF -> resize/Photo.jpg (解析度: 3840px, 品質: 90)`）。

---



# Release Notes v1.0.1


### 🚀 新功能與優化 (New Features & Improvements)

#### 1. 獨立副檔名計數 (Refined Duplicate Handling)
- **改進邏輯**：針對同一秒拍攝的檔案，現在會依照「副檔名」各自獨立計算流水號。
- **應用場景**：完美支援 RAW + JPG 同時拍攝的需求。
    - 舊版：`Img_001.nef`, `Img_002.jpg` (流水號混用)
    - **v1.0.1**：`Img_001.nef`, `Img_001.jpg` (各自獨立，整齊對應)

#### 2. 建置系統升級 (Build System)
- **自動化依賴下載**：修復了 ExifTool 下載連結 (更新至 v13.50)，打包腳本現在能自動處理依賴，無需手動介入。
- **Python 3.13 支援**：`build_macos.sh` 現在會優先檢測並使用 Python 3.13 建立環境，確保編譯結果更穩定。
- **Git 忽略優化**：將 `deps/` 目錄加入 `.gitignore`，保持儲存庫乾淨。

#### 3. 專案標準化 (Project Standards)
- **授權條款**：正式加入 MIT License。
- **版本控制**：新增 `release.sh` 發布腳本與版本號管理。

---

### 📥 如何使用
請下載下方的 `RenameMedia_v1.0.1.zip`，解壓縮後即可使用。
