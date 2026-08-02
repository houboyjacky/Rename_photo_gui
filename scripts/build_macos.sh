#!/bin/bash
# build_macos.sh
# Batch Media Renamer Packaging Script
# ---------------------------------------------------------

set -e

# Configuration
APP_NAME="RenameMedia"
# Determine project root (one level up from scripts/)
WORK_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DIST_DIR="${WORK_DIR}/dist"
BUILD_DIR="${WORK_DIR}/build"
# ...
EXIFTOOL_VER="13.50"
EXIFTOOL_URL="https://exiftool.org/Image-ExifTool-${EXIFTOOL_VER}.tar.gz"
DEPHOME="${WORK_DIR}/deps"

echo "=== Packaging ${APP_NAME} for macOS ==="
echo "Project Root: ${WORK_DIR}"
mkdir -p "${DEPHOME}"

# 1. Environment Setup (Virtual Environment)
echo "[1/4] Setting up Python environment..."
VENV_DIR="${WORK_DIR}/.venv"

# Detect Python 3.13
if command -v python3.13 &> /dev/null; then
    PY_CMD="python3.13"
elif command -v python3 &> /dev/null; then
    PY_CMD="python3"
else
    echo "Error: Python 3 not found."
    exit 1
fi

echo "Using Python executable: $PY_CMD"

if [ ! -d "${VENV_DIR}" ]; then
    echo "Creating virtual environment in .venv using $PY_CMD..."
    "$PY_CMD" -m venv "${VENV_DIR}"
fi

# Activate venv
source "${VENV_DIR}/bin/activate"
echo "Using Python: $(which python3)"

# Upgrade pip
pip install --upgrade pip --quiet

if [ -f "${WORK_DIR}/requirements.txt" ]; then
    echo "Installing dependencies..."
    pip install -r "${WORK_DIR}/requirements.txt" --quiet
fi
pip install pyinstaller --quiet

# 2. Prepare ExifTool
echo "[2/4] preparing ExifTool ${EXIFTOOL_VER}..."
cd "${DEPHOME}"
if [ ! -d "Image-ExifTool-${EXIFTOOL_VER}" ]; then
    if [ ! -f "Image-ExifTool-${EXIFTOOL_VER}.tar.gz" ]; then
        echo "Downloading ExifTool..."
        curl -L -o "Image-ExifTool-${EXIFTOOL_VER}.tar.gz" "${EXIFTOOL_URL}" --silent
    fi
    tar -xzf "Image-ExifTool-${EXIFTOOL_VER}.tar.gz"
fi

# Prepare clean dist folder for ExifTool (scripts + lib only)
# We create this temporarily in WORK_DIR for PyInstaller to pick up easily
cd "${WORK_DIR}"
rm -rf "exiftool_dist_clean"
mkdir -p "exiftool_dist_clean"
cp "${DEPHOME}/Image-ExifTool-${EXIFTOOL_VER}/exiftool" "exiftool_dist_clean/"
cp -r "${DEPHOME}/Image-ExifTool-${EXIFTOOL_VER}/lib" "exiftool_dist_clean/"

# 3. Build App
echo "[3/4] Running PyInstaller..."
rm -rf "${DIST_DIR}" "${BUILD_DIR}" "${APP_NAME}.spec"

# Set PYTHONPATH to include src so imports work
export PYTHONPATH="${WORK_DIR}/src"

pyinstaller --clean --noconfirm --name "${APP_NAME}" \
    --windowed \
    --paths "${WORK_DIR}/src" \
    --icon "${WORK_DIR}/assets/icon.icns" \
    --distpath "${DIST_DIR}" \
    --workpath "${BUILD_DIR}" \
    --specpath "${WORK_DIR}" \
    --collect-all customtkinter \
    --collect-all rich \
    --collect-all PIL \
    --collect-all tkinterdnd2 \
    --add-data "exiftool_dist_clean:exiftool_dist" \
    "${WORK_DIR}/src/rename_media_gui.py"



# Clean up temp folder
rm -rf "exiftool_dist_clean"

# 4. Verify
echo "[4/4] Verifying output..."
APP_PATH="${DIST_DIR}/${APP_NAME}.app"

if [ -d "${APP_PATH}" ]; then
    echo "✅ Success! Application Bundle:"
    echo "   ${APP_PATH}"
    echo "You can double-click this app to run it."
else
    echo "❌ Error: App bundle not found at ${APP_PATH}"
    ls -l "${DIST_DIR}"
    exit 1
fi
