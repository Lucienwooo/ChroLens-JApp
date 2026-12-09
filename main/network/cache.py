import json
import os
import threading
from utils.helpers import safe_print
from constants import AVWIKI_CACHE_FILE, AVWIKI_CACHE_LOCK

class AutoSavingDict(dict):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._loaded = False

    def __setitem__(self, key, value):
        with AVWIKI_CACHE_LOCK:
            super().__setitem__(key, value)
            if self._loaded:
                save_metadata_cache()

AVWIKI_CACHE = AutoSavingDict()

def get_cache_file_path():
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    target_path = os.path.join(base_dir, AVWIKI_CACHE_FILE)
    return target_path

def load_metadata_cache():
    global AVWIKI_CACHE
    target_path = get_cache_file_path()
    candidates = [
        target_path,
        os.path.join(os.path.dirname(target_path), "..", AVWIKI_CACHE_FILE),
        AVWIKI_CACHE_FILE
    ]
    loaded_data = {}
    for path in candidates:
        try:
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        loaded_data.update(data)
        except Exception as e:
            safe_print(f"Failed to load metadata cache from {path}: {e}")
            
    with AVWIKI_CACHE_LOCK:
        AVWIKI_CACHE.update(loaded_data)
    if loaded_data:
        safe_print(f"Loaded {len(AVWIKI_CACHE)} entries from metadata cache file.")
    AVWIKI_CACHE._loaded = True

def save_metadata_cache():
    try:
        with AVWIKI_CACHE_LOCK:
            cache_copy = dict(AVWIKI_CACHE)
        target_path = get_cache_file_path()
        tmp_path = f"{target_path}.{os.getpid()}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(cache_copy, f, ensure_ascii=False, indent=2)
        try:
            os.replace(tmp_path, target_path)
        except Exception:
            if os.path.exists(tmp_path):
                try: os.remove(tmp_path)
                except: pass
    except Exception as e:
        safe_print(f"Failed to save metadata cache: {e}")

load_metadata_cache()
