#!/bin/bash

# Configuration
VERSION_FILE="src/version.py"
APP_NAME="RenameMedia"
WORK_DIR="$(cd "$(dirname "$0")/.." && pwd)"

# 1. Read Current Version
CURRENT_VERSION=$(grep '__version__' "${WORK_DIR}/${VERSION_FILE}" | cut -d '"' -f 2)
echo "Current Version: $CURRENT_VERSION"

# 2. Ask for New Version
read -p "Enter new version (e.g., 1.0.1): " NEW_VERSION

if [ -z "$NEW_VERSION" ]; then
    echo "Version cannot be empty!"
    exit 1
fi

# 3. Update version.py
echo "__version__ = \"$NEW_VERSION\"" > "${WORK_DIR}/${VERSION_FILE}"
echo "Updated ${VERSION_FILE} to $NEW_VERSION"

# 4. Git Tag (Optional)
read -p "Create Git Tag v$NEW_VERSION? (y/n) " CREATE_TAG
if [[ "$CREATE_TAG" == "y" || "$CREATE_TAG" == "Y" ]]; then
    git add "${WORK_DIR}/${VERSION_FILE}"
    git commit -m "Bump version to $NEW_VERSION"
    git tag "v$NEW_VERSION"
    echo "Git tag v$NEW_VERSION created."
fi

# 5. Build App
echo "Building macOS App..."
"${WORK_DIR}/scripts/build_macos.sh"

# 6. Compress for Release
cd "${WORK_DIR}/dist"
ZIP_NAME="${APP_NAME}-v${NEW_VERSION}-macOS-$(uname -m).zip"
echo "Compressing to $ZIP_NAME..."
ditto -c -k --sequesterRsrc --keepParent "${APP_NAME}.app" "$ZIP_NAME"

echo "========================================"
echo "✅ Release Ready!"
echo "Version: $NEW_VERSION"
echo "File: ${WORK_DIR}/dist/$ZIP_NAME"
echo "========================================"
echo "Next steps:"
echo "1. Push to GitHub: git push && git push --tags"
echo "2. GitHub Actions publishes the release after the tagged builds pass."
