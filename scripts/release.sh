#!/bin/bash
set -euo pipefail

VERSION_FILE="src/version.py"
APP_NAME="RenameMedia"
WORK_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DIST_DIR="${WORK_DIR}/dist"

if ! git -C "${WORK_DIR}" diff --quiet -- "${VERSION_FILE}" ||
   ! git -C "${WORK_DIR}" diff --cached --quiet -- "${VERSION_FILE}"; then
    echo "Save or commit the current changes to ${VERSION_FILE} before changing its version." >&2
    exit 1
fi

CURRENT_VERSION="$(awk -F '"' '/__version__/ {print $2}' "${WORK_DIR}/${VERSION_FILE}")"
echo "Current version: $CURRENT_VERSION"
read -r -p "Enter new version (e.g., 1.0.1): " NEW_VERSION
if [[ ! "$NEW_VERSION" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]; then
    echo "Expected a version in X.Y.Z format." >&2
    exit 1
fi

read -r -p "Create a local commit and tag after verification? (y/n) " CREATE_TAG
TAG="v${NEW_VERSION}"
if [[ "$CREATE_TAG" =~ ^[Yy]$ ]] && git -C "${WORK_DIR}" show-ref --verify --quiet "refs/tags/${TAG}"; then
    echo "Tag ${TAG} already exists." >&2
    exit 1
fi
mkdir -p "${DIST_DIR}"
STAGING="$(mktemp -d "${DIST_DIR}/.release.XXXXXX")"
VERSION_PATH="${WORK_DIR}/${VERSION_FILE}"
COMMITTED=false

cleanup() {
    local status=$?
    if [[ "$status" -ne 0 && "$COMMITTED" == false ]] &&
       cmp -s "${VERSION_PATH}" "${STAGING}/requested.py"; then
        if ! cp "${STAGING}/previous.py" "${VERSION_PATH}"; then
            echo "The original version file is saved in ${STAGING}/previous.py." >&2
            return
        fi
    fi
    if [[ "$status" -ne 0 && "$COMMITTED" == true && -f "${STAGING}/app.zip" ]]; then
        echo "The verified archive is saved at ${STAGING}/app.zip." >&2
        return
    fi
    rm -rf "${STAGING}"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

cp "${VERSION_PATH}" "${STAGING}/previous.py"
printf '__version__ = "%s"\n' "$NEW_VERSION" > "${STAGING}/requested.py"
cp "${STAGING}/requested.py" "${VERSION_PATH}"

RENAME_MEDIA_DIST_DIR="${STAGING}/bundle" "${WORK_DIR}/scripts/build_macos.sh"
APP_PATH="${STAGING}/bundle/${APP_NAME}.app"
ARCH="$(/usr/bin/lipo -archs "${APP_PATH}/Contents/MacOS/${APP_NAME}")"
if [[ "$ARCH" == "x86_64 arm64" || "$ARCH" == "arm64 x86_64" ]]; then
    ARCH=universal2
fi
ZIP_PATH="${DIST_DIR}/${APP_NAME}-${TAG}-macOS-${ARCH}.zip"
if [[ -e "${ZIP_PATH}" || -L "${ZIP_PATH}" ]]; then
    echo "Archive already exists at ${ZIP_PATH}." >&2
    exit 1
fi
/usr/bin/ditto -c -k --sequesterRsrc --keepParent "${APP_PATH}" "${STAGING}/app.zip"
/usr/bin/unzip -tq "${STAGING}/app.zip"

if [[ "$CREATE_TAG" =~ ^[Yy]$ ]]; then
    git -C "${WORK_DIR}" commit --only -m "Bump version to ${NEW_VERSION}" -- "${VERSION_FILE}"
    COMMITTED=true
    git -C "${WORK_DIR}" tag "${TAG}"
    echo "Local tag ${TAG} created. GitHub Actions publishes only when the tag is pushed."
fi
mv -n "${STAGING}/app.zip" "${ZIP_PATH}"
test ! -e "${STAGING}/app.zip"
echo "Verified local archive: ${ZIP_PATH}"
