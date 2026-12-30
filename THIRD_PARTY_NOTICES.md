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

## Player libraries bundled in `main/vendor/`

Served by JApp's local player pages so playback does not depend on an outside CDN.

- hls.js 1.6.7 (https://github.com/video-dev/hls.js), Apache License 2.0.
  `hls.min.js` from cdnjs, SHA-256 98f063553824f201d7a46e124e1dabdeefbc517e35e800ba0c8cbeedd432ab67.
- Plyr 3.7.8 (https://github.com/sampotts/plyr), MIT License, Copyright (c) 2017 Sam Potts.
  `plyr.polyfilled.min.js` SHA-256 b0fc604958d3c5d9b393c4a4e48f77e232ab9928ee1a585a0e87e97984b5b024,
  `plyr.min.css` SHA-256 6bfc1e307a874e08da7f2529dd89cca1e4a213d32cc06afaa1086ed85179d8b1 (cdnjs),
  `plyr.svg` SHA-256 4846018760f6e11a8a1dea7639a5c75c712f198d978eccf117840820bb8c37d7 (cdn.plyr.io).

### hls.js license

Copyright (c) 2017 Dailymotion (http://www.dailymotion.com)

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.

src/remux/mp4-generator.js and src/demux/exp-golomb.ts implementation in this project
are derived from the HLS library for video.js (https://github.com/videojs/videojs-contrib-hls)

That work is also covered by the Apache 2 License, following copyright:
Copyright (c) 2013-2015 Brightcove


THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.

### Plyr license

The MIT License (MIT)

Copyright (c) 2017 Sam Potts

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.