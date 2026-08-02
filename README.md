# Rename_media_gui (Batch Media Renamer)

![License](https://img.shields.io/badge/license-MIT-blue.svg) ![Python](https://img.shields.io/badge/python-3.9+-blue.svg) ![Platform](https://img.shields.io/badge/platform-macOS-lightgrey.svg)

這是一個專為攝影師與整理狂設計的批次媒體重新命名工具。
它使用強大的 **ExifTool** 讀取照片與影片的原始拍攝時間 (DateTimeOriginal)，並將檔名標準化格式，解決檔案雜亂無章的問題。

本專案已封裝為 **macOS App**，無需指令即可使用。

## ✨ 特色功能 (Features)

- **自動化命名**: 格式為 `型號_YYYYMMDD_HHMMSS.ext` (例如 `iPhone15Pro_20231225_103000.HEIC`)。
- **圖片轉檔與縮圖**: 支援 4K (3840px) / Full HD (1920px) / 原始解析度與 95/90/85/80/75 JPG 品質，採用 Lanczos 重取樣濾鏡，自動寫入目的地 `resize` 子資料夾。
- **多核心平行轉檔**: 自動偵測 CPU 核心數 (Max Workers = Core Count + 1) 平行處理大容量圖片。
- **全視窗 Drag & Drop**: 支援拖拉 macOS Finder 檔案與資料夾至視窗任意處，搭配即時視覺化提示浮層與一鍵清除路徑按鈕 (`✕`)。
- **智慧檔名 Skipping**: 自動跳過符合命名規則的檔案。
- **強大元數據**: 支援 RAW檔 (ARW, NEF, CR2...), HEIC, JPG, MOV, MP4 等，精準抓取拍攝時間與相機型號。
- **防止檔名衝突**: 自動處理重複檔名，加上流水號 (001, 002...) 且依副檔名獨立計算。
- **安全與中斷機制**: 預設關閉子資料夾與 Dry Run，支援隨時點擊 `[中斷轉檔 / 停止執行]` 按鈕安全停止處理。


## 📂 專案結構

本專案採用標準的 Python 專案結構，方便維護與閱讀：

```text
/Rename_media_gui
├── src/                  # 原始碼目錄
│   ├── __init__.py
│   ├── rename_media.py       # 核心邏輯 (Core Logic)
│   └── rename_media_gui.py   # GUI 介面程式碼 (Entry Point)
├── assets/               # 資源檔 (App Icon)
├── scripts/              # 工具腳本
│   └── build_macos.sh        # 一鍵打包腳本
├── deps/                 # 第三方依賴 (ExifTool 下載區)
├── dist/                 # 打包產出的應用程式 (RenameMedia.app)
├── .venv/                # 虛擬環境
├── requirements.txt      # Python套件需求
└── README.md             # 說明文件
```

---

## 🚀 快速開始 (Quick Start)

### 1. 取得應用程式

您可以自行打包 (參見下方開發者指南)，或使用發布頁面下載 `RenameMedia.app.zip`。

### 2. 使用方法

1.  雙擊開啟 `RenameMedia.app`。
2.  **來源資料夾**: 選擇含有照片/影片的資料夾。
3.  **輸出資料夾 (選填)**: 
    - 若留空，則在原資料夾內改名。
    - 若指定，則會將改名後的檔案**移動**到該資料夾。
4.  開啟 **包含子資料夾 (Recursive)** 以包含子目錄。
5.  建議先開啟 **模擬執行 (Dry Run)** 試跑一次，確認改名結果滿意。
6.  點擊 **開始執行**。

### ⚠️ macOS 安全性提示

首次開啟 App 可能會被 Gatekeeper 阻擋，顯示「無法打開...因為它來自未識別的開發者」。
**解決方法**：
1.  在 Finder 中，**按住 Control 鍵** 並點擊 `RenameMedia.app`。
2.  選擇選單中的 **「開啟」**。
3.  在彈出的對話框中再次點擊 **「開啟」**。

---

## 🛠 開發者指南 (Developer Guide)

如果您想自行修改程式碼或重新打包，請依照以下步驟：

### 先決條件
- macOS 系統
- Python 3.9+ (建議使用 3.13)

### 步驟 1: 下載/Clone 專案
```bash
git clone https://github.com/houboyjacky/Rename_media_gui.git
cd Rename_media_gui
```

### 步驟 2: 一鍵打包
我們提供了一個自動化腳本，會自動建立虛擬環境、下載 ExifTool 並打包 App (初次執行需連接網路)：

```bash
chmod +x scripts/build_macos.sh
./scripts/build_macos.sh
```

### 步驟 3: 執行
打包完成後，應用程式位於 `dist/RenameMedia.app`。
您可以執行以下指令測試：
```bash
open dist/RenameMedia.app
```

---

## 📝 關於 ExifTool
本工具內建封裝了 [ExifTool](https://exiftool.org/) (由 Phil Harvey 開發)，無需使用者額外安裝。
ExifTool 是目前世界上最強大的媒體元數據讀寫工具。

## 🤝 貢獻
歡迎提交 Issue 或 Pull Request 來改進這個工具！

## 📄 授權
MIT License
