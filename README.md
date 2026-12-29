# RenameMedia (Batch Media Renamer)

![License](https://img.shields.io/badge/license-MIT-blue.svg) ![Python CI](https://img.shields.io/badge/CI%20Python-3.13-blue.svg) ![Platform](https://img.shields.io/badge/platform-macOS-lightgrey.svg)

這是一個專為攝影師與整理狂設計的批次媒體重新命名工具。
它使用 **ExifTool** 讀取照片與影片的拍攝時間和相機型號。日期依可用的拍攝與建立時間選取，最後使用檔案修改時間。

本專案已封裝為 **macOS App**，無需指令即可使用。

## ✨ 特色功能 (Features)

- **自動化命名**: 格式為 `型號_YYYYMMDD_HHMMSS.ext` (例如 `iPhone15Pro_20231225_103000.HEIC`)。
- **圖片轉檔與縮圖**: 支援 4K (3840px) / Full HD (1920px) / 原始解析度與 95/90/85/80/75 JPG 品質，採用 Lanczos 重取樣濾鏡，自動寫入目的地 `resize` 子資料夾。
- **多核心平行轉檔**: 自動偵測 CPU 核心數 (Max Workers = Core Count + 1) 平行處理大容量圖片。
- **全視窗 Drag & Drop**: 在 Apple WKWebView 介面中可拖放 Finder 檔案與資料夾。拖到指定欄位可直接設定來源或輸出，拖到視窗其他位置時會優先填入尚未設定的來源欄位。
- **智慧檔名 Skipping**: 自動跳過符合命名規則的檔案。
- **媒體格式**涵蓋 RAW（ARW、NEF、CR2 等）、HEIC、JPG、MOV 與 MP4。ExifTool 負責讀取更名所需的資料。轉出 JPG 時，Pillow 需能解碼原圖。
- **檔名衝突**會保留來源並顯示錯誤。同一批的新檔若型號、拍攝秒數與副檔名相同，會按拍攝小數秒順序分配流水號。轉檔使用本次工作清單中的照片，並保留既有 JPG，必要時加上流水號。
- **停止執行**會取消後續工作，已完成的更名或轉檔會保留。App 預設關閉子資料夾與 Dry Run。


## 📂 專案結構

本專案採用標準的 Python 專案結構，方便維護與閱讀：

```text
/Rename_photo_gui
├── src/                  # 原始碼目錄
│   ├── __init__.py
│   ├── media_filesystem.py   # 排除輸出目錄、安全開檔與搬移
│   ├── media_cli.py          # 命令列參數與終端進度顯示
│   ├── rename_media.py       # 核心邏輯 (Core Logic)
│   ├── rename_media_gui.py   # AppKit 視窗、Finder 拖放與 WKWebView 橋接
│   └── web/                  # 隨 App 封裝的 HTML、CSS、JavaScript
├── assets/               # 資源檔 (App Icon)
├── scripts/              # 工具腳本
│   ├── benchmark.py          # 使用合成資料量測核心耗時、CPU 與峰值記憶體
│   ├── release.sh            # 本機版本與 ZIP 驗證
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

可從 [GitHub Releases](https://github.com/houboyjacky/Rename_photo_gui/releases/latest) 下載後解壓縮。Apple Silicon 選 `macOS-arm64.zip`，Intel Mac 選 `macOS-x86_64.zip`。

### 2. 使用方法

1.  雙擊開啟 `RenameMedia.app`。
2.  **來源資料夾**: 選擇含有照片/影片的資料夾。
3.  **輸出資料夾 (選填)**: 
    - 若留空，則在原資料夾內改名。
    - 若指定，則會將改名後的檔案**移動**到該資料夾。
4.  開啟 **包含子資料夾 (Recursive)** 以包含子目錄。處理範圍排除隱藏項目、符號連結，以及本次位於來源內的輸出目錄和 `resize` 目錄。
5.  開啟 **模擬執行 (Dry Run)** 可在寫入前確認更名與轉檔目標。檔案解碼及寫入結果以正式執行為準。
6.  點擊 **開始執行**。

### ⚠️ macOS 安全性提示

GitHub Actions 建置的 App 使用臨時簽章，下載後首次啟動時，macOS Gatekeeper 可能要求額外確認。

---

## 🛠 開發者指南 (Developer Guide)

如果您想自行修改程式碼或重新打包，請依照以下步驟：

### 先決條件
- macOS 系統
- Python 3.13（GitHub Actions 建置版本）

### 步驟 1: 下載/Clone 專案
```bash
git clone https://github.com/houboyjacky/Rename_photo_gui.git
cd Rename_photo_gui
```

### 步驟 2: 一鍵打包
我們提供了一個自動化腳本，會自動建立虛擬環境、下載 ExifTool 並打包 App (初次執行需連接網路)：

```bash
chmod +x scripts/build_macos.sh
PYTHON=python3.13 ./scripts/build_macos.sh
```

打包會從 SHA-256 驗證過的封存檔取用 ExifTool。輸出通過簽章及資源檢查後，才更新 `dist/RenameMedia.app`。

### 步驟 3: 執行
打包完成後，應用程式位於 `dist/RenameMedia.app`。
您可以執行以下指令測試：
```bash
open dist/RenameMedia.app
```

### GitHub Actions 發版

推送 `main` 或開啟 Pull Request 時，GitHub Actions 會測試並打包 Apple Silicon 與 Intel 版本。發版時先更新 `src/version.py`，再推送對應的 `vX.Y.Z` tag。兩個架構的建置與測試通過後，GitHub Actions 會建立 Release 並附上兩份 ZIP。

如需在本機產出 ZIP，可使用 `scripts/release.sh`。它會在暫存目錄打包 App，驗證 ZIP 後才依選項建立本機版本提交和 tag，最後把 ZIP 放入 `dist`。需要更新 `dist/RenameMedia.app` 時，使用 `scripts/build_macos.sh`。

### 本機測試

```bash
.venv/bin/python -m unittest discover -s tests -v
node --test tests/test_web_bridge.cjs
```

---

### 效能量測及驗證邊界

[量測結果與重現步驟](docs/optimization.md)列出測試環境、原始數據、命名規則、並行搬移風險和回滾方式。

## 📝 關於 ExifTool
本工具內建封裝了 [ExifTool](https://exiftool.org/) (由 Phil Harvey 開發)，無需使用者額外安裝。
ExifTool 是目前世界上最強大的媒體元數據讀寫工具。

## 🤝 貢獻
歡迎提交 Issue 或 Pull Request 來改進這個工具！

## 📄 授權
MIT License
