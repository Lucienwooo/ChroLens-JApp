"""AI subtitle loader shared by every JApp player page (served together with /player_volume.js).

The player page URL carries ?code=. The script asks /subtitle_list for that code, adds the
finished subtitle files as <track> elements (zh-TW first, shown by default) and, while the
subtitle is still queued or being made, shows a small status note and checks again later.
"""

PLAYER_SUBTITLES_JS = r"""
(function () {
    if (window.__jappSubtitles) return;
    window.__jappSubtitles = true;
    const params = new URLSearchParams(location.search);
    const code = params.get('code');
    if (!code) return;
    const script = document.currentScript;
    const origin = script && script.src ? new URL(script.src).origin : location.origin;

    function note(text) {
        let box = document.getElementById('jsub-note');
        if (!box) {
            box = document.createElement('div');
            box.id = 'jsub-note';
            box.style.cssText = 'position:fixed;left:10px;top:10px;z-index:2147483000;padding:4px 10px;'
                + 'border-radius:8px;background:rgba(15,23,42,.8);color:#e2e8f0;font:12px/1.5 system-ui,sans-serif;'
                + 'pointer-events:none;transition:opacity .4s;';
            document.body.appendChild(box);
        }
        box.textContent = text;
        box.style.opacity = '1';
        clearTimeout(box._timer);
        box._timer = setTimeout(() => { box.style.opacity = '0'; }, 6000);
    }

    function addTracks(video, list) {
        const have = new Set(Array.from(video.querySelectorAll('track')).map(track => track.srclang));
        let added = false;
        list.forEach(item => {
            if (have.has(item.lang)) return;
            const track = document.createElement('track');
            track.kind = 'subtitles';
            track.srclang = item.lang;
            track.label = item.label;
            track.src = origin + item.src;
            video.appendChild(track);
            added = true;
        });
        if (added) {
            // Show the first language (zh-TW when it exists); the others stay selectable. The
            // browser may reset modes while the files load, so apply again shortly after.
            const apply = () => {
                const tracks = video.textTracks;
                for (let i = 0; i < tracks.length; i++) tracks[i].mode = i === 0 ? 'showing' : 'disabled';
            };
            apply();
            setTimeout(apply, 150);
            setTimeout(apply, 1200);
        }
        return added;
    }

    let checks = 0;
    async function check(first) {
        const video = document.querySelector('video');
        if (!video) {
            if (checks++ < 20) setTimeout(() => check(first), 500);
            return;
        }
        let info = null;
        try {
            const response = await fetch(origin + '/subtitle_list?code=' + encodeURIComponent(code), {cache: 'no-store'});
            info = await response.json();
        } catch (e) {
            return;
        }
        const list = info.languages || [];
        if (list.length) {
            if (addTracks(video, list) && !first) note('AI 字幕已完成，已載入');
            return;
        }
        if (first) {
            if (info.status === 'running') note(`AI 字幕生成中：${info.stage || ''}`);
            else if (info.status === 'queued') note(info.position ? `AI 字幕排隊中（第 ${info.position} 部）` : 'AI 字幕排隊中');
            else if (info.status === 'error') note(`AI 字幕失敗：${info.error || ''}`);
        }
        if (info.status === 'running' || info.status === 'queued') setTimeout(() => check(false), 60000);
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => check(true));
    else check(true);
})();
"""
