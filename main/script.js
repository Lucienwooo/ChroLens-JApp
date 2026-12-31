

// Block all external popup windows from parent using Window.prototype
try {
    Object.defineProperty(Window.prototype, 'open', {
        value: function() {
            console.log("[Parent] Blocked window.open popup!");
            return null;
        },
        writable: false,
        configurable: false
    });
} catch (e) {
    window.open = function() {
        console.log("[Parent] Blocked window.open popup!");
        return null;
    };
}
window.onbeforeunload = null;

// Block all external hyperlinks from parent window
document.addEventListener('click', (e) => {
    const target = e.target;
    const link = target.closest('a');
    if (link && link.href) {
        const href = link.href.toLowerCase();
        if (!href.startsWith('javascript:') && !href.startsWith('#') && !href.startsWith(window.location.origin)) {
            console.log("[Parent] Blocked external link navigation:", link.href);
            e.preventDefault();
            e.stopPropagation();
        }
    }
}, true);

window.onerror = function(message, source, lineno, colno, error) {
    if (window.pywebview && window.pywebview.api && window.pywebview.api.debug_log) {
        window.pywebview.api.debug_log(`Uncaught JS Error: ${message} at ${source}:${lineno}:${colno}`);
    }
    return false;
};

window.watchedHistory = [];
window.addEventListener('pywebviewready', () => {
    if (window.pywebview && window.pywebview.api && window.pywebview.api.get_watched_history) {
        window.pywebview.api.get_watched_history().then(res => {
            window.watchedHistory = res || [];
        });
    }
    if (window.pywebview && window.pywebview.api && window.pywebview.api.debug_log) {
        window.pywebview.api.debug_log("pywebview API is ready!");
    }
});

// Helper: Show Toast
function showToast(msg) {
    const toast = document.getElementById('toast');
    toast.innerText = msg;
    toast.classList.remove('hidden');
    setTimeout(() => {
        toast.classList.add('hidden');
    }, 1500); // fade out after 1.5s
}

// Helper to guarantee execution after DOM is ready
function onDOMReady(fn) {
    if (document.readyState === 'complete' || document.readyState === 'interactive') {
        fn();
    } else {
        document.addEventListener('DOMContentLoaded', fn);
    }
}

async function bgFetchHtml(url, timeoutMs = 15000) {
    try {
        console.log(`[bgFetchHtml] Trying direct fetch for: ${url}`);
        const controller = new AbortController();
        const id = setTimeout(() => controller.abort(), timeoutMs);
        
        const response = await fetch(url, {
            signal: controller.signal,
            headers: {
                'Accept-Language': 'zh-TW,zh;q=0.9,en;q=0.8'
            }
        });
        clearTimeout(id);
        if (response.ok) {
            const html = await response.text();
            if (html && html.trim().length > 0) {
                console.log(`[bgFetchHtml] Direct fetch succeeded! Length: ${html.length}`);
                return html;
            }
        }
    } catch (e) {
        console.warn(`[bgFetchHtml] Direct fetch failed/cors restricted:`, e);
    }
    
    // Fallback: Use iframe without sandbox to comply with --disable-web-security for cross-origin DOM access
    return new Promise((resolve) => {
        let iframe = document.getElementById('bgFetchIframe');
        if (!iframe) {
            iframe = document.createElement('iframe');
            iframe.id = 'bgFetchIframe';
            iframe.style.display = 'none';
            document.body.appendChild(iframe);
        }
        
        let isResolved = false;
        const complete = (html) => {
            if (!isResolved) {
                isResolved = true;
                iframe.onload = null;
                resolve(html);
            }
        };

        const timeout = setTimeout(() => {
            try {
                const doc = iframe.contentDocument || iframe.contentWindow.document;
                complete(doc.documentElement.outerHTML);
            } catch(e) {
                complete("");
            }
        }, timeoutMs);

        iframe.onload = () => {
            setTimeout(() => {
                try {
                    const doc = iframe.contentDocument || iframe.contentWindow.document;
                    const html = doc.documentElement.outerHTML;
                    if (html.includes('cf-browser-verification') || html.includes('Just a moment...')) {
                        setTimeout(() => {
                            try {
                                complete((iframe.contentDocument || iframe.contentWindow.document).documentElement.outerHTML);
                            } catch(e) { complete(""); }
                        }, 5000);
                    } else {
                        complete(html);
                    }
                } catch(e) {
                    complete("");
                }
            }, 1000);
        };
        
        iframe.src = url;
    });
}

// Initialize variables
let allVideos = [];
let homeVideos = [];
let currentContextMenuVideo = null;
let currentContextMenuSource = null;
let downloadRefreshBusy = false;
const selectedDownloadFormats = new Map();

const downloadStatusLabels = {
    probing: '正在取得影片規格',
    ready: '等待下載',
    queued: '排隊中',
    downloading: '下載中',
    finalizing: '正在完成檔案',
    completed: '已完成',
    file_deleted: '下載檔案已刪除',
    cancelled: '已取消',
    interrupted: '中斷，可重新下載',
    error: '下載失敗'
};

async function openDownloadedVideo(jobId) {
    try {
        const video = await window.pywebview.api.get_download_playback(jobId);
        if (!video || !video.success) {
            showToast(video && video.error ? video.error : '無法開啟下載影片');
            return;
        }
        await openPlayer(video.player_url, video.code, {
            playerUrl: video.player_url,
            autoPlay: true,
            enableLoopControls: true,
            videoObj: video
        });
    } catch (error) {
        showToast(`開啟影片失敗：${error.message || error}`);
    }
}

async function addDownloadedVideoToSync(jobId) {
    try {
        const video = await window.pywebview.api.get_download_playback(jobId);
        if (!video || !video.success) {
            showToast(video && video.error ? video.error : '無法加入同步播放');
            return;
        }
        await addToSyncWatch(video);
    } catch (error) {
        showToast(`加入同步播放失敗：${error.message || error}`);
    }
}

window.handleNativeVideoDrop = async function(filePaths) {
    let targetPaneId = window.nativeDropTargetPaneId;
    window.nativeDropTargetPaneId = null;
    document.body.classList.remove('external-file-dragging');
    document.querySelectorAll('.sync-pane').forEach(pane => pane.classList.remove('file-drop-target'));
    if (!targetPaneId || !window.pywebview || !window.pywebview.api.prepare_local_video) return;

    for (const filePath of filePaths || []) {
        let pane = document.getElementById(targetPaneId);
        if (!pane || pane.style.display === 'none') pane = null;
        if (!pane || !pane.classList.contains('empty-pane')) {
            pane = findFreeSyncPane();
        }
        if (!pane) {
            showToast(`同步觀看已達上限 ${SYNC_MAX_PANES} 欄，剩餘檔案未載入`);
            break;
        }

        const prepared = await window.pywebview.api.prepare_local_video(filePath);
        if (!prepared || !prepared.success) {
            showToast(prepared && prepared.error ? prepared.error : '無法載入拖入的影片');
            continue;
        }
        await addToSyncWatch(prepared, pane.id);
        targetPaneId = null;
    }
};

function setPanePlaybackState(paneId, state, detail = '') {
    const pane = document.getElementById(paneId);
    const badge = pane && pane.querySelector('.sync-code-badge');
    const data = syncPanesData[paneId];
    if (!badge) return;
    badge.dataset.state = state;
    badge.title = `${data && data.videoCode ? data.videoCode : '影片'}：${detail || state}`;
    if (data) data.playbackState = state;
}

// When the 123av player cannot play, switch that player to Javmix for the same code (checked
// on the backend). Only the iframe changes: saved presets and favorites keep the original URL.
async function tryPlaybackFallback(iframe, code, detail) {
    if (!iframe || !/\/123av_proxy/.test(iframe.src) || iframe.dataset.fallbackTried === iframe.src) return false;
    iframe.dataset.fallbackTried = iframe.src;
    if (!window.pywebview?.api?.get_playback_fallback || !code || code === '影片') return false;
    showToast(`[${code}] 123av 無法播放，正在尋找 Javmix 的同一部影片...`);
    let res = null;
    try { res = await window.pywebview.api.get_playback_fallback(code); } catch (e) {}
    if (!iframe.isConnected) return true;
    if (res && res.success && res.embed_url) {
        const muted = /[?&]muted=1/.test(iframe.src);
        let url = res.embed_url;
        if (muted && !/[?&]muted=/.test(url)) url += (url.includes('?') ? '&' : '?') + 'muted=1';
        iframe.dataset.fallbackTried = url;
        iframe.src = url;
        showToast(`[${code}] 123av 無法播放，已改用 Javmix 播放（組合與收藏不變）`);
    } else {
        showToast(`[${code}] 無法播放：123av ${detail || '串流載入失敗'}；${(res && res.reason) || '也沒有找到備用來源'}`);
    }
    return true;
}

window.addEventListener('message', event => {
    const message = event.data;
    if (!message || !['japp-playback-state', 'japp-playback-error'].includes(message.type)) return;
    const state = message.state || (message.type === 'japp-playback-error' ? 'error' : 'loading');
    const pane = Array.from(document.querySelectorAll('.sync-pane')).find(item => {
        const iframe = item.querySelector('iframe');
        return iframe && iframe.contentWindow === event.source;
    });
    if (!pane) {
        const main = document.getElementById('videoPlayer');
        if (state === 'error' && main && main.contentWindow === event.source) {
            tryPlaybackFallback(main, message.code, message.detail);
        }
        return;
    }
    setPanePlaybackState(pane.id, state, message.detail || '');
    if (state === 'error') {
        const data = syncPanesData[pane.id];
        const code = (data && data.videoCode) || message.code || '影片';
        const detail = message.detail || '串流載入失敗';
        tryPlaybackFallback(pane.querySelector('iframe'), code, detail).then(handled => {
            if (!handled) showToast(`[${code}] ${detail}`);
        });
        if (window.pywebview && window.pywebview.api.debug_log) window.pywebview.api.debug_log(`[${code}] ${detail}`);
    }
});

function getVideoCode(videoObj, url = '') {
    const code = (videoObj && (videoObj.code || videoObj.raw)) || '';
    const match = String(code || url).toUpperCase().match(/[A-Z]{2,10}-\d{2,}/);
    return match ? match[0] : (code || '未知番號');
}

async function queueVideoDownload(video) {
    if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.queue_download) {
        showToast('下載功能需要桌面版 JApp');
        return;
    }
    try {
        const result = await window.pywebview.api.queue_download(video);
        if (!result || !result.success) {
            showToast(result && result.error ? result.error : '加入下載清單失敗');
            return;
        }
        await refreshDownloadJobs();
        showToast(`已加入下載：${getVideoCode(video, video.url || '')}`);
    } catch (error) {
        showToast(`加入下載失敗：${error.message || error}`);
    }
}

function formatTransferSize(bytes) {
    if (!bytes) return '大小未知';
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let size = Number(bytes);
    let unit = 0;
    while (size >= 1024 && unit < units.length - 1) {
        size /= 1024;
        unit++;
    }
    return `${size.toFixed(1)} ${units[unit]}`;
}

// Download tab: a card grid of download jobs plus every video file in the download folder.
const DOWNLOAD_PAGE_SIZE = 30;
const ACTIVE_DOWNLOAD_STATES = ['probing', 'queued', 'downloading', 'finalizing'];
let downloadLibrary = [];
let downloadPage = 1;
let downloadQuery = '';
let downloadLibraryLoaded = false;
const downloadCards = new Map();

function downloadSectionVisible() {
    const section = document.getElementById('downloadsSection');
    return Boolean(section && !section.classList.contains('hidden-section'));
}

async function refreshDownloadJobs(force = false) {
    const api = window.pywebview && window.pywebview.api;
    if (downloadRefreshBusy || !api || !api.get_download_library) return;
    // The folder scan only matters while the tab is open (or when an action asks for it).
    if (!force && downloadLibraryLoaded && !downloadSectionVisible()) return;
    downloadRefreshBusy = true;
    try {
        const result = await api.get_download_library();
        downloadLibrary = (result && result.items) || [];
        downloadLibraryLoaded = true;
        const summary = document.getElementById('downloadSummary');
        if (summary) {
            const jobs = downloadLibrary.filter(row => row.kind === 'job').length;
            const files = downloadLibrary.filter(row => row.file_exists).length;
            const active = downloadLibrary.filter(row => ACTIVE_DOWNLOAD_STATES.includes(row.status)).length;
            summary.textContent = `${files} 部本地影片・${jobs} 筆下載紀錄・${active} 個進行中`;
        }
        renderDownloadPage();
    } catch (error) {
        console.error('Download library refresh failed:', error);
    } finally {
        downloadRefreshBusy = false;
    }
}

function filteredDownloads() {
    const query = downloadQuery.trim().toLowerCase();
    if (!query) return downloadLibrary;
    const terms = query.split(/\s+/).filter(Boolean);
    return downloadLibrary.filter(row => {
        const text = [row.code, row.title, row.japanese_title, row.actress, row.file_name, row.file_path]
            .filter(Boolean).join(' ').toLowerCase();
        return terms.every(term => text.includes(term));
    });
}

function renderDownloadPage() {
    const grid = document.getElementById('downloadsGrid');
    if (!grid) return;
    const rows = filteredDownloads();
    const totalPages = Math.max(1, Math.ceil(rows.length / DOWNLOAD_PAGE_SIZE));
    downloadPage = Math.min(Math.max(1, downloadPage), totalPages);
    const pageRows = rows.slice((downloadPage - 1) * DOWNLOAD_PAGE_SIZE, downloadPage * DOWNLOAD_PAGE_SIZE);

    const cards = pageRows.map(row => {
        const look = [row.img, row.preview, row.code, row.title, row.japanese_title, row.actress, row.upload_date, row.file_exists].join('|');
        let entry = downloadCards.get(row.key);
        if (!entry || entry.look !== look) {
            entry = {card: buildDownloadCard(row), look};
            downloadCards.set(row.key, entry);
        }
        entry.card.downloadRow = row;
        updateDownloadPanel(entry.card, row);
        return entry.card;
    });
    const liveKeys = new Set(downloadLibrary.map(row => row.key));
    for (const key of [...downloadCards.keys()]) if (!liveKeys.has(key)) downloadCards.delete(key);

    const shown = [...grid.children].map(child => child.dataset && child.dataset.key);
    const same = shown.length === cards.length && cards.every((card, index) => shown[index] === card.dataset.key);
    if (!same) {
        if (cards.length) {
            grid.replaceChildren(...cards);
        } else {
            const empty = document.createElement('div');
            empty.className = 'download-empty';
            empty.style.gridColumn = '1 / -1';
            empty.textContent = downloadQuery.trim() ? '下載資料夾中沒有符合搜尋的影片' : '目前沒有下載項目，下載資料夾也沒有影片';
            grid.replaceChildren(empty);
        }
        if (typeof applyAutoPreview === 'function') setTimeout(applyAutoPreview, 50);
    }

    const info = document.getElementById('downloadsPageInfo');
    if (info) {
        info.textContent = `第 ${downloadPage} / ${totalPages} 頁｜共 ${rows.length} 部` + (downloadQuery.trim() ? '（搜尋結果）' : '');
    }
    const prev = document.getElementById('downloadsPrevPageBtn');
    const next = document.getElementById('downloadsNextPageBtn');
    if (prev) prev.disabled = downloadPage <= 1;
    if (next) next.disabled = downloadPage >= totalPages;
}

function buildDownloadCard(row) {
    const card = createVideoCardElement({...row, found: false}, 'download');
    card.id = '';
    card.dataset.key = row.key;
    card.classList.add('download-card');
    // Favorite actions do not apply to local files.
    card.addEventListener('contextmenu', (e) => { e.preventDefault(); e.stopImmediatePropagation(); }, true);
    card.querySelector('.card-play.disabled')?.remove();
    const wrapper = card.querySelector('.card-img-wrapper');
    if (wrapper && row.file_exists) {
        wrapper.classList.add('is-playable');
        wrapper.title = '點一下播放';
        wrapper.addEventListener('click', () => openDownloadRow(card.downloadRow || row));
    }
    const panel = document.createElement('div');
    panel.className = 'download-card-panel';
    card.querySelector('.card-content')?.appendChild(panel);
    return card;
}

async function downloadRowPlayback(row) {
    const api = window.pywebview.api;
    const video = row.kind === 'job' ? await api.get_download_playback(row.id) : await api.get_library_playback(row.file_id);
    if (!video || !video.success) throw new Error((video && video.error) || '找不到影片檔案');
    return video;
}

async function openDownloadRow(row) {
    try {
        const video = await downloadRowPlayback(row);
        await openPlayer(video.player_url, video.code, {
            playerUrl: video.player_url, autoPlay: true, enableLoopControls: true, videoObj: video
        });
    } catch (error) {
        showToast(`開啟影片失敗：${error.message || error}`);
    }
}

async function addDownloadRowToSync(row) {
    try {
        await addToSyncWatch(await downloadRowPlayback(row));
    } catch (error) {
        showToast(`加入同步播放失敗：${error.message || error}`);
    }
}

function downloadStatusText(row) {
    if (row.kind === 'file') return `本地影片・${formatTransferSize(row.total_bytes)}`;
    const progress = Math.max(0, Math.min(100, Number(row.progress) || 0));
    if (row.status === 'downloading') {
        const speed = row.speed ? `・${formatTransferSize(row.speed)}/s` : '';
        return `${progress}%・${formatTransferSize(row.downloaded_bytes)}${row.total_bytes ? ` / ${formatTransferSize(row.total_bytes)}` : ''}${speed}`;
    }
    if (row.status === 'completed') return row.file_exists ? `已完成・${formatTransferSize(row.total_bytes)}` : '下載檔案不存在';
    return downloadStatusLabels[row.status] || row.status;
}

function downloadBadgeText(row) {
    if (row.kind === 'file') return '本地影片';
    if (row.status === 'downloading') return `下載中 ${Math.round(Number(row.progress) || 0)}%`;
    if (row.status === 'completed') return row.file_exists ? '已下載' : '檔案已刪除';
    return downloadStatusLabels[row.status] || row.status;
}

function downloadButton(label, className, title, handler) {
    const button = document.createElement('button');
    button.className = className;
    button.textContent = label;
    if (title) button.title = title;
    button.addEventListener('click', (e) => { e.stopPropagation(); handler(button); });
    return button;
}

function updateDownloadPanel(card, row) {
    const panel = card.querySelector('.download-card-panel');
    if (!panel) return;
    const signature = [row.status, row.progress, row.speed, row.downloaded_bytes, row.total_bytes, row.error,
        row.file_exists, (row.formats || []).length, row.selected_format].join('|');
    if (panel.dataset.signature === signature) return;
    panel.dataset.signature = signature;
    const badge = card.querySelector('.card-type-badge');
    if (badge) {
        badge.textContent = downloadBadgeText(row);
        badge.className = `card-type card-type-badge download-badge download-badge-${row.kind === 'file' ? 'local' : row.status}`;
    }
    panel.replaceChildren();

    let formatSelect = null;
    if (row.kind === 'job' && !['completed', 'file_deleted'].includes(row.status)) {
        formatSelect = document.createElement('select');
        formatSelect.className = 'download-format-select';
        formatSelect.disabled = !['ready', 'interrupted'].includes(row.status) || !(row.formats || []).length;
        (row.formats || []).forEach(format => {
            const option = document.createElement('option');
            option.value = format.format_id;
            option.textContent = `${format.resolution} · ${format.ext.toUpperCase()} · ${format.size_text}`;
            option.selected = format.format_id === (selectedDownloadFormats.get(row.id) || row.selected_format);
            formatSelect.appendChild(option);
        });
        if (!(row.formats || []).length) {
            const option = document.createElement('option');
            option.textContent = downloadStatusLabels[row.status] || '尚無可用規格';
            formatSelect.appendChild(option);
        }
        formatSelect.addEventListener('click', e => e.stopPropagation());
        formatSelect.addEventListener('change', () => selectedDownloadFormats.set(row.id, formatSelect.value));
        panel.appendChild(formatSelect);
    }

    const status = document.createElement('div');
    status.className = 'download-meta';
    status.textContent = row.error || downloadStatusText(row);
    status.title = row.file_path || row.error || '';
    panel.appendChild(status);
    if (['downloading', 'finalizing'].includes(row.status)) {
        const track = document.createElement('div');
        track.className = 'download-progress-track';
        const fill = document.createElement('div');
        fill.className = 'download-progress-fill';
        fill.style.width = `${Math.max(0, Math.min(100, Number(row.progress) || 0))}%`;
        track.appendChild(fill);
        panel.appendChild(track);
    }

    const controls = document.createElement('div');
    controls.className = 'download-controls';
    const api = window.pywebview.api;
    if (row.file_exists) {
        controls.appendChild(downloadButton('開啟', 'primary-btn sm-btn', '在播放視窗開啟影片', () => openDownloadRow(row)));
        controls.appendChild(downloadButton('加入同步', 'glass-btn sm-btn', '', () => addDownloadRowToSync(row)));
    }
    if (row.kind === 'job') {
        if (row.status === 'completed' && row.file_exists) {
            controls.appendChild(downloadButton('刪除檔案', 'glass-btn sm-btn', '只刪除影片檔，保留下載紀錄', async () => {
                if (!window.confirm(`確定刪除下載檔案「${row.title || row.code}」？`)) return;
                const result = await api.delete_download_file(row.id);
                if (!result.success) showToast(result.error || '無法刪除下載檔案');
                refreshDownloadJobs(true);
            }));
        }
        if (['ready', 'interrupted'].includes(row.status)) {
            const start = downloadButton('下載', 'primary-btn sm-btn', '', async () => {
                const result = await api.start_download(row.id, formatSelect ? formatSelect.value : '');
                if (!result.success) showToast(result.error || '無法開始下載');
                refreshDownloadJobs(true);
            });
            start.disabled = !(row.formats || []).length;
            controls.appendChild(start);
        }
        if (row.status === 'error') {
            controls.appendChild(downloadButton('重試', 'glass-btn sm-btn', '', async () => {
                const result = await api.retry_download(row.id);
                if (!result.success) showToast(result.error || '無法重試下載');
                refreshDownloadJobs(true);
            }));
        }
        if (ACTIVE_DOWNLOAD_STATES.includes(row.status)) {
            controls.appendChild(downloadButton('取消', 'glass-btn sm-btn', '', async () => {
                await api.cancel_download(row.id);
                refreshDownloadJobs(true);
            }));
        } else {
            controls.appendChild(downloadButton('清除紀錄', 'glass-btn sm-btn', '只從下載清單移除，不會刪除影片檔', async () => {
                const result = await api.remove_download(row.id);
                if (!result.success) showToast(result.error || '無法移除');
                refreshDownloadJobs(true);
            }));
        }
    }
    panel.appendChild(controls);
}

function initDownloadLibraryControls() {
    const input = document.getElementById('downloadSearchInput');
    const button = document.getElementById('downloadSearchBtn');
    if (!input || input.dataset.ready) return;
    input.dataset.ready = '1';
    const apply = () => {
        downloadQuery = input.value;
        downloadPage = 1;
        renderDownloadPage();
    };
    input.addEventListener('input', apply);
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') apply(); });
    button?.addEventListener('click', apply);
    document.getElementById('downloadsPrevPageBtn')?.addEventListener('click', () => {
        downloadPage -= 1;
        renderDownloadPage();
        document.getElementById('downloadsGrid')?.scrollIntoView({block: 'start'});
    });
    document.getElementById('downloadsNextPageBtn')?.addEventListener('click', () => {
        downloadPage += 1;
        renderDownloadPage();
        document.getElementById('downloadsGrid')?.scrollIntoView({block: 'start'});
    });
}
onDOMReady(initDownloadLibraryControls);

// Navigation Logic
onDOMReady(() => {
    document.querySelectorAll('.nav-item').forEach(item => {
        item.addEventListener('click', (e) => {
            e.preventDefault();
            
            // 如果當前是 settings-item 但沒有 settings Section 或是 settings-item 的特定邏輯
            const targetId = item.getAttribute('data-target');
            if (!targetId) return;
            
            document.querySelectorAll('.nav-item').forEach(nav => nav.classList.remove('active'));
            item.classList.add('active');
            
            document.querySelectorAll('.content-section').forEach(sec => sec.classList.add('hidden-section'));
            const targetSection = document.getElementById(targetId);
            if (targetSection) targetSection.classList.remove('hidden-section');
            
            // 動態控制 UI 切換按鈕的啟用與禁用
            const toggleUiBtn = document.getElementById('toggleUiBtn');
            if (toggleUiBtn) {
                if (targetId === 'syncWatch') {
                    autoLoadSyncPreset();
                    toggleUiBtn.classList.remove('disabled-ui');
                    toggleUiBtn.title = "啟動純淨同步觀看模式 (隱藏 UI)";
                } else {
                    toggleUiBtn.classList.add('disabled-ui');
                    toggleUiBtn.title = "純淨同步觀看模式 (僅在同步觀看分頁可用)";
                }
            }
            
            // 當切換到對應分頁時，通知對應的 Manager 確保資料已渲染
            if (targetId === 'homeSection' && window.pywebview) {
                homeManager.onHomeActivated();
            } else if (targetId === 'normalSection' && window.pywebview) {
                normalManager.onHomeActivated();
            } else if (targetId === 'uncensoredSection' && window.pywebview) {
                uncensoredManager.onHomeActivated();
            } else if (targetId === 'fc2Section' && window.pywebview) {
                fc2Manager.onHomeActivated();
            } else if (targetId === 'aniSection' && window.pywebview) {
                aniManager.onHomeActivated();
            } else if (targetId === 'huangguoSection' && window.pywebview) {
                huangguoManager.onHomeActivated();
            } else if (targetId === 'downloadsSection') {
                refreshDownloadJobs(true);
            }
        });
    });
});

// ============================================================================
// JApp 1.2 Online Tab Manager Factory
// ============================================================================

const FAVORITE_PLACEHOLDERS = new Set(['', '未知', '未知女優', '未知演員', '新加入', '女優', '女优', '演員', 'unknown', 'n/a', 'na', 'none', 'null', 'undefined', '-', '--', 'cached actress', 'actress', 'actresses']);
// Keep in sync with utils/actress_names.py (JUNK_TERMS / LATIN_JUNK).
const FAVORITE_JUNK_TERMS = [
    '系列', 'シリーズ', '不明', '無資料', '无资料', '資料', '在線', '在线', '線上', '线上', '首發', '首发',
    '限量', '限定', '字幕', '中文', '無碼', '无码', '無修正', '破解', '流出', '女優', '女优', '男優',
    '合集', '精選', '精选', '特輯', '特辑', '作品', '出演', '動画', '動畫', '影片', '觀看', '观看',
    '下載', '下载', '高清', '完整版', '人妻', '熟女', '巨乳', '美乳', '中出', '筆下ろし', '本番',
    '獨家', '独家', '配信', '排行', '名單', '名单', '推薦', '推荐', '最新', '熱門', '热门', '專屬', '专属',
    '企劃', '企画', '監督', '监督', '撮影', 'ベスト', '総集編', '總集編', '時間', '番組', '解禁',
    '在籍', '寫真', '写真', '素人人', '分鐘', '分钟',
    'さん', 'ちゃん', 'たち', 'お姉', '彼女', '女子', '義母', '義姉', '義妹', '奥さん', '先生', '上司',
    '部下', '同僚', '後輩', '先輩', '痴漢', '痴女', '癡漢', '少女', 'ナンパ', 'デビュー', 'セックス',
    'エッチ', '老師', '老师', '姐姐', '妹妹', '媽媽', '妈妈', '老婆', '女友', '同事', '鄰居', '邻居',
    '學生', '学生', '美女', '新人', '出道', '首次', '初次'
];
const NAME_TITLE_CHARS = new Set('的是你我他她們们被讓让卻却了嗎吗吧呢這这那很都就把給给想沒没還还對对從从');
const FAVORITE_LATIN_JUNK = new Set(['tv', 'av', 'hd', 'fhd', 'uhd', '4k', 'vr', 'wiki', 'cached', 'actress', 'actresses', 'unknown',
    'best', 'rookie', 'series', 'none', 'null', 'undefined', 'leaked', 'uncensored', 'censored',
    'jav', 'porn', 'sex', 'video', 'videos', 'online', 'free', 'full', 'new', 'hot', 'top']);
const NAME_CJK_CLASS = '\\u3040-\\u30ff\\u3400-\\u4dbf\\u4e00-\\u9fff\\uf900-\\ufaff\\u3005\\u30fc';
const NAME_CJK_RE = new RegExp('[' + NAME_CJK_CLASS + ']');
const NAME_ALLOWED_RE = new RegExp('^[' + NAME_CJK_CLASS + "A-Za-z\\u00c0-\\u024f・·\\s.'\\-]+$");
const NAME_EDGE_CHARS = "\\s*＊○●◯◎・·•\\-_~～/\\\\|,，、.。:：;；!！?？'\"「」『』【】\\[\\]";
const NAME_EDGE_RE = new RegExp('^[' + NAME_EDGE_CHARS + ']+|[' + NAME_EDGE_CHARS + ']+$', 'g');
const NAME_OPEN = '(（';
const NAME_CLOSE = ')）';
const NAME_SEPARATORS = new Set([',', '，', '、', '+', '＋', '/', '／', ';', '；', '\n']);

