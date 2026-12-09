import os
import threading

VERSION = "1.4.1"
PROXY_PORT_DEFAULT = 32569

# Cache settings
AVWIKI_CACHE_FILE = "MetadataCache.json"
AVWIKI_CACHE_LOCK = threading.RLock()

# User Agents
DEFAULT_USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'

# URLs
JAVMIX_BASE_URL = 'https://javmix.tv'
JAVGURU_BASE_URL = 'https://jav.guru'

# Inject Scripts
AUTO_PLAY_SCRIPT = """
    // Attempt to click the play button automatically
    setTimeout(() => {
        const playBtn = document.querySelector('.vjs-big-play-button') || document.querySelector('.plyr__control--overlaid');
        if (playBtn) playBtn.click();
    }, 1500);
"""

# Regexes
SEARCH_NORMAL_REGEX = r'^([a-zA-Z]{2,6})[-_\s]?(\d{3,5})$'
SEARCH_FC2_REGEX = r'^(fc2)[-_\s]?(ppv)?[-_\s]?(\d{5,8})$'
