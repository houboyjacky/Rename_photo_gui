#!/bin/bash
# Build and verify the standalone macOS app.
set -euo pipefail

APP_NAME="RenameMedia"
WORK_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DIST_DIR="${WORK_DIR}/dist"
BUILD_DIR="${WORK_DIR}/build"
VENV_DIR="${WORK_DIR}/.venv"
EXIFTOOL_VER="13.50"
EXIFTOOL_NAME="Image-ExifTool-${EXIFTOOL_VER}"
EXIFTOOL_SHA256="27e2d66eb21568cc0d59520f89afcaaa50735e1ad9fa4b36d0a4ccf916c70d31"
DEPHOME="${WORK_DIR}/deps"
EXIFTOOL_DIR="${DEPHOME}/${EXIFTOOL_NAME}"
APP_PATH="${DIST_DIR}/${APP_NAME}.app"

echo "[1/4] Installing Python dependencies..."
if [ ! -x "${VENV_DIR}/bin/python" ]; then
    "${PYTHON:-python3}" -m venv "${VENV_DIR}"
fi
PYTHON_BIN="${VENV_DIR}/bin/python"
"${PYTHON_BIN}" -m pip install -r "${WORK_DIR}/requirements.txt"
VERSION="$(cd "${WORK_DIR}" && "${PYTHON_BIN}" -c 'from src.version import __version__; print(__version__)')"

echo "[2/4] Preparing ExifTool ${EXIFTOOL_VER}..."
if [ ! -f "${EXIFTOOL_DIR}/exiftool" ]; then
    mkdir -p "${DEPHOME}"
    ARCHIVE="${DEPHOME}/${EXIFTOOL_NAME}.tar.gz"
    if [ ! -f "${ARCHIVE}" ]; then
        curl --fail --show-error --silent --location --retry 3 \
            "https://cpan.metacpan.org/authors/id/E/EX/EXIFTOOL/${EXIFTOOL_NAME}.tar.gz" -o "${ARCHIVE}.part"
        mv "${ARCHIVE}.part" "${ARCHIVE}"
    fi
    echo "${EXIFTOOL_SHA256}  ${ARCHIVE}" | /usr/bin/shasum -a 256 -c -
    tar -xzf "${ARCHIVE}" -C "${DEPHOME}"
fi

echo "[3/4] Building ${APP_NAME} ${VERSION}..."
"${PYTHON_BIN}" -m PyInstaller --clean --noconfirm --name "${APP_NAME}" \
    --windowed \
    --paths "${WORK_DIR}/src" \
    --icon "${WORK_DIR}/assets/icon.icns" \
    --osx-bundle-identifier "com.houboyjacky.RenameMedia" \
    --distpath "${DIST_DIR}" \
    --workpath "${BUILD_DIR}" \
    --specpath "${WORK_DIR}" \
    --collect-all rich \
    --add-data "${WORK_DIR}/src/web:web" \
    --add-data "${EXIFTOOL_DIR}/exiftool:exiftool_dist" \
    --add-data "${EXIFTOOL_DIR}/lib:exiftool_dist/lib" \
    "${WORK_DIR}/src/rename_media_gui.py"

echo "[4/4] Verifying the app bundle..."
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString ${VERSION}" "${APP_PATH}/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Add :CFBundleVersion string ${VERSION}" "${APP_PATH}/Contents/Info.plist"
/usr/bin/codesign --force --sign - "${APP_PATH}"
/usr/bin/codesign --verify --deep --strict "${APP_PATH}"
for resource in index.html style.css app.js; do
    test -f "${APP_PATH}/Contents/Resources/web/${resource}"
done
test "$(/usr/bin/perl "${APP_PATH}/Contents/Resources/exiftool_dist/exiftool" -ver)" = "${EXIFTOOL_VER}"
echo "${APP_PATH}"