function normalizeFavoriteName(value) {
    return String(value || '').normalize('NFKC').toLocaleLowerCase('zh-TW').replace(/[\s・·.'\-]+/g, '');
}

function cleanNameToken(value) {
    let text = String(value || '').normalize('NFKC').replace(/\*\*/g, '').replace(/\s+/g, ' ').trim();
    let previous = null;
    while (previous !== text) {
        previous = text;
        text = text.replace(NAME_EDGE_RE, '').trim();
    }
    return text;
}

function isPlausibleActress(value) {
    const text = cleanNameToken(value);
    const lowered = text.toLocaleLowerCase('zh-TW');
    if (!text || FAVORITE_PLACEHOLDERS.has(lowered) || text === '素人') return false;
    if (/\d/.test(text) || !NAME_ALLOWED_RE.test(text)) return false;
    if (FAVORITE_JUNK_TERMS.some(term => lowered.includes(term.toLocaleLowerCase('zh-TW')))) return false;
    const hasCjk = NAME_CJK_RE.test(text);
    const hasLatin = /[A-Za-z]/.test(text);
    if (hasCjk && hasLatin) return false;
    if (hasLatin) {
        const words = lowered.split(/[\s.\-']+/).filter(Boolean);
        if (!words.length || words.length > 4 || words.some(word => FAVORITE_LATIN_JUNK.has(word))) return false;
        const letters = lowered.replace(/[^a-zÀ-ɏ]/g, '').length;
        return letters >= 2 && letters <= 30;
    }
    const core = text.replace(/[\s・·]/g, '');
    if (core.length < 2 || core.length > 10) return false;
    if (!/[\u3040-\u30ff]/.test(core) && (core.length > 6 || [...core].some(char => NAME_TITLE_CHARS.has(char)))) return false;
    const parts = text.split(' ');
    return parts.length <= 2 && !(parts.length === 2 && parts.some(part => part.length > 5));
}

function splitPerformerEntries(value) {
    const parts = [];
    let depth = 0;
    let current = '';
    for (const char of value) {
        if (NAME_OPEN.includes(char)) depth += 1;
        else if (NAME_CLOSE.includes(char)) depth = Math.max(0, depth - 1);
        if (depth === 0 && NAME_SEPARATORS.has(char)) {
            parts.push(current);
            current = '';
        } else {
            current += char;
        }
    }
    parts.push(current);
    return parts.map(part => part.trim()).filter(Boolean);
}

function performerPrimaryAndAliases(entry) {
    let primary = '';
    let buffer = '';
    let depth = 0;
    const aliases = [];
    for (const char of entry) {
        if (NAME_OPEN.includes(char)) {
            if (depth === 0) buffer = '';
            else buffer += ' ';
            depth += 1;
        } else if (NAME_CLOSE.includes(char)) {
            depth = Math.max(0, depth - 1);
            if (depth === 0) aliases.push(...buffer.split(/[,，、/／;；\s]+/));
            else buffer += ' ';
        } else if (depth) {
            buffer += char;
        } else {
            primary += char;
        }
    }
    if (depth && buffer) aliases.push(...buffer.split(/[,，、/／;；]+/));
    return [cleanNameToken(primary), ...aliases.map(cleanNameToken)].filter(Boolean);
}

// Parse an actress field into alias groups: "A (a1、a2), B" -> [{name, aliases, keys}].
function parsePerformers(value) {
    const text = String(value || '').normalize('NFKC').replace(/\*\*/g, '')
        .replace(/(?:^|(?<=[\s,，、]))N\/A(?=$|[\s,，、])/gi, '、');
    const groups = [];
    for (const entry of splitPerformerEntries(text)) {
        const names = [];
        const seen = new Set();
        for (const name of performerPrimaryAndAliases(entry)) {
            const key = normalizeFavoriteName(name);
            if (isPlausibleActress(name) && !seen.has(key)) {
                seen.add(key);
                names.push(name);
            }
        }
        if (!names.length) continue;
        const existing = groups.find(group => names.some(name => group.keys.has(normalizeFavoriteName(name))));
        if (existing) {
            for (const name of names) {
                const key = normalizeFavoriteName(name);
                if (!existing.keys.has(key)) {
                    existing.aliases.push(name);
                    existing.keys.add(key);
                }
            }
        } else {
            groups.push({name: names[0], aliases: names.slice(1), keys: seen});
        }
    }
    return groups;
}

function performerNames(value) {
    return parsePerformers(value).map(group => group.name);
}

function collectibleVideoKey(video) {
    const code = String(video.code || video.raw || '').normalize('NFKC').toUpperCase();
    const fc2 = code.match(/FC2[\s_-]*(?:PPV[\s_-]*)?(\d+)/);
    if (fc2) return 'FC2' + fc2[1];
    return code.replace(/[^\p{L}\p{N}]/gu, '') || video.url || '';
}

function collectibleVideoDate(video) {
    for (const field of ['release_date', 'upload_date', 'date', 'relative_time']) {
        const match = String(video[field] || '').match(/(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})/);
        if (match) return Number(match[1]) * 10000 + Number(match[2]) * 100 + Number(match[3]);
    }
    return 0;
}

// Followed actresses from favorites, aliases merged: Map(key -> {name, terms, keys, count}).
function favoriteActresses(favorites) {
    const groups = [];
    for (const video of favorites) {
        for (const performer of parsePerformers(video.actress)) {
            const overlapping = groups.filter(group => [...performer.keys].some(key => group.keys.has(key)));
            const target = overlapping[0] || {name: performer.name, terms: [], keys: new Set(), count: 0};
            if (!overlapping.length) groups.push(target);
            for (const other of overlapping.slice(1)) {
                other.terms.forEach(term => target.terms.includes(term) || target.terms.push(term));
                other.keys.forEach(key => target.keys.add(key));
                target.count += other.count;
                groups.splice(groups.indexOf(other), 1);
            }
            for (const name of [performer.name, ...performer.aliases]) {
                if (!target.terms.includes(name)) target.terms.push(name);
            }
            performer.keys.forEach(key => target.keys.add(key));
            target.count += 1;
        }
    }
    return new Map(groups.map(group => [normalizeFavoriteName(group.name), group]));
}

function videoMatchesFavoriteKeys(video, keys, titleKeys) {
    if (parsePerformers(video.actress).some(group => [...group.keys].some(key => keys.has(key)))) return true;
    if (!titleKeys.length) return false;
    const text = normalizeFavoriteName([video.title, video.japanese_title, ...(video.search_labels || [])].filter(Boolean).join(' '));
    return titleKeys.some(key => text.includes(key));
}

function filterUncollectedVideos(videos, favorites, selected) {
    const followed = favoriteActresses(favorites);
    const chosen = selected ? (followed.has(selected) ? [followed.get(selected)] : []) : [...followed.values()];
    const keys = new Set(chosen.flatMap(group => [...group.keys]));
    const titleKeys = [...keys].filter(key => key.length >= 3);
    const excluded = new Set(favorites.map(collectibleVideoKey));
    const found = new Map();
    for (const video of videos) {
        const key = collectibleVideoKey(video);
        if (!key || excluded.has(key) || !videoMatchesFavoriteKeys(video, keys, titleKeys)) continue;
        const previous = found.get(key);
        if (!previous || collectibleVideoDate(video) > collectibleVideoDate(previous)) found.set(key, video);
    }
    return [...found.values()].sort((a, b) => collectibleVideoDate(b) - collectibleVideoDate(a));
}

function createOnlineTabManager(prefix, defaultUrl, sectionId, options = {}) {
    const mediaSite = options.site || '';
    let currentPage    = 1;
    let totalPages     = 1;
    let currentBaseUrl = defaultUrl;
    let isSearchActive = false;
    let currentSearchQuery = '';
    let isDateFiltered = false;
    let isLoading      = false;
    let preloadedData  = null;
    let preloadDone    = false;
    const FAVORITE_PAGE_SIZE = 30;
    let favoriteActive = false;
    const FAVORITE_BATCH_SIZE = 2;
    const FAVORITE_AUTO_ROUNDS = 4;
    const FAVORITE_MAX_PAGES = 5;
    const FAVORITE_RESOLVE_LIMIT = 24;
    let favoriteRun = 0;
    let firstCatalogPage = null;
    let rankPeriod = '';            // '', 'year', 'month', 'week'
    let favoriteCatalog = null;
    let lastSourceNotice = '';


    // Load custom home URL if it is the home tab
    if (prefix === 'home') {
        const savedUrl = localStorage.getItem('custom_home_url');
        if (savedUrl) {
            currentBaseUrl = savedUrl;
        }
    }

    const $ = (suffix) => document.getElementById(prefix + suffix);

    // The listing currently shown: the tab's base listing, or its view-count ranking.
    function listUrl() {
        return rankPeriod ? rankingUrl(currentBaseUrl, rankPeriod) : currentBaseUrl;
    }

    function paintRankButtons() {
        document.querySelectorAll('#' + sectionId + ' .rank-btn').forEach(btn => {
            const on = btn.dataset.period === rankPeriod;
            btn.classList.toggle('active', on);
            btn.setAttribute('aria-pressed', on ? 'true' : 'false');
        });
    }

    function clearRank() {
        if (!rankPeriod) return;
        rankPeriod = '';
        paintRankButtons();
    }

    // Ranking replaces search, date filter and favorite filter; any of those later replaces it.
    function setRank(period) {
        if (isLoading) return;
        rankPeriod = rankPeriod === period ? '' : period;
        clearFavoriteFilter();
        isSearchActive = false;
        currentSearchQuery = '';
        isDateFiltered = false;
        const input = $('SearchInput');
        if (input) input.value = '';
        paintRankButtons();
        fetchPage(1, listUrl());
        if (rankPeriod && /huangguoai\.com/.test(currentBaseUrl)) {
            showToast('黃果沒有依期間的排行，顯示站方熱播排序');
        }
    }

    function buildRankButtons() {
        const holder = document.querySelector('#' + sectionId + ' .rank-group');
        if (!holder || holder.childElementCount) return;
        const label = document.createElement('span');
        label.className = 'rank-label';
        label.textContent = '觀看次數';
        holder.appendChild(label);
        RANK_PERIODS.forEach(([period, text, hint]) => {
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'rank-btn';
            btn.dataset.period = period;
            btn.textContent = text;
            btn.title = rankHint(currentBaseUrl, period) || hint;
            btn.setAttribute('aria-pressed', 'false');
            btn.addEventListener('click', () => setRank(period));
            holder.appendChild(btn);
        });
    }

    function showLoading(show) {
        const el = $('LoadingText');
        const grid = $('Grid');
        if (!el) return;
        if (show) {
            el.style.display = 'block';
            if (grid) grid.innerHTML = '';
        } else {
            el.style.display = 'none';
        }
    }

    function updatePagination() {
        const info = $('PageInfo');
        const prev = $('PrevPageBtn');
        const next = $('NextPageBtn');
        const pagination = $('Pagination');
        if (!info) return;

        if (pagination) pagination.style.display = 'flex';

        info.textContent = "第 " + currentPage + " 頁 / 共 " + totalPages + " 頁";
        if (prev) prev.disabled = currentPage <= 1;
        if (next) next.disabled = currentPage >= totalPages;
    }

    function renderTabVideos(videos, emptyText = '找不到符合條件的影片') {
        const grid = $('Grid');
        if (!grid) return;
        grid.innerHTML = '';

        const allowCrossSource = isSearchActive || isDateFiltered || favoriteActive || prefix === 'home';
        let filteredVideos = videos || [];

        if (!allowCrossSource) {
            let activeSource = 'javmix';
            if (currentBaseUrl.includes('jav.guru')) activeSource = 'javguru';
            filteredVideos = videos.filter(v => {
                if (activeSource === 'javguru') return v.source === 'javguru';
                return v.source !== 'javguru';
            });
        }

        if (!filteredVideos || filteredVideos.length === 0) {
            const empty = document.createElement('div');
            empty.style.cssText = 'grid-column:1/-1;text-align:center;padding:3rem;color:#94a3b8;';
            empty.textContent = emptyText;
            grid.replaceChildren(empty);
            updatePagination();
            return;
        }

        filteredVideos.forEach(v => {
            // --- Smart type detection ---
            // Priority: tab prefix > code prefix > URL keywords > fallback
            let videoType = '正常版';
            const codeStr = (v.code || '').toUpperCase();
            const urlStr  = (v.url  || '').toLowerCase();

            if (prefix === 'uncensored') {
                videoType = '無碼破解版';
            } else if (prefix === 'normal') {
                videoType = '正常版';
            } else if (prefix === 'fc2') {
                videoType = 'FC2';
            } else {
                // home tab — derive from code or URL
                if (codeStr.startsWith('FC2')) {
                    videoType = 'FC2';
                } else if (
                    urlStr.includes('uncensored-leaked') ||
                    urlStr.includes('uncensored_leaked') ||
                    urlStr.includes('uncensored-leak')  ||
                    urlStr.includes('-uncensored')       ||
                    urlStr.includes('leaked')            ||
                    urlStr.includes('破解')
                ) {
                    videoType = '無碼破解版';
                } else {
                    videoType = '正常版';
                }
            }

            const adapted = {
                ...v,
                code:          v.code || '',
                title:         v.title || '',
                actress:       v.actress || '',
                img:           v.cover || v.img || '',
                preview:       v.preview || '',
                url:           v.url || '',
                upload_date:   v.upload_date || '',
                relative_time: v.relative_time || '',
                type:          videoType,
                found:         true,
                cover:         v.cover || v.img || '',
                japanese_title: v.japanese_title || ''
            };
            grid.appendChild(createVideoCardElement(adapted, 'home'));
        });

        updatePagination();
        
        if (!favoriteActive && videos && videos.length > 0) {
            triggerAsyncMetadataFetch(videos);
        }
    }

    async function fetchPage(page, baseUrl) {
        if (isLoading) return;
        isLoading = true;
        showLoading(true);

        try {
            let urlToLoad = baseUrl;
            if (page > 1) {
                urlToLoad = urlToLoad.includes('?')
                    ? urlToLoad + "&page=" + page
                    : urlToLoad + "?page=" + page;
            }

            if (window.pywebview && window.pywebview.api.debug_log) {
                window.pywebview.api.debug_log("[" + prefix + "] fetchPage start: page=" + page + ", baseUrl=" + baseUrl + ", urlToLoad=" + urlToLoad);
            }

            const res = await window.pywebview.api.get_home_videos(urlToLoad);

            if (window.pywebview && window.pywebview.api.debug_log) {
                window.pywebview.api.debug_log("[" + prefix + "] fetchPage response success: videos count=" + (res ? (res.videos ? res.videos.length : 'no videos') : 'null') + ", total_pages=" + (res ? res.total_pages : 'null') + ", current_page=" + (res ? res.current_page : 'null'));
            }

            if (res && res.videos) {
                if (page === 1 && res.videos.length && baseUrl === currentBaseUrl) {
                    firstCatalogPage = {url: baseUrl, rows: res.videos};
                }
                currentPage = res.current_page || page;
                totalPages  = res.total_pages  || 1;
                if (res.notice && lastSourceNotice !== res.notice) {
                    lastSourceNotice = res.notice;
                    showToast(res.notice);
                }
                renderTabVideos(res.videos, res.notice || '找不到符合條件的影片');
            } else {
                renderTabVideos([]);
            }
        } catch (e) {
            console.error("[" + prefix + "] fetchPage error:", e);
            if (window.pywebview && window.pywebview.api.debug_log) {
                window.pywebview.api.debug_log("[" + prefix + "] fetchPage JS error: " + e.message + "\nStack: " + e.stack);
            }
            renderTabVideos([]);
        } finally {
            isLoading = false;
            showLoading(false);
        }
    }

    async function doSearch(query, page = 1) {
        if (isLoading) return;
        clearFavoriteFilter();
        if (!query || !query.trim()) {
            isSearchActive = false;
            currentSearchQuery = '';
            await fetchPage(1, listUrl());
            return;
        }

        isSearchActive = true;
        currentSearchQuery = query.trim();
        isDateFiltered = false;
        clearRank();
        isLoading = true;
        showLoading(true);

        try {
            const res = mediaSite
                ? await window.pywebview.api.search_media_site(mediaSite, currentSearchQuery, page)
                : await window.pywebview.api.search_all_platforms(currentSearchQuery, page);
            const videos = (res && res.videos) ? res.videos : [];
            currentPage = (res && res.current_page) ? res.current_page : page;
            totalPages  = (res && res.total_pages)  ? res.total_pages  : 1;

            const adapted = videos.map(v => ({
                ...v,
                img:   v.img   || v.cover || '',
                cover: v.cover || v.img   || ''
            }));

            renderTabVideos(adapted);
        } catch (e) {
            console.error("[" + prefix + "] search error:", e);
            renderTabVideos([]);
        } finally {
            isLoading = false;
            showLoading(false);
            updatePagination();
        }
    }

    function initDateFilters() {
        const yearSel  = $('YearFilter');
        const monthSel = $('MonthFilter');
        const daySel   = $('DayFilter');
        if (!yearSel) return;

        const thisYear = new Date().getFullYear();
        yearSel.innerHTML = '<option value="">所有年份</option>';
        for (let y = thisYear; y >= thisYear - 5; y--) {
            const opt = document.createElement('option');
            opt.value = y;
            opt.textContent = y + " 年";
            yearSel.appendChild(opt);
        }

        function populateMonths() {
            monthSel.innerHTML = '<option value="">所有月份</option>';
            for (let m = 1; m <= 12; m++) {
                const opt = document.createElement('option');
                opt.value = String(m).padStart(2, '0');
                opt.textContent = m + " 月";
                monthSel.appendChild(opt);
            }
        }

        function populateDays(year, month) {
            daySel.innerHTML = '<option value="">所有日期</option>';
            if (!year || !month) return;
            const daysInMonth = new Date(year, parseInt(month), 0).getDate();
            for (let d = 1; d <= daysInMonth; d++) {
                const opt = document.createElement('option');
                opt.value = String(d).padStart(2, '0');
                opt.textContent = d + " 日";
                daySel.appendChild(opt);
            }
        }

        yearSel.addEventListener('change', () => {
            const y = yearSel.value;
            if (y) {
                monthSel.disabled = false;
                populateMonths();
            } else {
                monthSel.disabled = true;
                monthSel.innerHTML = '<option value="">所有月份</option>';
                daySel.disabled = true;
                daySel.innerHTML = '<option value="">所有日期</option>';
            }
        });

        monthSel.addEventListener('change', () => {
            const m = monthSel.value;
            if (m) {
                daySel.disabled = false;
                populateDays(yearSel.value, m);
            } else {
                daySel.disabled = true;
                daySel.innerHTML = '<option value="">所有日期</option>';
            }
        });
    }

    async function doDateFilter() {
        if (isLoading) return;
        const y = $('YearFilter')  ? $('YearFilter').value  : '';
        const m = $('MonthFilter') ? $('MonthFilter').value : '';
        const d = $('DayFilter')   ? $('DayFilter').value   : '';

        if (!y) {
            showToast('[!] 請先選擇年份');
            return;
        }

        let prefixVal = y;
        if (m) prefixVal += "-" + m;
        if (m && d) prefixVal += "-" + d;

        clearFavoriteFilter();
        clearRank();
        isDateFiltered = true;
        isSearchActive = false;
        isLoading = true;
        showLoading(true);

        try {
            const pages = await window.pywebview.api.scan_pages_for_date(currentBaseUrl, prefixVal);
            const candidatePages = pages && pages.length ? pages : [1];
            const merged = [];

            for (const pageNum of candidatePages) {
                let urlToLoad = currentBaseUrl;
                if (pageNum > 1) {
                    urlToLoad = urlToLoad.includes('?')
                        ? urlToLoad + "&page=" + pageNum
                        : urlToLoad + "?page=" + pageNum;
                }
                const res = await window.pywebview.api.get_home_videos(urlToLoad);
                const list = res && res.videos ? res.videos : [];
                list.forEach(v => {
                    const dateText = (v.upload_date || v.relative_time || '').trim();
                    if (!dateText) return;
                    if (dateText.startsWith(prefixVal)) {
                        merged.push(v);
                    }
                });
            }

            const result = merged.length > 0 ? merged : [];
            if (result.length === 0) {
                showLoading(false);
                isLoading = false;
                const grid = $('Grid');
                if (grid) grid.innerHTML = '<div style="grid-column:1/-1;text-align:center;padding:3rem;color:#94a3b8;">找不到 ' + prefixVal + ' 的影片</div>';
                return;
            }

            currentPage = 1;
            totalPages = Math.max(candidatePages.length, 1);
            renderTabVideos(result);
            showToast('[+] 找到 ' + prefixVal + ' 的影片，共 ' + result.length + ' 部');
        } catch (e) {
            console.error("[" + prefix + "] dateFilter error:", e);
            renderTabVideos([]);
        } finally {
            isLoading = false;
            showLoading(false);
        }
    }

    function clearFilters() {
        if (isLoading) return;
        clearFavoriteFilter();
        clearRank();
        isSearchActive = false;
        currentSearchQuery = '';
        isDateFiltered = false;
        const si = $('SearchInput');
        if (si) si.value = '';
        const ys = $('YearFilter');
        const ms = $('MonthFilter');
        const ds = $('DayFilter');
        if (ys) { ys.value = ''; }
        if (ms) { ms.value = ''; ms.disabled = true; }
        if (ds) { ds.value = ''; ds.disabled = true; }
        fetchPage(1, currentBaseUrl);
    }

    async function preload() {
        if (preloadDone) return;
        console.log("[" + prefix + "Manager] Background preload starting...");
        try {
            const baseUrl = currentBaseUrl;
            const res = await window.pywebview.api.get_home_videos(baseUrl);
            if (baseUrl !== currentBaseUrl) return;
            if (res && res.videos) {
                if (res.videos.length) firstCatalogPage = {url: baseUrl, rows: res.videos};
                if (favoriteActive || isLoading || isSearchActive || isDateFiltered || rankPeriod) return;
                // An empty or fallback result is not kept: opening the tab fetches again, which
                // shows the source notice and picks 123av up again once it answers.
                if (!res.videos.length || res.notice) return;
                preloadedData = res;
                preloadDone   = true;
                totalPages    = res.total_pages || 1;
                currentPage   = 1;
                console.log("[" + prefix + "Manager] Preload done: " + res.videos.length + " videos, " + totalPages + " pages");

                const sect = document.getElementById(sectionId);
                if (sect && !sect.classList.contains('hidden-section')) {
                    const grid = $('Grid');
                    if (grid && grid.innerHTML.trim() === '') {
                        renderTabVideos(res.videos);
                    }
                }
            }
        } catch (e) {
            console.warn("[" + prefix + "Manager] Preload failed:", e);
        }
    }

    async function onTabActivated() {
        refreshFavoriteActressSelect();
        // Update currentBaseUrl in case it was updated in settings
        if (prefix === 'home') {
            const savedUrl = localStorage.getItem('custom_home_url');
            if (savedUrl && currentBaseUrl !== savedUrl) {
                currentBaseUrl = savedUrl;
                clearFavoriteFilter();
                preloadedData = null;
                preloadDone = false;
            }
        }

        if (favoriteActive) {
            renderFavoritePage(currentPage);
            return;
        }
        const grid = $('Grid');
        if (!grid) return;

        if (preloadDone && preloadedData && grid.innerHTML.trim() === '') {
            renderTabVideos(preloadedData.videos);
            return;
        }

        if (grid.innerHTML.trim() !== '' && !isLoading) return;

        await fetchPage(1, currentBaseUrl);
    }


    function favoriteRowAllowed(video) {
        if (prefix === 'fc2') return collectibleVideoKey(video).startsWith('FC2');
        if (prefix === 'uncensored') {
            return /無碼|无码|破解|uncensored|leaked|decensored/i.test(String(video.type || '') + ' ' + String(video.url || ''));
        }
        return true;
    }

    function favoriteMatches(state) {
        return filterUncollectedVideos(state.rows.filter(favoriteRowAllowed), allVideos, $('FavoriteActressSelect').value);
    }

    function syncFavoriteSearches(state) {
        for (const [key, group] of favoriteActresses(allVideos)) {
            const entry = state.searches.get(key);
            if (entry) {
                entry.terms = group.terms.slice(0, 3);
                entry.count = group.count;
            } else {
                state.searches.set(key, {terms: group.terms.slice(0, 3), count: group.count, page: 1, hasMore: true, failures: 0});
            }
        }
    }

    function pendingFavoriteSearches(state, selection) {
        const entries = [...state.searches.entries()]
            .filter(([key, entry]) => entry.hasMore && (!selection || key === selection));
        entries.sort((a, b) => a[1].page - b[1].page || b[1].count - a[1].count);
        return entries;
    }

    function addFavoriteRows(state, rows) {
        for (const row of rows) {
            const key = collectibleVideoKey(row);
            if (!key) continue;
            const existing = state.rowsByKey.get(key);
            if (!existing) {
                state.rowsByKey.set(key, row);
                state.rows.push(row);
            } else if (!parsePerformers(existing.actress).length && parsePerformers(row.actress).length) {
                existing.actress = row.actress;
            }
        }
    }

    // Look up actress names for rows that still have none, then cache them on the backend.
    async function resolveFavoriteActresses(state, active) {
        if (!window.pywebview?.api.resolve_unknown_actresses) return;
        const codes = [];
        for (const row of state.rows) {
            const key = collectibleVideoKey(row);
            if (!row.code || key.startsWith('FC2') || state.resolved.has(key) || parsePerformers(row.actress).length) continue;
            state.resolved.add(key);
            codes.push(row.code);
            if (codes.length >= FAVORITE_RESOLVE_LIMIT) break;
        }
        if (!codes.length) return;
        state.resolving = true;
        renderFavoritePage(currentPage);
        try {
            const result = await window.pywebview.api.resolve_unknown_actresses(codes).catch(() => null);
            if (!active() || !result?.actresses) return;
            const names = new Map(Object.entries(result.actresses).map(([code, actress]) => [collectibleVideoKey({code}), actress]));
            for (const row of state.rows) {
                const actress = names.get(collectibleVideoKey(row));
                if (actress) row.actress = actress;
            }
        } finally {
            state.resolving = false;
        }
    }

    function refreshFavoriteActressSelect() {
        const select = $('FavoriteActressSelect');
        if (!select) return;
        const selected = select.value;
        const names = [...favoriteActresses(allVideos)].sort((a, b) => a[1].name.localeCompare(b[1].name, 'zh-TW'));
        select.replaceChildren(new Option('全部', ''), ...names.map(([key, group]) => {
            const option = new Option(group.name + (group.count > 1 ? ' (' + group.count + ')' : ''), key);
            if (group.terms.length > 1) option.title = group.terms.join('、');
            return option;
        }));
        select.value = names.some(([key]) => key === selected) ? selected : '';
    }

    function renderFavoritePage(page) {
        const state = favoriteCatalog;
        const matches = favoriteMatches(state);
        totalPages = Math.max(1, Math.ceil(matches.length / FAVORITE_PAGE_SIZE));
        currentPage = Math.min(Math.max(page, 1), totalPages);
        const offset = (currentPage - 1) * FAVORITE_PAGE_SIZE;
        renderTabVideos(matches.slice(offset, offset + FAVORITE_PAGE_SIZE));

        const selection = $('FavoriteActressSelect').value;
        const searches = [...state.searches.entries()].filter(([key]) => !selection || key === selection);
        const searched = searches.filter(([, entry]) => entry.page > 1 || !entry.hasMore).length;
        const info = $('PageInfo');
        if (info) {
            info.textContent = '第 ' + currentPage + ' / ' + totalPages + ' 頁';
            if (searches.length > 1) info.textContent += '｜已搜尋 ' + searched + '/' + searches.length + ' 位女優';
            if (state.loading) info.textContent += state.resolving ? '｜正在補齊女優資料…' : '｜正在跨站搜尋…';
            else if (state.retry) info.textContent += '｜來源讀取失敗，可按下一頁重試';
            else if (state.hasMore) info.textContent += '｜按下一頁繼續搜尋';
            info.textContent += '｜已找到 ' + matches.length + ' 部';
        }
        const next = $('NextPageBtn');
        if (next && state.hasMore && !state.loading) next.disabled = false;
        const empty = $('Grid')?.firstElementChild;
        if (!matches.length && empty && (state.loading || state.hasMore)) {
            empty.textContent = state.loading
                ? '正在搜尋收藏女優的其他作品…'
                : '目前尚無符合影片，可按下一頁繼續搜尋。';
        }
    }

    function resetFavoriteCatalog(usePreview) {
        const preview = usePreview && firstCatalogPage?.url === currentBaseUrl ? firstCatalogPage.rows.map(row => ({...row})) : [];
        favoriteCatalog = {
            url: currentBaseUrl, rows: [], rowsByKey: new Map(), searches: new Map(), resolved: new Set(),
            hasMore: true, loading: false, resolving: false, retry: false
        };
        addFavoriteRows(favoriteCatalog, preview);
        syncFavoriteSearches(favoriteCatalog);
    }

    async function loadFavoriteBatch(requestedPage = currentPage) {
        const state = favoriteCatalog;
        if (!state || state.loading) return;
        syncFavoriteSearches(state);
        const selection = $('FavoriteActressSelect').value;
        state.loading = true;
        state.retry = false;
        const run = favoriteRun;
        const active = () => favoriteActive && favoriteRun === run && favoriteCatalog === state;
        const initialPage = currentPage;
        renderFavoritePage(currentPage);

        // Search a few actresses at a time across every platform, and keep going
        // automatically until the requested page is filled or the round limit is hit.
        try {
            await resolveFavoriteActresses(state, active);
            for (let round = 0; round < FAVORITE_AUTO_ROUNDS && active(); ++round) {
                if (favoriteMatches(state).length >= requestedPage * FAVORITE_PAGE_SIZE) break;
                const batch = pendingFavoriteSearches(state, selection).slice(0, FAVORITE_BATCH_SIZE);
                if (!batch.length) break;
                const results = await Promise.all(batch.map(([, entry]) => Promise.resolve()
                    .then(() => window.pywebview.api.get_favorite_actress_videos(entry.terms, entry.page))
                    .catch(() => null)));
                if (!active()) return;
                let failed = 0;
                results.forEach((result, index) => {
                    const entry = batch[index][1];
                    if (!result?.success) {
                        ++failed;
                        entry.failures += 1;
                        if (entry.failures >= 2) entry.hasMore = false;
                        return;
                    }
                    entry.failures = 0;
                    addFavoriteRows(state, result.videos || []);
                    entry.page += 1;
                    entry.hasMore = Boolean(result.has_next) && entry.page <= FAVORITE_MAX_PAGES;
                });
                renderFavoritePage(currentPage);
                if (failed === results.length) {
                    state.retry = true;
                    break;
                }
                await resolveFavoriteActresses(state, active);
            }
        } finally {
            state.loading = false;
            state.hasMore = pendingFavoriteSearches(state, selection).length > 0;
            if (active()) {
                const sameView = selection === $('FavoriteActressSelect').value && currentPage === initialPage;
                renderFavoritePage(sameView ? requestedPage : currentPage);
            }
        }
    }

    async function toggleFavoriteFilter(restart = false) {
        if (favoriteActive && !restart) {
            clearFavoriteFilter();
            await fetchPage(1, currentBaseUrl);
            return;
        }
        if (isLoading || !window.pywebview?.api.get_favorite_actress_videos) return;
        refreshFavoriteActressSelect();
        if (!favoriteActresses(allVideos).size) {
            showToast('收藏中目前沒有可用的女優名稱');
            return;
        }

        ++favoriteRun;
        favoriteActive = true;
        clearRank();
        isSearchActive = false;
        isDateFiltered = false;
        currentSearchQuery = '';
        const btn = $('FavoriteFilterBtn');
        btn.setAttribute('aria-pressed', 'true');
        btn.classList.add('active');
        if (restart || favoriteCatalog?.url !== currentBaseUrl || favoriteCatalog.loading) {
            resetFavoriteCatalog(!restart);
        }
        renderFavoritePage(1);
        await loadFavoriteBatch(1);
    }

    function clearFavoriteFilter() {
        ++favoriteRun;
        favoriteActive = false;
        const button = $('FavoriteFilterBtn');
        button?.setAttribute('aria-pressed', 'false');
        button?.classList.remove('active');
    }

    function bindEvents() {
        const reloadBtn = $('LoadBtn');
        if (reloadBtn) reloadBtn.addEventListener('click', () => {
            if (favoriteActive) {
                toggleFavoriteFilter(true);
            } else if (isSearchActive) {
                doSearch(currentSearchQuery, 1);
            } else {
                fetchPage(1, listUrl());
            }
        });

        const favoriteButton = $('FavoriteFilterBtn');
        const favoriteSelect = $('FavoriteActressSelect');
        favoriteButton?.addEventListener('click', () => toggleFavoriteFilter());
        favoriteSelect?.addEventListener('focus', refreshFavoriteActressSelect);
        favoriteSelect?.addEventListener('change', () => {
            if (!favoriteActive || !favoriteCatalog) return;
            favoriteCatalog.hasMore = pendingFavoriteSearches(favoriteCatalog, favoriteSelect.value).length > 0;
            renderFavoritePage(1);
            if (!favoriteCatalog.loading && favoriteCatalog.hasMore) loadFavoriteBatch(1);
        });

        const prevBtn = $('PrevPageBtn');
        if (prevBtn) prevBtn.addEventListener('click', () => {
            if (currentPage > 1) {
                if (favoriteActive) {
                    if (!isLoading) renderFavoritePage(currentPage - 1);
                } else if (isSearchActive) {
                    doSearch(currentSearchQuery, currentPage - 1);
                } else {
                    fetchPage(currentPage - 1, listUrl());
                }
            }
        });

        const nextBtn = $('NextPageBtn');
        if (nextBtn) nextBtn.addEventListener('click', () => {
            if (favoriteActive) {
                if (currentPage < totalPages) renderFavoritePage(currentPage + 1);
                else if (favoriteCatalog.hasMore) loadFavoriteBatch(currentPage + 1);
                return;
            }
            if (currentPage < totalPages) {
                if (isSearchActive) {
                    doSearch(currentSearchQuery, currentPage + 1);
                } else {
                    fetchPage(currentPage + 1, listUrl());
                }
            }
        });

        const searchBtn = $('SearchBtn');
        if (searchBtn) searchBtn.addEventListener('click', () => {
            const q = $('SearchInput') ? $('SearchInput').value : '';
            doSearch(q);
        });

        const searchInput = $('SearchInput');
        if (searchInput) {
            searchInput.addEventListener('keydown', (e) => {
                if (e.key === 'Enter') doSearch(searchInput.value);
            });
        }

        const listingSelect = $('ListingSelect');
        if (listingSelect && mediaSite) {
            window.pywebview?.api?.get_media_listings?.(mediaSite).then((items) => {
                if (!Array.isArray(items) || !items.length) return;
                listingSelect.innerHTML = '';
                items.forEach((item) => {
                    const opt = document.createElement('option');
                    opt.value = item.url;
                    opt.textContent = item.label;
                    if (item.url === currentBaseUrl) opt.selected = true;
                    listingSelect.appendChild(opt);
                });
            }).catch(() => {});
            listingSelect.addEventListener('change', () => {
                if (!listingSelect.value) return;
                clearFavoriteFilter();
                isSearchActive = false;
                currentSearchQuery = '';
                const input = $('SearchInput');
                if (input) input.value = '';
                currentBaseUrl = listingSelect.value;
                preloadDone = false;
                preloadedData = null;
                fetchPage(1, listUrl());
            });
        }

        const confirmBtn = $('ConfirmDateBtn');
        if (confirmBtn) confirmBtn.addEventListener('click', doDateFilter);

        const clearBtn = $('ClearDateBtn');
        if (clearBtn) clearBtn.addEventListener('click', clearFilters);

        initDateFilters();
        buildRankButtons();
    }

    return {
        init:            bindEvents,
        refreshFavoriteControls() {
            refreshFavoriteActressSelect();
            if (favoriteActive && !isLoading) renderFavoritePage(currentPage);
        },
        preload:         preload,
        onHomeActivated: onTabActivated,
        doSearch:        doSearch,
        setUrl:          function(url) { clearFavoriteFilter(); clearRank(); currentBaseUrl = url; preloadDone = false; preloadedData = null; },
        reload:          function() { fetchPage(1, listUrl()); },
        reloadPage:      function(page) { fetchPage(page || 1, listUrl()); },
        getRankPeriod:   function() { return rankPeriod; },
        getCurrentPage:  function() { return currentPage; }
    };
}

// [TKTube備份] 原始 tktube URL（已停用，網站無法訪問）
//const homeManager = createOnlineTabManager('home', 'https://tktube.com/zh/', 'homeSection');
//const normalManager = createOnlineTabManager('normal', 'https://tktube.com/zh/categories/d7925a1dc9f80c4da5a47d8bf0ffb1d6/', 'normalSection');
//const uncensoredManager = createOnlineTabManager('uncensored', 'https://tktube.com/zh/categories/454545388bfe05b5b43cdc4fb9496ac6/', 'uncensoredSection');
//const fc2Manager = createOnlineTabManager('fc2', 'https://tktube.com/zh/categories/fc2/', 'fc2Section');

// ============================================================================
// View-count rankings: each site's own ranking listing for the chosen period
// ============================================================================
const RANK_PERIODS = [
    ['year', '今年', '今年發行的影片，依總觀看次數排序'],
    ['month', '本月', '本月觀看排行'],
    ['week', '本週', '本週觀看排行'],
];

function rankHint(baseUrl, period) {
    if (/huangguoai\.com/.test(baseUrl)) return '黃果沒有依期間的排行：三個按鈕都顯示站方熱播排序';
    if (/hanime1\.me/.test(baseUrl)) {
        return {year: '今年上市的影片，依觀看次數排序（Hanime1）', month: 'Hanime1 本月排行', week: 'Hanime1 本週排行'}[period];
    }
    if (/123av\.com/.test(baseUrl)) {
        return {year: '今年發行的影片，依總觀看次數排序（123AV）', month: '123AV 每月觀看排行', week: '123AV 每週觀看排行'}[period];
    }
    return '';
}

function rankingUrl(baseUrl, period) {
    let url;
    try { url = new URL(baseUrl); } catch (e) { return baseUrl; }
    const year = String(new Date().getFullYear());
    if (/123av\.com$/.test(url.hostname)) {
        ['sort', 'year', 'page'].forEach(k => url.searchParams.delete(k));
        if (period === 'year') {
            url.searchParams.set('sort', 'views');
            url.searchParams.set('year', year);
        } else {
            url.searchParams.set('sort', period);
        }
        return url.toString();
    }
    if (/hanime1\.me$/.test(url.hostname)) {
        ['sort', 'date', 'page'].forEach(k => url.searchParams.delete(k));
        if (!url.searchParams.has('query')) url.searchParams.set('query', '');
        if (period === 'year') {
            url.searchParams.set('sort', '觀看次數');
            url.searchParams.set('date', year + ' 年');
        } else {
            url.searchParams.set('sort', period === 'month' ? '本月排行' : '本週排行');
        }
        return url.toString();
    }
    if (/huangguoai\.com$/.test(url.hostname)) {
        // /ai-duanju/ -> /ai-duanju/hot/ (the site's only popularity order; no period rankings)
        const section = url.pathname.split('/').filter(Boolean)[0] || 'ai-duanju';
        return url.origin + '/' + section + '/hot/';
    }
    return baseUrl;
}

// 改用 123av.com 作為首頁及所有分類來源
const homeManager = createOnlineTabManager('home', 'https://123av.com/tw/new', 'homeSection');
const normalManager = createOnlineTabManager('normal', 'https://123av.com/tw/censored', 'normalSection');
const uncensoredManager = createOnlineTabManager('uncensored', 'https://123av.com/tw/uncensored-leaked', 'uncensoredSection');
const fc2Manager = createOnlineTabManager('fc2', 'https://123av.com/tw/uncensored', 'fc2Section');
const aniManager = createOnlineTabManager('ani', 'https://hanime1.me/search?query=&sort=%E6%9C%80%E6%96%B0%E4%B8%8A%E5%B8%82', 'aniSection', {site: 'hanime'});
const huangguoManager = createOnlineTabManager('huangguo', 'https://huangguoai.com/ai-duanju/', 'huangguoSection', {site: 'huangguo'});

// 保留向後相容的空函式（其他程式碼可能殘留呼叫）
let homeLoaded = false;
async function loadHomeContent() {
    homeManager.onHomeActivated();
}

// Sync Watch Logic
const syncPanesData = {};
let paneCount = 4;
let lastClickedPaneId = null;
let hotkeyStart = localStorage.getItem('hotkey_start') || 'z';
let hotkeyEnd = localStorage.getItem('hotkey_end') || 'x';

// Run all sync and hotkey setup on DOMContentLoaded
onDOMReady(() => {
    const savedSlots = localStorage.getItem('sync_slots') || '4';
    setSyncGridSlots(savedSlots);
    
    // Register grid selector buttons
    document.querySelectorAll('.grid-sel-btn').forEach(btn => {
        btn.addEventListener('click', () => {
            const slots = btn.getAttribute('data-slots');
            localStorage.setItem('sync_slots', slots);
            setSyncGridSlots(slots);
        });
    });
    
    // Init settings hotkeys recording UI
    initSettingsHotkeys();
});

const SYNC_MAX_PANES = 9;
let syncPaneGrewTo = 0;

// The first empty visible pane. When every visible pane is in use, the grid grows one pane at a
// time (up to 9) instead of refusing; returns null only when all 9 are in use.
function findFreeSyncPane() {
    for (let count = paneCount; count <= SYNC_MAX_PANES; count++) {
        if (count > paneCount) {
            setSyncGridSlots(String(count));
            try { localStorage.setItem('sync_slots', String(count)); } catch (e) {}
            syncPaneGrewTo = count;
        }
        for (let i = 0; i < paneCount; i++) {
            const candidate = document.getElementById(`sync-pane-${i}`);
            if (candidate && candidate.classList.contains('empty-pane')) return candidate;
        }
    }
    return null;
}

function setSyncGridSlots(slots) {
    const grid = document.getElementById('syncGrid');
    if (!grid) return;
    
    const numSlots = parseInt(slots) || 4;
    
    // Update active button state in header
    document.querySelectorAll('.grid-sel-btn').forEach(btn => {
        if (parseInt(btn.getAttribute('data-slots')) === numSlots) {
            btn.classList.add('active');
        } else {
            btn.classList.remove('active');
        }
    });
    
    // Ensure grid expands and fills full container dimensions
    grid.style.width = '100%';
    grid.style.height = '100%';
    
    // Update the columns and rows layout dynamically to preserve full quadrant sizes
    if (numSlots === 1) {
        grid.style.gridTemplateColumns = '1fr';
        grid.style.gridTemplateRows = '1fr';
    } else if (numSlots === 2) {
        grid.style.gridTemplateColumns = 'repeat(2, 1fr)';
        grid.style.gridTemplateRows = '1fr';
    } else if (numSlots === 3) {
        grid.style.gridTemplateColumns = 'repeat(3, 1fr)';
        grid.style.gridTemplateRows = '1fr';
    } else if (numSlots === 4) {
        grid.style.gridTemplateColumns = 'repeat(2, 1fr)';
        grid.style.gridTemplateRows = 'repeat(2, 1fr)';
    } else if (numSlots <= 6) {
        grid.style.gridTemplateColumns = 'repeat(3, 1fr)';
        grid.style.gridTemplateRows = 'repeat(2, 1fr)';
    } else {
        grid.style.gridTemplateColumns = 'repeat(3, 1fr)';
        grid.style.gridTemplateRows = 'repeat(3, 1fr)';
    }
    
    // Check all possible 9 slot configurations
    for (let i = 0; i < 9; i++) {
        const paneId = `sync-pane-${i}`;
        let pane = document.getElementById(paneId);
        
        if (!pane) {
            pane = document.createElement('div');
            pane.className = 'sync-pane empty-pane';
            pane.id = paneId;
            pane.innerHTML = '<span class="pane-text">等待新增影片</span>';
            
            pane.addEventListener('click', () => {
                setActivePane(paneId);
            });

            pane.addEventListener('pointerenter', () => {
                if (document.body.classList.contains('external-file-dragging')) {
                    window.nativeDropTargetPaneId = paneId;
                }
            });

            pane.addEventListener('dragenter', (e) => {
                if (!Array.from(e.dataTransfer.types || []).includes('Files')) return;
                e.preventDefault();
                window.nativeDropTargetPaneId = paneId;
                pane.classList.add('file-drop-target');
                document.body.classList.add('external-file-dragging');
            });
            
            pane.addEventListener('dragover', (e) => {
                e.preventDefault();
                if (Array.from(e.dataTransfer.types || []).includes('Files')) {
                    window.nativeDropTargetPaneId = paneId;
                    e.dataTransfer.dropEffect = 'copy';
                    pane.classList.add('file-drop-target');
                    document.body.classList.add('external-file-dragging');
                    return;
                }
                e.dataTransfer.dropEffect = 'move';
                pane.classList.add('drag-over');
            });
            pane.addEventListener('dragleave', () => {
                pane.classList.remove('drag-over');
                pane.classList.remove('file-drop-target');
            });
            pane.addEventListener('drop', (e) => {
                e.preventDefault();
                const hasFiles = Array.from(e.dataTransfer.types || []).includes('Files');
                if (hasFiles) {
                    window.nativeDropTargetPaneId = paneId;
                    pane.classList.remove('file-drop-target');
                    document.body.classList.remove('external-file-dragging');
                    return;
                }
                e.stopPropagation();
                document.body.classList.remove('sync-dragging');
                document.querySelectorAll('.sync-pane iframe').forEach(f => f.style.pointerEvents = '');
                document.querySelectorAll('.sync-pane').forEach(p => {
                    p.style.opacity = '1';
                    p.classList.remove('drag-over');
                    p.classList.remove('file-drop-target');
                });
                
                if (window.isSwappingPanes) return;
                const sourceId = e.dataTransfer.getData('text/plain');
                if (sourceId && sourceId !== paneId) {
                    window.isSwappingPanes = true;
                    try {
                        if (typeof swapPanes === 'function') {
                            swapPanes(sourceId, paneId);
                        }
                    } finally {
                        setTimeout(() => { window.isSwappingPanes = false; }, 350);
                    }
                }
            });
            
            grid.appendChild(pane);
        }
        
        if (i < numSlots) {
            pane.style.display = ''; // Show
        } else {
            pane.style.display = 'none'; // Hide instead of remove
            
            // Pause video to prevent background audio and optimize performance
            const data = syncPanesData[paneId];
            if (data && data.video) {
                try { data.video.pause(); } catch(e){}
            }
        }
    }
    
    paneCount = numSlots;
    
    // Clear active pane focus if the active pane was removed/hidden
    if (lastClickedPaneId) {
        const activeIndex = parseInt(lastClickedPaneId.replace('sync-pane-', ''));
        if (activeIndex >= numSlots) {
            lastClickedPaneId = null;
            updateActivePaneIndicator();
        }
    }
}

function initSettingsHotkeys() {
    const startInput = document.getElementById('hotkeyStartInput');
    const endInput = document.getElementById('hotkeyEndInput');
    const saveMsg = document.getElementById('hotkeySaveMsg');
    
    if (startInput && endInput) {
        startInput.value = hotkeyStart.toUpperCase();
        endInput.value = hotkeyEnd.toUpperCase();
        
        const setupHotkeyRecording = (input, isStart) => {
            input.addEventListener('click', () => {
                input.value = "請按下任意鍵...";
                input.style.borderColor = 'var(--accent)';
                
                const keyListener = (e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    
                    const pressedKey = e.key;
                    if (['Shift', 'Control', 'Alt', 'Meta'].includes(pressedKey)) return;
                    
                    const finalKey = pressedKey.toLowerCase();
                    if (isStart) {
                        hotkeyStart = finalKey;
                        localStorage.setItem('hotkey_start', finalKey);
                    } else {
                        hotkeyEnd = finalKey;
                        localStorage.setItem('hotkey_end', finalKey);
                    }
                    
                    input.value = pressedKey.toUpperCase();
                    input.style.borderColor = '';
                    
                    if (saveMsg) {
                        saveMsg.classList.remove('hidden');
                        setTimeout(() => saveMsg.classList.add('hidden'), 3000);
                    }
                    
                    updateActivePaneIndicator();
                    window.removeEventListener('keydown', keyListener, true);
                };
                
                window.addEventListener('keydown', keyListener, true);
            });
        };
        
        setupHotkeyRecording(startInput, true);
        setupHotkeyRecording(endInput, false);
    }
}

function swapPanes(id1, id2) {
    if (!id1 || !id2 || id1 === id2) return;
    const p1 = document.getElementById(id1);
    const p2 = document.getElementById(id2);
    if (!p1 || !p2) return;

    const data1 = syncPanesData[id1];
    const data2 = syncPanesData[id2];

    const info1 = (data1 && !p1.classList.contains('empty-pane')) ? { 
        url: p1.querySelector('iframe') ? p1.querySelector('iframe').src : '', 
        obj: data1.videoObj,
        seg: {segments: data1.segments, index: data1.segIndex}
    } : null;
    
    const info2 = (data2 && !p2.classList.contains('empty-pane')) ? { 
        url: p2.querySelector('iframe') ? p2.querySelector('iframe').src : '', 
        obj: data2.videoObj,
        seg: {segments: data2.segments, index: data2.segIndex}
    } : null;

    // Reset both cleanly without showing duplicate "已清空" toasts
    clearSyncPane(id1, true);
    clearSyncPane(id2, true);

    if (info2) {
        p1.classList.remove('empty-pane');
        setupPaneControls(p1, info2.url, info2.obj, null, null, info2.seg);
    }
    if (info1) {
        p2.classList.remove('empty-pane');
        setupPaneControls(p2, info1.url, info1.obj, null, null, info1.seg);
    }

    if (info1) {
        setActivePane(id2);
    } else if (info2) {
        setActivePane(id1);
    }

    showToast("🔀 已互換影片欄位");
}

function setActivePane(paneId) {
    const pane = document.getElementById(paneId);
    if (!pane || pane.classList.contains('empty-pane')) return;
    
    lastClickedPaneId = paneId;
    
    // Remove active style from all panes
    document.querySelectorAll('.sync-pane').forEach(p => {
        p.classList.remove('active-pane');
        const pill = p.querySelector('.loop-status-pill');
        if (pill) pill.classList.remove('active-pill');
    });
    
    // Add active style to this pane
    pane.classList.add('active-pane');
    const pill = pane.querySelector('.loop-status-pill');
    if (pill) pill.classList.add('active-pill');
    
    // Steal focus back to document body so parent window receives keydown immediately
    // without requiring the user to click the video iframe first
    try { document.body.focus(); } catch(e) {}
    
    updateActivePaneIndicator();
}

function updateActivePaneIndicator() {
    const indicator = document.getElementById('activePaneIndicator');
    if (indicator) {
        if (lastClickedPaneId) {
            const num = parseInt(lastClickedPaneId.replace('sync-pane-', '')) + 1;
            indicator.innerHTML = `🎯 鎖定視窗 #${num} 重播按鍵-起點(${hotkeyStart})-終點(${hotkeyEnd})`;
            indicator.style.opacity = '1';
        } else {
            indicator.innerHTML = `🎯 點選視窗可用快捷鍵控制`;
            indicator.style.opacity = '0.7';
        }
    }
}

// Global key down listener on main window (use capture phase to intercept reliably)
window.addEventListener('keydown', (e) => {
    // Ignore key triggers if user is typing in forms/inputs
    if (document.activeElement.tagName === 'INPUT' || document.activeElement.tagName === 'SELECT' || document.activeElement.tagName === 'TEXTAREA') {
        return;
    }
    
    // Check if player modal is open
    const modal = document.getElementById('playerModal');
    if (modal && !modal.classList.contains('hidden')) {
        const video = getPlayerVideoElement();
        if (video) {
            if (e.code === 'Space') {
                e.preventDefault();
                if (video.paused) video.play();
                else video.pause();
                return;
            } else if (e.code === 'ArrowLeft') {
                e.preventDefault();
                video.currentTime = Math.max(0, video.currentTime - 5);
                return;
            } else if (e.code === 'ArrowRight') {
                e.preventDefault();
                video.currentTime = Math.min(video.duration || 999999, video.currentTime + 5);
                return;
            }
        }
    }
    
    if (lastClickedPaneId) {
        handleGlobalHotkey(e.key, lastClickedPaneId);
    }
}, true);

// Forwarded keydown messages from player iframes (supports nested frames via parent traversal)
window.addEventListener('message', (e) => {
    if (e.data && e.data.type === 'keydown') {
        let sendingPaneId = null;
        
        // 1. Try matching using activeElement (fast and extremely reliable)
        if (document.activeElement && document.activeElement.tagName === 'IFRAME') {
            const pane = document.activeElement.closest('.sync-pane');
            if (pane) {
                sendingPaneId = pane.id;
            }
        }
        
        // 2. Fall back to window object checking if not identified
        if (!sendingPaneId) {
            const iframes = document.querySelectorAll('.sync-pane iframe');
            for (let iframe of iframes) {
                let win = e.source;
                let matched = false;
                try {
                    while (win && win !== window) {
                        if (iframe.contentWindow === win) {
                            matched = true;
                            break;
                        }
                        win = win.parent;
                    }
                } catch (err) {
                    // Cross-origin boundary might prevent traversal, fall back to exact match
                }
                if (matched || iframe.contentWindow === e.source) {
                    sendingPaneId = iframe.closest('.sync-pane').id;
                    break;
                }
            }
        }
        
        const targetPaneId = sendingPaneId || lastClickedPaneId;
        if (targetPaneId) {
            if (sendingPaneId && sendingPaneId !== lastClickedPaneId) {
                setActivePane(sendingPaneId);
            }
            handleGlobalHotkey(e.data.key, targetPaneId);
        }
    }
});

// Periodically check activeElement to detect focus on player iframes
setInterval(() => {
    const active = document.activeElement;
    if (active && active.tagName === 'IFRAME') {
        const pane = active.closest('.sync-pane');
        if (pane && pane.id && pane.id !== lastClickedPaneId) {
            setActivePane(pane.id);
        }
    }
}, 300);

function handleGlobalHotkey(key, paneId) {
    const k = key.toLowerCase();
    if (k === hotkeyStart.toLowerCase()) {
        // Toggle: if start already set, clear it; otherwise set it
        const data = syncPanesData[paneId];
        if (data && data.start !== null) {
            clearLoopStart(paneId);
        } else {
            setLoopStart(paneId);
        }
    } else if (k === hotkeyEnd.toLowerCase()) {
        // Toggle: if end already set, clear it; otherwise set it
        const data = syncPanesData[paneId];
        if (data && data.end !== null) {
            clearLoopEnd(paneId);
        } else {
            setLoopEnd(paneId);
        }
    }
}

function clearLoopStart(paneId) {
    const data = syncPanesData[paneId];
    if (!data) return;
    data.start = null;
    data.end = null; // clearing start also clears end (end depends on start)
    commitPaneSegment(paneId);
    showToast(`已清除片段 ${data.segIndex + 1} 的起點與終點`);
}

function clearLoopEnd(paneId) {
    const data = syncPanesData[paneId];
    if (!data) return;
    data.end = null;
    commitPaneSegment(paneId);
    showToast(`已清除片段 ${data.segIndex + 1} 的終點`);
}

// Embed URLs resolved this session, so switching back to a preset does not ask the backend again.
// Token-based player URLs are not cached (the backend only keeps a limited number of tokens).
const embedUrlCache = new Map();
async function cachedEmbedUrl(url, code) {
    const key = `${url}|${code || ''}`;
    if (embedUrlCache.has(key)) return embedUrlCache.get(key);
    const resolved = await window.pywebview.api.get_embed_url(url, code);
    if (resolved && !/[?&]token=/.test(resolved)) {
        embedUrlCache.set(key, resolved);
        if (embedUrlCache.size > 300) embedUrlCache.delete(embedUrlCache.keys().next().value);
    }
    return resolved;
}

async function addToSyncWatch(videoOrUrl, targetPaneId = null, options = {}) {
    let url = typeof videoOrUrl === 'object' ? videoOrUrl.url : videoOrUrl;
    let videoObj = typeof videoOrUrl === 'object' ? videoOrUrl : null;
    
    if (!url) {
        alert("此影片無有效連結可播放！");
        return;
    }
    
    // Fetch clean player embed URL
    let playerUrl = url;
    if (videoObj && videoObj.is_local) {
        playerUrl = videoObj.player_url || url;
    } else if(window.pywebview) {
        const code = videoObj ? videoObj.code : null;
        playerUrl = await cachedEmbedUrl(url, code);
    }
    if (options.isStale && options.isStale()) return;
    if (!(videoObj && videoObj.is_local) && playerUrl && !playerUrl.includes('muted=')) {
        playerUrl += (playerUrl.includes('?') ? '&' : '?') + 'muted=1';
    }

    let pane = targetPaneId ? document.getElementById(targetPaneId) : null;
    if (!pane || pane.style.display === 'none') pane = findFreeSyncPane();
    
    if (pane) {
        if (!pane.classList.contains('empty-pane')) clearSyncPane(pane.id, true);
        pane.classList.remove('empty-pane');
        
        // Before setupPaneControls, check if the video has saved segment memory
        let segState = readReplaySegments(null);
        const presetSegments = window.__syncPresetRestoring && videoObj &&
            (Array.isArray(videoObj.segments) || replayNumber(videoObj.segmentStart) !== null);
        if (presetSegments) {
            segState = readReplaySegments(videoObj);
        } else if (videoObj && videoObj.code) {
            const cleanTarget = videoObj.code.toLowerCase().trim();
            const favVideo = allVideos.find(v => (v.code || '').toLowerCase().trim() === cleanTarget);
            if (favVideo) segState = readReplaySegments(favVideo);
        }

        setupPaneControls(pane, playerUrl, videoObj, null, null, segState);
        if (syncPanesData[pane.id]) syncPanesData[pane.id].sourceUrl = url;
        if (!window.__syncPresetRestoring) {
            showToast(syncPaneGrewTo ? `已加入同步觀看，欄位自動增加為 ${syncPaneGrewTo} 欄` : "已加入同步觀看");
        }
        syncPaneGrewTo = 0;
    } else {
        showToast(`同步觀看已達上限 ${SYNC_MAX_PANES} 欄，請先清空一個欄位再加入`);
    }
}

function setupAdBlockerForIframe(iframe, playerUrl) {
    if (!iframe || !playerUrl) return;
    
    let ticks = 0;
    const poller = setInterval(() => {
        ticks++;
        if (ticks > 600) { // Stop polling after 90 seconds
            clearInterval(poller);
            return;
        }
        
        if (!document.contains(iframe)) {
            clearInterval(poller);
            return;
        }
        
        try {
            const iframeWin = iframe.contentWindow;
            const iframeDoc = iframe.contentDocument || (iframeWin && iframeWin.document);
            if (iframeWin && iframeDoc) {
                // 0. Prevent iframe redirection to ad pages
                try {
                    const currentUrl = iframeWin.location.href;
                    if (currentUrl && currentUrl !== 'about:blank') {
                        let isSameOrigin = false;
                        try {
                            const currentOrigin = new URL(currentUrl).origin;
                            const playerOrigin = new URL(playerUrl).origin;
                            isSameOrigin = (currentOrigin === playerOrigin);
                        } catch (e) {}
                        
                        const isTargetDomain = currentUrl.includes('123av.com') ||
                                               currentUrl.includes('javplayer.cc') ||
                                               currentUrl.includes('123av_proxy') ||
                                               currentUrl.includes('javmix.tv') ||
                                               currentUrl.includes('iplayerhls.com') ||
                                               currentUrl.includes('minochinos.com') ||
                                               currentUrl.includes('streamtape.com') ||
                                               currentUrl.includes('vidoza.net') ||
                                               currentUrl.includes('asianclub.tv') ||
                                               currentUrl.includes('surrit.store') ||
                                               currentUrl.includes('missav.ws') || 
                                               currentUrl.includes('missav.com') ||
                                               currentUrl.includes('av123_proxy') ||
                                               currentUrl.includes('javmix_proxy') ||
                                               currentUrl.includes('missav_proxy') ||
                                               currentUrl.includes('127.0.0.1');
                        
                        if (!isSameOrigin && !isTargetDomain) {
                            console.log("[AdBlock] Detected ad redirect inside iframe:", currentUrl, "resetting to:", playerUrl);
                            iframeWin.location.replace(playerUrl);
                            return;
                        }
                    }
                } catch (urlErr) {
                    // SOP fallback (parent context override)
                    try {
                        if (iframe.src !== playerUrl) {
                            console.log("[AdBlock] SOP caught redirect, resetting iframe.src to:", playerUrl);
                            iframe.src = playerUrl;
                            return;
                        }
                    } catch(e) {}
                }

                // 1. Force override window.open to block popups using Window.prototype
                if (!iframeWin.__adBlockActive) {
                    try {
                        Object.defineProperty(iframeWin.Window.prototype, 'open', {
                            value: function() {
                                console.log("[AdBlock] Blocked iframe Window.prototype.open popup!");
                                return null;
                            },
                            writable: false,
                            configurable: false
                        });
                    } catch (e) {
                        iframeWin.open = function() {
                            console.log("[AdBlock] Blocked iframe window.open popup!");
                            return null;
                        };
                    }
                    iframeWin.__adBlockActive = true;
                    iframeWin.onbeforeunload = null;
                    
                    // Intercept XMLHttpRequests to block ad URLs
                    try {
                        const _origXHRProto = iframeWin.XMLHttpRequest.prototype.open;
                        iframeWin.XMLHttpRequest.prototype.open = function(method, url) {
                            if (url && typeof url === 'string') {
                                const lowerUrl = url.toLowerCase();
                                if (lowerUrl.includes('magsrv.com') || lowerUrl.includes('vast') || lowerUrl.includes('adlib') || lowerUrl.includes('exo_pc') || lowerUrl.includes('exoclick') || lowerUrl.includes('rv16888') || lowerUrl.includes('tklivechat')) {
                                    console.log("[AdBlock] Blocked ad XHR:", url);
                                    arguments[1] = 'data:application/xml,<VAST version="3.0"></VAST>';
                                }
                            }
                            return _origXHRProto.apply(this, arguments);
                        };
                    } catch (xhrErr) {
                        console.warn("[AdBlock] Failed to override XHR prototype:", xhrErr);
                    }

                    // Block form submissions
                    iframeDoc.addEventListener('submit', (e) => {
                        console.log("[AdBlock] Blocked form submission in iframe!");
                        e.preventDefault();
                        e.stopPropagation();
                    }, true);
                }
                
                // 2. Inject CSS to hide known ad elements and transparent overlays
                if (!iframeDoc.__cssInjected) {
                    const style = iframeDoc.createElement('style');
                    style.id = '__japp_adblock_css';
                    style.textContent = `
                        [class*="popunder"], [id*="popunder"], [class*="ad-container"], [id*="ad-banner"], 
                        iframe[src*="magsrv"], iframe[src*="adlib"], iframe[src*="exoclick"],
                        .mg-native-wrap, .exoclick-ad, a[href*="magsrv.com"], a[href*="exoclick"],
                        [id*="ads"], [class*="ads-overlay"], [id*="overlay-ad"],
                        #adbd, .overdiv, #over, img[src*="player_blank"],
                        div[style*="position: fixed"][style*="z-index: 9999"],
                        div[style*="position:fixed"][style*="z-index:9999"] { 
                            display: none !important; 
                            visibility: hidden !important; 
                            pointer-events: none !important; 
                            width: 0 !important; 
                            height: 0 !important; 
                        }
                    `;
                    iframeDoc.head.appendChild(style);
                    iframeDoc.__cssInjected = true;
                }
                
                // 3. Aggressively remove transparent/overlay ad elements on every tick
                try {
                    // Auto-remove known iplayerhls and overlay click-traps
                    const knownOverlays = iframeDoc.querySelectorAll('#over, #adbd, .overdiv, img[src*="player_blank"]');
                    knownOverlays.forEach(ov => {
                        try { ov.remove(); } catch(e){}
                    });

                    const bodyW = iframeDoc.body && iframeDoc.body.clientWidth || window.innerWidth;
                    const bodyH = iframeDoc.body && iframeDoc.body.clientHeight || window.innerHeight;
                    
                    iframeDoc.querySelectorAll('a[target="_blank"], a[href*="javascript:void"], div, span').forEach(el => {
                        // Only examine elements that could be ad overlays
                        const style = iframeWin.getComputedStyle(el);
                        const zIndex = parseInt(style.zIndex) || 0;
                        const position = style.position;
                        
                        // Skip elements inside video player controls
                        if (el.closest('video, .plyr, .jw-controls, .fp-controls, .fp-ui, button')) return;
                        
                        // High z-index fixed/absolute positioned elements covering significant screen area
                        if (zIndex > 900 && (position === 'fixed' || position === 'absolute')) {
                            const rect = el.getBoundingClientRect();
                            const coverageX = rect.width / bodyW;
                            const coverageY = rect.height / bodyH;
                            
                            // Remove if it covers more than 15% of screen (likely an ad overlay)
                            if (coverageX > 0.15 && coverageY > 0.15) {
                                const tagLower = el.tagName.toLowerCase();
                                // Don't remove video elements or player containers
                                if (tagLower !== 'video' && !el.querySelector('video') &&
                                    !el.id.match(/player|video|plyr|jw-/i) &&
                                    !el.className.match(/player|video|plyr|jw-|controls/i)) {
                                    console.log("[AdBlock] Removed high-z overlay ad:", el.tagName, zIndex, rect.width+'x'+rect.height);
                                    try { el.remove(); } catch(e) {}
                                    return;
                                }
                            }
                        }
                        
                        // Remove anchor tags targeting _blank with no purpose
                        if (el.tagName === 'A' && el.getAttribute('target') === '_blank') {
                            const href = (el.href || '').toLowerCase();
                            if (href && !href.startsWith('javascript:') && !href.startsWith('#')) {
                                el.style.pointerEvents = 'none';
                                el.style.display = 'none';
                            }
                        }
                    });
                } catch (overlayErr) {
                    // Ignore errors from overlay removal
                }
                
                // 4. Block click/mousedown/mouseup events on non-controls and hyperlinks inside iframe
                if (!iframeDoc.__clickInterceptorBound) {
                    const blockAdEvents = (e) => {
                        if (!e.isTrusted) return; // Always allow programmatic clicks!
                        if (e.button === 2) return; // NEVER block right-click / context menu!
                        const target = e.target;
                        
                        // Always block clicks on anchor tags or elements with href (hyperlinks)
                        const link = target.closest('a');
                        if (link && link.href) {
                            const href = link.href.toLowerCase();
                            if (!href.startsWith('javascript:') && !href.startsWith('#')) {
                                console.log("[AdBlock] Blocked hyperlink event inside iframe:", link.href);
                                e.preventDefault();
                                e.stopPropagation();
                                return;
                            }
                        }
                        
                        // Block clicks on target="_blank"
                        if (target.closest('[target="_blank"]')) {
                            console.log("[AdBlock] Blocked target=_blank event inside iframe");
                            e.preventDefault();
                            e.stopPropagation();
                            return;
                        }
                        
                        const isControl = target.closest('.fp-controls, .fp-ui, .plyr, .plyr__controls, video, button, .loop-btn, [class*="kt-api-btn"], .kt-api-btn-start, .fp-ad-skip, .fp-skip, [class*="fp-skip"], [class*="skip-ad"], .fp-icon, .jw-controls, [class*="player-control"], .jw-display-icon-container, .jw-icon-display, .jw-preview, #vplayer, [class*="play"], svg, path');
                        if (!isControl) {
                            console.log("[AdBlock] Blocked event on non-control inside iframe:", e.type, target);
                            e.preventDefault();
                            e.stopPropagation();
                        }
                    };
                    
                    iframeDoc.addEventListener('click', blockAdEvents, true);
                    iframeDoc.addEventListener('mousedown', blockAdEvents, true);
                    iframeDoc.addEventListener('mouseup', blockAdEvents, true);
                    
                    // Attach context menu listener on iframeDoc immediately
                    const parentPane = iframe.closest('.sync-pane');
                    if (parentPane) {
                        iframeDoc.addEventListener('contextmenu', (e) => {
                            e.preventDefault();
                            const iframeRect = iframe.getBoundingClientRect();
                            const pageX = iframeRect.left + e.clientX + window.scrollX;
                            const pageY = iframeRect.top + e.clientY + window.scrollY;
                            showSyncPaneContextMenu(parentPane.id, pageX, pageY);
                        });
                    }
                    
                    iframeDoc.__clickInterceptorBound = true;
                }
                
                // 5. Automatically click "Open AD & Play" (first layer)
                let btn = iframeDoc.querySelector('button.kt-api-btn-start, .kt-api-btn-start, [class*="kt-api-btn"]');
                if (!btn) {
                    const allBtnElems = iframeDoc.querySelectorAll('button, a, div, span');
                    for (let el of allBtnElems) {
                        if ((el.innerText || '').toLowerCase().includes('open ad')) {
                            btn = el;
                            break;
                        }
                    }
                }
                if (btn && (btn.offsetParent !== null || btn.offsetWidth > 0) && !iframeDoc.__openAdClicked) {
                    console.log("[AdBlock] Clicking Open AD button programmatically...");
                    try { 
                        btn.click(); 
                        iframeDoc.__openAdClicked = true;
                    } catch(e){}
                }
                
                // 6. Automatically click "Skip AD" (second layer)
                let skipBtn = iframeDoc.querySelector('.fp-ad-skip, .fp-skip, [class*="fp-skip"], [class*="skip-ad"], .skip-ad-btn');
                if (!skipBtn) {
                    // Also search for "skip" text in visible, small elements
                    const allElems = iframeDoc.querySelectorAll('*');
                    for (let el of allElems) {
                        if (el.children.length < 4 && (el.innerText || '').toLowerCase().includes('skip ad') && (el.offsetParent !== null || el.offsetWidth > 0)) {
                            skipBtn = el;
                            break;
                        }
                    }
                }
                if (skipBtn && (skipBtn.offsetParent !== null || skipBtn.offsetWidth > 0)) {
                    console.log("[AdBlock] Clicking Skip AD button programmatically...");
                    try { skipBtn.click(); } catch(e){}
                }
                
                // 7. Detect and auto-click any "close" / "x" button on ad popups/modals
                if (ticks % 3 === 0) { // Only every 3 ticks to reduce CPU
                    const closeBtnCandidates = iframeDoc.querySelectorAll(
                        '[aria-label*="close" i], [title*="close" i], [class*="close"], [id*="close"], ' +
                        '[class*="dismiss"], [class*="exit"], [class*="modal-close"], ' +
                        'button[class*="close"], .popup-close, .ad-close, .overlay-close'
                    );
                    closeBtnCandidates.forEach(el => {
                        // Only click if it's visible and not part of the main player
                        if ((el.offsetParent !== null || el.offsetWidth > 0) &&
                            !el.closest('video, .plyr, .jw-wrapper') &&
                            !el.closest('#video-player, #player-wrap')) {
                            console.log("[AdBlock] Auto-clicking ad close button:", el.className || el.id || el.tagName);
                            try { el.click(); } catch(e) {}
                        }
                    });
                }
            }
        } catch (e) {
            // SOP errors (should be bypassed by --disable-web-security)
        }
    }, 150);
}


function setupPaneControls(pane, playerUrl, videoObj = null, start = null, end = null, segState = null) {
    if (!segState) {
        segState = readReplaySegments({segmentStart: start, segmentEnd: end});
    }
    const segments = segState.segments.map(item => item ? {...item} : null);
    const segIndex = segState.index;
    start = segments[segIndex] ? segments[segIndex].start : null;
    end = segments[segIndex] ? segments[segIndex].end : null;
    const paneId = pane.id;
    
    // Reset any previous data/timer
    if (syncPanesData[paneId]) {
        if (syncPanesData[paneId].monitor) clearInterval(syncPanesData[paneId].monitor);
    }
    
    syncPanesData[paneId] = {
        video: null,
        start: start,
        end: end,
        segments: segments,
        segIndex: segIndex,
        iframe: null,
        monitor: null,
        videoObj: videoObj,
        videoCode: getVideoCode(videoObj, playerUrl),
        playbackState: 'loading',
        playbackWatchdog: null
    };

    const displayTime = (start !== null && end !== null) 
        ? `${formatTime(start)} → ${formatTime(end)}`
        : (start !== null ? `${formatTime(start)} → ...` : "未設定");
        
    const startBtnText = start !== null ? formatTime(start) : "起點";
    const startBtnClass = start !== null ? "loop-btn btn-set-a active-a" : "loop-btn btn-set-a";
    
    const endBtnText = end !== null ? formatTime(end) : "終點";
    const endBtnClass = end !== null ? "loop-btn btn-set-b active-b" : "loop-btn btn-set-b";

    pane.innerHTML = `
        <iframe src="${playerUrl}" scrolling="no" class="" frameborder="0" allowfullscreen></iframe>
        <div class="sync-pane-drag-handle" draggable="true" title="按住拖曳可互換影片欄位">
            <span class="drag-grip">⋮⋮</span>
        </div>
        <div class="sync-loop-overlay">
            <div class="loop-status-pill" draggable="true">
                <div class="loop-btn-group">
                    <span class="loop-slot-group" title="三段重播片段，點數字切換">
                        ${[0, 1, 2].map(i => `<button class="loop-slot${i === segIndex ? ' active' : ''}${replaySegmentComplete(segments[i]) ? ' has' : ''}" data-slot="${i}" onclick="selectLoopSlot('${paneId}', ${i}); event.stopPropagation();" title="${replaySlotTitle(segments[i], i + 1)}">${i + 1}</button>`).join('')}
                    </span>
                    <button class="${startBtnClass}" onclick="setLoopStart('${paneId}'); event.stopPropagation();" title="將當前時間設為起點">${startBtnText}</button>
                    <button class="${endBtnClass}" onclick="setLoopEnd('${paneId}'); event.stopPropagation();" title="將當前時間設為終點">${endBtnText}</button>
                    <button class="loop-btn btn-reset" onclick="resetLoop('${paneId}'); event.stopPropagation();" title="清除目前選取的片段" style="display: inline-flex;">🔄</button>
                    <button class="loop-btn btn-clear" onclick="clearSyncPane('${paneId}'); event.stopPropagation();" title="清空此播放欄位" style="background: rgba(239, 68, 68, 0.2); border-color: rgba(239, 68, 68, 0.3); color: #f87171;">❌</button>
                </div>
                <span class="loop-time-display">${displayTime}</span>
                <span class="sync-code-badge" data-state="loading">${syncPanesData[paneId].videoCode}</span>
            </div>
        </div>
    `;
    
    // Add overlay click listener to capture active focus pane
    const overlay = pane.querySelector('.sync-loop-overlay');
    if (overlay) {
        overlay.addEventListener('click', (e) => {
            e.stopPropagation();
            setActivePane(paneId);
        });
        
        // Context menu listener on overlay
        overlay.addEventListener('contextmenu', (e) => {
            e.preventDefault();
            showSyncPaneContextMenu(paneId, e.pageX, e.pageY);
        });
    }

    const attachDragHandle = (el) => {
        if (!el) return;
        el.setAttribute('draggable', 'true');
        el.addEventListener('dragstart', (e) => {
            e.stopPropagation();
            e.dataTransfer.setData('text/plain', paneId);
            e.dataTransfer.effectAllowed = 'move';
            document.body.classList.add('sync-dragging');
            document.querySelectorAll('.sync-pane iframe').forEach(f => f.style.pointerEvents = 'none');
            pane.style.opacity = '0.5';
        });
        el.addEventListener('dragend', () => {
            document.body.classList.remove('sync-dragging');
            document.querySelectorAll('.sync-pane iframe').forEach(f => f.style.pointerEvents = '');
            document.querySelectorAll('.sync-pane').forEach(p => {
                p.style.opacity = '1';
                p.classList.remove('drag-over');
            });
        });
    };

    attachDragHandle(pane.querySelector('.sync-pane-drag-handle'));
    attachDragHandle(pane.querySelector('.loop-status-pill'));

    // 拖曳換位把手：載入後短暫顯示 3 秒，之後由 hover 控制
    const dragHandleEl = pane.querySelector('.sync-pane-drag-handle');
    if (dragHandleEl) {
        dragHandleEl.classList.add('drag-handle-visible');
        setTimeout(() => {
            dragHandleEl.classList.remove('drag-handle-visible');
        }, 3000);
    }

    // Context menu listener directly on pane slot
    pane.oncontextmenu = (e) => {
        e.preventDefault();
        showSyncPaneContextMenu(paneId, e.pageX, e.pageY);
    };
    
    // Focus this slot automatically when a video is loaded into it
    setActivePane(paneId);

    // Start tracking the video inside this pane recursively
    trackPaneVideo(paneId);
}

function findVideo(win) {
    try {
        const doc = win.document;
        if (!doc) return null;
        const video = doc.querySelector('video');
        if (video) return video;
        
        const iframes = doc.querySelectorAll('iframe');
        for (let i = 0; i < iframes.length; i++) {
            const res = findVideo(iframes[i].contentWindow);
            if (res) return res;
        }
    } catch (e) {
        // Ignore SOP errors
    }
    return null;
}

function findActiveVideo(paneId) {
    const pane = document.getElementById(paneId);
    if (!pane) return null;
    const iframe = pane.querySelector('iframe');
    if (!iframe || !iframe.contentWindow) return null;
    return findVideo(iframe.contentWindow);
}

function isVideoAttached(video) {
    if (!video) return false;
    try {
        return video.isConnected || (video.ownerDocument && video.ownerDocument.body && video.ownerDocument.body.contains(video));
    } catch (e) {
        return false;
    }
}

function ensureActiveVideo(paneId) {
    const data = syncPanesData[paneId];
    if (!data) return null;
    if (!data.video || !isVideoAttached(data.video)) {
        const v = findActiveVideo(paneId);
        if (v) data.video = v;
    }
    return data.video;
}

function trackPaneVideo(paneId) {
    const pane = document.getElementById(paneId);
    if (!pane || pane.classList.contains('empty-pane')) return;
    
    const iframe = pane.querySelector('iframe');
    if (!iframe) return;
    if (syncPanesData[paneId]) syncPanesData[paneId].iframe = iframe;
    
    // Start the ad blocker on this iframe
    setupAdBlockerForIframe(iframe, iframe.src);
    
    const poller = setInterval(() => {
        const currentPane = document.getElementById(paneId);
        if (!currentPane || currentPane.classList.contains('empty-pane')) {
            clearInterval(poller);
            return;
        }
        
        try {
            const video = findVideo(iframe.contentWindow);
            if (video) {
                clearInterval(poller);
                // Default muted for sync watch
                let userHasUnmuted = false;
                try {
                    video.muted = true;
                    video.defaultMuted = true;
                    video.addEventListener('volumechange', () => {
                        if (!video.muted) {
                            userHasUnmuted = true;
                        }
                    });
                    const keepMutedOnStartup = () => {
                        if (!userHasUnmuted) {
                            try { video.muted = true; } catch(e) {}
                        }
                    };
                    video.addEventListener('loadedmetadata', keepMutedOnStartup, { once: true });
                    video.addEventListener('play', keepMutedOnStartup, { once: true });
                    video.addEventListener('canplay', keepMutedOnStartup, { once: true });
                } catch(e) {}

                // Only pause if autoplaying with audio at start (avoid fighting user clicks)
                try { 
                    if (!video.paused && video.currentTime < 2 && !video.muted) {
                        video.pause(); 
                    }
                } catch(e){}
                
                const paneData = syncPanesData[paneId];
                if (paneData) {
                    paneData.video = video;
                    paneData.iframe = iframe;
                    const setState = (state, detail) => {
                        setPanePlaybackState(paneId, state, detail);
                        if (paneData.playbackWatchdog) clearTimeout(paneData.playbackWatchdog);
                        if (state === 'waiting' || state === 'stalled') {
                            paneData.playbackWatchdog = setTimeout(() => {
                                if (syncPanesData[paneId] === paneData && paneData.playbackState === state) {
                                    const message = `${paneData.videoCode} 播放逾時，播放器持續等待串流資料；可右鍵重新載入或重新加入。`;
                                    setPanePlaybackState(paneId, 'error', message);
                                    showToast(message);
                                    if (window.pywebview && window.pywebview.api.debug_log) window.pywebview.api.debug_log(message);
                                }
                            }, 15000);
                        }
                    };
                    video.addEventListener('loadstart', () => setState('loading', '正在載入'));
                    video.addEventListener('loadedmetadata', () => setState('ready', '已取得影片資訊'));
                    video.addEventListener('canplay', () => setState('ready', '影片可播放'));
                    video.addEventListener('playing', () => setState('playing', '播放中'));
                    video.addEventListener('waiting', () => setState('waiting', '等待串流資料'));
                    video.addEventListener('stalled', () => setState('stalled', '串流下載停滯'));
                    video.addEventListener('error', () => {
                        const mediaError = video.error;
                        const detail = mediaError ? `媒體錯誤 ${mediaError.code}${mediaError.message ? `：${mediaError.message}` : ''}` : '媒體播放錯誤';
                        setState('error', detail);
                        if (window.pywebview && window.pywebview.api.debug_log) window.pywebview.api.debug_log(`${paneData.videoCode}: ${detail}`);
                    });
                    
                    // Seek to stored start time if present
                    if (paneData.start !== null) {
                        const setTime = () => {
                            try {
                                video.currentTime = paneData.start;
                            } catch(e) {}
                        };
                        if (video.readyState >= 1) {
                            setTime();
                        } else {
                            video.addEventListener('loadedmetadata', setTime, { once: true });
                        }
                    }
                }
                
                const pill = currentPane.querySelector('.loop-status-pill');
                if (pill) {
                    pill.style.borderColor = 'rgba(74, 222, 128, 0.5)';
                    pill.style.boxShadow = '0 4px 15px rgba(74, 222, 128, 0.2)';
                }
                
                // Bind click and key listeners INSIDE cross-origin iframe once video mounts!
                const iframeDoc = iframe.contentDocument || iframe.contentWindow.document;
                if (iframeDoc) {
                    iframeDoc.addEventListener('click', () => {
                        setActivePane(paneId);
                    });
                    iframeDoc.addEventListener('keydown', (e) => {
                        handleGlobalHotkey(e.key, paneId);
                    });
                    
                    // Context menu listener inside iframe doc
                    iframeDoc.addEventListener('contextmenu', (e) => {
                        e.preventDefault();
                        const iframeRect = iframe.getBoundingClientRect();
                        const pageX = iframeRect.left + e.clientX + window.scrollX;
                        const pageY = iframeRect.top + e.clientY + window.scrollY;
                        showSyncPaneContextMenu(paneId, pageX, pageY);
                    });
                }
                
                startLoopMonitor(paneId);
            }
        } catch (e) {
            // keep checking
        }
    }, 500);
    setTimeout(() => {
        const data = syncPanesData[paneId];
        if (data && data.iframe === iframe && !data.video) {
            clearInterval(poller);
            setPanePlaybackState(paneId, 'error', 'WebView 20 秒內未偵測到 video 元素');
            if (window.pywebview && window.pywebview.api.debug_log) window.pywebview.api.debug_log(`${data.videoCode}: no video element after 20s, src=${iframe.src}`);
        }
    }, 20000);
}

// Replay segments: each video keeps up to REPLAY_SLOT_COUNT segments plus the selected one.
// Stored as segments: [{start, end} | null, ...] and segmentIndex; segmentStart/segmentEnd mirror
// the selected segment so older versions and older saved data keep working.
const REPLAY_SLOT_COUNT = 3;

function replayNumber(value) {
    if (value === null || value === undefined || value === '') return null;
    const number = Number(value);
    return Number.isFinite(number) && number >= 0 ? number : null;
}

function readReplaySegments(source) {
    const segments = [];
    for (let i = 0; i < REPLAY_SLOT_COUNT; i++) {
        const item = source && Array.isArray(source.segments) ? source.segments[i] : null;
        const start = item ? replayNumber(item.start) : null;
        segments.push(start === null ? null : {start, end: replayNumber(item.end)});
    }
    if (!segments.some(Boolean) && source) {
        const start = replayNumber(source.segmentStart);
        if (start !== null) segments[0] = {start, end: replayNumber(source.segmentEnd)};
    }
    let index = parseInt(source && source.segmentIndex, 10);
    if (!(index >= 0 && index < REPLAY_SLOT_COUNT)) index = 0;
    return {segments, index};
}

function writeReplaySegments(target, segments, index) {
    if (!target) return;
    target.segments = segments.map(item => item ? {start: item.start, end: item.end} : null);
    target.segmentIndex = index;
    const current = segments[index];
    target.segmentStart = current ? current.start : null;
    target.segmentEnd = current ? current.end : null;
}

function replaySegmentComplete(item) {
    return Boolean(item) && item.end !== null && item.end > item.start;
}

// Chained replay: clicking slot N plays N, then every later saved slot in order (empty ones skipped),
// then back to N. The selected slot stays the one the user edits; playIdx is the one playing now.
function replayChain(segments, selected) {
    if (!replaySegmentComplete(segments[selected])) return [];
    const chain = [selected];
    for (let i = selected + 1; i < segments.length; i++) {
        if (replaySegmentComplete(segments[i])) chain.push(i);
    }
    return chain;
}

// One monitor tick. state keeps playIdx and lastJump between ticks. Returns true when playIdx changed.
function stepReplayChain(state, segments, selected, video) {
    const chain = replayChain(segments, selected);
    if (!chain.length) {
        const changed = state.playIdx !== null && state.playIdx !== undefined;
        state.playIdx = null;
        return changed;
    }
    let changed = false;
    if (!chain.includes(state.playIdx)) {
        state.playIdx = chain[0];
        changed = true;
    }
    if (!video || video.seeking || (video.readyState < 2 && !video.ended)) return changed;
    // Give a seek issued by the previous jump time to land before judging the position again.
    if (Date.now() - (state.lastJump || 0) < 700) return changed;
    const now = video.currentTime;
    const current = segments[state.playIdx];
    const inside = item => now >= item.start && now < item.end;
    if (!inside(current)) {
        // The user dragged into another segment of the chain: follow it instead of jumping away.
        const other = chain.find(i => i !== state.playIdx && inside(segments[i]));
        if (other !== undefined) {
            state.playIdx = other;
            return true;
        }
    }
    if (video.ended || now >= current.end - 0.05) {
        const next = chain[(chain.indexOf(state.playIdx) + 1) % chain.length];
        if (next !== state.playIdx) changed = true;
        state.playIdx = next;
        state.lastJump = Date.now();
        video.currentTime = segments[next].start;
        if (video.paused || video.ended) video.play().catch(() => {});
    }
    return changed;
}

function paintReplayPlaying(buttons, playIdx) {
    buttons.forEach(button => {
        const playing = playIdx !== null && playIdx !== undefined && Number(button.dataset.slot) === playIdx;
        button.classList.toggle('playing', playing);
    });
}

function replaySlotTitle(item, number) {
    if (!item) return `片段 ${number}：未設定`;
    return `片段 ${number}：${formatTime(item.start)} → ${item.end === null ? '...' : formatTime(item.end)}`;
}

function formatTime(secs) {
    if (isNaN(secs)) return "00:00";
    const h = Math.floor(secs / 3600);
    const m = Math.floor((secs % 3600) / 60);
    const s = Math.floor(secs % 60);
    
    const mm = m < 10 ? '0' + m : m;
    const ss = s < 10 ? '0' + s : s;
    
    if (h > 0) {
        const hh = h < 10 ? '0' + h : h;
        return `${hh}:${mm}:${ss}`;
    }
    return `${mm}:${ss}`;
}

function setLoopStart(paneId) {
    const data = syncPanesData[paneId];
    if (!data) return;
    
    const video = ensureActiveVideo(paneId);
    if (!video) {
        showToast("⚠️ 請先播放影片後再設定！");
        return;
    }
    
    data.start = video.currentTime;
    data.end = null;
    commitPaneSegment(paneId);
    showToast(`片段 ${data.segIndex + 1} 起點：${formatTime(data.start)}`);
}

function setLoopEnd(paneId) {
    const data = syncPanesData[paneId];
    if (!data) return;
    
    const video = ensureActiveVideo(paneId);
    if (!video) {
        showToast("⚠️ 請先播放影片後再設定！");
        return;
    }
    
    const current = video.currentTime;
    
    // 若起點尚未設定或當前時間小於等於起點：先設定終點時起點預設為 0
    if (data.start === null || current <= data.start) {
        data.start = 0;
    }
    
    data.end = current;
    commitPaneSegment(paneId);

    // 當下就是終點了，設定後立刻回到起點播放
    data.playIdx = data.segIndex;
    data.lastJump = Date.now();
    video.currentTime = data.start;

    showToast(`片段 ${data.segIndex + 1} 開始重播：${formatTime(data.start)} → ${formatTime(data.end)}`);
}

function resetLoop(paneId) {
    const data = syncPanesData[paneId];
    if (!data) return;
    data.start = null;
    data.end = null;
    commitPaneSegment(paneId);
    showToast(`已清除片段 ${data.segIndex + 1}`);
}

// Store the pane's current start/end into its selected slot, repaint and remember it.
function commitPaneSegment(paneId) {
    const data = syncPanesData[paneId];
    if (!data) return;
    data.segments[data.segIndex] = data.start === null ? null : {start: data.start, end: data.end};
    paintPaneLoop(paneId);
    saveVideoSegmentMemory(paneId);
}

function paintPaneLoop(paneId) {
    const data = syncPanesData[paneId];
    const pane = document.getElementById(paneId);
    if (!data || !pane) return;
    const btnA = pane.querySelector('.btn-set-a');
    const btnB = pane.querySelector('.btn-set-b');
    const display = pane.querySelector('.loop-time-display');
    if (btnA) {
        btnA.classList.toggle('active-a', data.start !== null);
        btnA.textContent = data.start !== null ? formatTime(data.start) : '起點';
    }
    if (btnB) {
        btnB.classList.toggle('active-b', data.end !== null);
        btnB.textContent = data.end !== null ? formatTime(data.end) : '終點';
        btnB.disabled = false;
    }
    if (display) {
        display.textContent = data.start === null
            ? '未設定'
            : `${formatTime(data.start)} → ${data.end === null ? '...' : formatTime(data.end)}`;
    }
    pane.querySelectorAll('.loop-slot').forEach(button => {
        const index = Number(button.dataset.slot);
        const item = data.segments[index];
        button.classList.toggle('active', index === data.segIndex);
        button.classList.toggle('has', replaySegmentComplete(item));
        button.title = replaySlotTitle(item, index + 1) + '（點一下從此片段開始接續重播）';
    });
    if (!replayChain(data.segments, data.segIndex).includes(data.playIdx)) data.playIdx = null;
    paintReplayPlaying(pane.querySelectorAll('.loop-slot'), data.playIdx);
}

function selectLoopSlot(paneId, index) {
    const data = syncPanesData[paneId];
    if (!data || index < 0 || index >= REPLAY_SLOT_COUNT) return;
    data.segIndex = index;
    const item = data.segments[index];
    data.start = item ? item.start : null;
    data.end = item ? item.end : null;
    data.playIdx = replaySegmentComplete(item) ? index : null;
    data.lastJump = Date.now();
    paintPaneLoop(paneId);
    saveVideoSegmentMemory(paneId);
    if (replaySegmentComplete(item)) {
        const video = ensureActiveVideo(paneId);
        if (video) {
            video.currentTime = item.start;
            video.play().catch(() => {});
        }
        showToast(replayChainToast(data.segments, index));
    } else {
        showToast(`切換到片段 ${index + 1}（未設定，按起點／終點設定）`);
    }
}

function replayChainToast(segments, index) {
    const chain = replayChain(segments, index);
    if (chain.length > 1) return `接續重播：片段 ${chain.map(i => i + 1).join(' → ')} → ${index + 1}`;
    const item = segments[index];
    return `重播片段 ${index + 1}：${formatTime(item.start)} → ${formatTime(item.end)}`;
}

function saveVideoSegmentMemory(paneId) {
    const data = syncPanesData[paneId];
    if (!data || !data.videoObj) return;
    
    const code = data.videoObj.code;
    if (!code) return;
    
    const cleanTarget = code.toLowerCase().trim();
    const favVideo = allVideos.find(v => (v.code || '').toLowerCase().trim() === cleanTarget);
    
    if (favVideo) {
        writeReplaySegments(favVideo, data.segments, data.segIndex);
                
        if (window.pywebview) {
            window.pywebview.api.save_videos(allVideos).catch(e => console.error(e));
        }
    }
}

function clearSyncPane(paneId, silent = false) {
    const pane = document.getElementById(paneId);
    if (!pane) return;
    
    const data = syncPanesData[paneId];
    if (data) {
        if (data.monitor) clearInterval(data.monitor);
        syncPanesData[paneId] = null;
    }
    
    pane.classList.add('empty-pane');
    pane.innerHTML = '<span class="pane-text">等待新增影片</span>';
    
    if (lastClickedPaneId === paneId) {
        lastClickedPaneId = null;
        updateActivePaneIndicator();
    }
    
    if (!silent) {
        showToast("🗑️ 已清空播放欄位");
    }
}

function startLoopMonitor(paneId) {
    if (syncPanesData[paneId].monitor) {
        clearInterval(syncPanesData[paneId].monitor);
    }
    
    syncPanesData[paneId].monitor = setInterval(() => {
        const data = syncPanesData[paneId];
        if (!data || !document.getElementById(paneId) || document.getElementById(paneId).classList.contains('empty-pane')) {
            if (data && data.monitor) clearInterval(data.monitor);
            return;
        }
        
        const video = ensureActiveVideo(paneId);
        if (stepReplayChain(data, data.segments, data.segIndex, video)) {
            const pane = document.getElementById(paneId);
            if (pane) paintReplayPlaying(pane.querySelectorAll('.loop-slot'), data.playIdx);
        }
    }, 250);
}

// Context Menu Logic
document.addEventListener('click', (e) => {
    const contextMenu = document.getElementById('customContextMenu');
    if (contextMenu) {
        contextMenu.classList.add('hidden');
    }
    const syncMenu = document.getElementById('syncPaneContextMenu');
    if (syncMenu) {
        syncMenu.classList.add('hidden');
    }
});

let currentSyncPaneContextMenuId = null;

function showSyncPaneContextMenu(paneId, pageX, pageY) {
    const pane = document.getElementById(paneId);
    if (!pane || pane.classList.contains('empty-pane')) return;
    
    currentSyncPaneContextMenuId = paneId;
    
    const syncMenu = document.getElementById('syncPaneContextMenu');
    if (!syncMenu) return;
    
    const data = syncPanesData[paneId];
    const videoObj = data ? data.videoObj : null;
    const removeFavBtn = document.getElementById('menuSyncRemoveFav');
    const addFavBtn = document.getElementById('menuSyncAddFav');
    const addToCatItem = document.getElementById('menuSyncAddToCategory');
    const searchActressBtn = document.getElementById('menuSyncSearchActress');
    
    const inFav = videoObj && isVideoInFavorites(videoObj.code);
    
    if (removeFavBtn) removeFavBtn.style.display = inFav ? 'block' : 'none';
    if (addFavBtn) addFavBtn.style.display = (videoObj && !inFav) ? 'block' : 'none';
    
    if (searchActressBtn) {
        if (videoObj && videoObj.actress && videoObj.actress !== '未知' && videoObj.actress !== '未知女優' && videoObj.actress !== 'None' && videoObj.actress !== 'undefined' && videoObj.actress.trim() !== '') {
            searchActressBtn.style.display = 'block';
        } else {
            searchActressBtn.style.display = 'none';
        }
    }
    
    if (addToCatItem) {
        addToCatItem.style.display = (typeof customCategories !== 'undefined' && customCategories.length > 0) ? 'flex' : 'none';
    }
    
    if (typeof refreshCategorySubmenus === 'function') refreshCategorySubmenus();
    
    placeContextMenu(syncMenu, pageX, pageY);
}

function isVideoInFavorites(code) {
    if (!code) return false;
    const cleanTarget = code.toLowerCase().trim();
    return allVideos.some(v => (v.code || '').toLowerCase().trim() === cleanTarget);
}

function forceSearchActressOnHome(actressName) {
    const cleanName = (actressName || '').replace(/\*\*/g, '').trim();
    if (!cleanName || cleanName === '未知' || cleanName === '未知女優' || cleanName === 'None' || cleanName === 'undefined' || cleanName === '') {
        if (typeof showToast === 'function') showToast('⚠️ 此影片暫無女優資訊');
        else alert('⚠️ 此影片暫無女優資訊');
        return;
    }

    const homeTab = document.querySelector('.nav-item[data-target="homeSection"]');
    if (homeTab) homeTab.click();

    const input = document.getElementById('homeSearchInput');
    if (input) input.value = cleanName;
    if (typeof homeManager !== 'undefined' && homeManager) {
        homeManager.doSearch(cleanName);
    }
}

onDOMReady(() => {
    const menuDownload = document.getElementById('menuDownloadVideo');
    if (menuDownload) {
        menuDownload.addEventListener('click', () => {
            const video = currentContextMenuVideo;
            document.getElementById('customContextMenu')?.classList.add('hidden');
            if (video) queueVideoDownload(video);
        });
    }

    const openDownloadFolder = document.getElementById('openDownloadFolderBtn');
    if (openDownloadFolder) {
        openDownloadFolder.addEventListener('click', async () => {
            const result = await window.pywebview.api.open_download_folder();
            if (!result.success) showToast(result.error || '無法開啟下載資料夾');
        });
    }

    const menuSubtitle = document.getElementById('menuGenerateSubtitle');
    if (menuSubtitle) {
        menuSubtitle.addEventListener('click', async () => {
            const video = currentContextMenuVideo;
            document.getElementById('customContextMenu')?.classList.add('hidden');
            if (!video || !window.pywebview?.api?.generate_subtitle) return;
            const result = await window.pywebview.api.generate_subtitle(video.code || video.raw || '');
            showToast(result && result.success ? '已排入 AI 字幕生成' : '只有收藏中的影片可以生成字幕');
            refreshSubtitleStatus();
        });
    }

    const openFavoritesTxt = document.getElementById('openFavoritesTxtBtn');
    if (openFavoritesTxt) {
        openFavoritesTxt.addEventListener('click', async () => {
            const result = await window.pywebview.api.open_favorites_txt();
            if (!result.success) showToast(result.error || '無法開啟 Favorites.txt');
        });
    }

    refreshDownloadJobs();
    setInterval(refreshDownloadJobs, 1500);

    const menuSyncWatch = document.getElementById('menuSyncWatch');
    if (menuSyncWatch) {
        menuSyncWatch.addEventListener('click', () => {
            if(currentContextMenuVideo) {
                addToSyncWatch(currentContextMenuVideo);
            }
        });
    }

    const menuSearchActress = document.getElementById('menuSearchActress');
    if (menuSearchActress) {
        menuSearchActress.addEventListener('click', () => {
            if (currentContextMenuVideo) {
                const actressName = (currentContextMenuVideo.actress || '').replace(/\*\*/g, '').trim();
                forceSearchActressOnHome(actressName);
            }
        });
    }

    const menuSyncSearchActress = document.getElementById('menuSyncSearchActress');
    if (menuSyncSearchActress) {
        menuSyncSearchActress.addEventListener('click', () => {
            if (currentSyncPaneContextMenuId && syncPanesData[currentSyncPaneContextMenuId]) {
                const videoObj = syncPanesData[currentSyncPaneContextMenuId].videoObj;
                if (videoObj) {
                    const actressName = (videoObj.actress || '').replace(/\*\*/g, '').trim();
                    forceSearchActressOnHome(actressName);
                }
            }
        });
    }

    const menuRemoveFav = document.getElementById('menuRemoveFav');
    if (menuRemoveFav) {
        menuRemoveFav.addEventListener('click', async () => {
            if(currentContextMenuVideo && currentContextMenuSource === 'fav') {
                const code = currentContextMenuVideo.code;
                if(confirm(`確定要將 [${code.toUpperCase()}] 從收藏中移除嗎？`)) {
                    const cleanTarget = (code || '').toLowerCase().trim();
                    allVideos = allVideos.filter(v => (v.code || '').toLowerCase().trim() !== cleanTarget);
                    renderVideos(allVideos);
                    updateStats(allVideos);
                    if(window.pywebview) {
                        await window.pywebview.api.save_videos(allVideos);
                    }
                }
            }
        });
    }

    const menuPlayMissavNormal = document.getElementById('menuPlayMissavNormal');
    if (menuPlayMissavNormal) {
        menuPlayMissavNormal.addEventListener('click', () => {
            if(currentContextMenuVideo) {
                const code = currentContextMenuVideo.code.toLowerCase().trim();
                openPlayer(`https://missav.ws/${code}`);
            }
        });
    }

    const menuPlayMissavLeaked = document.getElementById('menuPlayMissavLeaked');
    if (menuPlayMissavLeaked) {
        menuPlayMissavLeaked.addEventListener('click', () => {
            if(currentContextMenuVideo) {
                const code = currentContextMenuVideo.code.toLowerCase().trim();
                openPlayer(`https://missav.ws/${code}-uncensored-leak`);
            }
        });
    }

    const menuPlayJavguru = document.getElementById('menuPlayJavguru');
    if (menuPlayJavguru) {
        menuPlayJavguru.addEventListener('click', () => {
            if(currentContextMenuVideo) {
                const code = currentContextMenuVideo.code.toLowerCase().trim();
                openPlayer(`https://jav.guru/category/decensored/${code}/`);
            }
        });
    }

    const menuSyncAddFav = document.getElementById('menuSyncAddFav');
    if (menuSyncAddFav) {
        menuSyncAddFav.addEventListener('click', async () => {
            const paneId = currentSyncPaneContextMenuId;
            if (!paneId) return;
            const data = syncPanesData[paneId];
            const videoObj = data ? data.videoObj : null;
            if (!videoObj || !videoObj.code) {
                showToast('無法取得影片資訊');
                return;
            }
            const cleanTarget = (videoObj.code || '').toLowerCase().trim();
            if (allVideos.find(v => (v.code || '').toLowerCase().trim() === cleanTarget)) {
                showToast('已在收藏清單中');
                return;
            }
            const today = new Date().toISOString().slice(0, 10);
            const videoData = {
                raw: videoObj.code,
                clean: videoObj.code.toLowerCase(),
                code: videoObj.code,
                url: videoObj.url || '',
                source_urls: videoObj.source_urls || [],
                title: videoObj.title || '',
                img: videoObj.img || videoObj.cover || '',
                preview: videoObj.preview || '',
                found: true,
                type: videoObj.type || '正常版',
                actress: videoObj.actress || '未知',
                japanese_title: videoObj.japanese_title || videoObj.title || '',
                upload_date: videoObj.upload_date || '',
                relative_time: `加入日期: ${today}`,
                favorited_at: today
            };
            allVideos.unshift(videoData);
            if (window.pywebview) await window.pywebview.api.save_videos(allVideos);
            renderVideos(allVideos);
            updateStats(allVideos);
            showToast(`已將 [${videoData.code}] 加入收藏`);
            
            if (window.pywebview && window.pywebview.api && window.pywebview.api.get_metadata) {
                window.pywebview.api.get_metadata(videoData.code).then(meta => {
                    if (meta && (meta.date || meta.actress)) {
                        let changed = false;
                        if (meta.date && !videoData.upload_date) {
                            videoData.upload_date = meta.date;
                            changed = true;
                        }
                        if (meta.actress && meta.actress !== '未知' && (!videoData.actress || videoData.actress === '未知')) {
                            videoData.actress = meta.actress;
                            changed = true;
                        }
                        if (meta.japanese_title && !videoData.japanese_title) {
                            videoData.japanese_title = meta.japanese_title;
                            changed = true;
                        }
                        if (changed) {
                            window.pywebview.api.save_videos(allVideos);
                            renderVideos(allVideos);
                        }
                    }
                }).catch(() => {});
            }
        });
    }

    const menuSyncRemoveFav = document.getElementById('menuSyncRemoveFav');
    if (menuSyncRemoveFav) {
        menuSyncRemoveFav.addEventListener('click', async () => {
            const paneId = currentSyncPaneContextMenuId;
            if (paneId) {
                const data = syncPanesData[paneId];
                const videoObj = data ? data.videoObj : null;
                if (videoObj) {
                    const code = videoObj.code;
                    if (confirm(`確定要將 [${code.toUpperCase()}] 從收藏中移除嗎？`)) {
                        const cleanTarget = (code || '').toLowerCase().trim();
                        allVideos = allVideos.filter(v => (v.code || '').toLowerCase().trim() !== cleanTarget);
                        renderVideos(allVideos);
                        updateStats(allVideos);
                        if (window.pywebview) {
                            await window.pywebview.api.save_videos(allVideos);
                        }
                        showToast(`已從收藏移除 [${code.toUpperCase()}]`);
                    }
                }
            }
        });
    }

    const menuSyncReload = document.getElementById('menuSyncReload');
    if (menuSyncReload) {
        menuSyncReload.addEventListener('click', () => {
            const paneId = currentSyncPaneContextMenuId;
            if (paneId) {
                const pane = document.getElementById(paneId);
                const iframe = pane ? pane.querySelector('iframe') : null;
                if (iframe) {
                    const origSrc = iframe.src;
                    iframe.src = 'about:blank';
                    setTimeout(() => {
                        iframe.src = origSrc;
                    }, 50);
                    
                    const data = syncPanesData[paneId];
                    if (data) {
                        data.video = null;
                        if (data.monitor) clearInterval(data.monitor);
                    }
                    trackPaneVideo(paneId);
                    
                    showToast("🔄 影片已重新載入");
                }
            }
        });
    }

    const menuSyncCancel = document.getElementById('menuSyncCancel');
    if (menuSyncCancel) {
        menuSyncCancel.addEventListener('click', (e) => {
            e.stopPropagation();
            const syncMenu = document.getElementById('syncPaneContextMenu');
            if (syncMenu) {
                syncMenu.classList.add('hidden');
            }
        });
    }
});

// Add menu item for adding to favorites from home
onDOMReady(() => {
    const menu = document.getElementById('customContextMenu');
    const addFavItem = document.createElement('div');
    addFavItem.className = 'menu-item';
    addFavItem.id = 'menuAddFav';
    addFavItem.textContent = '❤️ 新增至收藏';
    addFavItem.style.display = 'none';
    
    addFavItem.addEventListener('click', async () => {
        if (currentContextMenuSource === 'home' && currentContextMenuVideo) {
            const cleanTarget = (currentContextMenuVideo.code || '').toLowerCase().trim();
            // Case-insensitive duplicate check
            if(!allVideos.find(v => (v.code || '').toLowerCase().trim() === cleanTarget)) {
                // Ensure correct structure
                const today = new Date().toISOString().slice(0, 10);
                const videoData = {
                    raw: currentContextMenuVideo.code,
                    clean: currentContextMenuVideo.code.toLowerCase(),
                    code: currentContextMenuVideo.code,
                    url: currentContextMenuVideo.url,
                    source_urls: currentContextMenuVideo.source_urls || [],
                    title: currentContextMenuVideo.title || '',
                    img: currentContextMenuVideo.cover,
                    preview: currentContextMenuVideo.preview,
                    found: true,
                    type: currentContextMenuVideo.type,
                    actress: currentContextMenuVideo.actress,
                    japanese_title: currentContextMenuVideo.japanese_title || "",
                    upload_date: currentContextMenuVideo.upload_date || "",
                    relative_time: `加入日期: ${today}`,
                    favorited_at: today
                };
                allVideos.unshift(videoData);
                await window.pywebview.api.save_videos(allVideos);
                renderVideos(allVideos);
                updateStats(allVideos);
                showToast(`已成功將 [${videoData.code}] 加入收藏`);
                
                if (window.pywebview && window.pywebview.api && window.pywebview.api.get_metadata) {
                    window.pywebview.api.get_metadata(videoData.code).then(meta => {
                        if (meta && (meta.date || meta.actress)) {
                            let changed = false;
                            if (meta.date && !videoData.upload_date) {
                                videoData.upload_date = meta.date;
                                changed = true;
                            }
                            if (meta.actress && meta.actress !== '未知' && (!videoData.actress || videoData.actress === '未知')) {
                                videoData.actress = meta.actress;
                                changed = true;
                            }
                            if (meta.japanese_title && !videoData.japanese_title) {
                                videoData.japanese_title = meta.japanese_title;
                                changed = true;
                            }
                            if (changed) {
                                window.pywebview.api.save_videos(allVideos);
                                renderVideos(allVideos);
                            }
                        }
                    }).catch(() => {});
                }
            } else {
                showToast("已在收藏清單中");
            }
        }
    });
    
    menu.insertBefore(addFavItem, document.getElementById('menuRemoveFav'));
});

function initializeApp() {
    loadAutoPreviewSetting();
    initDownloadSettings();
    initSubtitleSettings();
    console.log("JApp: Initializing app data and prefetching home content...");
    loadData();
    
    const checkAndInit = () => {
        // 啟動後立即載入首頁並背景預載其他線上影音分頁
        if (!homeLoaded) {
            homeLoaded = true;
            homeManager.onHomeActivated();
            setTimeout(() => {
                console.log("JApp: Background preloading remaining sections...");
                normalManager.preload();
                uncensoredManager.preload();
                fc2Manager.preload();
            }, 300);
        }
    };
    
    checkAndInit();
}

if (window.pywebview && window.pywebview.api) {
    console.log("JApp: window.pywebview already exists, checking DOM readiness...");
    onDOMReady(initializeApp);
} else {
    console.log("JApp: window.pywebview not ready, waiting for pywebviewready event...");
    window.watchedHistory = [];
window.addEventListener('pywebviewready', () => {
    if (window.pywebview && window.pywebview.api && window.pywebview.api.get_watched_history) {
        window.pywebview.api.get_watched_history().then(res => {
            window.watchedHistory = res || [];
        });
    }
        onDOMReady(initializeApp);
    });
}

async function loadData() {
    try {
        const data = await window.pywebview.api.get_videos();
        // One-time migration: backfill favorited_at for existing items that don't have it
        let needsSave = false;
        data.forEach(v => {
            if (!v.favorited_at) {
                // Try to extract from relative_time first
                const rt = v.relative_time || '';
                const rtMatch = rt.match(/(\d{4})-(\d{2})-(\d{2})/);
                if (rtMatch) {
                    v.favorited_at = `${rtMatch[1]}-${rtMatch[2]}-${rtMatch[3]}`;
                } else if (v.upload_date) {
                    const udMatch = v.upload_date.match(/(\d{4})[-\/](\d{1,2})[-\/](\d{1,2})/);
                    if (udMatch) {
                        v.favorited_at = `${udMatch[1]}-${String(udMatch[2]).padStart(2,'0')}-${String(udMatch[3]).padStart(2,'0')}`;
                    }
                }
                if (v.favorited_at) needsSave = true;
            }
        });
        allVideos = data;
        if (needsSave && window.pywebview) {
            window.pywebview.api.save_videos(allVideos).catch(e => console.error('favorited_at migration save error:', e));
        }
        updateStats(data);
        renderVideos(data);
    } catch (e) {
        document.querySelector('.loading').innerText = "資料載入失敗: " + e;
    }
}

function updateStats(videos) {
    document.getElementById('totalCount').innerText = videos.length;
    const linked = videos.filter(v => v.found).length;
    document.getElementById('linkCount').innerText = linked;
}

function getTypeClass(type) {
    if (type === '無碼破解版') return 'type-uncensored';
    if (type === '正常版') return 'type-normal';
    return 'type-none';
}

function getPreviewUrl(v) {
    if (v.preview) return v.preview;
    return "";
}

function populateFilters() {
    const actressSelect = document.getElementById('actressFilter');
    const typeSelect = document.getElementById('typeFilter');
    if (!actressSelect || !typeSelect) return;

    [homeManager, normalManager, uncensoredManager, fc2Manager].forEach(manager => manager.refreshFavoriteControls());
    const selectedActress = actressSelect.value;
    const selectedType = typeSelect.value;

    const actresses = new Set();
    const types = new Set();

    allVideos.forEach(v => {
        if (v.actress) {
            const clean = v.actress.replace(/\*\*/g, '');
            clean.split(/[,，\+]/).forEach(a => {
                const name = a.trim();
                if (name && name !== '未知女優' && name !== '未知' && name !== '新加入') {
                    actresses.add(name);
                }
            });
        }
        if (v.type && v.type !== '無') {
            types.add(v.type.trim());
        }
    });

    actressSelect.innerHTML = '<option value="">👤 所有女優</option>';
    Array.from(actresses).sort().forEach(a => {
        const opt = document.createElement('option');
        opt.value = a;
        opt.textContent = a;
        if (a === selectedActress) opt.selected = true;
        actressSelect.appendChild(opt);
    });

    typeSelect.innerHTML = '<option value="">🏷️ 所有類型</option>';
    Array.from(types).sort().forEach(t => {
        const opt = document.createElement('option');
        opt.value = t;
        opt.textContent = t;
        if (t === selectedType) opt.selected = true;
        typeSelect.appendChild(opt);
    });
}

function filterAndRenderVideos() {
    const term = document.getElementById('searchInput').value.toLowerCase();
    const actressVal = document.getElementById('actressFilter').value;
    const typeVal = document.getElementById('typeFilter').value;

    const filtered = allVideos.filter(v => {
        const codeMatch = v.code && v.code.toLowerCase().includes(term);
        const actressMatch = v.actress && v.actress.toLowerCase().includes(term);
        const titleMatch = [v.title, v.japanese_title].some(title => (title || '').toLowerCase().includes(term));
        const matchesSearch = codeMatch || actressMatch || titleMatch;

        let matchesActress = true;
        if (actressVal) {
            matchesActress = v.actress && v.actress.replace(/\*\*/g, '').includes(actressVal);
        }

        let matchesType = true;
        if (typeVal) {
            matchesType = v.type === typeVal;
        }

        return matchesSearch && matchesActress && matchesType;
    });

    renderVideos(filtered, false);
}

function extractActressFromTitle(title) {
    if (!title) return null;
    const match1 = title.match(/(?:——|—|-)\s*([A-Za-z\u4e00-\u9fa5\u3040-\u309f\u30a0-\u30ff\u3100-\u312f\u3005]+)$/);
    if (match1) return match1[1].trim();
    const match2 = title.match(/[（\(]([A-Za-z\u4e00-\u9fa5\u3040-\u309f\u30a0-\u30ff\u3005]+)(?:[，,\s][^）\)]*)?[）\)]$/);
    if (match2) return match2[1].trim();
    const match3 = title.match(/\s+(?:\d+)\s+([A-Za-z\u4e00-\u9fa5\u3040-\u309f\u30a0-\u30ff\u3005]+)$/);
    if (match3) return match3[1].trim();
    return null;
}

function createVideoCardElement(v, source = 'fav') {
    const card = document.createElement('div');
    card.className = 'video-card';
    card.videoData = v; // Store reference to object for metadata updates

    // 確保物件屬性安全
    const cleanCode = (v.code || '').trim().toUpperCase();
    card.id = 'video-card-' + cleanCode;
    
    let cleanActress = (v.actress || '').replace(/\*\*/g, '').trim();
    const actressPending = v.actress_verified === false;
    if (!actressPending && (!cleanActress || cleanActress === '未知' || cleanActress === '未知女優' || cleanActress === 'None')) {
        const extracted = extractActressFromTitle(v.japanese_title || v.title);
        if (extracted) {
            cleanActress = extracted;
            v.actress = extracted;
        }
    }
    const displayTitle = v.title || '';
    const displayType = v.type || '正常版';

    // Add Context Menu Event
    card.addEventListener('contextmenu', (e) => {
        e.preventDefault();
        currentContextMenuVideo = v;
        currentContextMenuSource = source;
        const menu = document.getElementById('customContextMenu');
        updateSubtitleMenuItem(v);
        
        const removeBtn = document.getElementById('menuRemoveFav');
        const addFavBtn = document.getElementById('menuAddFav');
        const addToCatItem = document.getElementById('menuAddToCategory');
        if (source === 'home') {
            if(removeBtn) removeBtn.style.display = 'none';
            if(addFavBtn) addFavBtn.style.display = 'block';
            if(addToCatItem) addToCatItem.style.display = 'none';
        } else {
            if(removeBtn) removeBtn.style.display = 'block';
            if(addFavBtn) addFavBtn.style.display = 'none';
            if(addToCatItem) addToCatItem.style.display = (typeof customCategories !== 'undefined' && customCategories.length > 0) ? 'flex' : 'none';
        }

        // Show/hide and update Search Actress button in context menu
        const searchActressBtn = document.getElementById('menuSearchActress');
        if (searchActressBtn) {
            searchActressBtn.style.display = 'block';
            let currentActress = (v.actress || '').replace(/\*\*/g, '').trim();
            if (!currentActress || currentActress === '未知' || currentActress === '未知女優' || currentActress === 'None' || currentActress === 'undefined' || currentActress === '') {
                const extracted = extractActressFromTitle(v.japanese_title || v.title);
                if (extracted) {
                    currentActress = extracted;
                    v.actress = extracted;
                }
            }
            if (currentActress && currentActress !== '未知' && currentActress !== '未知女優' && currentActress !== 'None' && currentActress !== 'undefined' && currentActress !== '') {
                searchActressBtn.textContent = `🔍 搜尋女優: ${currentActress}`;
                searchActressBtn.classList.remove('disabled-menu-item');
            } else {
                searchActressBtn.textContent = `🔍 搜尋女優 (未知)`;
                searchActressBtn.classList.add('disabled-menu-item');
            }
        }

        if (typeof refreshCategorySubmenus === 'function') refreshCategorySubmenus();

        placeContextMenu(menu, e.pageX, e.pageY);
    });

    // Hover Copy for Favorites
    if (source === 'fav') {
        let lastCopied = "";
        card.addEventListener('mouseenter', async () => {
            const textToCopy = `${cleanCode} ${cleanActress}`;
            if (textToCopy !== lastCopied) {
                try {
                    if (window.pywebview && window.pywebview.api.copy_to_clipboard) {
                        const success = await window.pywebview.api.copy_to_clipboard(textToCopy);
                        if (success) {
                            lastCopied = textToCopy;
                            const codeEl = card.querySelector('.card-code');
                            const originalColor = codeEl.style.color;
                            codeEl.style.color = '#4ade80';
                            setTimeout(() => { codeEl.style.color = originalColor || ''; }, 500);
                        }
                    } else {
                        await navigator.clipboard.writeText(textToCopy);
                        lastCopied = textToCopy;
                        const codeEl = card.querySelector('.card-code');
                        const originalColor = codeEl.style.color;
                        codeEl.style.color = '#4ade80';
                        setTimeout(() => { codeEl.style.color = originalColor || ''; }, 500);
                    }
                } catch(err) {
                    console.error("Copy failed", err);
                }
            }
        });
    }

    const imgSrc = source === 'home' ? v.cover : v.img;
    const isFound = source === 'home' ? true : v.found;
    const url = v.url || '';
    const previewUrl = getPreviewUrl(v);
    const hasReplayClip = source === 'fav' && readReplaySegments(v).segments.some(replaySegmentComplete);

    const imgHtml = imgSrc 
        ? `<img src="${imgSrc}" class="card-img" alt="Cover" loading="lazy">` 
        : `<div class="no-img">無預覽圖</div>`;

    const isVideoPreview = previewUrl && (previewUrl.toLowerCase().includes('.mp4') || previewUrl.toLowerCase().includes('.webm') || previewUrl.toLowerCase().includes('/get_file/') || previewUrl.toLowerCase().includes('tktube') || previewUrl.toLowerCase().includes('123av') || previewUrl.toLowerCase().includes('javmix') || !previewUrl.toLowerCase().endsWith('.png'));

    const previewHtml = isVideoPreview 
        ? `<video class="preview-video" muted loop playsinline preload="none"></video>`
        : '';

    
    // Build upload date string (YYYY/MM/DD)
    function formatDateSlash(raw) {
        if (!raw) return '';
        raw = raw.trim();
        if (/^\d{8}$/.test(raw)) {
            return `${raw.slice(0,4)}/${raw.slice(4,6)}/${raw.slice(6,8)}`;
        }
        const m = raw.match(/(\d{4})[-\/年:](\d{1,2})[-\/月:](\d{1,2})/);
        if (m) return `${m[1]}/${String(m[2]).padStart(2,'0')}/${String(m[3]).padStart(2,'0')}`;
        return '';
    }

    // Upload date (right side)
    const rawUpload = v.upload_date ? v.upload_date.trim() : (v.relative_time ? (v.relative_time.match(/(\d{4}-\d{2}-\d{2})/) || [])[1] || '' : '');
    const uploadDateStr = formatDateSlash(rawUpload);

    // Release date from MetadataCache (left side)
    const releaseDateRaw = getReleaseDate(v);
    const releaseDateStr = releaseDateRaw !== '0000-00-00' ? releaseDateRaw.replace(/-/g, '/') : '';

    let dateHtml = '';
    if (releaseDateStr || uploadDateStr) {
        let dateParts = [];
        if (releaseDateStr) dateParts.push(`<span style="color:#7dd3fc">配信${releaseDateStr}</span>`);
        if (uploadDateStr) dateParts.push(`<span>${uploadDateStr}</span>`);
        dateHtml = `<div class="card-date" title="配信日期 / 上傳日期">${dateParts.join('<span class="card-date-sep">·</span>')}</div>`;
    }
    
    const noPerformerSite = /^(HANIME-|HUANGGUO)/.test(cleanCode);
    const finalActress = noPerformerSite ? ''
        : actressPending ? '查詢中…'
        : (cleanActress && cleanActress !== '新加入' && cleanActress !== '未知' && cleanActress !== '未知女優')
            ? cleanActress
            : '未知女優';

    const fullTitle = v.japanese_title || v.title || '';
    const playAttr = isFound ? ` onclick="openPlayer('${url}', '${cleanCode}')"` : '';
    card.innerHTML = `
        <div class="card-img-wrapper${isFound ? ' is-playable' : ''}"${playAttr}>
            ${imgHtml}
            ${previewHtml}
            ${hasReplayClip ? '<span class="replay-clip-badge" title="此收藏已設定重播片段">重播片段</span>' : ''}
            <span class="card-type card-type-badge ${getTypeClass(displayType)}">${displayType}</span>
            ${v.views ? `<span class="card-views" title="站方顯示的總觀看次數">觀看 ${String(v.views).replace(/[<>&"]/g, '')}</span>` : ''}
            ${isFound ? '' : '<button class="card-link card-play disabled" title="無連結">無連結</button>'}
        </div>
        <div class="card-content">
            <div class="card-header">
                <div class="card-code">${cleanCode}</div>
                <div class="card-actress${actressPending ? ' actress-pending' : ''}">${finalActress.replace(/\*\*/g, '')}</div>
            </div>
            ${fullTitle ? `<div class="card-jp-title" title="${fullTitle.replace(/"/g, '&quot;')}">${fullTitle}</div>` : ''}
            ${dateHtml}
        </div>
    `;
    // Preview Hover Seek / Scrubbing Logic
    if (isVideoPreview) {
        const wrapper = card.querySelector('.card-img-wrapper');
        const video = card.querySelector('.preview-video');
        let isLoaded = false;
        let isLoading = false;

        video.addEventListener('playing', () => {
            video.classList.add('is-playing');
            wrapper.classList.add('has-preview-playing');
        });

        video.addEventListener('error', () => {
            video.classList.remove('is-playing');
            wrapper.classList.remove('has-preview-playing');
        });

        const startPreview = () => {
            if (!isLoaded && !isLoading) {
                isLoading = true;
                video.src = previewUrl;
                video.preload = "auto";
                video.load();
                isLoaded = true;
                isLoading = false;
            }
            video.play().then(() => {
                video.classList.add('is-playing');
                wrapper.classList.add('has-preview-playing');
            }).catch(e => {
                video.classList.remove('is-playing');
                wrapper.classList.remove('has-preview-playing');
            });
        };
        const stopPreview = (rewind) => {
            video.pause();
            video.classList.remove('is-playing');
            wrapper.classList.remove('has-preview-playing');
            if (isLoaded && rewind) {
                video.currentTime = 0;
            }
        };
        wrapper._previewStart = startPreview;
        wrapper._previewStop = stopPreview;
        wrapper.classList.add('has-preview');
        observeAutoPreview(wrapper);

        wrapper.addEventListener('mouseenter', startPreview);

        wrapper.addEventListener('mouseleave', () => {
            // With auto preview on, visible cards keep playing after the pointer leaves.
            if (autoPreviewEnabled && wrapper._previewVisible) return;
            stopPreview(true);
        });

        wrapper.addEventListener('mousemove', (e) => {
            if (isLoaded && video.duration) {
                const rect = wrapper.getBoundingClientRect();
                const x = e.clientX - rect.left;
                const percent = x / rect.width;
                video.currentTime = Math.min(Math.max(0, percent * video.duration), video.duration - 0.1);
            }
        });
    }

    if (source !== 'fav' && window.watchedHistory && window.watchedHistory.includes(cleanCode)) {
        card.classList.add('watched-card');
    }
    return card;
}

function renderSectionVideos(videos, gridId) {
    const grid = document.getElementById(gridId);
    if (!grid) return;
    grid.innerHTML = '';
    if (videos.length === 0) {
        grid.innerHTML = '<div style="grid-column: 1/-1; text-align: center; padding: 2rem; color: #94a3b8; font-size: 0.9rem;">無收藏影片</div>';
        return;
    }
    videos.forEach(v => {
        grid.appendChild(createVideoCardElement(v, 'fav'));
    });
}

let currentSortOrder = 'favorited_desc';

// Extract the actual favorited date from favorited_at field first, then fallback to relative_time.
function getFavoritedAt(v) {
    if (!v) return '0000-00-00';
    // Priority 1: dedicated favorited_at field (most reliable)
    if (v.favorited_at) {
        const m = v.favorited_at.match(/(\d{4})-(\d{2})-(\d{2})/);
        if (m) return `${m[1]}-${m[2]}-${m[3]}`;
    }
    // Priority 2: extract date from relative_time
    const rt = v.relative_time || '';
    if (rt) {
        const m = rt.match(/(\d{4})-(\d{2})-(\d{2})/);
        if (m) return `${m[1]}-${m[2]}-${m[3]}`;
    }
    // Fallback: use upload_date as last resort
    if (v.upload_date) {
        const m = v.upload_date.match(/(\d{4})[-\/](\d{1,2})[-\/](\d{1,2})/);
        if (m) return `${m[1]}-${String(m[2]).padStart(2, '0')}-${String(m[3]).padStart(2, '0')}`;
    }
    return '0000-00-00';
}

// Extract the release/distribution date (upload_date = av-wiki distribution start date)
function getReleaseDate(v) {
    if (!v) return '0000-00-00';
    if (v.upload_date) {
        const m = v.upload_date.match(/(\d{4})[-\/年](\d{1,2})[-\/月](\d{1,2})/);
        if (m) return `${m[1]}-${String(m[2]).padStart(2, '0')}-${String(m[3]).padStart(2, '0')}`;
    }
    return '0000-00-00';
}

function sortVideos(videos) {
    if (!videos || !Array.isArray(videos)) return [];
    const list = [...videos];
    list.sort((a, b) => {
        if (currentSortOrder === 'favorited_desc') {
            const dateA = getFavoritedAt(a);
            const dateB = getFavoritedAt(b);
            if (dateA !== dateB) return dateB.localeCompare(dateA);
            return (b.code || '').localeCompare(a.code || '');
        } else if (currentSortOrder === 'favorited_asc') {
            const dateA = getFavoritedAt(a);
            const dateB = getFavoritedAt(b);
            if (dateA !== dateB) return dateA.localeCompare(dateB);
            return (a.code || '').localeCompare(b.code || '');
        } else if (currentSortOrder === 'release_desc') {
            const dateA = getReleaseDate(a);
            const dateB = getReleaseDate(b);
            if (dateA !== dateB) return dateB.localeCompare(dateA);
            return (b.code || '').localeCompare(a.code || '');
        } else if (currentSortOrder === 'release_asc') {
            const dateA = getReleaseDate(a);
            const dateB = getReleaseDate(b);
            if (dateA !== dateB) return dateA.localeCompare(dateB);
            return (a.code || '').localeCompare(b.code || '');
        } else if (currentSortOrder === 'actress_asc') {
            const actA = (a.actress || '').replace(/\*\*/g, '').trim();
            const actB = (b.actress || '').replace(/\*\*/g, '').trim();
            const isUnknownA = !actA || actA === '未知' || actA === '未知女優';
            const isUnknownB = !actB || actB === '未知' || actB === '未知女優';
            if (isUnknownA && !isUnknownB) return 1;
            if (!isUnknownA && isUnknownB) return -1;
            const cmp = actA.localeCompare(actB, 'zh-Hant');
            if (cmp !== 0) return cmp;
            return (a.code || '').localeCompare(b.code || '');
        } else if (currentSortOrder === 'actress_desc') {
            const actA = (a.actress || '').replace(/\*\*/g, '').trim();
            const actB = (b.actress || '').replace(/\*\*/g, '').trim();
            const isUnknownA = !actA || actA === '未知' || actA === '未知女優';
            const isUnknownB = !actB || actB === '未知' || actB === '未知女優';
            if (isUnknownA && !isUnknownB) return 1;
            if (!isUnknownA && isUnknownB) return -1;
            const cmp = actB.localeCompare(actA, 'zh-Hant');
            if (cmp !== 0) return cmp;
            return (a.code || '').localeCompare(b.code || '');
        }
        return 0;
    });
    return list;
}

function renderVideos(videos, shouldPopulateFilters = true) {
    const grid = document.getElementById('videoGrid');
    if (grid) {
        grid.innerHTML = '';
        const sorted = sortVideos(videos);
        if (sorted.length === 0) {
            grid.innerHTML = '<div style="grid-column: 1/-1; text-align: center; padding: 2rem;">找不到符合的影片</div>';
        } else {
            sorted.forEach(v => {
                grid.appendChild(createVideoCardElement(v, 'fav'));
            });
        }
    }

    if (shouldPopulateFilters) {
        populateFilters();
    }
    
    // Dynamically trigger background metadata scraping for rendered cards if actress is unknown
    if (videos && videos.length > 0) {
        triggerAsyncMetadataFetch(videos);
    }
}

// Bind search and filter events
onDOMReady(() => {
    const searchInput = document.getElementById('searchInput');
    const actressFilter = document.getElementById('actressFilter');
    const typeFilter = document.getElementById('typeFilter');
    const sortOrderSelect = document.getElementById('sortOrderSelect');
    const btnSortActress = document.getElementById('btnSortActress');

    if (searchInput) searchInput.addEventListener('input', filterAndRenderVideos);
    if (actressFilter) actressFilter.addEventListener('change', filterAndRenderVideos);
    if (typeFilter) typeFilter.addEventListener('change', filterAndRenderVideos);

    if (sortOrderSelect) {
        sortOrderSelect.value = currentSortOrder;
        sortOrderSelect.addEventListener('change', (e) => {
            currentSortOrder = e.target.value;
            filterAndRenderVideos();
        });
    }

    if (btnSortActress) {
        btnSortActress.addEventListener('click', () => {
            if (currentSortOrder === 'actress_asc') {
                currentSortOrder = 'actress_desc';
            } else {
                currentSortOrder = 'actress_asc';
            }
            if (sortOrderSelect) {
                sortOrderSelect.value = currentSortOrder;
            }
            filterAndRenderVideos();
        });
    }

    const btnUpgradeUncensored = document.getElementById('btnUpgradeUncensored');
    if (btnUpgradeUncensored) {
        btnUpgradeUncensored.addEventListener('click', async () => {
            if (!window.pywebview || !window.pywebview.api.upgrade_uncensored_favorites) return;
            const originalText = btnUpgradeUncensored.innerHTML;
            btnUpgradeUncensored.disabled = true;
            btnUpgradeUncensored.innerHTML = '🔄 偵測中...';
            try {
                await window.pywebview.api.upgrade_uncensored_favorites();
                if (typeof loadData === 'function') {
                    await loadData();
                }
            } catch (err) {
                console.error('Upgrade uncensored error:', err);
            } finally {
                btnUpgradeUncensored.disabled = false;
                btnUpgradeUncensored.innerHTML = originalText;
            }
        });
    }

    // Setup home URL settings input and save button
    const homeUrlInput = document.getElementById('homeUrlInput');
    const saveHomeUrlBtn = document.getElementById('saveHomeUrlBtn');
    const saveMsg = document.getElementById('saveMsg');
    
    if (homeUrlInput && saveHomeUrlBtn) {
        const savedUrl = localStorage.getItem('custom_home_url');
        if (savedUrl) {
            homeUrlInput.value = savedUrl;
        }
        
        saveHomeUrlBtn.addEventListener('click', () => {
            const url = homeUrlInput.value.trim();
            if (url) {
                localStorage.setItem('custom_home_url', url);
                if (saveMsg) {
                    saveMsg.classList.remove('hidden');
                    setTimeout(() => saveMsg.classList.add('hidden'), 2000);
                }
                showToast("首頁網址儲存成功");
            }
        });
    }

    // 線上分頁管理器事件初始化
    homeManager.init();
    normalManager.init();
    uncensoredManager.init();
    fc2Manager.init();
    aniManager.init();
    huangguoManager.init();
});

// Background Async Polling
let metadataPollTimer = null;
let pendingMetadataCodes = new Set();

async function triggerAsyncMetadataFetch(videos) {
    if (!window.pywebview || !window.pywebview.api) return;
    
    let newCodes = [];
    videos.forEach(v => {
        if (/^(HANIME-|HUANGGUO)/i.test(v.code || '')) return;
        if (v.code && (v.actress_verified === false || !v.actress || v.actress === '未知' || v.actress === '未知女優' || v.actress === 'None' || v.actress === '')) {
            newCodes.push(v.code.trim().toUpperCase());
            pendingMetadataCodes.add(v.code.trim().toUpperCase());
        }
    });
    
    if (newCodes.length > 0) {
        // First: immediately query existing cache to render any already-known data
        try {
            const cachedResults = await window.pywebview.api.get_cached_metadata(newCodes);
            if (cachedResults) {
                applyMetadataToCards(cachedResults, newCodes);
            }
        } catch(e) {}
        
        // Then: trigger background fetch for remaining unknowns
        newCodes.forEach(code => {
            window.pywebview.api.request_actress_async(code).catch(e => console.error(e));
        });
        
        if (!metadataPollTimer) {
            metadataPollTimer = setInterval(pollMetadata, 1500);
        }
    }
}

function applyMetadataToCards(results, codesToPoll) {
    let dbChanged = false;
    for (const code of codesToPoll) {
        const codeLower = code.toLowerCase();
        const codeUpper = code.toUpperCase();
        const metadata = results[codeLower] || results[codeUpper] || results[code];
        if (!metadata) continue;
        pendingMetadataCodes.delete(codeUpper);  // present in cache = lookup finished

        const act = metadata.actress;
        const jpTitle = metadata.japanese_title;
        const card = document.getElementById('video-card-' + codeUpper);

        if (card && card.videoData && card.videoData.actress_verified === false) {
            // Lookup finished: the verified answer wins over the listing hint, even when unknown.
            const verified = act && act !== '未知' && act !== '' ? act.replace(/\*\*/g, '') : '';
            card.videoData.actress = verified || '未知';
            card.videoData.actress_verified = true;
            const actressElem = card.querySelector('.card-actress');
            if (actressElem) {
                actressElem.classList.remove('actress-pending');
                actressElem.textContent = verified || '未知女優';
            }
            pendingMetadataCodes.delete(codeUpper);
        }

        if (card) {
            if (card.videoData) {
                if (act && act !== '未知' && card.videoData.actress !== act) {
                    card.videoData.actress = act;
                    dbChanged = true;
                }
                if (jpTitle && card.videoData.japanese_title !== jpTitle) {
                    card.videoData.japanese_title = jpTitle;
                    dbChanged = true;
                }
            }
            
            if (act && act !== '未知' && act !== '') {
                const actressElem = card.querySelector('.card-actress');
                if (actressElem && actressElem.textContent !== act) {
                    actressElem.textContent = act.replace(/\*\*/g, '');
                    actressElem.style.color = '#38bdf8';
                    actressElem.style.fontWeight = '600';
                }
                pendingMetadataCodes.delete(codeUpper);
            }
            
            if (jpTitle) {
                const jpTitleElem = card.querySelector('.card-jp-title');
                if (jpTitleElem && jpTitleElem.textContent !== jpTitle) {
                    jpTitleElem.textContent = jpTitle;
                    jpTitleElem.title = jpTitle;
                }
            }
        }
    }
    if (dbChanged && window.pywebview && allVideos) {
        window.pywebview.api.save_videos(allVideos).catch(e => console.error(e));
    }
}

async function pollMetadata() {
    if (!window.pywebview || pendingMetadataCodes.size === 0) {
        clearInterval(metadataPollTimer);
        metadataPollTimer = null;
        return;
    }
    
    try {
        const codesToPoll = Array.from(pendingMetadataCodes);
        const results = await window.pywebview.api.get_cached_metadata(codesToPoll);
        if (results) {
            applyMetadataToCards(results, codesToPoll);
        }
    } catch(e) {
        console.error("pollMetadata error:", e);
    }
}

// Modal Player Logic
function getPlayerVideoElement() {
    const iframe = document.getElementById('videoPlayer');
    if (!iframe) return null;
    try {
        const doc = iframe.contentDocument || iframe.contentWindow.document;
        if (doc) {
            return doc.querySelector('video');
        }
    } catch (e) {
        console.error("[Player] Failed to access iframe DOM:", e);
    }
    return null;
}

const modalLoopState = { start: null, end: null, timer: null, segments: [null, null, null], index: 0, videoCode: '', playIdx: null, lastJump: 0 };

function modalFavorite() {
    const target = (modalLoopState.videoCode || '').toLowerCase().trim();
    return target ? allVideos.find(v => (v.code || '').toLowerCase().trim() === target) : null;
}

function commitModalSegment() {
    modalLoopState.segments[modalLoopState.index] = modalLoopState.start === null
        ? null : {start: modalLoopState.start, end: modalLoopState.end};
    const favorite = modalFavorite();
    if (favorite) {
        writeReplaySegments(favorite, modalLoopState.segments, modalLoopState.index);
        if (window.pywebview) window.pywebview.api.save_videos(allVideos).catch(e => console.error(e));
    }
    updateModalLoopDisplay();
}

function selectModalLoopSlot(index) {
    if (index < 0 || index >= REPLAY_SLOT_COUNT) return;
    modalLoopState.index = index;
    const item = modalLoopState.segments[index];
    modalLoopState.start = item ? item.start : null;
    modalLoopState.end = item ? item.end : null;
    modalLoopState.playIdx = replaySegmentComplete(item) ? index : null;
    modalLoopState.lastJump = Date.now();
    const favorite = modalFavorite();
    if (favorite) {
        writeReplaySegments(favorite, modalLoopState.segments, index);
        if (window.pywebview) window.pywebview.api.save_videos(allVideos).catch(e => console.error(e));
    }
    updateModalLoopDisplay();
    const video = getPlayerVideoElement();
    if (replaySegmentComplete(item)) {
        if (video) {
            video.currentTime = item.start;
            video.play().catch(() => {});
        }
        showToast(replayChainToast(modalLoopState.segments, index));
    } else {
        showToast(`切換到片段 ${index + 1}（未設定，按起點／終點設定）`);
    }
}

function updateModalLoopDisplay() {
    const startButton = document.getElementById('modalLoopStartBtn');
    const endButton = document.getElementById('modalLoopEndBtn');
    const display = document.getElementById('modalLoopTime');
    const code = document.getElementById('modalLoopCode');
    document.querySelectorAll('#modalLoopOverlay .loop-slot').forEach(button => {
        const index = Number(button.dataset.slot);
        const item = modalLoopState.segments[index];
        button.classList.toggle('active', index === modalLoopState.index);
        button.classList.toggle('has', replaySegmentComplete(item));
        button.title = replaySlotTitle(item, index + 1) + '（點一下從此片段開始接續重播）';
    });
    if (!replayChain(modalLoopState.segments, modalLoopState.index).includes(modalLoopState.playIdx)) modalLoopState.playIdx = null;
    paintReplayPlaying(document.querySelectorAll('#modalLoopOverlay .loop-slot'), modalLoopState.playIdx);
    if (startButton) startButton.textContent = modalLoopState.start === null ? '起點' : formatTime(modalLoopState.start);
    if (endButton) endButton.textContent = modalLoopState.end === null ? '終點' : formatTime(modalLoopState.end);
    if (display) {
        display.textContent = modalLoopState.start === null
            ? '未設定'
            : `${formatTime(modalLoopState.start)} → ${modalLoopState.end === null ? '...' : formatTime(modalLoopState.end)}`;
    }
    if (code) code.textContent = modalLoopState.videoCode || '';
}

function setupModalLoopControls(enabled, videoObj = null) {
    if (modalLoopState.timer) clearInterval(modalLoopState.timer);
    modalLoopState.videoCode = videoObj ? getVideoCode(videoObj) : '';
    const favorite = modalFavorite();
    const state = readReplaySegments(favorite || null);
    modalLoopState.segments = state.segments;
    modalLoopState.index = state.index;
    const current = state.segments[state.index];
    modalLoopState.start = current ? current.start : null;
    modalLoopState.end = current ? current.end : null;
    modalLoopState.playIdx = null;
    modalLoopState.lastJump = 0;
    const overlay = document.getElementById('modalLoopOverlay');
    if (!overlay) return;
    overlay.classList.toggle('hidden', !enabled);
    updateModalLoopDisplay();
    if (!enabled) return;

    modalLoopState.timer = setInterval(() => {
        const video = getPlayerVideoElement();
        if (stepReplayChain(modalLoopState, modalLoopState.segments, modalLoopState.index, video)) {
            paintReplayPlaying(document.querySelectorAll('#modalLoopOverlay .loop-slot'), modalLoopState.playIdx);
        }
    }, 150);
}

function setModalLoopStart() {
    const video = getPlayerVideoElement();
    if (!video) return showToast('請先等待影片載入');
    modalLoopState.start = video.currentTime;
    modalLoopState.end = null;
    commitModalSegment();
    showToast(`片段 ${modalLoopState.index + 1} 起點：${formatTime(modalLoopState.start)}`);
}

function setModalLoopEnd() {
    const video = getPlayerVideoElement();
    if (!video) return showToast('請先等待影片載入');
    if (modalLoopState.start === null || video.currentTime <= modalLoopState.start) modalLoopState.start = 0;
    const endTime = video.currentTime;
    if (endTime <= modalLoopState.start) return showToast('終點需晚於起點');
    modalLoopState.end = endTime;
    modalLoopState.playIdx = modalLoopState.index;
    modalLoopState.lastJump = Date.now();
    video.currentTime = modalLoopState.start;
    commitModalSegment();
    video.play().catch(() => {});
    showToast(`片段 ${modalLoopState.index + 1} 開始重播：${formatTime(modalLoopState.start)} → ${formatTime(modalLoopState.end)}`);
}

function resetModalLoop() {
    modalLoopState.start = null;
    modalLoopState.end = null;
    commitModalSegment();
    showToast(`已清除片段 ${modalLoopState.index + 1}`);
}

// Modal Player Logic
async function openPlayer(url, code = '', options = {}) {
    if (!url && !options.playerUrl) return;
    
    const speedSelect = document.getElementById('playerSpeedSelect');
    if (speedSelect) speedSelect.value = "1.0";
    
    // Fetch clean player embed URL
    let playerUrl = url;
    const oldIframe = document.getElementById('videoPlayer');
    if (oldIframe) oldIframe.remove();
    if (modalLoopState.timer) clearInterval(modalLoopState.timer);
    if(window.pywebview && !options.playerUrl) {
        playerUrl = await window.pywebview.api.get_embed_url(url, code);
    } else if (options.playerUrl) {
        playerUrl = options.playerUrl;
    }
    
    const modal = document.getElementById('playerModal');
    const container = document.querySelector('.iframe-container');
    
    // Create new iframe with crop class
    const iframe = document.createElement('iframe');
    iframe.id = 'videoPlayer';
    iframe.src = playerUrl;
    iframe.setAttribute('scrolling', 'no');
    iframe.className = '';
    iframe.setAttribute('frameborder', '0');
    iframe.setAttribute('allowfullscreen', 'true');
    iframe.setAttribute('allow', 'autoplay; fullscreen');
    container.appendChild(iframe);
    setupModalLoopControls(Boolean(options.enableLoopControls), options.videoObj || null);
    
    // Setup ad blocker for built-in player
    setupAdBlockerForIframe(iframe, playerUrl);
    
    // Apply speed and key listener inside iframe onload
    iframe.onload = function() {
        try {
            const doc = iframe.contentDocument || iframe.contentWindow.document;
            if (doc) {
                const currentSpeed = speedSelect ? parseFloat(speedSelect.value) : 1.0;
                
                const applySpeed = () => {
                    const video = doc.querySelector('video');
                    if (video) {
                        video.playbackRate = currentSpeed;
                    }
                };
                
                applySpeed();
                doc.addEventListener('play', applySpeed, true);
                doc.addEventListener('playing', applySpeed, true);
                
                doc.addEventListener('keydown', function(e) {
                    if (doc.activeElement && (doc.activeElement.tagName === 'INPUT' || doc.activeElement.tagName === 'SELECT' || doc.activeElement.tagName === 'TEXTAREA')) {
                        return;
                    }
                    
                    const video = doc.querySelector('video');
                    if (!video) return;
                    
                    if (e.code === 'Space') {
                        e.preventDefault();
                        if (video.paused) video.play();
                        else video.pause();
                    } else if (e.code === 'ArrowLeft') {
                        e.preventDefault();
                        video.currentTime = Math.max(0, video.currentTime - 5);
                    } else if (e.code === 'ArrowRight') {
                        e.preventDefault();
                        video.currentTime = Math.min(video.duration || 999999, video.currentTime + 5);
                    }
                });
            }
        } catch (err) {
            console.error("[Player] Failed to initialize speed/shortcuts inside iframe:", err);
        }
    };
    
    // Pause-on-load: detect any video that autostarts inside the iframe and pause it
    // so the user must explicitly click play (prevents sudden audio surprise)
    let pauseTicks = 0;
    if (!options.autoPlay) setInterval(() => {
        pauseTicks++;
        if (pauseTicks > 120 || !document.contains(iframe)) {
            clearInterval(pausePoller);
            return;
        }
        try {
            const iframeWin = iframe.contentWindow;
            if (iframeWin) {
                const video = findVideo(iframeWin);
                if (video && !video.paused && !video.__pausedOnLoad) {
                    video.__pausedOnLoad = true;
                    clearInterval(pausePoller);
                    video.pause();
                    console.log('[JApp] Auto-paused iframe video on load');
                }
            }
        } catch(e) {}
    }, 200);
    
    modal.classList.remove('hidden');
}

document.getElementById('closeModal').addEventListener('click', () => {
    const modal = document.getElementById('playerModal');
    const iframe = document.getElementById('videoPlayer');
    modal.classList.add('hidden');
    if (modalLoopState.timer) clearInterval(modalLoopState.timer);
    const loopOverlay = document.getElementById('modalLoopOverlay');
    if (loopOverlay) loopOverlay.classList.add('hidden');
    if(iframe) {
        iframe.src = ""; // Stop video playback
        iframe.remove(); // Clean up
    }
});

document.getElementById('modalLoopStartBtn')?.addEventListener('click', setModalLoopStart);
document.getElementById('modalLoopEndBtn')?.addEventListener('click', setModalLoopEnd);
document.getElementById('modalLoopResetBtn')?.addEventListener('click', resetModalLoop);
document.querySelectorAll('#modalLoopOverlay .loop-slot').forEach(button => {
    button.addEventListener('click', () => selectModalLoopSlot(Number(button.dataset.slot)));
});

// ==========================================
// JApp Auto Update Frontend Logic
// ==========================================
let currentUpdateInfo = null;

// Initialize Update panel on startup
onDOMReady(() => {
    if (window.pywebview) {
        window.pywebview.api.get_version().then(v => {
            const currentVersionText = document.getElementById('currentVersionText');
            if (currentVersionText) currentVersionText.innerText = 'v' + v;
        });
    }
    
    const checkUpdateBtn = document.getElementById('checkUpdateBtn');
    if (checkUpdateBtn) {
        checkUpdateBtn.addEventListener('click', checkUpdate);
    }
    
    const startUpdateBtn = document.getElementById('startUpdateBtn');
    if (startUpdateBtn) {
        startUpdateBtn.addEventListener('click', startUpdate);
    }
});

async function checkUpdate() {
    const btn = document.getElementById('checkUpdateBtn');
    const statusText = document.getElementById('updateStatusText');
    const infoArea = document.getElementById('updateInfoArea');
    
    if (!window.pywebview) {
        showToast("無法連接至 Python API！");
        return;
    }
    
    btn.disabled = true;
    btn.style.opacity = '0.6';
    btn.innerText = "正在檢查...";
    statusText.innerText = "正在向 GitHub 查詢最新版本...";
    infoArea.classList.add('hidden');
    
    try {
        const res = await window.pywebview.api.check_for_updates();
        btn.disabled = false;
        btn.style.opacity = '1';
        btn.innerText = "檢查更新";
        
        if (res) {
            currentUpdateInfo = res;
            statusText.innerText = "發現新版本！請確認是否要安裝。";
            statusText.style.color = "#4ade80";
            
            const newVersionText = document.getElementById('newVersionText');
            const releaseNotesText = document.getElementById('releaseNotesText');
            
            if (newVersionText) newVersionText.innerText = 'v' + res.version;
            if (releaseNotesText) releaseNotesText.innerText = res.release_notes || "無更新說明";
            
            infoArea.classList.remove('hidden');
            showToast("發現有新版本 " + res.version + " 可用！");
        } else {
            currentUpdateInfo = null;
            statusText.innerText = "目前已是最新版本。";
            statusText.style.color = "#94a3b8";
            showToast("目前已是最新版本！");
        }
    } catch (e) {
        btn.disabled = false;
        btn.style.opacity = '1';
        btn.innerText = "檢查更新";
        statusText.innerText = "檢查更新失敗，請檢查網路連線。";
        statusText.style.color = "#f87171";
        showToast("檢查更新時發生錯誤: " + e);
    }
}

async function startUpdate() {
    const startBtn = document.getElementById('startUpdateBtn');
    const checkBtn = document.getElementById('checkUpdateBtn');
    const progressArea = document.getElementById('updateProgressArea');
    
    if (!currentUpdateInfo || !currentUpdateInfo.download_url) {
        showToast("找不到有效的下載網址！");
        return;
    }
    
    startBtn.disabled = true;
    startBtn.style.opacity = '0.6';
    startBtn.innerText = "正在下載...";
    checkBtn.disabled = true;
    checkBtn.style.opacity = '0.6';
    
    progressArea.classList.remove('hidden');
    
    try {
        const res = await window.pywebview.api.start_update(currentUpdateInfo.download_url);
        if (!res.success) {
            showToast(res.msg);
            startBtn.disabled = false;
            startBtn.style.opacity = '1';
            startBtn.innerText = "立即安裝更新";
            checkBtn.disabled = false;
            checkBtn.style.opacity = '1';
        } else {
            showToast("已啟動背景下載與更新流程...");
        }
    } catch (e) {
        startBtn.disabled = false;
        startBtn.style.opacity = '1';
        startBtn.innerText = "立即安裝更新";
        checkBtn.disabled = false;
        checkBtn.style.opacity = '1';
        showToast("啟動更新失敗: " + e);
    }
}

// Push notification progress callback from Python VersionManager
window.onUpdateProgress = function(status, percent, detail, error) {
    const progressBar = document.getElementById('updateProgressBar');
    const percentText = document.getElementById('progressPercentText');
    const detailText = document.getElementById('progressDetailText');
    const statusText = document.getElementById('updateStatusText');
    
    if (progressBar) progressBar.style.width = percent + '%';
    if (percentText) percentText.innerText = percent + '%';
    if (detailText) detailText.innerText = detail;
    
    if (status === 'downloading') {
        statusText.innerText = "正在下載新版本檔案...";
        statusText.style.color = "#3b82f6";
    } else if (status === 'extracting') {
        statusText.innerText = "下載完成！正在解壓縮檔案...";
        statusText.style.color = "#8b5cf6";
    } else if (status === 'applying') {
        statusText.innerText = "解壓縮完成！正在準備更新安裝腳本...";
        statusText.style.color = "#d946ef";
    } else if (status === 'completed') {
        statusText.innerText = "更新套用成功！";
        statusText.style.color = "#10b981";
        showToast("更新安裝成功，正在重啟程式...");
    } else if (status === 'error') {
        statusText.innerText = "更新安裝失敗";
        statusText.style.color = "#f87171";
        showToast("更新失敗: " + error);
        
        // Restore controls
        const startBtn = document.getElementById('startUpdateBtn');
        const checkBtn = document.getElementById('checkUpdateBtn');
        if (startBtn) {
            startBtn.disabled = false;
            startBtn.style.opacity = '1';
            startBtn.innerText = "立即安裝更新";
        }
        if (checkBtn) {
            checkBtn.disabled = false;
            checkBtn.style.opacity = '1';
        }
    }
};

// ==========================================
// JApp Pure Sync Mode (Stealth UI) Toggle Logic
// ==========================================
onDOMReady(() => {
    const toggleUiBtn = document.getElementById('toggleUiBtn');
    const restoreUiBtn = document.getElementById('restoreUiBtn');
    
    let stealthInitialTimer = null;
    let isMouseNearTop = false;

    const enterStealthMode = () => {
        document.body.classList.add('stealth-ui-mode');
        if (restoreUiBtn) {
            restoreUiBtn.classList.remove('hidden');
            restoreUiBtn.classList.add('stealth-btn-visible');
            
            if (stealthInitialTimer) clearTimeout(stealthInitialTimer);
            stealthInitialTimer = setTimeout(() => {
                stealthInitialTimer = null;
                if (!isMouseNearTop && restoreUiBtn) {
                    restoreUiBtn.classList.remove('stealth-btn-visible');
                }
            }, 3000);
        }
        showToast("已啟用純淨同步觀看！按 Esc 鍵或滑鼠移至頂部中間可恢復 UI。");
    };
    
    const exitStealthMode = () => {
        document.body.classList.remove('stealth-ui-mode');
        if (stealthInitialTimer) {
            clearTimeout(stealthInitialTimer);
            stealthInitialTimer = null;
        }
        if (restoreUiBtn) {
            restoreUiBtn.classList.remove('stealth-btn-visible');
            restoreUiBtn.classList.add('hidden');
        }
        showToast("已恢復 UI 介面。");
    };

    window.addEventListener('mousemove', (e) => {
        if (!document.body.classList.contains('stealth-ui-mode') || !restoreUiBtn) return;
        
        // Detect if mouse is near top-center area (top 70px, within 240px from screen center)
        const centerX = window.innerWidth / 2;
        const nearTopCenter = (e.clientY <= 70) && (Math.abs(e.clientX - centerX) <= 240);
        isMouseNearTop = nearTopCenter;
        
        if (nearTopCenter) {
            restoreUiBtn.classList.add('stealth-btn-visible');
        } else if (!stealthInitialTimer) {
            restoreUiBtn.classList.remove('stealth-btn-visible');
        }
    });

    if (restoreUiBtn) {
        restoreUiBtn.addEventListener('mouseenter', () => {
            isMouseNearTop = true;
            restoreUiBtn.classList.add('stealth-btn-visible');
        });
        restoreUiBtn.addEventListener('mouseleave', () => {
            isMouseNearTop = false;
            if (!stealthInitialTimer) {
                restoreUiBtn.classList.remove('stealth-btn-visible');
            }
        });
    }

    if (toggleUiBtn) {
        toggleUiBtn.addEventListener('click', (e) => {
            e.preventDefault();
            if (toggleUiBtn.classList.contains('disabled-ui')) {
                showToast("⚠️ 請先切換至「3. 同步觀看」分頁喔！");
                return;
            }
            enterStealthMode();
        });
    }
    
    if (restoreUiBtn) {
        restoreUiBtn.addEventListener('click', (e) => {
            e.preventDefault();
            exitStealthMode();
        });
    }
    
    // 全域 Esc 鍵退出純淨模式
    window.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' || e.key === 'Esc') {
            if (document.body.classList.contains('stealth-ui-mode')) {
                exitStealthMode();
            }
        }
    });
});

// ============================================================================
// Custom Categories System (收藏 - 自訂分類)
// ============================================================================

const MAX_CATEGORIES = 20;
const CATEGORIES_KEY = 'fav_custom_categories'; // localStorage key: [{ id, name }]
const CAT_VIDEOS_KEY = 'fav_category_videos';   // localStorage key: { catId: [code,...] }

let customCategories = [];      // [{ id, name }]
let categoryVideos = {};        // { catId: Set<code> }
let activeCategoryId = null;    // null = 全部, or a category id string

async function loadCategories() {
    customCategories = [];
    categoryVideos = {};

    let backendState = null;
    try {
        if (window.pywebview && window.pywebview.api && window.pywebview.api.get_custom_category_state) {
            backendState = await window.pywebview.api.get_custom_category_state();
        }
    } catch (e) {
        console.warn('Failed to load categories from backend:', e);
    }

    if (backendState && Array.isArray(backendState.categories)) {
        customCategories = backendState.categories;
    } else {
        try {
            const raw = localStorage.getItem(CATEGORIES_KEY);
            customCategories = raw ? JSON.parse(raw) : [];
        } catch(e) { customCategories = []; }
    }

    if (backendState && backendState.categoryVideos) {
        categoryVideos = {};
        for (const [id, codes] of Object.entries(backendState.categoryVideos)) {
            categoryVideos[id] = new Set(Array.isArray(codes) ? codes : []);
        }
    } else {
        try {
            const raw2 = localStorage.getItem(CAT_VIDEOS_KEY);
            const parsed = raw2 ? JSON.parse(raw2) : {};
            categoryVideos = {};
            for (const [id, codes] of Object.entries(parsed)) {
                categoryVideos[id] = new Set(Array.isArray(codes) ? codes : []);
            }
        } catch(e) { categoryVideos = {}; }
    }
}

function saveCategories() {
    localStorage.setItem(CATEGORIES_KEY, JSON.stringify(customCategories));
    const plain = {};
    for (const [id, set] of Object.entries(categoryVideos)) {
        plain[id] = Array.from(set);
    }
    localStorage.setItem(CAT_VIDEOS_KEY, JSON.stringify(plain));

    if (window.pywebview && window.pywebview.api && window.pywebview.api.save_custom_category_state) {
        window.pywebview.api.save_custom_category_state({
            categories: customCategories,
            categoryVideos: plain
        }).catch(error => console.warn('Save custom categories failed:', error));
    }
}

function generateCategoryId() {
    return 'cat_' + Date.now() + '_' + Math.floor(Math.random() * 9999);
}

function renderCategoryBar() {
    const bar = document.getElementById('customCategoryBar');
    if (!bar) return;

    // Fully rebuild bar content to avoid any duplicate button issues
    bar.innerHTML = '';

    customCategories.forEach(cat => {
        const btn = document.createElement('button');
        btn.className = 'cat-btn' + (activeCategoryId === cat.id ? ' active' : '');
        btn.dataset.catId = cat.id;
        btn.textContent = cat.name;
        btn.title = `點擊篩選「${cat.name}」，右鍵可重新命名或刪除`;

        btn.addEventListener('click', () => {
            if (activeCategoryId === cat.id) {
                activeCategoryId = null;
            } else {
                activeCategoryId = cat.id;
            }
            renderCategoryBar();
            filterAndRenderVideos();
        });

        btn.addEventListener('contextmenu', (e) => {
            e.preventDefault();
            showCategoryContextMenu(cat.id, e.pageX, e.pageY);
        });

        bar.appendChild(btn);
    });

    // Re-add the "+" button at the end
    const addBtn = document.createElement('button');
    addBtn.id = 'addCategoryBtn';
    addBtn.className = 'cat-btn cat-add-btn';
    addBtn.title = '新增自訂分類';
    addBtn.textContent = '＋';
    addBtn.addEventListener('click', onAddCategoryClick);
    bar.appendChild(addBtn);

    // Also update both context menu submenus
    refreshCategorySubmenus();
}

// ---- Category Context Menu (rename / delete) ----
let catCtxMenuEl = null;
let catCtxTargetId = null;

function getCatCtxMenu() {
    if (catCtxMenuEl) return catCtxMenuEl;
    catCtxMenuEl = document.createElement('div');
    catCtxMenuEl.className = 'context-menu hidden';
    catCtxMenuEl.id = 'catContextMenu';
    catCtxMenuEl.style.zIndex = '10002';

    const renameItem = document.createElement('div');
    renameItem.className = 'menu-item';
    renameItem.textContent = '✏️ 重新命名';
    renameItem.addEventListener('click', () => {
        catCtxMenuEl.classList.add('hidden');
        if (!catCtxTargetId) return;
        const cat = customCategories.find(c => c.id === catCtxTargetId);
        if (!cat) return;
        const btn = document.querySelector(`.cat-btn[data-cat-id="${catCtxTargetId}"]`);
        if (!btn) return;
        const input = document.createElement('input');
        input.className = 'cat-rename-input';
        input.value = cat.name;
        btn.replaceWith(input);
        input.focus();
        input.select();
        const commit = () => {
            const newName = input.value.trim();
            if (newName) { cat.name = newName; saveCategories(); }
            renderCategoryBar();
        };
        input.addEventListener('blur', commit);
        input.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') { input.blur(); }
            if (e.key === 'Escape') { cat.name = cat.name; renderCategoryBar(); }
        });
    });

    const deleteItem = document.createElement('div');
    deleteItem.className = 'menu-item';
    deleteItem.textContent = '🗑️ 刪除分類';
    deleteItem.style.color = '#f87171';
    deleteItem.addEventListener('click', () => {
        catCtxMenuEl.classList.add('hidden');
        if (!catCtxTargetId) return;
        customCategories = customCategories.filter(c => c.id !== catCtxTargetId);
        delete categoryVideos[catCtxTargetId];
        if (activeCategoryId === catCtxTargetId) {
            activeCategoryId = null;
        }
        saveCategories();
        renderCategoryBar();
        filterAndRenderVideos();
    });

    catCtxMenuEl.appendChild(renameItem);
    catCtxMenuEl.appendChild(deleteItem);
    document.body.appendChild(catCtxMenuEl);

    // Close on click outside
    document.addEventListener('click', () => {
        catCtxMenuEl.classList.add('hidden');
    });

    return catCtxMenuEl;
}

function showCategoryContextMenu(catId, pageX, pageY) {
    catCtxTargetId = catId;
    const menu = getCatCtxMenu();
    placeContextMenu(menu, pageX, pageY);
}

// ---- Category Submenus in card/sync context menus ----
function refreshCategorySubmenus() {
    ['categorySubmenu', 'categorySyncSubmenu'].forEach(subId => {
        const sub = document.getElementById(subId);
        if (!sub) return;
        sub.innerHTML = '';
        if (customCategories.length === 0) {
            const empty = document.createElement('div');
            empty.className = 'submenu-empty';
            empty.textContent = '尚無自訂分類';
            sub.appendChild(empty);
            return;
        }
        customCategories.forEach(cat => {
            const item = document.createElement('div');
            item.className = 'menu-item';
            item.textContent = cat.name;
            item.dataset.catId = cat.id;
            sub.appendChild(item);
        });
    });

    // Bind click events
    const cardSub = document.getElementById('categorySubmenu');
    if (cardSub) {
        cardSub.querySelectorAll('.menu-item[data-cat-id]').forEach(item => {
            item.addEventListener('click', () => {
                const catId = item.dataset.catId;
                addVideoToCategory(currentContextMenuVideo, catId);
                document.getElementById('customContextMenu').classList.add('hidden');
            });
        });
    }

    const syncSub = document.getElementById('categorySyncSubmenu');
    if (syncSub) {
        syncSub.querySelectorAll('.menu-item[data-cat-id]').forEach(item => {
            item.addEventListener('click', () => {
                const catId = item.dataset.catId;
                const paneId = currentSyncPaneContextMenuId;
                if (paneId) {
                    const data = syncPanesData[paneId];
                    const videoObj = data ? data.videoObj : null;
                    addVideoToCategory(videoObj, catId);
                }
                document.getElementById('syncPaneContextMenu').classList.add('hidden');
            });
        });
    }
}

function addVideoToCategory(videoObj, catId) {
    if (!videoObj || !videoObj.code || !catId) return;
    const code = videoObj.code.toLowerCase().trim();
    if (!categoryVideos[catId]) categoryVideos[catId] = new Set();
    if (categoryVideos[catId].has(code)) {
        const cat = customCategories.find(c => c.id === catId);
        showToast(`[${videoObj.code.toUpperCase()}] 已在「${cat ? cat.name : ''}」分類中`);
        return;
    }
    categoryVideos[catId].add(code);
    saveCategories();
    const cat = customCategories.find(c => c.id === catId);
    showToast(`✅ 已將 [${videoObj.code.toUpperCase()}] 加入「${cat ? cat.name : ''}」`);
}

// ---- "+" button click handler (shared, so renderCategoryBar can re-attach it) ----
function onAddCategoryClick() {
    if (customCategories.length >= MAX_CATEGORIES) {
        showToast(`⚠️ 自訂分類上限已達 ${MAX_CATEGORIES} 個！`);
        return;
    }
    const newCat = { id: generateCategoryId(), name: '新分類' };
    customCategories.push(newCat);
    saveCategories();
    renderCategoryBar();
    // Immediately trigger rename on the new button
    const btn = document.querySelector(`.cat-btn[data-cat-id="${newCat.id}"]`);
    if (btn) {
        const input = document.createElement('input');
        input.className = 'cat-rename-input';
        input.value = newCat.name;
        btn.replaceWith(input);
        input.focus();
        input.select();
        const commit = () => {
            const newName = input.value.trim();
            if (newName) { newCat.name = newName; saveCategories(); }
            else { customCategories = customCategories.filter(c => c.id !== newCat.id); saveCategories(); }
            renderCategoryBar();
        };
        input.addEventListener('blur', commit);
        input.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') input.blur();
            if (e.key === 'Escape') {
                customCategories = customCategories.filter(c => c.id !== newCat.id);
                saveCategories();
                renderCategoryBar();
            }
        });
    }
}

// ---- One-time initialization guard ----
let _catInitDone = false;
onDOMReady(() => {
    if (_catInitDone) return;
    _catInitDone = true;
    loadCategories().then(() => {
        renderCategoryBar();
    }).catch(() => {
        renderCategoryBar();
    });
    // Note: addCategoryBtn click is wired inside renderCategoryBar via onAddCategoryClick
});

// ---- Patch filterAndRenderVideos to apply category filter ----
// Override the existing filterAndRenderVideos to also apply category filter
const _origFilterAndRender = filterAndRenderVideos;
filterAndRenderVideos = function() {
    const term = (document.getElementById('searchInput') ? document.getElementById('searchInput').value : '').toLowerCase();
    const actressVal = document.getElementById('actressFilter') ? document.getElementById('actressFilter').value : '';
    const typeVal = document.getElementById('typeFilter') ? document.getElementById('typeFilter').value : '';

    let videos = allVideos.filter(v => {
        const codeMatch = v.code && v.code.toLowerCase().includes(term);
        const actressMatch = v.actress && v.actress.toLowerCase().includes(term);
        const matchesSearch = codeMatch || actressMatch;

        let matchesActress = true;
        if (actressVal) {
            matchesActress = v.actress && v.actress.replace(/\*\*/g, '').includes(actressVal);
        }

        let matchesType = true;
        if (typeVal) {
            matchesType = v.type === typeVal;
        }

        return matchesSearch && matchesActress && matchesType;
    });

    // Apply custom category filter
    if (activeCategoryId && categoryVideos[activeCategoryId]) {
        const catSet = categoryVideos[activeCategoryId];
        videos = videos.filter(v => catSet.has((v.code || '').toLowerCase().trim()));
    }

    renderVideos(videos, false);
};

// Speed select change listener
onDOMReady(() => {
    const speedSelect = document.getElementById('playerSpeedSelect');
    if (speedSelect) {
        speedSelect.addEventListener('change', function() {
            const speed = parseFloat(this.value);
            const video = getPlayerVideoElement();
            if (video) {
                video.playbackRate = speed;
            }
        });
    }
});

// Source configuration mapping (njav.tv removed - SPA, not scrapeable)
const tabSourceUrls = {
    home: {
        javmix: 'https://javmix.tv/',
        javguru: 'https://jav.guru/'
    },
    normal: {
        javmix: 'https://javmix.tv/video/',
        javguru: 'https://jav.guru/categories/censored/'
    },
    uncensored: {
        javmix: 'https://javmix.tv/xvideo/',
        javguru: 'https://jav.guru/categories/uncensored/'
    },
    fc2: {
        javmix: 'https://javmix.tv/fc2ppv/',
        javguru: 'https://jav.guru/tags/fc2/'
    }
};

// Per-tab saved pages (keyed by prefix + sourceId)
const savedSourcePages = {};

// Initialize source selector buttons for a tab prefix and manager
// Source selector bar disabled: 123av is the default platform for all tabs
function initSourceSelectors(prefix, manager) {
    return;
}

onDOMReady(() => {
    // Top Javmix / Guru selector bars removed
});



// ============================================================================
// Download and AI subtitle settings
// ============================================================================
async function initDownloadSettings() {
    const select = document.getElementById('downloadConcurrentSelect');
    const rate = document.getElementById('downloadRateInput');
    if (!select || !rate || !window.pywebview?.api?.get_download_settings) return;
    try {
        const settings = await window.pywebview.api.get_download_settings();
        if (![...select.options].some(option => Number(option.value) === settings.max_concurrent)) {
            select.add(new Option(String(settings.max_concurrent), String(settings.max_concurrent)));
        }
        select.value = String(settings.max_concurrent);
        rate.value = settings.rate_limit_mb || 0;
    } catch (error) {
        console.error('Download settings load failed:', error);
    }
    const save = async () => {
        const saved = await window.pywebview.api.set_download_settings({
            max_concurrent: Number(select.value) || 2,
            rate_limit_mb: Math.max(0, Number(rate.value) || 0)
        });
        rate.value = saved.rate_limit_mb || 0;
        showToast('下載設定已儲存');
    };
    select.addEventListener('change', save);
    rate.addEventListener('change', save);
    rate.addEventListener('keydown', (e) => { if (e.key === 'Enter') rate.blur(); });
}

const subtitleStatusLabels = {queued: '排隊', running: '生成中', done: '完成', error: '失敗', idle: '未生成'};

// The context menu item names the video's subtitle state, so it is clear what clicking does.
async function updateSubtitleMenuItem(video) {
    const item = document.getElementById('menuGenerateSubtitle');
    if (!item) return;
    item.textContent = '生成 AI 字幕';
    item.title = '';
    const code = video && (video.code || video.raw);
    if (!code || !window.pywebview?.api?.get_subtitle_status) return;
    try {
        const info = await window.pywebview.api.get_subtitle_status(code);
        if (currentContextMenuVideo !== video || !info || !info.status) return;
        if (info.status === 'done' || (info.languages || []).length) {
            item.textContent = 'AI 字幕：已完成（點擊重新生成）';
        } else if (info.status === 'running') {
            item.textContent = `AI 字幕：生成中 ${info.progress || 0}%`;
            item.title = info.stage || '';
        } else if (info.status === 'queued') {
            item.textContent = info.position ? `AI 字幕：排隊第 ${info.position} 部（點擊插隊）` : 'AI 字幕：排隊中（點擊插隊）';
        } else if (info.status === 'error') {
            item.textContent = 'AI 字幕：失敗（點擊重試）';
            item.title = info.error || '';
        }
    } catch (e) {}
}

async function refreshSubtitleStatus() {
    const text = document.getElementById('subtitleStatusText');
    if (!text || !window.pywebview?.api?.get_subtitle_status) return;
    try {
        const status = await window.pywebview.api.get_subtitle_status();
        const counts = status.counts || {};
        const parts = Object.keys(subtitleStatusLabels)
            .filter(key => counts[key])
            .map(key => subtitleStatusLabels[key] + ' ' + counts[key]);
        let line = parts.length ? parts.join('・') : '目前沒有收藏';
        if (status.current && status.current_state) {
            line += '｜' + status.current + '：' + (status.current_state.stage || '處理中');
        }
        if (!status.settings?.enabled) line += '｜AI 字幕已關閉';
        const errors = (status.recent_errors || []).map(item => `${item.code}：${item.error}`);
        text.textContent = line + (errors.length ? '\n最近失敗：' + errors.join('；') : '');
        text.style.whiteSpace = 'pre-line';
    } catch (error) {
        text.textContent = '無法取得字幕狀態';
    }
}

async function initSubtitleSettings() {
    const enabled = document.getElementById('subtitleEnabledToggle');
    const chinese = document.getElementById('subtitleChineseToggle');
    if (!enabled || !chinese || !window.pywebview?.api?.get_subtitle_settings) return;
    try {
        const settings = await window.pywebview.api.get_subtitle_settings();
        enabled.checked = Boolean(settings.enabled);
        chinese.checked = Boolean(settings.chinese);
    } catch (error) {
        console.error('Subtitle settings load failed:', error);
    }
    const save = async () => {
        await window.pywebview.api.set_subtitle_settings({enabled: enabled.checked, chinese: chinese.checked});
        refreshSubtitleStatus();
    };
    enabled.addEventListener('change', save);
    chinese.addEventListener('change', save);
    refreshSubtitleStatus();
    setInterval(() => {
        if (!document.getElementById('settings')?.classList.contains('hidden-section')) refreshSubtitleStatus();
    }, 5000);
}


// ============================================================================
// Auto preview: every visible card on the current page plays its preview
// ============================================================================
var autoPreviewEnabled = localStorage.getItem('japp.autoPreview') !== '0';
var autoPreviewObserver = ('IntersectionObserver' in window) ? new IntersectionObserver(entries => {
    for (const entry of entries) {
        const wrapper = entry.target;
        wrapper._previewVisible = entry.isIntersecting && wrapper.offsetParent !== null;
        if (!wrapper.isConnected) {
            autoPreviewObserver.unobserve(wrapper);
            continue;
        }
        if (autoPreviewEnabled && wrapper._previewVisible) wrapper._previewStart();
        else if (!wrapper.matches(':hover')) wrapper._previewStop(false);
    }
}, {rootMargin: '100px 0px', threshold: 0.2}) : null;

function observeAutoPreview(wrapper) {
    if (autoPreviewObserver) autoPreviewObserver.observe(wrapper);
}

function applyAutoPreview() {
    document.querySelectorAll('.card-img-wrapper.has-preview').forEach(wrapper => {
        if (!wrapper.isConnected) return;
        if (autoPreviewEnabled && wrapper._previewVisible && wrapper.offsetParent !== null) wrapper._previewStart();
        else if (!wrapper.matches(':hover')) wrapper._previewStop(false);
    });
    document.querySelectorAll('.preview-toggle').forEach(btn => {
        btn.classList.toggle('active', autoPreviewEnabled);
        btn.setAttribute('aria-pressed', String(autoPreviewEnabled));
        btn.textContent = autoPreviewEnabled ? '播放預覽：開' : '播放預覽：關';
    });
}

function setAutoPreview(enabled) {
    autoPreviewEnabled = Boolean(enabled);
    localStorage.setItem('japp.autoPreview', autoPreviewEnabled ? '1' : '0');
    window.pywebview?.api?.set_ui_setting?.('auto_preview', autoPreviewEnabled).catch?.(() => {});
    applyAutoPreview();
}

onDOMReady(() => {
    // The toggle sits at the right end of each tab's page bar. The favorites page has no
    // page bar, so it keeps the toggle in its filter row.
    const hosts = [
        ...document.querySelectorAll('.pagination-container'),
        document.getElementById('sortOrderSelect')?.parentElement
    ].filter(Boolean);
    for (const host of hosts) {
        if (host.querySelector(':scope > .preview-toggle')) continue;
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'preview-toggle';
        btn.title = '開啟時，目前分頁畫面中的影片圖卡會同步播放預覽';
        btn.addEventListener('click', () => setAutoPreview(!autoPreviewEnabled));
        host.appendChild(btn);
    }
    applyAutoPreview();
    // Switching sections hides grids without leaving the viewport math stale.
    document.addEventListener('click', (e) => {
        if (e.target.closest('.nav-item, .sidebar-item, .menu-item, nav')) setTimeout(applyAutoPreview, 150);
    }, true);
});

// The last choice is kept in UiSettings.json, so it survives restarts until the user changes it.
async function loadAutoPreviewSetting() {
    try {
        const settings = await window.pywebview?.api?.get_ui_settings?.();
        if (settings && typeof settings.auto_preview === 'boolean' && settings.auto_preview !== autoPreviewEnabled) {
            autoPreviewEnabled = settings.auto_preview;
            localStorage.setItem('japp.autoPreview', autoPreviewEnabled ? '1' : '0');
            applyAutoPreview();
        }
    } catch (error) {
        console.error('UI settings load failed:', error);
    }
}


// ============================================================================
// Context menus always stay fully inside the window
// ============================================================================
const CONTEXT_MENU_MARGIN = 8;

function placeContextMenu(menu, pageX, pageY) {
    if (!menu) return;
    // Menus are position: fixed; callers pass page coordinates.
    menu._anchor = {x: pageX - (window.scrollX || 0), y: pageY - (window.scrollY || 0)};
    menu.classList.remove('hidden');
    clampContextMenu(menu);
    watchContextMenu(menu);
}

function clampContextMenu(menu) {
    if (!menu || !menu._anchor || menu.classList.contains('hidden')) return;
    const margin = CONTEXT_MENU_MARGIN;
    const viewW = window.innerWidth;
    const viewH = window.innerHeight;
    menu.style.maxHeight = '';
    menu.style.overflowY = '';
    menu.style.left = '0px';
    menu.style.top = '0px';
    const width = menu.offsetWidth;
    let height = menu.offsetHeight;
    if (height > viewH - margin * 2) {
        height = viewH - margin * 2;
        menu.style.maxHeight = height + 'px';
        menu.style.overflowY = 'auto';
    }
    let {x, y} = menu._anchor;
    if (x + width > viewW - margin) x = x - width;          // open to the left of the pointer
    if (y + height > viewH - margin) y = y - height;        // open above the pointer
    x = Math.min(Math.max(margin, x), Math.max(margin, viewW - width - margin));
    y = Math.min(Math.max(margin, y), Math.max(margin, viewH - height - margin));
    menu.style.left = x + 'px';
    menu.style.top = y + 'px';
    menu.style.transformOrigin = (x < menu._anchor.x ? 'right' : 'left') + ' ' + (y < menu._anchor.y ? 'bottom' : 'top');
    // Submenus open to whichever side has room.
    const submenuWidth = 180;
    menu.classList.toggle('submenu-left', x + width + submenuWidth > viewW - margin && x - submenuWidth >= margin);
}

function watchContextMenu(menu) {
    if (menu._clampObserver) return;
    // Items shown or added after opening (favorites, categories, AI subtitles) re-clamp the menu.
    menu._clampObserver = new MutationObserver((records) => {
        // Ignore the menu's own position writes and submenu offsets made by the clamp itself.
        const relevant = records.some(r => !(r.attributeName === 'style' &&
            (r.target === menu || r.target.classList?.contains('submenu'))));
        if (!relevant || menu._clamping) return;
        menu._clamping = true;
        requestAnimationFrame(() => { clampContextMenu(menu); menu._clamping = false; });
    });
    menu._clampObserver.observe(menu, {childList: true, subtree: true, characterData: true,
                                       attributes: true, attributeFilter: ['style', 'class'], });
    menu.addEventListener('mouseover', (e) => {
        const holder = e.target.closest('.menu-item-submenu');
        const submenu = holder && holder.querySelector('.submenu');
        if (!submenu) return;
        submenu.style.top = '0px';
        const rect = submenu.getBoundingClientRect();
        const overflow = rect.bottom - (window.innerHeight - CONTEXT_MENU_MARGIN);
        if (overflow > 0) submenu.style.top = (-Math.min(overflow, rect.top - CONTEXT_MENU_MARGIN)) + 'px';
    });
}

window.addEventListener('resize', () => {
    document.querySelectorAll('.context-menu').forEach(menu => clampContextMenu(menu));
});

// ============================================================================
// Sync-watch presets: 預設 / A / B / C
//   儲存組合 writes the current pane count and videos into the selected slot (UiSettings.json).
//   Switching keeps the state being left in memory, so switching back loses nothing unsaved.
// ============================================================================
// Sync-watch presets (1.4.3): "預設" is a scratch area that is never saved. A, B and C always
// exist and can be renamed; "+" adds named groups up to SYNC_PRESET_MAX. "儲存組合" asks which
// group to store into.
const SYNC_PRESET_MAX = 15;
const SYNC_PRESET_BASE = ['A', 'B', 'C'];
const SYNC_PRESET_NAME_MAX = 12;
const SYNC_PRESET_FIELDS = ['url', 'code', 'title', 'japanese_title', 'actress', 'img', 'cover', 'type',
                            'platform', 'is_local', 'file_path', 'upload_date'];
let syncPresets = {version: 3, active: 'default', order: [...SYNC_PRESET_BASE], names: {A: 'A', B: 'B', C: 'C'}, slots: {}};
// The unsaved "預設" content of this session, and the generation of the newest preset load:
// a newer click always wins, older loads stop adding panes.
let syncPresetScratch = null;
let syncPresetLoadGen = 0;
let syncPresetLoading = '';
let syncPresetsReady = false;
let syncPresetAutoLoaded = false;

function syncPresetLabel(slot) {
    return slot === 'default' ? '預設' : (syncPresets.names[slot] || slot);
}

function isSyncPresetSlot(slot) {
    return slot === 'default' || syncPresets.order.includes(slot);
}

function snapshotSyncPanes() {
    const panes = [];
    for (let i = 0; i < paneCount; i++) {
        const data = syncPanesData[`sync-pane-${i}`];
        const pane = document.getElementById(`sync-pane-${i}`);
        if (!data || !pane || pane.classList.contains('empty-pane')) {
            panes.push(null);
            continue;
        }
        const source = data.videoObj || {};
        const item = {};
        SYNC_PRESET_FIELDS.forEach(key => {
            if (source[key] !== undefined && source[key] !== null && source[key] !== '') item[key] = source[key];
        });
        if (!item.is_local) item.url = data.sourceUrl || item.url;
        if (!item.url && !item.file_path) { panes.push(null); continue; }
        writeReplaySegments(item, data.segments || [null, null, null], data.segIndex || 0);
        const video = ensureActiveVideo(`sync-pane-${i}`);
        if (video) {
            item.volume = Math.round(Math.min(1, Math.max(0, video.volume)) * 100) / 100;
            item.muted = Boolean(video.muted);
        } else if (data.restoreVolume) {
            item.volume = data.restoreVolume.volume;
            item.muted = data.restoreVolume.muted;
        }
        panes.push(item);
    }
    return {version: 2, count: paneCount, panes};
}

// Saved presets before 1.4.2 stored one segment per pane (segmentStart/segmentEnd).
// Convert them to the three-slot form so nothing already saved is lost.
function migrateSyncPresetState(state) {
    if (!state || typeof state !== 'object' || !Array.isArray(state.panes)) return null;
    const count = Math.min(9, Math.max(1, parseInt(state.count, 10) || state.panes.length || 1));
    const panes = state.panes.slice(0, 9).map(item => {
        if (!item || typeof item !== 'object') return null;
        const copy = {...item};
        const segments = readReplaySegments(copy);
        writeReplaySegments(copy, segments.segments, segments.index);
        return copy;
    });
    return {version: 2, count, panes};
}

async function persistSyncPresets() {
    try {
        const ok = await window.pywebview?.api?.set_ui_setting?.('sync_presets', syncPresets);
        if (ok === false) throw new Error('rejected');
        return true;
    } catch (e) {
        showToast('組合存檔寫入失敗，請確認 JApp 資料夾可以寫入');
        return false;
    }
}

// Returns the cleaned name, or null (with a toast) when it is empty or already used by another group.
function cleanSyncPresetName(raw, exceptSlot) {
    const name = String(raw || '').replace(/\s+/g, ' ').trim().slice(0, SYNC_PRESET_NAME_MAX);
    if (!name) return null;
    const key = name.toLowerCase();
    const clash = ['default', ...syncPresets.order].some(slot => slot !== exceptSlot && syncPresetLabel(slot).toLowerCase() === key);
    if (clash) {
        showToast(`已有名為「${name}」的組合，請換一個名稱`);
        return null;
    }
    return name;
}

function savedPresetText(slot) {
    const saved = syncPresets.slots[slot];
    return saved ? `${saved.panes.filter(Boolean).length} 部／${saved.count} 欄` : '空';
}

function renderSyncPresetSlots() {
    const box = document.getElementById('syncPresetSlots');
    if (!box) return;
    if (box.querySelector('input.preset-rename')) return;  // do not destroy an open name editor
    box.replaceChildren();
    for (const slot of ['default', ...syncPresets.order]) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'preset-slot';
        btn.dataset.slot = slot;
        const label = document.createElement('span');
        label.className = 'preset-label';
        label.textContent = syncPresetLabel(slot);
        btn.appendChild(label);
        if (slot === 'default') {
            btn.title = '暫存區：可自由載入影片，但不會被儲存';
        } else {
            btn.title = `${syncPresetLabel(slot)}（${savedPresetText(slot)}）｜雙擊或右鍵可改名`;
        }
        if (slot !== 'default' && !SYNC_PRESET_BASE.includes(slot)) {
            const del = document.createElement('span');
            del.className = 'preset-del';
            del.textContent = '×';
            del.title = '刪除這個組合';
            del.addEventListener('click', (e) => { e.stopPropagation(); deleteSyncPreset(slot); });
            btn.appendChild(del);
        }
        let clickTimer = 0;
        btn.addEventListener('click', () => {
            if (btn.querySelector('input')) return;
            clearTimeout(clickTimer);
            // Delay a little so a double-click (rename) does not also switch.
            clickTimer = setTimeout(() => switchSyncPreset(slot), slot === 'default' ? 0 : 220);
        });
        btn.addEventListener('dblclick', (e) => { e.preventDefault(); clearTimeout(clickTimer); renameSyncPreset(btn); });
        btn.addEventListener('contextmenu', (e) => { e.preventDefault(); e.stopPropagation(); clearTimeout(clickTimer); renameSyncPreset(btn); });
        box.appendChild(btn);
    }
}

function paintSyncPresetBar() {
    renderSyncPresetSlots();
    document.querySelectorAll('#syncPresetSlots .preset-slot').forEach(btn => {
        const slot = btn.dataset.slot;
        btn.classList.toggle('active', slot === syncPresets.active);
        btn.classList.toggle('loading', slot === syncPresetLoading);
        btn.classList.toggle('saved', slot === 'default' || !!syncPresets.slots[slot]);
    });
    const add = document.getElementById('syncPresetAddBtn');
    if (add) {
        const full = syncPresets.order.length >= SYNC_PRESET_MAX;
        add.disabled = full;
        add.title = full ? `已達上限 ${SYNC_PRESET_MAX} 組，請先刪除不用的組合` : `新增並命名組合（最多 ${SYNC_PRESET_MAX} 組）`;
    }
    const hint = document.getElementById('syncPresetHint');
    if (hint) {
        const slot = syncPresets.active;
        const savedCount = syncPresets.order.filter(id => syncPresets.slots[id]).length;
        hint.textContent = syncPresetLoading
            ? `正在載入「${syncPresetLabel(syncPresetLoading)}」...`
            : (slot === 'default'
                ? `「預設」不會被儲存；按「儲存組合」選擇要存到哪一組（已有 ${savedCount} 組存檔）`
                : (syncPresets.slots[slot] ? `目前：「${syncPresetLabel(slot)}」已儲存 ${savedPresetText(slot)}` : `目前：「${syncPresetLabel(slot)}」尚未儲存`));
    }
}

// Presets from 1.4.2 remember each pane's volume and mute state; older presets have neither
// and keep the player's default (muted).
function restorePaneVolume(paneId, item) {
    const volume = replayNumber(item && item.volume);
    if (volume === null || typeof item.muted !== 'boolean') return;
    const data = syncPanesData[paneId];
    if (!data) return;
    const wanted = {volume: Math.min(1, volume), muted: item.muted};
    data.restoreVolume = wanted;
    let ticks = 0;
    let appliedAt = -1;
    const timer = setInterval(() => {
        ticks++;
        const current = syncPanesData[paneId];
        if (current !== data || ticks > 60) {
            clearInterval(timer);
            return;
        }
        const video = ensureActiveVideo(paneId);
        if (!video || video.readyState < 1) return;
        if (appliedAt < 0) appliedAt = ticks;
        // Players set their own default mute shortly after start, so apply for about 3 seconds.
        const wasPlaying = !video.paused;
        video.volume = wanted.volume;
        video.muted = wanted.muted;
        if (wasPlaying && !wanted.muted) {
            setTimeout(() => {
                if (video.paused) {
                    // WebView refused unmuted playback without a click: keep playing muted.
                    video.muted = true;
                    video.play().catch(() => {});
                }
            }, 300);
        }
        if (ticks - appliedAt >= 6) {
            data.restoreVolume = null;
            clearInterval(timer);
        }
    }, 500);
}

// Loads a saved layout into the panes. Returns {loaded, missing, stale}.
async function loadSyncState(state, gen = ++syncPresetLoadGen) {
    const stale = () => gen !== syncPresetLoadGen;
    window.__syncPresetRestoring = true;
    let loaded = 0;
    let missing = 0;
    try {
        const count = Math.min(9, Math.max(1, parseInt(state?.count) || paneCount));
        for (let i = 0; i < 9; i++) {
            const pane = document.getElementById(`sync-pane-${i}`);
            if (pane && !pane.classList.contains('empty-pane')) clearSyncPane(pane.id, true);
        }
        setSyncGridSlots(String(count));
        try { localStorage.setItem('sync_slots', String(count)); } catch (e) {}
        const items = (state?.panes || []).slice(0, count);
        // Load every pane at once: each one waits on the backend (embed URL, local file), and doing
        // them one after another made switching presets take the sum of all those waits.
        await Promise.all(items.map(async (item, i) => {
            if (!item || stale()) return;
            const paneId = `sync-pane-${i}`;
            try {
                let video = {...item};
                if (item.is_local) {
                    const prepared = item.file_path && await window.pywebview?.api?.prepare_local_video?.(item.file_path);
                    if (!prepared || !prepared.success) throw new Error('local file missing');
                    video = {...item, ...prepared};
                }
                if (stale()) return;
                await addToSyncWatch(video, paneId, {isStale: stale});
                if (stale()) return;
                const data = syncPanesData[paneId];
                if (!data) throw new Error('pane not created');
                if (!item.is_local) data.sourceUrl = item.url;
                restorePaneVolume(paneId, item);
                loaded++;
            } catch (e) {
                if (stale()) return;
                missing++;
                const pane = document.getElementById(paneId);
                if (pane) {
                    const note = document.createElement('span');
                    note.className = 'pane-text';
                    note.textContent = `影片已無法載入：${item.code || item.title || ''}`;
                    pane.replaceChildren(note);
                }
            }
        }));
    } finally {
        if (!stale()) window.__syncPresetRestoring = false;
    }
    return {loaded, missing, stale: stale()};
}

function presetVideoKeys(state) {
    return JSON.stringify((state?.panes || []).map(item => item ? (item.file_path || item.url || '') : ''));
}

// Switching always loads what is saved for the group (or the session's "預設" scratch).
// Unsaved changes of the group being left are kept in "預設" so nothing is lost silently.
async function switchSyncPreset(slot, {quiet = false} = {}) {
    if (!isSyncPresetSlot(slot)) return;
    const current = syncPresets.active;
    const live = snapshotSyncPanes();
    if (!syncPresetLoading) {
        if (current === 'default') {
            syncPresetScratch = live;
        } else if (live.panes.some(Boolean) && presetVideoKeys(live) !== presetVideoKeys(syncPresets.slots[current])) {
            syncPresetScratch = live;
            if (slot !== 'default') showToast(`「${syncPresetLabel(current)}」有未儲存的變更，已暫存到「預設」`);
        }
    }
    const gen = ++syncPresetLoadGen;
    syncPresets.active = slot;
    syncPresetLoading = slot;
    paintSyncPresetBar();
    persistSyncPresets();
    const state = slot === 'default' ? syncPresetScratch : syncPresets.slots[slot];
    const label = syncPresetLabel(slot);
    let result;
    try {
        result = await loadSyncState(state || {count: paneCount, panes: []}, gen);
    } catch (e) {
        result = {loaded: 0, missing: 0, stale: gen !== syncPresetLoadGen, error: e};
    }
    if (result.stale) return;
    syncPresetLoading = '';
    paintSyncPresetBar();
    if (result.error) {
        showToast(`載入「${label}」時發生錯誤：${result.error.message || result.error}`);
    } else if (!state || !state.panes.some(Boolean)) {
        if (!quiet) showToast(slot === 'default'
            ? '已切換到「預設」：這裡的內容不會被儲存'
            : `「${label}」還沒有儲存內容：載入影片後按「儲存組合」選它`);
    } else if (result.missing) {
        showToast(`已載入「${label}」：${result.loaded} 部成功，${result.missing} 部無法載入（欄位內有說明）`);
    } else if (!quiet || result.loaded) {
        showToast(`已載入「${label}」：${result.loaded} 部影片／${state.count} 欄`);
    }
}

// First visit to the sync tab: open the group that was in use last time.
function autoLoadSyncPreset() {
    if (syncPresetAutoLoaded || !syncPresetsReady) return;
    syncPresetAutoLoaded = true;
    const slot = syncPresets.active;
    if (slot === 'default' || !syncPresets.slots[slot]) return;
    if (snapshotSyncPanes().panes.some(Boolean)) return;
    switchSyncPreset(slot, {quiet: true});
}

function saveSyncPresetTo(slot) {
    if (!syncPresets.order.includes(slot)) return;
    if (syncPresets.slots[slot] && !window.confirm(`「${syncPresetLabel(slot)}」已有儲存內容（${savedPresetText(slot)}），確定要覆寫嗎？`)) return;
    const state = snapshotSyncPanes();
    syncPresets.slots[slot] = state;
    syncPresets.active = slot;
    paintSyncPresetBar();
    persistSyncPresets().then(ok => {
        if (ok) showToast(`已儲存到「${syncPresetLabel(slot)}」：${state.panes.filter(Boolean).length} 部影片／${state.count} 欄`);
    });
}

function toggleSyncPresetSavePop(force) {
    const pop = document.getElementById('syncPresetSavePop');
    if (!pop) return;
    const open = force !== undefined ? force : pop.classList.contains('hidden');
    if (!open) { pop.classList.add('hidden'); return; }
    pop.replaceChildren();
    const title = document.createElement('div');
    title.className = 'preset-save-title';
    title.textContent = '存到哪一組？';
    pop.appendChild(title);
    for (const slot of syncPresets.order) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'preset-save-choice' + (slot === syncPresets.active ? ' active' : '');
        btn.dataset.slot = slot;
        const name = document.createElement('span');
        name.textContent = syncPresetLabel(slot);
        const info = document.createElement('small');
        info.textContent = syncPresets.slots[slot] ? `已存 ${savedPresetText(slot)}` : '空';
        btn.append(name, info);
        btn.addEventListener('click', (e) => { e.stopPropagation(); pop.classList.add('hidden'); saveSyncPresetTo(slot); });
        pop.appendChild(btn);
    }
    pop.classList.remove('hidden');
}

function deleteSyncPreset(slot) {
    if (SYNC_PRESET_BASE.includes(slot) || !syncPresets.order.includes(slot)) return;
    if (!window.confirm(`確定刪除組合「${syncPresetLabel(slot)}」？已儲存的內容會一起刪除。`)) return;
    const name = syncPresetLabel(slot);
    syncPresets.order = syncPresets.order.filter(id => id !== slot);
    delete syncPresets.names[slot];
    delete syncPresets.slots[slot];
    // The videos on screen stay; they now belong to the unsaved "預設" area.
    if (syncPresets.active === slot) syncPresets.active = 'default';
    persistSyncPresets();
    paintSyncPresetBar();
    showToast(`已刪除組合「${name}」`);
}

// Inline name editor. onCommit(name) returns false to keep the editor open (e.g. duplicate name).
function openPresetNameEditor(host, initial, onCommit, onCancel) {
    const input = document.createElement('input');
    input.className = 'preset-rename';
    input.value = initial;
    input.maxLength = SYNC_PRESET_NAME_MAX;
    host.replaceChildren(input);
    input.focus();
    input.select();
    let done = false;
    // From Enter a rejected name keeps the editor open; from blur it is dropped.
    const finish = (commit, fromBlur) => {
        if (done) return;
        // Set first: removing the editor fires blur, which must not run this again.
        done = true;
        if (commit && input.value.trim()) {
            if (onCommit(input.value) === false) {
                if (!fromBlur) { done = false; input.focus(); input.select(); return; }
                onCancel();
            }
        } else {
            onCancel();
        }
        if (input.isConnected) input.remove();
        paintSyncPresetBar();
    };
    input.addEventListener('keydown', (e) => {
        e.stopPropagation();
        if (e.key === 'Enter') finish(true, false);
        if (e.key === 'Escape') finish(false, false);
    });
    input.addEventListener('click', (e) => e.stopPropagation());
    input.addEventListener('dblclick', (e) => e.stopPropagation());
    input.addEventListener('blur', () => finish(true, true));
}

function renameSyncPreset(btn) {
    const slot = btn.dataset.slot;
    if (slot === 'default' || btn.querySelector('input')) return;
    openPresetNameEditor(btn, syncPresetLabel(slot), (raw) => {
        const name = cleanSyncPresetName(raw, slot);
        if (!name) return false;
        syncPresets.names[slot] = name;
        persistSyncPresets();
        return true;
    }, () => {});
}

function addSyncPreset() {
    if (syncPresets.order.length >= SYNC_PRESET_MAX) {
        showToast(`組合已達上限 ${SYNC_PRESET_MAX} 組，請先刪除不用的組合`);
        return;
    }
    const box = document.getElementById('syncPresetSlots');
    if (!box || box.querySelector('input.preset-rename')) return;
    const holder = document.createElement('button');
    holder.type = 'button';
    holder.className = 'preset-slot preset-new';
    box.appendChild(holder);
    let n = syncPresets.order.length + 1;
    while (['default', ...syncPresets.order].some(s => syncPresetLabel(s) === `組合 ${n}`)) n++;
    openPresetNameEditor(holder, `組合 ${n}`, (raw) => {
        const name = cleanSyncPresetName(raw, '');
        if (!name) return false;
        let id;
        do { id = 'P' + Date.now().toString(36) + Math.random().toString(36).slice(2, 5); } while (syncPresets.names[id]);
        syncPresets.order.push(id);
        syncPresets.names[id] = name;
        holder.remove();
        persistSyncPresets();
        showToast(`已新增組合「${name}」：按「儲存組合」選它即可存入目前畫面`);
        return true;
    }, () => holder.remove());
}

// Accepts every saved format: 1.4.2 and older ({active, names, slots: {default, A, B, C}}) and 1.4.3 (version 3).
// A preset saved in the old "預設" slot moves to a new group named 原預設, so nothing is lost.
function migrateSyncPresets(saved) {
    const result = {version: 3, active: 'default', order: [...SYNC_PRESET_BASE], names: {A: 'A', B: 'B', C: 'C'}, slots: {}};
    let changed = !saved || saved.version !== 3;
    if (!saved || typeof saved !== 'object') return {presets: result, changed: false};
    const names = (saved.names && typeof saved.names === 'object') ? saved.names : {};
    const slots = (saved.slots && typeof saved.slots === 'object') ? saved.slots : {};
    const extra = Array.isArray(saved.order) ? saved.order.filter(id => typeof id === 'string' && id && id !== 'default' && !SYNC_PRESET_BASE.includes(id)) : [];
    result.order = [...SYNC_PRESET_BASE, ...[...new Set(extra)]].slice(0, SYNC_PRESET_MAX);
    for (const slot of result.order) {
        const name = String(names[slot] || '').trim().slice(0, SYNC_PRESET_NAME_MAX);
        result.names[slot] = name || slot;
        const state = migrateSyncPresetState(slots[slot]);
        if (state) {
            if (slots[slot].version !== 2) changed = true;
            result.slots[slot] = state;
        }
    }
    const oldDefault = migrateSyncPresetState(slots.default);
    if (oldDefault && oldDefault.panes.some(Boolean)) {
        if (result.order.length < SYNC_PRESET_MAX) {
            const id = 'Pdefault';
            result.order.push(id);
            let name = '原預設';
            let n = 2;
            while (Object.values(result.names).includes(name)) name = `原預設 ${n++}`;
            result.names[id] = name;
            result.slots[id] = oldDefault;
        }
        changed = true;
    }
    result.active = result.order.includes(saved.active) ? saved.active : 'default';
    if (saved.active === 'default' && oldDefault && result.order.includes('Pdefault')) result.active = 'Pdefault';
    return {presets: result, changed};
}

async function initSyncPresets() {
    const bar = document.getElementById('syncPresetBar');
    if (!bar || bar.dataset.ready) return;
    bar.dataset.ready = '1';
    try {
        const settings = await window.pywebview?.api?.get_ui_settings?.();
        const saved = settings && settings.sync_presets;
        if (saved && typeof saved === 'object') {
            const migrated = migrateSyncPresets(saved);
            syncPresets = migrated.presets;
            if (migrated.changed) persistSyncPresets();
        }
    } catch (e) {
        showToast('讀取同步組合存檔失敗：' + (e.message || e));
    }
    syncPresetsReady = true;
    if (!document.getElementById('syncWatch')?.classList.contains('hidden-section')) autoLoadSyncPreset();
    document.getElementById('syncPresetSaveBtn')?.addEventListener('click', (e) => { e.stopPropagation(); toggleSyncPresetSavePop(); });
    document.getElementById('syncPresetSavePop')?.addEventListener('click', (e) => e.stopPropagation());
    document.getElementById('syncPresetAddBtn')?.addEventListener('click', addSyncPreset);
    const help = document.getElementById('syncPresetHelp');
    const helpPop = document.getElementById('syncPresetHelpPop');
    if (help && helpPop) {
        help.addEventListener('click', (e) => { e.stopPropagation(); helpPop.classList.toggle('hidden'); });
        helpPop.addEventListener('click', (e) => e.stopPropagation());
    }
    document.addEventListener('click', () => {
        helpPop?.classList.add('hidden');
        toggleSyncPresetSavePop(false);
    });
    paintSyncPresetBar();
    setTimeout(warmSyncPresetUrls, 4000);
}

// Resolve the embed URLs of saved presets in the background (three at a time), so the first
// switch to a preset does not wait for them.
async function warmSyncPresetUrls() {
    const seen = new Set();
    const jobs = [];
    for (const slot of syncPresets.order) {
        for (const item of (syncPresets.slots[slot]?.panes || [])) {
            if (!item || item.is_local || !item.url) continue;
            const key = `${item.url}|${item.code || ''}`;
            if (seen.has(key) || jobs.length >= 45) continue;
            seen.add(key);
            jobs.push(item);
        }
    }
    const worker = async () => {
        while (jobs.length) {
            const item = jobs.shift();
            try { await cachedEmbedUrl(item.url, item.code); } catch (e) {}
        }
    };
    await Promise.all([worker(), worker(), worker()]);
}

window.addEventListener('pywebviewready', initSyncPresets);
onDOMReady(() => { if (window.pywebview?.api) initSyncPresets(); });

// Automatic update check (1.4.3): shortly after start and every 6 hours, unless turned off in
// settings. Only the public GitHub release is queried; failures stay silent.
const AUTO_UPDATE_INTERVAL = 6 * 3600 * 1000;
let autoUpdateEnabled = true;
let skippedUpdateVersion = '';
let autoUpdateTimer = 0;
let autoUpdateStarted = false;

async function runAutoUpdateCheck() {
    if (!autoUpdateEnabled || !window.pywebview?.api?.check_for_updates) return;
    const modal = document.getElementById('updatePromptModal');
    if (modal && !modal.classList.contains('hidden')) return;
    let res = null;
    try { res = await window.pywebview.api.check_for_updates(); } catch (e) { return; }
    if (!autoUpdateEnabled || !res || !res.download_url || !res.version) return;
    if (res.version === skippedUpdateVersion) return;
    showUpdatePrompt(res);
}

function showUpdatePrompt(res) {
    const modal = document.getElementById('updatePromptModal');
    if (!modal) return;
    document.getElementById('updatePromptText').textContent = `JApp v${res.version} 已發布，要立即更新嗎？更新完成後 JApp 會自動重新啟動。`;
    document.getElementById('updatePromptNotes').textContent = res.release_notes || '無更新說明';
    modal.dataset.version = res.version;
    modal._update = res;
    modal.classList.remove('hidden');
}

function closeUpdatePrompt() {
    document.getElementById('updatePromptModal')?.classList.add('hidden');
}

function scheduleAutoUpdate() {
    clearInterval(autoUpdateTimer);
    autoUpdateTimer = 0;
    if (autoUpdateEnabled) autoUpdateTimer = setInterval(runAutoUpdateCheck, AUTO_UPDATE_INTERVAL);
}

async function initAutoUpdate() {
    if (autoUpdateStarted || !window.pywebview?.api) return;
    autoUpdateStarted = true;
    try {
        const settings = await window.pywebview.api.get_ui_settings?.();
        if (settings && settings.auto_update_check === false) autoUpdateEnabled = false;
        skippedUpdateVersion = (settings && settings.skipped_update_version) || '';
    } catch (e) {}
    const toggle = document.getElementById('autoUpdateCheckToggle');
    if (toggle) {
        toggle.checked = autoUpdateEnabled;
        toggle.addEventListener('change', () => {
            autoUpdateEnabled = toggle.checked;
            window.pywebview.api.set_ui_setting?.('auto_update_check', autoUpdateEnabled);
            scheduleAutoUpdate();
            showToast(autoUpdateEnabled ? '已開啟自動檢查更新' : '已關閉自動檢查更新');
        });
    }
    const modal = document.getElementById('updatePromptModal');
    document.getElementById('updatePromptLater')?.addEventListener('click', closeUpdatePrompt);
    document.getElementById('updatePromptSkip')?.addEventListener('click', () => {
        skippedUpdateVersion = modal.dataset.version || '';
        window.pywebview.api.set_ui_setting?.('skipped_update_version', skippedUpdateVersion);
        closeUpdatePrompt();
        showToast(`已略過 v${skippedUpdateVersion}，有更新的版本時會再提醒`);
    });
    document.getElementById('updatePromptNow')?.addEventListener('click', () => {
        const res = modal._update;
        closeUpdatePrompt();
        if (!res) return;
        // Reuse the settings page flow so its progress bar shows the download and install.
        currentUpdateInfo = res;
        document.querySelector('.nav-item[data-target="settings"]')?.click();
        const status = document.getElementById('updateStatusText');
        if (status) status.innerText = `發現新版本 v${res.version}，正在更新...`;
        document.getElementById('newVersionText') && (document.getElementById('newVersionText').innerText = 'v' + res.version);
        document.getElementById('releaseNotesText') && (document.getElementById('releaseNotesText').innerText = res.release_notes || '無更新說明');
        document.getElementById('updateInfoArea')?.classList.remove('hidden');
        startUpdate();
    });
    scheduleAutoUpdate();
    setTimeout(runAutoUpdateCheck, 8000);
}
window.addEventListener('pywebviewready', initAutoUpdate);
onDOMReady(() => { if (window.pywebview?.api) initAutoUpdate(); });
