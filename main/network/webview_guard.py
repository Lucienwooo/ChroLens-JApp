"""Popup and redirect guard for the pywebview (WebView2) window.

Embedded third-party players (iplayerhls, streamtape, minochinos and others used by Javmix,
jav.guru and similar sources) live in cross-origin frames, so JApp's injected window.open
overrides cannot reach them. WebView2 reports their window.open calls and target=_blank clicks
as NewWindowRequested, and pywebview's default handler then opens the ad in the default browser.
JApp itself never opens new windows, so every such request is dropped here.

Ad frames may also try to navigate the whole JApp window away (top.location = ...).
Main-frame navigations are only allowed to JApp's own pages.
"""
import threading
import urllib.parse

BLOCKED = {'popups': 0, 'navigations': 0, 'last': ''}
_lock = threading.Lock()
_installed = False

LOCAL_HOSTS = ('127.0.0.1', 'localhost', '[::1]', '::1')


def _note(kind, uri, log):
    with _lock:
        BLOCKED[kind] += 1
        BLOCKED['last'] = uri
    if log:
        try:
            log(f'[WebviewGuard] Blocked {kind[:-1]}: {uri[:160]}')
        except Exception:
            pass


def main_frame_allowed(uri):
    """True when the main window may navigate to uri (JApp's own pages only)."""
    try:
        parsed = urllib.parse.urlparse(str(uri or ''))
    except Exception:
        return False
    scheme = (parsed.scheme or '').lower()
    if scheme in ('about', 'data'):
        return True
    if scheme == 'file':
        return parsed.path.lower().endswith('/index.html')
    if scheme in ('http', 'https'):
        return (parsed.hostname or '').lower() in LOCAL_HOSTS
    return False


def _set(args, name, value):
    try:
        setattr(args, name, value)
    except Exception:
        getattr(args, 'set_' + name)(value)


def install(log=None):
    """Patch pywebview's EdgeChrome browser class. Safe to call more than once."""
    global _installed
    if _installed:
        return True
    try:
        from webview.platforms import edgechromium
    except Exception:
        return False
    edge = getattr(edgechromium, 'EdgeChrome', None)
    if edge is None:
        return False

    def on_new_window_request(self, sender, args):
        _set(args, 'Handled', True)
        try:
            uri = str(args.Uri)
        except Exception:
            uri = ''
        _note('popups', uri, log)

    def on_navigation_starting(sender, args):
        try:
            uri = str(args.Uri)
        except Exception:
            return
        if not main_frame_allowed(uri):
            _set(args, 'Cancel', True)
            _note('navigations', uri, log)

    original_ready = edge.on_webview_ready

    def on_webview_ready(self, sender, args):
        original_ready(self, sender, args)
        try:
            if args.IsSuccess:
                sender.CoreWebView2.NavigationStarting += on_navigation_starting
        except Exception as error:
            if log:
                log(f'[WebviewGuard] Could not watch navigations: {error}')

    edge.on_new_window_request = on_new_window_request
    edge.on_webview_ready = on_webview_ready
    _installed = True
    return True
