#!/usr/bin/env bash
# Build a self-contained plug-and-play Linux x86_64 AppImage (bundles ADB, scrcpy-server, and PyAV H.264).
# Usage: ./scripts/build_linux_appimage.sh [version]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

PYTHON_BIN="${PYTHON_BIN:-python3}"

RAW_VERSION="${1:-${APP_VERSION:-}}"
if [[ -z "${RAW_VERSION}" ]]; then
    RAW_VERSION="$("${PYTHON_BIN}" -c "import src; print(src.__version__)")"
fi
VERSION="${RAW_VERSION#v}"
VERSION="$(printf '%s' "${VERSION}" | sed 's/[^0-9A-Za-z._-]/-/g')"

echo "==> Building Android Macro Creator v${VERSION} plug-and-play Linux AppImage..."

# Ensure icons exist
if [[ ! -f "assets/icon.png" ]]; then
    "${PYTHON_BIN}" scripts/generate_icons.py
fi

# Fetch official Linux adb + scrcpy-server into vendor/linux/
"${PYTHON_BIN}" scripts/fetch_vendor.py --platform linux

BUILD_ROOT="${REPO_ROOT}/build/linux"
APPDIR="${BUILD_ROOT}/AppDir"
DIST_DIR="${REPO_ROOT}/dist"
TOOLS_DIR="${REPO_ROOT}/build/tools"

rm -rf "${BUILD_ROOT}"
mkdir -p "${APPDIR}/usr/bin" "${APPDIR}/usr/share/applications" "${APPDIR}/usr/share/icons/hicolor/256x256/apps" "${DIST_DIR}" "${TOOLS_DIR}"

# Build onedir bundle with PyInstaller (bundles Python, Tk, Pillow, NumPy, PyAV/libavcodec, ADB & scrcpy-server)
"${PYTHON_BIN}" -m PyInstaller \
    --noconfirm \
    --clean \
    --onedir \
    --windowed \
    --name AndroidMacroCreator \
    --distpath "${BUILD_ROOT}/pyinstaller-dist" \
    --workpath "${BUILD_ROOT}/pyinstaller-work" \
    --specpath "${BUILD_ROOT}" \
    --add-data "${REPO_ROOT}/assets:assets" \
    --add-data "${REPO_ROOT}/vendor/linux:vendor" \
    --hidden-import PIL._tkinter_finder \
    --hidden-import PIL.ImageTk \
    --hidden-import cv2 \
    --hidden-import shapely \
    --hidden-import pyclipper \
    --hidden-import yaml \
    --collect-all av \
    --collect-all rapidocr_onnxruntime \
    --collect-all onnxruntime \
    --collect-submodules src \
    "${REPO_ROOT}/main.py"

cp -a "${BUILD_ROOT}/pyinstaller-dist/AndroidMacroCreator" "${APPDIR}/usr/bin/AndroidMacroCreator"

# Desktop entry
cat > "${APPDIR}/android-macro-creator.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Android Macro Creator
Comment=Automate repetitive Android game farming over ADB and scrcpy
Exec=AndroidMacroCreator
Icon=android-macro-creator
Categories=Utility;Game;
Terminal=false
EOF
cp "${APPDIR}/android-macro-creator.desktop" "${APPDIR}/usr/share/applications/android-macro-creator.desktop"

# Application icon
cp "assets/icon.png" "${APPDIR}/android-macro-creator.png"
cp "assets/icon.png" "${APPDIR}/.DirIcon"
cp "assets/icon.png" "${APPDIR}/usr/share/icons/hicolor/256x256/apps/android-macro-creator.png"

# AppRun launcher
cat > "${APPDIR}/AppRun" <<'EOF'
#!/usr/bin/env bash
set -e
HERE="$(dirname "$(readlink -f "$0")")"
export APPDIR="${HERE}"
exec "${HERE}/usr/bin/AndroidMacroCreator/AndroidMacroCreator" "$@"
EOF
chmod +x "${APPDIR}/AppRun"

# Locate or download appimagetool
APPIMAGETOOL_BIN="${APPIMAGETOOL:-}"
if [[ -z "${APPIMAGETOOL_BIN}" ]]; then
    if command -v appimagetool >/dev/null 2>&1; then
        APPIMAGETOOL_BIN="$(command -v appimagetool)"
    else
        APPIMAGETOOL_BIN="${TOOLS_DIR}/appimagetool-x86_64.AppImage"
        if [[ ! -x "${APPIMAGETOOL_BIN}" ]]; then
            echo "==> Downloading appimagetool-x86_64.AppImage..."
            curl -fSL -o "${APPIMAGETOOL_BIN}" \
                "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage"
            chmod +x "${APPIMAGETOOL_BIN}"
        fi
    fi
fi

OUTPUT_APPIMAGE="${DIST_DIR}/AndroidMacroCreator-${VERSION}-linux-x86_64.AppImage"
rm -f "${OUTPUT_APPIMAGE}"

if [[ "${APPIMAGETOOL_BIN}" == *.AppImage ]]; then
    ARCH=x86_64 "${APPIMAGETOOL_BIN}" --appimage-extract-and-run "${APPDIR}" "${OUTPUT_APPIMAGE}"
else
    ARCH=x86_64 "${APPIMAGETOOL_BIN}" "${APPDIR}" "${OUTPUT_APPIMAGE}"
fi

chmod +x "${OUTPUT_APPIMAGE}"
echo "==> Linux plug-and-play AppImage build complete: ${OUTPUT_APPIMAGE}"
ls -lh "${OUTPUT_APPIMAGE}"
