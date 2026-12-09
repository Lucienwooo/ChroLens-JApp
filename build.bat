@echo off

chcp 65001 >nul

setlocal enabledelayedexpansion



:: ==========================================

::  JApp 一鍵打包腳本

::  - 使用 PyInstaller onedir 模式打包

::  - 自動壓縮為 .zip 發行包

:: ==========================================



echo.

echo =========================================

echo   JApp 一鍵打包工具

echo =========================================

echo.



:: 設定根目錄路徑

set "ROOT_DIR=%~dp0"

set "MAIN_DIR=%ROOT_DIR%main"

set "PYTHON_EXE=%ROOT_DIR%..\.venv\Scripts\python.exe"

if not exist "%PYTHON_EXE%" (
    echo [錯誤] 找不到 workspace Python 環境: %PYTHON_EXE%
    echo 請先建立 workspace .venv 並安裝 JApp 打包依賴。
    pause
    exit /b 1
)



:: 讀取版本號 (從 japp.py 第 22 行直接解析，不 import 模組)

set VERSION=unknown

for /f "tokens=3 delims= " %%v in ('findstr /C:"VERSION = " "%MAIN_DIR%\japp.py"') do (

    set RAW=%%v

    set VERSION=!RAW:"=!

    set VERSION=!VERSION:'=!

    goto :got_version

)

:got_version

echo   版本: v%VERSION%

echo.



:: 確認 WinForms/CLR backend 可在打包環境正常載入
"%PYTHON_EXE%" -c "import webview.platforms.winforms" >nul 2>&1
if %errorlevel% neq 0 (
    echo [錯誤] WinForms/CLR backend 載入失敗，請檢查 workspace .venv 的 pywebview/pythonnet。
    pause
    exit /b 1
)

:: 確認 yt-dlp 存在
"%PYTHON_EXE%" -c "import yt_dlp" >nul 2>&1
if %errorlevel% neq 0 (
    echo [準備] 安裝影片下載元件 yt-dlp...
    "%PYTHON_EXE%" -m pip install yt-dlp
    if errorlevel 1 (
        echo [錯誤] yt-dlp 安裝失敗，無法建置下載功能。
        pause
        exit /b 1
    )
)

:: 確認 PyInstaller 存在

"%PYTHON_EXE%" -m PyInstaller --version >nul 2>&1

if %errorlevel% neq 0 (

    echo [錯誤] 找不到 PyInstaller！

    echo 請先在 workspace .venv 安裝 PyInstaller。

    echo.

    pause

    exit /b 1

)



:: 切換到 main 目錄（PyInstaller 需要在此目錄執行）

cd /d "%MAIN_DIR%"



:: 清理舊的 build 與 dist/JApp

echo [步驟 1/4] 清理舊的建置資料...

if exist "build" (

    rmdir /s /q "build"

    echo   已清除 build\

)

set "KEEP_DIR=%MAIN_DIR%\dist\_userdata_keep"

if exist "dist\JApp" (

    call :stash_userdata

    rmdir /s /q "dist\JApp"

    echo   已清除 dist\JApp\

)



:: 執行 PyInstaller (onedir)

echo.

echo [步驟 2/4] 執行 PyInstaller (onedir 模式)...

echo.

"%PYTHON_EXE%" -m PyInstaller JApp.spec --noconfirm

if %errorlevel% neq 0 (

    echo.

    echo =========================================

    echo   [錯誤] PyInstaller 打包失敗！

    echo   請查看上方錯誤訊息。

    echo =========================================

    pause

    call :restore_userdata

    exit /b 1

)

echo.

echo   PyInstaller 打包成功！



:: 確認 Favorites.json 存在於 dist\JApp\

echo.

echo [步驟 3/4] 確認並複製 Favorites.json...

if not exist "dist\JApp\Favorites.json" (

    if exist "Favorites.json" (

        copy /y "Favorites.json" "dist\JApp\Favorites.json" >nul

        echo   已複製 Favorites.json 到 dist\JApp\

    ) else (

        echo   [警告] 找不到 Favorites.json，建立空白版本...

        echo [] > "dist\JApp\Favorites.json"

    )

) else (

    echo   dist\JApp\Favorites.json 已存在，保留現有資料庫不覆蓋。

)



