#!/bin/bash
# Build and verify the standalone macOS app.
set -euo pipefail

APP_NAME="RenameMedia"
WORK_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DIST_DIR="${RENAME_MEDIA_DIST_DIR:-${WORK_DIR}/dist}"
VENV_DIR="${WORK_DIR}/.venv"
EXIFTOOL_VER="13.68"
EXIFTOOL_NAME="Image-ExifTool-${EXIFTOOL_VER}"
EXIFTOOL_SHA256="5924f8d1c12f1ac2327eaa0fc59516506d3ae14fdaf5e691b025a0946c2453ef"
DEPHOME="${WORK_DIR}/deps"
APP_PATH="${DIST_DIR}/${APP_NAME}.app"

mkdir -p "${DIST_DIR}" "${DEPHOME}"
STAGING="$(mktemp -d "${DIST_DIR}/.build.XXXXXX")"
STAGED_APP="${STAGING}/${APP_NAME}.app"
PREVIOUS_APP="${STAGING}/previous.app"

cleanup() {
    if [[ -d "${PREVIOUS_APP}" && ! -e "${APP_PATH}" ]]; then
        mv "${PREVIOUS_APP}" "${APP_PATH}" || return
    fi
    rm -rf "${STAGING}"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

echo "[1/4] Installing Python dependencies..."
if [ ! -x "${VENV_DIR}/bin/python" ]; then
    "${PYTHON:-python3}" -m venv "${VENV_DIR}"
fi
PYTHON_BIN="${VENV_DIR}/bin/python"
"${PYTHON_BIN}" -m pip install -r "${WORK_DIR}/requirements.txt"
VERSION="$(cd "${WORK_DIR}" && "${PYTHON_BIN}" -c 'from src.version import __version__; print(__version__)')"

echo "[2/4] Preparing ExifTool ${EXIFTOOL_VER}..."
ARCHIVE="${DEPHOME}/${EXIFTOOL_NAME}.tar.gz"
STAGED_ARCHIVE="${STAGING}/${EXIFTOOL_NAME}.tar.gz"
if [ -f "${ARCHIVE}" ]; then
    cp "${ARCHIVE}" "${STAGED_ARCHIVE}"
fi

verify_archive() {
    echo "${EXIFTOOL_SHA256}  ${STAGED_ARCHIVE}" | /usr/bin/shasum -a 256 -c -
}

if [ -f "${STAGED_ARCHIVE}" ] && verify_archive; then
    tar -xzf "${STAGED_ARCHIVE}" -C "${STAGING}"
else
    curl --fail --show-error --silent --location --retry 3 \
        "https://cpan.metacpan.org/authors/id/E/EX/EXIFTOOL/${EXIFTOOL_NAME}.tar.gz" -o "${STAGED_ARCHIVE}"
    verify_archive
    tar -xzf "${STAGED_ARCHIVE}" -C "${STAGING}"
    mv "${STAGED_ARCHIVE}" "${ARCHIVE}"
fi
EXIFTOOL_DIR="${STAGING}/${EXIFTOOL_NAME}"

echo "[3/4] Building ${APP_NAME} ${VERSION}..."
"${PYTHON_BIN}" -m PyInstaller --clean --noconfirm --name "${APP_NAME}" \
    --windowed \
    --paths "${WORK_DIR}/src" \
    --icon "${WORK_DIR}/assets/icon.icns" \
    --osx-bundle-identifier "com.houboyjacky.RenameMedia" \
    --distpath "${STAGING}" \
    --workpath "${STAGING}/pyinstaller-work" \
    --specpath "${STAGING}" \
    --exclude-module rich \
    --add-data "${WORK_DIR}/src/web:web" \
    --add-data "${EXIFTOOL_DIR}/exiftool:exiftool_dist" \
    --add-data "${EXIFTOOL_DIR}/lib:exiftool_dist/lib" \
    "${WORK_DIR}/src/rename_media_gui.py"

echo "[4/4] Verifying the app bundle..."
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString ${VERSION}" "${STAGED_APP}/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Add :CFBundleVersion string ${VERSION}" "${STAGED_APP}/Contents/Info.plist"
/usr/bin/codesign --force --sign - "${STAGED_APP}"
/usr/bin/codesign --verify --deep --strict "${STAGED_APP}"
for resource in index.html style.css app.js; do
    test -f "${STAGED_APP}/Contents/Resources/web/${resource}"
done
test "$(/usr/bin/perl "${STAGED_APP}/Contents/Resources/exiftool_dist/exiftool" -config "" -ver)" = "${EXIFTOOL_VER}"
if [[ -L "${APP_PATH}" || ( -e "${APP_PATH}" && ! -d "${APP_PATH}" ) ]]; then
    echo "Bundle destination is not an app directory: ${APP_PATH}" >&2
    exit 1
fi
if [ -d "${APP_PATH}" ]; then
    mv "${APP_PATH}" "${PREVIOUS_APP}"
fi
"${PYTHON_BIN}" -c 'import os, sys; os.rename(sys.argv[1], sys.argv[2])' "${STAGED_APP}" "${APP_PATH}"
echo "${APP_PATH}"
