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