:: 壓縮前移除 Favorites.json (避免將個人收藏資料庫打包進發行包)

echo.

echo   移除 dist\JApp\Favorites.json (不含入發行包)...

if exist "dist\JApp\Favorites.json" del /q "dist\JApp\Favorites.json"
if exist "dist\JApp\Favorites.json.tmp" del /q "dist\JApp\Favorites.json.tmp"
if exist "dist\JApp\update_log.txt" del /q "dist\JApp\update_log.txt"
if exist "dist\JApp\update_now.bat" del /q "dist\JApp\update_now.bat"

:: 壓縮成 zip

echo.

echo [步驟 4/4] 壓縮為 JApp.zip...

set "ZIP_NAME=JApp.zip"

set "ZIP_OUTPUT=%MAIN_DIR%\dist\%ZIP_NAME%"



:: 刪除同名舊 zip

if exist "%ZIP_OUTPUT%" del "%ZIP_OUTPUT%"



:: 使用 PowerShell 壓縮

powershell -NoProfile -Command "Compress-Archive -Path '%MAIN_DIR%\dist\JApp' -DestinationPath '%ZIP_OUTPUT%' -Force"

if %errorlevel% neq 0 (

    echo.

    echo   [錯誤] 壓縮 zip 失敗！

    pause

    call :restore_userdata

    exit /b 1

)



echo.

call :restore_userdata

echo =========================================

echo   打包完成！

echo.

echo   輸出資料夾: main\dist\JApp\

echo   壓縮檔案:   main\dist\%ZIP_NAME%

echo =========================================

echo.



:: 自動開啟 dist 資料夾

explorer "%MAIN_DIR%\dist"



pause

goto :eof

:: ------------------------------------------
::  使用者資料保護：清理 dist\JApp 前移出，壓縮發行包後再移回
::  (避免刪除收藏、模型與備份，也避免把個人資料打包進 JApp.zip)
:: ------------------------------------------
:stash_userdata
if exist "%KEEP_DIR%" (
    echo   [錯誤] 發現上次未還原的 dist\_userdata_keep，請先手動移回 dist\JApp 後再打包。
    pause
    exit 1
)
mkdir "%KEEP_DIR%"
for %%F in (Favorites.json Favorites.txt DownloadQueue.json DownloadSettings.json SubtitleSettings.json UiSettings.json MetadataCache.json History.json CustomCategories.json) do (
    if exist "%MAIN_DIR%\dist\JApp\%%F" move /y "%MAIN_DIR%\dist\JApp\%%F" "%KEEP_DIR%\" >nul
)
for %%D in (favorites_images AIModels Subtitles Downloads .backups) do (
    if exist "%MAIN_DIR%\dist\JApp\%%D" move /y "%MAIN_DIR%\dist\JApp\%%D" "%KEEP_DIR%\%%D" >nul
)
echo   已暫存使用者資料於 dist\_userdata_keep
goto :eof

:restore_userdata
if not defined KEEP_DIR goto :eof
if not exist "%KEEP_DIR%" goto :eof
if not exist "%MAIN_DIR%\dist\JApp" mkdir "%MAIN_DIR%\dist\JApp"
for %%F in (Favorites.json Favorites.txt DownloadQueue.json DownloadSettings.json SubtitleSettings.json UiSettings.json MetadataCache.json History.json CustomCategories.json) do (
    if exist "%KEEP_DIR%\%%F" move /y "%KEEP_DIR%\%%F" "%MAIN_DIR%\dist\JApp\" >nul
)
for %%D in (favorites_images AIModels Subtitles Downloads .backups) do (
    if exist "%KEEP_DIR%\%%D" if not exist "%MAIN_DIR%\dist\JApp\%%D" move /y "%KEEP_DIR%\%%D" "%MAIN_DIR%\dist\JApp\%%D" >nul
)
rmdir "%KEEP_DIR%" 2>nul
echo   已還原 dist\JApp 使用者資料。
goto :eof
