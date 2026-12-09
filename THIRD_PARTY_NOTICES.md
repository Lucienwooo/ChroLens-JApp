# Third-Party Notices

## UAV-Downloader

- Project: https://github.com/Alos21750/UAV-Downloader
- License: Apache License 2.0 (https://www.apache.org/licenses/LICENSE-2.0)

JApp's public media source adapters (`main/scrapers/media_sites.py`), the
download queue limits (`main/download_manager.py`) and the local AI subtitle
pipeline (`main/subtitles.py`) are independent implementations that follow the
approach of UAV-Downloader. They were modified for JApp: rewritten as compact
modules, integrated with JApp's favorites, player and yt-dlp downloader, and
limited to favorited videos.

At runtime JApp downloads two SHA-256 pinned model packs published in the
UAV-Downloader v3.1.0 release. Each pack keeps its own license files:

- `UAV_reazonspeech_asr_v1.zip`: ReazonSpeech K2 v2 (Apache-2.0),
  sherpa-onnx runtime (Apache-2.0), ONNX Runtime (MIT).
- `UAV_local_translation_v1.zip`: FuguMT ja-en (CC BY-SA 4.0),
  OPUS-MT en-zh (Apache-2.0), converted with CTranslate2.

## Python packages used for subtitles

- CTranslate2 (MIT), SentencePiece (Apache-2.0),
  opencc-python-reimplemented (Apache-2.0).
