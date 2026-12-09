"""Vertical volume control shared by every JApp player page (served at /player_volume.js).

Hovering the speaker opens a vertical slider; clicking the speaker toggles mute. Plyr players keep
their own mute button (the horizontal volume bar is hidden so the progress bar gets the width).
Players with native controls get the same speaker above the control bar and lose the native
volume control. Muted-by-default is left to each player page.
"""

PLAYER_VOLUME_JS = r"""
(function () {
    if (window.__jappVolume) return;
    window.__jappVolume = true;

    const css = `
.plyr [data-plyr="volume"], .plyr .plyr__volume input:not(.jv-range) { display: none !important; }
.plyr .plyr__volume { min-width: 0 !important; width: auto !important; max-width: none !important; }
video::-webkit-media-controls-volume-slider,
video::-webkit-media-controls-volume-control-container,
video.jv-native::-webkit-media-controls-mute-button { display: none !important; }
.jv-vol { position: relative; display: inline-flex; align-items: center; }
.jv-vol-pop { position: absolute; bottom: 100%; left: 50%; transform: translateX(-50%); display: none;
  flex-direction: column; align-items: center; gap: 6px; padding: 10px 8px 8px; margin-bottom: 4px;
  background: rgba(15, 23, 42, 0.92); border: 1px solid rgba(255, 255, 255, 0.15); border-radius: 10px;
  box-shadow: 0 8px 20px rgba(0, 0, 0, 0.5); z-index: 2147483000; }
.jv-vol-pop::after { content: ''; position: absolute; left: 0; right: 0; top: 100%; height: 10px; }
.jv-vol:hover .jv-vol-pop, .jv-vol.jv-open .jv-vol-pop, .jv-vol:focus-within .jv-vol-pop { display: flex; }
.jv-range { writing-mode: vertical-lr; direction: rtl; width: 18px; height: 110px; margin: 0;
  accent-color: #38bdf8; cursor: pointer; background: transparent; }
.plyr input.jv-range { -webkit-appearance: auto !important; appearance: auto !important; writing-mode: vertical-lr !important;
  direction: rtl !important; width: 18px !important; min-width: 18px !important; height: 110px !important;
  padding: 0 !important; border: 0 !important; border-radius: 0 !important; color: inherit !important; }
.jv-val { color: #e2e8f0; font: 600 11px/1 system-ui, sans-serif; min-width: 24px; text-align: center; }
.jv-native-wrap { position: fixed; right: 14px; bottom: 58px; z-index: 2147483000; transition: opacity 0.2s; }
.jv-native-wrap.jv-idle { opacity: 0; pointer-events: none; }
.jv-btn { width: 36px; height: 36px; border-radius: 50%; border: 0; padding: 0; cursor: pointer;
  display: inline-flex; align-items: center; justify-content: center; color: #fff;
  background: rgba(15, 23, 42, 0.75); box-shadow: 0 2px 8px rgba(0, 0, 0, 0.45); }
.jv-btn:hover { background: rgba(56, 189, 248, 0.85); }
.jv-btn svg { width: 20px; height: 20px; fill: currentColor; }
`;
    const ICON_ON = '<svg viewBox="0 0 24 24"><path d="M3 9v6h4l5 5V4L7 9H3zm13.5 3A4.5 4.5 0 0 0 14 7.97v8.05c1.48-.73 2.5-2.25 2.5-4.02zM14 3.23v2.06c2.89.86 5 3.54 5 6.71s-2.11 5.85-5 6.71v2.06c4.01-.91 7-4.49 7-8.77s-2.99-7.86-7-8.77z"/></svg>';
    const ICON_OFF = '<svg viewBox="0 0 24 24"><path d="M16.5 12A4.5 4.5 0 0 0 14 7.97v2.21l2.45 2.45c.03-.2.05-.41.05-.63zM19 12c0 .94-.2 1.82-.54 2.64l1.51 1.51A8.8 8.8 0 0 0 21 12c0-4.28-2.99-7.86-7-8.77v2.06c2.89.86 5 3.54 5 6.71zM4.27 3 3 4.27 7.73 9H3v6h4l5 5v-6.73l4.25 4.25c-.67.52-1.42.93-2.25 1.18v2.06a8.99 8.99 0 0 0 3.69-1.81L19.73 21 21 19.73l-9-9L4.27 3zM12 4 9.91 6.09 12 8.18V4z"/></svg>';

    function addStyle() {
        if (document.getElementById('jv-style')) return;
        const style = document.createElement('style');
        style.id = 'jv-style';
        style.textContent = css;
        (document.head || document.documentElement).appendChild(style);
    }

    function makePopup(video) {
        const pop = document.createElement('div');
        pop.className = 'jv-vol-pop';
        pop.innerHTML = '<input class="jv-range" type="range" min="0" max="1" step="0.02" aria-label="音量"><span class="jv-val"></span>';
        const range = pop.querySelector('input');
        const value = pop.querySelector('.jv-val');
        const sync = () => {
            const level = video.muted ? 0 : video.volume;
            range.value = String(level);
            value.textContent = Math.round(level * 100);
        };
        range.addEventListener('input', () => {
            const level = Number(range.value);
            video.volume = level;
            video.muted = level === 0;
            sync();
        });
        range.addEventListener('click', (e) => e.stopPropagation());
        pop.addEventListener('click', (e) => e.stopPropagation());
        video.addEventListener('volumechange', sync);
        sync();
        return {pop, sync};
    }

    function attachPlyr(video, container) {
        const mute = container.querySelector('.plyr__controls [data-plyr="mute"]');
        if (!mute) return false;
        if (mute.parentElement && mute.parentElement.classList.contains('jv-vol')) return true;
        if (video.__jvPop) video.removeEventListener('volumechange', video.__jvPop.sync);
        const holder = document.createElement('div');
        holder.className = 'jv-vol';
        mute.parentElement.insertBefore(holder, mute);
        holder.appendChild(mute);
        video.__jvPop = makePopup(video);
        holder.appendChild(video.__jvPop.pop);
        return true;
    }

    function attachNative(video) {
        video.classList.add('jv-native');
        const wrap = document.createElement('div');
        wrap.className = 'jv-native-wrap jv-vol';
        const button = document.createElement('button');
        button.className = 'jv-btn';
        button.type = 'button';
        button.title = '點一下靜音／取消靜音，移到上方可調整音量';
        const paint = () => { button.innerHTML = (video.muted || video.volume === 0) ? ICON_OFF : ICON_ON; };
        button.addEventListener('click', (e) => {
            e.stopPropagation();
            if (video.muted && video.volume === 0) video.volume = 0.5;
            video.muted = !video.muted;
        });
        const popup = makePopup(video);
        wrap.appendChild(popup.pop);
        wrap.appendChild(button);
        document.body.appendChild(wrap);
        video.addEventListener('volumechange', paint);
        paint();
        // Show with the native controls: on pointer movement, while paused, or while hovered.
        let timer = 0;
        const wake = () => {
            wrap.classList.remove('jv-idle');
            clearTimeout(timer);
            timer = setTimeout(() => {
                if (!video.paused && !wrap.matches(':hover')) wrap.classList.add('jv-idle');
            }, 2500);
        };
        ['mousemove', 'touchstart', 'keydown'].forEach(name => document.addEventListener(name, wake, true));
        video.addEventListener('pause', wake);
        video.addEventListener('play', wake);
        wake();
        // Native video fullscreen would hide the speaker: fullscreen the page instead.
        const onFullscreen = () => {
            if (document.fullscreenElement === video) {
                document.exitFullscreen().then(() => document.documentElement.requestFullscreen()).catch(() => {});
            }
        };
        document.addEventListener('fullscreenchange', onFullscreen);
        // Undo everything if a Plyr player later takes over this video.
        return () => {
            clearTimeout(timer);
            ['mousemove', 'touchstart', 'keydown'].forEach(name => document.removeEventListener(name, wake, true));
            video.removeEventListener('pause', wake);
            video.removeEventListener('play', wake);
            video.removeEventListener('volumechange', paint);
            video.removeEventListener('volumechange', popup.sync);
            document.removeEventListener('fullscreenchange', onFullscreen);
            video.classList.remove('jv-native');
            wrap.remove();
        };
    }

    function scan() {
        addStyle();
        document.querySelectorAll('video').forEach(video => {
            const container = video.closest('.plyr');
            if (container) {
                // Plyr is created after the page loads (HLS pages wait for the manifest), so a
                // video first seen with native controls may be wrapped later: switch it over.
                if (video.__jvNative) {
                    video.__jvNative();
                    video.__jvNative = null;
                }
                attachPlyr(video, container);
            } else if (!video.__jvNative && video.controls && !video.closest('.card-img-wrapper')) {
                video.__jvNative = attachNative(video);
            }
        });
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', scan);
    else scan();
    new MutationObserver(scan).observe(document.documentElement, {childList: true, subtree: true});
})();
"""
