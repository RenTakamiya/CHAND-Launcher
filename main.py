import os
import json
import platform
import subprocess
import tempfile
import webbrowser
import base64
import hashlib
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

import psutil
import webview


APP_DATA_DIR = Path(os.getenv("APPDATA") or Path.home()) / "CHAND_Launcher"
APP_DATA_DIR.mkdir(parents=True, exist_ok=True)

# Paylaşırken True yap: kendi ayar/görsellerin yerine ayrı paylaşım dosyası açılır.
CLEAN_START_FOR_SHARE = True
CONFIG_PATH = (
    APP_DATA_DIR / "launcher_config_shared.json"
    if CLEAN_START_FOR_SHARE
    else APP_DATA_DIR / "launcher_config.json"
)

COLOR_THEME_LABELS = {
    "green": "Yeşil",
    "blue": "Mavi",
    "pink": "Pembe",
    "purple": "Mor",
    "tohka": "Koyu Mor",
}


def make_stable_id(prefix: str, value: str) -> str:
    digest = hashlib.sha256(value.encode("utf-8", errors="ignore")).hexdigest()[:10]
    return f"{prefix}_{digest}"


def file_to_data_uri(file_path: Path) -> str:
    if not file_path.exists() or not file_path.is_file():
        return ""
    ext = file_path.suffix.lower().lstrip(".")
    mime_map = {
        "jpg": "jpeg",
        "jpeg": "jpeg",
        "png": "png",
        "webp": "webp",
        "gif": "gif",
        "ico": "x-icon",
    }
    mime = mime_map.get(ext, "png")
    try:
        data = base64.b64encode(file_path.read_bytes()).decode("ascii")
        return f"data:image/{mime};base64,{data}"
    except Exception:
        return ""


class LauncherAPI:
    def __init__(self):
        self._window = None
        psutil.cpu_percent(interval=None)
        for p in psutil.process_iter(["cpu_percent"]):
            try:
                _ = p.info.get("cpu_percent")
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

        net = psutil.net_io_counters()
        self._last_recv = net.bytes_recv
        self._last_sent = net.bytes_sent
        self._last_net_time = datetime.now().timestamp()
        self._boot_time = psutil.boot_time()
        self._history_logs = []
        self._last_history_ts = 0.0
        self._config = self._load_config()

    def _default_char_media(self) -> dict:
        return {
            theme_key: {"bg_uri": "", "avatar_uri": ""}
            for theme_key in COLOR_THEME_LABELS
        }

    def _load_config(self) -> dict:
        default_cfg = {
            "language": "tr",
            "theme": "purple",
            "auto_bg_color": True,
            "glass_opacity": 42,
            "username": "CHAND",
            "greeting_desc": "",
            "theme_quote": "",
            "weather_city": "",
            "weather_lat": None,
            "weather_lon": None,
            "weather_region": "",
            "weather_country": "",
            "custom_apps": [],
            "note": "",
            "bg_uri": "",
            "avatar_uri": "",
            "character_media": self._default_char_media(),
            "saved_images": [],
        }

        if CONFIG_PATH.exists():
            try:
                data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    default_cfg.update(data)
            except Exception:
                pass

        if default_cfg.get("language") not in ("tr", "en", "fr", "ja"):
            default_cfg["language"] = "tr"

        merged_media = self._default_char_media()
        saved_media = default_cfg.get("character_media")
        if isinstance(saved_media, dict):
            for k, v in saved_media.items():
                if k in merged_media and isinstance(v, dict):
                    merged_media[k] = {
                        "bg_uri": v.get("bg_uri") or "",
                        "avatar_uri": v.get("avatar_uri") or "",
                    }
        default_cfg["character_media"] = merged_media

        saved_imgs = default_cfg.get("saved_images")
        if not isinstance(saved_imgs, list) or not saved_imgs:
            legacy = default_cfg.get("media_gallery")
            saved_imgs = legacy if isinstance(legacy, list) else []

        seen_uris = set()
        normalized_imgs = []
        for item in saved_imgs:
            if not isinstance(item, dict):
                continue
            uri = item.get("uri", "")
            if not uri or uri in seen_uris:
                continue
            seen_uris.add(uri)
            normalized_imgs.append({
                "id": item.get("id") or make_stable_id("saved", uri),
                "label": item.get("label") or "Görsel",
                "tag": item.get("tag") or "GENEL",
                "uri": uri,
                "saved_at": item.get("saved_at") or datetime.now().strftime("%d.%m.%Y %H:%M"),
            })
        default_cfg["saved_images"] = normalized_imgs[:30]

        if default_cfg.get("theme") not in COLOR_THEME_LABELS:
            default_cfg["theme"] = "purple"

        custom_apps = default_cfg.get("custom_apps")
        if isinstance(custom_apps, list):
            for app in custom_apps:
                if isinstance(app, dict):
                    app.setdefault("icon_uri", "")

        return default_cfg

    def _save_config(self):
        try:
            CONFIG_PATH.write_text(
                json.dumps(self._config, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    def _extract_windows_icon_data_uri(self, target_path: str) -> str:
        if os.name != "nt":
            return ""
        raw = (target_path or "").strip().strip('"')
        if not raw or raw.startswith(("http://", "https://")):
            return ""
        p = Path(os.path.expandvars(raw))
        if not p.exists():
            return ""
        if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico"):
            return file_to_data_uri(p)

        tmp_png = Path(tempfile.gettempdir()) / f"chand_icon_{make_stable_id('ico', str(p))}.png"
        esc = str(p).replace("'", "''")
        out_esc = str(tmp_png).replace("'", "''")
        ps = (
            "Add-Type -AssemblyName System.Drawing; "
            f"$p = '{esc}'; "
            "if ($p.ToLower().EndsWith('.lnk')) { "
            "  $sh = New-Object -ComObject WScript.Shell; "
            "  $tp = $sh.CreateShortcut($p).TargetPath; "
            "  if ($tp -and (Test-Path $tp)) { $p = $tp } "
            "} "
            "$ico = [System.Drawing.Icon]::ExtractAssociatedIcon($p); "
            "if ($ico -ne $null) { "
            "  $bmp = $ico.ToBitmap(); "
            f"  $bmp.Save('{out_esc}', [System.Drawing.Imaging.ImageFormat]::Png); "
            "  $bmp.Dispose(); $ico.Dispose(); "
            "}"
        )
        try:
            subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                capture_output=True,
                timeout=6,
                check=False,
            )
            if tmp_png.exists() and tmp_png.stat().st_size > 0:
                uri = file_to_data_uri(tmp_png)
                tmp_png.unlink(missing_ok=True)
                return uri
        except Exception:
            pass
        return ""

    def _pick_image_file(self) -> tuple[str, str]:
        if not self._window:
            return "", ""
        try:
            file_types = ("Image Files (*.png;*.jpg;*.jpeg;*.webp;*.gif)", "All files (*.*)")
            result = self._window.create_file_dialog(
                webview.OPEN_DIALOG,
                allow_multiple=False,
                file_types=file_types,
            )
            if not result:
                return "", ""
            p = Path(result[0])
            return file_to_data_uri(p), p.stem
        except Exception:
            return "", ""

    def _save_image_to_library(self, label: str, uri: str, tag: str = "GENEL"):
        if not uri:
            return
        imgs = self._config.get("saved_images", [])
        existing = [item for item in imgs if item.get("uri") != uri]
        existing.insert(0, {
            "id": make_stable_id("saved", uri),
            "label": label or "Görsel",
            "tag": (tag or "GENEL").upper(),
            "uri": uri,
            "saved_at": datetime.now().strftime("%d.%m.%Y %H:%M"),
        })
        self._config["saved_images"] = existing[:30]

    def save_image_to_archive(self, tag: str = "GENEL"):
        uri, label = self._pick_image_file()
        if not uri:
            return {"ok": False, "msg": "Görsel seçilmedi."}
        self._save_image_to_library(label, uri, tag)
        self._save_config()
        return {
            "ok": True,
            "msg": f"'{label}' kalıcı görsel arşivine kaydedildi.",
            "saved_images": self._config["saved_images"],
        }

    def delete_saved_image(self, image_id: str):
        self._config["saved_images"] = [
            item for item in self._config.get("saved_images", []) if item.get("id") != image_id
        ]
        self._save_config()
        return {
            "ok": True,
            "msg": "Görsel arşivden silindi.",
            "saved_images": self._config["saved_images"],
        }

    def choose_background_image(self, theme_key: str = ""):
        uri, label = self._pick_image_file()
        if not uri:
            return {"ok": False, "msg": "Görsel seçilmedi."}
        active_theme = theme_key if theme_key in COLOR_THEME_LABELS else self._config.get("theme", "purple")
        color_label = COLOR_THEME_LABELS.get(active_theme, active_theme).upper()
        self._config["bg_uri"] = uri
        self._config["auto_bg_color"] = True
        char_media = self._config.setdefault("character_media", self._default_char_media())
        char_media.setdefault(active_theme, {"bg_uri": "", "avatar_uri": ""})
        char_media[active_theme]["bg_uri"] = uri
        self._save_image_to_library(f"{color_label} - {label}", uri, color_label)
        self._save_config()
        return {
            "ok": True,
            "msg": "Arka plan kalıcı olarak kaydedildi.",
            "bg_uri": uri,
            "character_media": char_media,
            "saved_images": self._config["saved_images"],
        }

    def apply_gallery_media(self, media_id: str, mode: str = "bg"):
        gallery = self._config.get("saved_images", [])
        chosen = next((item for item in gallery if item.get("id") == media_id), None)
        if not chosen:
            return {"ok": False, "msg": "Görsel bulunamadı."}
        uri = chosen.get("uri", "")
        active_theme = self._config.get("theme", "purple")
        char_media = self._config.setdefault("character_media", self._default_char_media())
        char_media.setdefault(active_theme, {"bg_uri": "", "avatar_uri": ""})

        if mode == "avatar":
            self._config["avatar_uri"] = uri
            char_media[active_theme]["avatar_uri"] = uri
            msg = f"'{chosen.get('label')}' avatar olarak ayarlandı."
        else:
            self._config["bg_uri"] = uri
            self._config["auto_bg_color"] = True
            char_media[active_theme]["bg_uri"] = uri
            msg = f"'{chosen.get('label')}' arka plan olarak ayarlandı."

        self._save_config()
        return {
            "ok": True,
            "msg": msg,
            "bg_uri": self._config["bg_uri"],
            "avatar_uri": self._config["avatar_uri"],
            "character_media": char_media,
        }

    def clear_background_image(self, theme_key: str = ""):
        active_theme = theme_key if theme_key in COLOR_THEME_LABELS else self._config.get("theme", "purple")
        self._config["bg_uri"] = ""
        char_media = self._config.setdefault("character_media", self._default_char_media())
        if active_theme in char_media:
            char_media[active_theme]["bg_uri"] = ""
        self._save_config()
        return {"ok": True, "msg": "Arka plan görseli sıfırlandı.", "bg_uri": "", "character_media": char_media}

    def choose_avatar_image(self, theme_key: str = ""):
        uri, label = self._pick_image_file()
        if not uri:
            return {"ok": False, "msg": "Fotoğraf seçilmedi."}
        active_theme = theme_key if theme_key in COLOR_THEME_LABELS else self._config.get("theme", "purple")
        color_label = COLOR_THEME_LABELS.get(active_theme, active_theme).upper()
        self._config["avatar_uri"] = uri
        char_media = self._config.setdefault("character_media", self._default_char_media())
        char_media.setdefault(active_theme, {"bg_uri": "", "avatar_uri": ""})
        char_media[active_theme]["avatar_uri"] = uri
        self._save_image_to_library(f"{color_label} - {label}", uri, color_label)
        self._save_config()
        return {
            "ok": True,
            "msg": "Profil fotoğrafı kalıcı olarak kaydedildi.",
            "avatar_uri": uri,
            "character_media": char_media,
            "saved_images": self._config["saved_images"],
        }

    def clear_avatar_image(self, theme_key: str = ""):
        active_theme = theme_key if theme_key in COLOR_THEME_LABELS else self._config.get("theme", "purple")
        self._config["avatar_uri"] = ""
        char_media = self._config.setdefault("character_media", self._default_char_media())
        if active_theme in char_media:
            char_media[active_theme]["avatar_uri"] = ""
        self._save_config()
        return {"ok": True, "msg": "Varsayılan hilal ikonuna dönüldü.", "avatar_uri": "", "character_media": char_media}

    def get_config(self):
        return self._config

    def save_language_pref(self, lang: str):
        chosen = lang if lang in ("tr", "en", "fr", "ja") else "tr"
        self._config["language"] = chosen
        self._save_config()
        return {"ok": True, "language": chosen}

    def detect_current_location(self):
        providers = [
            ("https://ipapi.co/json/", lambda d: (
                d.get("city"), d.get("region"), d.get("country_name"), d.get("latitude"), d.get("longitude")
            )),
            ("http://ip-api.com/json/?fields=status,city,regionName,country,lat,lon", lambda d: (
                d.get("city"), d.get("regionName"), d.get("country"), d.get("lat"), d.get("lon")
            ) if d.get("status") == "success" else (None, None, None, None, None)),
        ]
        for url, parser in providers:
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "CHAND-Launcher/1.0"})
                with urllib.request.urlopen(req, timeout=5) as r:
                    data = json.loads(r.read().decode("utf-8"))
                city, region, country, lat, lon = parser(data)
                if lat is not None and lon is not None and city:
                    place = {
                        "name": str(city).strip(),
                        "admin1": str(region or "").strip(),
                        "country": str(country or "").strip(),
                        "lat": float(lat),
                        "lon": float(lon),
                    }
                    self.save_weather_location(place)
                    return {"ok": True, "place": place}
            except Exception:
                continue
        return {"ok": False, "msg": "Konum algılanamadı."}

    def search_weather_locations(self, query: str, lang: str = ""):
        q = (query or "").strip()
        if len(q) < 2:
            return {"ok": False, "results": []}
        lang_code = lang if lang in ("tr", "en", "fr", "ja") else (self._config.get("language") or "tr")

        def _fetch(lcode):
            url = f"https://geocoding-api.open-meteo.com/v1/search?name={urllib.parse.quote(q)}&count=8&language={lcode}"
            with urllib.request.urlopen(url, timeout=6) as r:
                data = json.loads(r.read().decode("utf-8"))
            return data.get("results") or []

        try:
            raw = _fetch(lang_code)
            if not raw and lang_code != "en":
                raw = _fetch("en")
            results = []
            for item in raw:
                results.append({
                    "name": item.get("name") or q,
                    "admin1": item.get("admin1") or "",
                    "country": item.get("country") or "",
                    "country_code": item.get("country_code") or "",
                    "lat": item.get("latitude"),
                    "lon": item.get("longitude"),
                })
            return {"ok": True, "results": results}
        except Exception:
            return {"ok": False, "results": []}

    def save_weather_location(self, place: dict):
        if not isinstance(place, dict):
            return {"ok": False}
        self._config["weather_city"] = (place.get("name") or "").strip()
        self._config["weather_region"] = (place.get("admin1") or "").strip()
        self._config["weather_country"] = (place.get("country") or "").strip()
        self._config["weather_lat"] = place.get("lat")
        self._config["weather_lon"] = place.get("lon")
        self._save_config()
        return {"ok": True}

    def get_weather_by_city(self, city: str = "", lang: str = ""):
        lang_code = lang if lang in ("tr", "en", "fr", "ja") else (self._config.get("language") or "tr")
        lat = self._config.get("weather_lat")
        lon = self._config.get("weather_lon")
        target = (city or self._config.get("weather_city") or "").strip()
        region = self._config.get("weather_region") or ""
        country = self._config.get("weather_country") or ""

        if (lat is None or lon is None) and not target:
            return {"ok": False, "code": "no_city", "city": ""}

        try:
            if lat is None or lon is None:
                q_city = urllib.parse.quote(target)
                geo_url = f"https://geocoding-api.open-meteo.com/v1/search?name={q_city}&count=1&language={lang_code}"
                with urllib.request.urlopen(geo_url, timeout=6) as r:
                    geo = json.loads(r.read().decode("utf-8"))
                results = geo.get("results") or []
                if not results and lang_code != "en":
                    geo_url_en = f"https://geocoding-api.open-meteo.com/v1/search?name={q_city}&count=1&language=en"
                    with urllib.request.urlopen(geo_url_en, timeout=6) as r:
                        geo = json.loads(r.read().decode("utf-8"))
                    results = geo.get("results") or []
                if not results:
                    return {"ok": False, "code": "not_found", "city": target}
                place = results[0]
                lat, lon = place["latitude"], place["longitude"]
                target = place.get("name") or target
                region = place.get("admin1") or ""
                country = place.get("country") or ""

            wx_url = (
                f"https://api.open-meteo.com/v1/forecast"
                f"?latitude={lat}&longitude={lon}"
                f"&current=temperature_2m,relative_humidity_2m,wind_speed_10m,weather_code"
                f"&timezone=auto"
            )
            with urllib.request.urlopen(wx_url, timeout=6) as r:
                wx = json.loads(r.read().decode("utf-8"))

            current = wx.get("current") or {}
            temp = current.get("temperature_2m")
            code = current.get("weather_code", 0)
            humidity = current.get("relative_humidity_2m")
            wind = current.get("wind_speed_10m")
            obs_time = current.get("time") or ""
            if temp is None:
                return {"ok": False, "code": "error", "city": target}

            return {
                "ok": True,
                "city": target,
                "region": region,
                "country": country,
                "temp": round(float(temp)),
                "code": int(code),
                "humidity": round(float(humidity)) if humidity is not None else None,
                "wind_kmh": round(float(wind)) if wind is not None else None,
                "observed_at": obs_time.replace("T", " ")[-5:] if obs_time else datetime.now().strftime("%H:%M"),
                "source": "Open-Meteo",
            }
        except Exception:
            return {"ok": False, "code": "error", "city": target}

    def save_theme_pref(self, theme_name: str, auto_bg_color: bool = True, apply_char_media: bool = False):
        key = theme_name if theme_name in COLOR_THEME_LABELS else "purple"
        self._config["theme"] = key
        self._config["auto_bg_color"] = bool(auto_bg_color)
        if apply_char_media:
            c_entry = self._config.get("character_media", {}).get(key, {})
            if c_entry.get("bg_uri"):
                self._config["bg_uri"] = c_entry["bg_uri"]
            if c_entry.get("avatar_uri"):
                self._config["avatar_uri"] = c_entry["avatar_uri"]
        self._save_config()
        return {
            "ok": True,
            "bg_uri": self._config.get("bg_uri", ""),
            "avatar_uri": self._config.get("avatar_uri", ""),
        }

    def save_glass_opacity(self, opacity_val: int):
        clamped = max(5, min(75, int(opacity_val)))
        self._config["glass_opacity"] = clamped
        self._save_config()
        return {"ok": True, "glass_opacity": clamped}

    def save_profile_prefs(self, username: str, greeting_desc: str, note: str, theme_quote: str = ""):
        clean_user = (username or "").strip() or "CHAND"
        clean_desc = (greeting_desc or "").strip()
        clean_quote = (theme_quote or "").strip()
        self._config["username"] = clean_user
        self._config["greeting_desc"] = clean_desc
        self._config["theme_quote"] = clean_quote
        self._config["note"] = note or ""
        self._save_config()
        return {
            "ok": True,
            "msg": "Profil, söz ve not kaydedildi.",
            "username": clean_user,
            "greeting_desc": clean_desc,
            "theme_quote": clean_quote,
        }

    def search_pc_files(self, query: str, scope: str = "user"):
        q = (query or "").strip().lower()
        if len(q) < 2:
            return {"ok": False, "msg": "En az 2 karakter yaz.", "results": []}

        home = Path.home()
        if scope == "downloads":
            roots = [home / "Downloads"]
        elif scope == "desktop":
            roots = [home / "Desktop"]
        elif scope == "documents":
            roots = [home / "Documents"]
        elif scope == "drive_c" and os.name == "nt":
            roots = [Path("C:\\")]
        else:
            roots = [home / "Desktop", home / "Downloads", home / "Documents"]

        skip_dirs = {
            "node_modules", ".git", "appdata", "windows", "programdata",
            "__pycache__", "$recycle.bin", "system volume information",
        }
        results = []
        visited = 0
        max_visits = 25000 if scope == "drive_c" else 12000

        for root in roots:
            if not root.exists():
                continue
            for current, dirs, files in os.walk(root):
                dirs[:] = [
                    d for d in dirs
                    if d.lower() not in skip_dirs and not d.startswith(".")
                ]
                for fname in files:
                    visited += 1
                    if visited > max_visits:
                        break
                    if q in fname.lower():
                        fpath = Path(current) / fname
                        try:
                            size_kb = round(fpath.stat().st_size / 1024, 1)
                        except Exception:
                            size_kb = 0.0
                        results.append({
                            "name": fname,
                            "path": str(fpath),
                            "size_kb": size_kb,
                        })
                        if len(results) >= 40:
                            return {"ok": True, "msg": f"{len(results)} sonuç bulundu.", "results": results}
                if visited > max_visits:
                    break

        return {"ok": True, "msg": f"{len(results)} sonuç bulundu.", "results": results}

    def open_pc_file(self, file_path: str, reveal_folder: bool = False):
        raw = (file_path or "").strip().strip('"')
        p = Path(os.path.normpath(raw)) if raw else Path("")
        if not raw or not p.exists():
            return {"ok": False, "msg": "Dosya bulunamadı."}
        try:
            if os.name == "nt":
                if reveal_folder:
                    subprocess.Popen(["explorer", "/select,", str(p)])
                else:
                    os.startfile(str(p))
            else:
                target = str(p.parent if reveal_folder else p)
                cmd = "open" if platform.system() == "Darwin" else "xdg-open"
                subprocess.Popen([cmd, target])
            return {"ok": True, "msg": "Açıldı."}
        except Exception as e:
            return {"ok": False, "msg": f"Açılamadı: {e}"}

    def add_custom_app(self, name: str, target: str, badge: str = "", color: str = "#9333ea"):
        clean_name = (name or "").strip()
        clean_target = (target or "").strip()
        if not clean_name or not clean_target:
            return {"ok": False, "msg": "Uygulama adı ve yol/link gerekli."}

        clean_badge = (badge or clean_name[:2]).strip().upper()[:2]
        app_id = make_stable_id("custom", f"{clean_name}_{clean_target}")
        icon_uri = self._extract_windows_icon_data_uri(clean_target)
        entry = {
            "id": app_id,
            "name": clean_name,
            "target": clean_target,
            "badge": clean_badge,
            "color": color or "#9333ea",
            "icon_uri": icon_uri,
        }
        self._config["custom_apps"].append(entry)
        self._save_config()
        return {"ok": True, "msg": f"{clean_name} eklendi.", "apps": self._config["custom_apps"]}

    def remove_custom_app(self, app_id: str):
        self._config["custom_apps"] = [
            a for a in self._config.get("custom_apps", []) if a.get("id") != app_id
        ]
        self._save_config()
        return {"ok": True, "msg": "Kısayol kaldırıldı.", "apps": self._config["custom_apps"]}

    def set_window(self, window):
        self._window = window

    def minimize_window(self):
        if self._window:
            self._window.minimize()

    def toggle_maximize(self):
        if self._window:
            self._window.toggle_fullscreen()

    def close_window(self):
        self._save_config()
        if self._window:
            self._window.destroy()

    def _collect_all_processes(self, limit: int = 80):
        procs = []
        for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_info"]):
            try:
                name = p.info.get("name") or ""
                if not name:
                    continue
                mem_info = p.info.get("memory_info")
                mem_mb = round((mem_info.rss if mem_info else 0) / (1024 * 1024), 1)
                cpu_val = round(float(p.info.get("cpu_percent") or 0.0), 1)
                procs.append({
                    "pid": p.info["pid"],
                    "name": name,
                    "cpu": cpu_val,
                    "ram_mb": mem_mb,
                })
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        procs.sort(key=lambda x: (x["ram_mb"], x["cpu"]), reverse=True)
        return procs[:limit]

    def get_system_stats(self):
        cpu = round(psutil.cpu_percent(interval=None))
        mem = psutil.virtual_memory()
        ram = round(mem.percent)
        disk_path = "C:\\" if os.name == "nt" else "/"
        dsk = psutil.disk_usage(disk_path)
        disk = round(dsk.percent)

        now_ts = datetime.now().timestamp()
        uptime_sec = max(0, int(now_ts - self._boot_time))
        boot_at = datetime.fromtimestamp(self._boot_time).strftime("%H:%M")
        net = psutil.net_io_counters()
        dt = max(0.5, now_ts - self._last_net_time)
        dl_kbps = round((net.bytes_recv - self._last_recv) / 1024 / dt, 1)
        ul_kbps = round((net.bytes_sent - self._last_sent) / 1024 / dt, 1)
        self._last_recv = net.bytes_recv
        self._last_sent = net.bytes_sent
        self._last_net_time = now_ts

        all_procs = self._collect_all_processes(80)

        if now_ts - self._last_history_ts >= 10:
            self._last_history_ts = now_ts
            stamp = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
            for item in all_procs[:4]:
                self._history_logs.insert(0, {
                    "time": stamp,
                    "name": item["name"],
                    "pid": item["pid"],
                    "cpu": f"{item['cpu']}%",
                    "ram": f"{item['ram_mb']} MB",
                    "net": f"↓{dl_kbps} / ↑{ul_kbps} KB/s",
                })
            self._history_logs = self._history_logs[:40]

        alerts = []
        if cpu >= 85:
            alerts.append({"level": "warn", "val": cpu})
        if ram >= 85:
            alerts.append({"level": "ram", "val": ram})
        if disk >= 90:
            alerts.append({"level": "disk", "val": disk})

        return {
            "cpu": cpu,
            "ram": ram,
            "disk": disk,
            "uptime_sec": uptime_sec,
            "boot_at": boot_at,
            "dl_kbps": dl_kbps,
            "ul_kbps": ul_kbps,
            "ram_used_gb": round(mem.used / (1024 ** 3), 1),
            "ram_total_gb": round(mem.total / (1024 ** 3), 1),
            "disk_free_gb": round(dsk.free / (1024 ** 3), 1),
            "disk_total_gb": round(dsk.total / (1024 ** 3), 1),
            "cores": psutil.cpu_count(logical=True) or 4,
            "process_count": len(psutil.pids()),
            "processes": all_procs,
            "history": self._history_logs,
            "alerts": alerts,
        }

    def kill_process(self, pid: int):
        try:
            proc = psutil.Process(int(pid))
            name = proc.name()
            proc.terminate()
            return {"ok": True, "msg": f"{name} (PID {pid}) kapatıldı."}
        except Exception as e:
            return {"ok": False, "msg": f"İşlem kapatılamadı: {e}"}

    def get_system_info(self):
        os_name = f"{platform.system()} {platform.release()}"
        proc = platform.processor() or platform.machine() or "Bilinmiyor"
        if len(proc) > 30:
            proc = proc[:30] + "..."
        total_ram_gb = round(psutil.virtual_memory().total / (1024 ** 3))
        disk_path = "C:\\" if os.name == "nt" else "/"
        total_disk_gb = round(psutil.disk_usage(disk_path).total / (1024 ** 3))
        return {
            "os": os_name,
            "cpu_name": proc,
            "ram_total": f"{total_ram_gb} GB",
            "disk_total": f"{total_disk_gb} GB",
            "user": os.getenv("USERNAME") or os.getenv("USER") or "CHAND",
        }

    def launch_app(self, app_id: str):
        local_appdata = os.getenv("LOCALAPPDATA", "")
        appdata = os.getenv("APPDATA", "")
        program_files = os.getenv("ProgramFiles", r"C:\Program Files")
        program_files_x86 = os.getenv("ProgramFiles(x86)", r"C:\Program Files (x86)")

        for custom in self._config.get("custom_apps", []):
            if custom.get("id") == app_id:
                target = custom.get("target", "")
                try:
                    if target.startswith(("http://", "https://")):
                        webbrowser.open(target)
                    elif os.name == "nt" and os.path.exists(target):
                        subprocess.Popen([target])
                    elif os.name == "nt":
                        os.startfile(target)
                    else:
                        subprocess.Popen(target, shell=True)
                    return {"ok": True, "msg": f"{custom.get('name')} başlatıldı."}
                except Exception as e:
                    return {"ok": False, "msg": f"Başlatılamadı: {e}"}

        targets = {
            "discord": [os.path.join(local_appdata, "Discord", "Update.exe")],
            "spotify": [os.path.join(appdata, "Spotify", "Spotify.exe"), "spotify:"],
            "vscode": [
                os.path.join(local_appdata, "Programs", "Microsoft VS Code", "Code.exe"),
                os.path.join(program_files, "Microsoft VS Code", "Code.exe"),
                "code",
            ],
            "steam": [os.path.join(program_files_x86, "Steam", "steam.exe"), "steam://open/main"],
            "youtube": ["https://www.youtube.com"],
            "chrome": [
                os.path.join(program_files, "Google", "Chrome", "Application", "chrome.exe"),
                os.path.join(program_files_x86, "Google", "Chrome", "Application", "chrome.exe"),
                "https://www.google.com",
            ],
            "github": ["https://github.com"],
            "terminal": ["wt.exe", "cmd.exe"],
            "taskmgr": ["taskmgr.exe"],
            "snipping": ["snippingtool.exe"],
        }

        for item in targets.get(app_id, []):
            try:
                if item.startswith(("http://", "https://")):
                    webbrowser.open(item)
                    return {"ok": True, "msg": f"{app_id} tarayıcıda açıldı."}
                if item.endswith(":"):
                    os.startfile(item)
                    return {"ok": True, "msg": f"{app_id} başlatıldı."}
                if app_id == "discord" and os.path.exists(item):
                    subprocess.Popen([item, "--processStart", "Discord.exe"])
                    return {"ok": True, "msg": "Discord başlatılıyor..."}
                if os.path.exists(item):
                    subprocess.Popen([item])
                    return {"ok": True, "msg": f"{app_id} başlatıldı."}
            except Exception:
                continue

        try:
            subprocess.Popen(app_id, shell=True)
            return {"ok": True, "msg": f"{app_id} çalıştırıldı."}
        except Exception as e:
            return {"ok": False, "msg": f"Başlatılamadı: {e}"}

    def power_action(self, action: str):
        if os.name == "nt":
            if action == "restart":
                os.system("shutdown /r /t 3")
                return "restart"
            elif action == "shutdown":
                os.system("shutdown /s /t 3")
                return "shutdown"
        else:
            if action == "restart":
                os.system("reboot")
            elif action == "shutdown":
                os.system("shutdown -h now")
        return "ok"


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>CHAND Launcher</title>
<style>
  :root {
    --bg-base: rgba(8, 6, 16, 0.42);
    --bg-gradient: linear-gradient(135deg, rgba(10, 6, 22, 0.48) 0%, rgba(28, 12, 56, 0.42) 55%, rgba(52, 16, 88, 0.36) 100%);
    --bg-glow-1: rgba(168, 85, 247, 0.24);
    --bg-glow-2: rgba(126, 34, 206, 0.16);
    --sidebar-bg: rgba(10, 7, 22, 0.46);
    --panel-bg: rgba(14, 9, 28, 0.46);
    --tile-bg: rgba(22, 14, 42, 0.42);
    --border-glow: rgba(216, 180, 254, 0.28);
    --border-strong: rgba(243, 232, 255, 0.68);
    --accent: #a855f7;
    --accent-bright: #e9d5ff;
    --accent-soft: rgba(168, 85, 247, 0.26);
    --quote-font: Georgia, 'Trebuchet MS', 'Segoe UI', sans-serif;
    --text-main: #ffffff;
    --text-muted: #e2e8f0;
    --text-shadow: 0 2px 10px rgba(0, 0, 0, 0.92);
  }

  * { box-sizing: border-box; margin: 0; padding: 0; user-select: none; font-family: 'Segoe UI', system-ui, -apple-system, sans-serif; }
  body { width: 100vw; height: 100vh; overflow: hidden; background-color: #090614; color: var(--text-main); position: relative; }
  .bg-layer { position: fixed; inset: 0; z-index: -2; background-image: radial-gradient(circle at 78% 28%, var(--bg-glow-1), transparent 46%), radial-gradient(circle at 22% 82%, var(--bg-glow-2), transparent 50%), var(--bg-gradient); background-size: cover; background-position: center; }
  .glass-tint { position: fixed; inset: 0; z-index: -1; background: var(--bg-base); transition: background 0.2s ease; }
  .app-shell { display: grid; grid-template-columns: 242px 1fr; width: 100%; height: 100%; border: 1px solid rgba(255, 255, 255, 0.12); }

  .sidebar { display: flex; flex-direction: column; justify-content: space-between; padding: 22px 16px 18px; border-right: 1px solid var(--border-glow); background: var(--sidebar-bg); }
  .brand { text-align: center; margin-bottom: 18px; }
  .moon-emblem { position: relative; width: 70px; height: 70px; margin: 0 auto 8px; border-radius: 50%; background: radial-gradient(circle at 30% 30%, rgba(255, 255, 255, 0.24), var(--accent-soft) 58%, rgba(12, 6, 26, 0.56)); border: 1px solid var(--border-strong); box-shadow: 0 0 24px var(--bg-glow-1); display: flex; align-items: center; justify-content: center; overflow: hidden; }
  .moon-emblem img { width: 100%; height: 100%; object-fit: cover; }
  .brand h1 { font-size: 20px; letter-spacing: 4.5px; font-weight: 800; color: #fff; text-shadow: var(--text-shadow); }
  .brand span { display: inline-block; margin-top: 2px; font-size: 11px; color: var(--accent-bright); letter-spacing: 2px; text-transform: uppercase; text-shadow: var(--text-shadow); }

  .nav-list { display: flex; flex-direction: column; gap: 6px; }
  .nav-item { display: flex; align-items: center; gap: 12px; padding: 10px 16px; border-radius: 999px; color: #f8fafc; font-size: 13.5px; font-weight: 500; cursor: pointer; border: 1px solid transparent; text-shadow: var(--text-shadow); transition: background 0.16s ease, border-color 0.16s ease; }
  .nav-item svg { width: 16px; height: 16px; stroke: var(--accent-bright); flex-shrink: 0; }
  .nav-item:hover { background: var(--accent-soft); border-color: var(--border-glow); }
  .nav-item.active { background: var(--accent-soft); border-color: var(--border-strong); }

  .sidebar-bottom { display: flex; flex-direction: column; gap: 10px; }
  .uptime-box { background: var(--panel-bg); border: 1px solid var(--border-glow); border-radius: 16px; padding: 11px 14px; display: flex; flex-direction: column; gap: 3px; text-shadow: var(--text-shadow); }
  .uptime-lbl { font-size: 10.5px; letter-spacing: 0.8px; text-transform: none; color: var(--accent-bright); font-weight: 600; }
  .uptime-val { font-size: 15px; font-weight: 700; color: #fff; }
  .uptime-sub { font-size: 10.5px; color: var(--text-muted); }
  .version-bar { display: flex; align-items: center; justify-content: space-between; padding: 10px 14px; border-radius: 14px; background: var(--panel-bg); border: 1px solid var(--border-glow); font-size: 11px; color: var(--text-muted); text-shadow: var(--text-shadow); }
  .status-dot { width: 8px; height: 8px; border-radius: 50%; background: #34d399; box-shadow: 0 0 8px #34d399; }

  .main-area { display: flex; flex-direction: column; padding: 16px 26px 20px; overflow-y: auto; }
  .topbar { display: flex; align-items: center; justify-content: space-between; margin-bottom: 14px; -webkit-app-region: drag; }
  .search-box { -webkit-app-region: no-drag; display: flex; align-items: center; justify-content: space-between; width: 430px; padding: 9px 16px; border-radius: 999px; background: var(--panel-bg); border: 1px solid var(--border-glow); }
  .search-box input { background: transparent; border: none; outline: none; color: #fff; font-size: 13px; width: 100%; margin-left: 10px; user-select: text; }
  .kbd-badge { font-size: 11px; padding: 3px 9px; border-radius: 8px; background: var(--accent-soft); border: 1px solid var(--border-glow); color: var(--accent-bright); white-space: nowrap; }

  .window-controls { -webkit-app-region: no-drag; display: flex; gap: 8px; }
  .win-btn { width: 32px; height: 32px; border-radius: 10px; border: 1px solid rgba(255, 255, 255, 0.18); background: var(--panel-bg); color: #f8fafc; cursor: pointer; font-size: 13px; }
  .win-btn:hover { background: var(--accent); }
  .win-btn.close:hover { background: rgba(225, 29, 72, 0.88); }

  .tab-view { display: none; flex-direction: column; gap: 15px; }
  .tab-view.active { display: flex; }

  .hero-row { display: flex; align-items: center; justify-content: space-between; gap: 14px; flex-wrap: wrap; }
  .hero-widgets { display: flex; align-items: stretch; gap: 12px; }
  .welcome-box { display: flex; align-items: center; gap: 18px; }
  .avatar-ring { width: 94px; height: 94px; border-radius: 50%; padding: 3px; background: linear-gradient(135deg, var(--accent-bright), var(--accent)); box-shadow: 0 0 22px var(--bg-glow-1); flex-shrink: 0; }
  .avatar-inner { width: 100%; height: 100%; border-radius: 50%; background: rgba(16, 9, 32, 0.56); display: flex; align-items: center; justify-content: center; overflow: hidden; }
  .avatar-inner img { width: 100%; height: 100%; object-fit: cover; }

  .welcome-text .sub { font-size: 15px; color: #f8fafc; text-shadow: var(--text-shadow); }
  .welcome-text h2 { font-size: 38px; font-weight: 800; letter-spacing: 3.5px; line-height: 1.08; color: #ffffff; text-shadow: 0 4px 18px rgba(0, 0, 0, 0.94); }
  .welcome-text .desc { font-size: 13px; color: var(--accent-bright); margin-top: 4px; text-shadow: var(--text-shadow); }

  .weather-card { position: relative; min-width: 235px; max-width: 270px; padding: 12px 16px; border-radius: 20px; background: var(--panel-bg); border: 1px solid var(--border-glow); cursor: pointer; transition: border-color 0.2s ease, transform 0.2s ease; }
  .weather-card:hover { border-color: var(--border-strong); }
  .weather-top { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
  .weather-temp { font-size: 24px; font-weight: 800; line-height: 1.05; text-shadow: var(--text-shadow); }
  .weather-cond { font-size: 12px; font-weight: 600; color: #fff; text-shadow: var(--text-shadow); }
  .weather-loc { font-size: 11px; color: var(--accent-bright); text-shadow: var(--text-shadow); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 190px; }
  .weather-meta { display: flex; justify-content: space-between; gap: 8px; margin-top: 8px; padding-top: 7px; border-top: 1px solid rgba(255,255,255,0.12); font-size: 10.5px; color: var(--text-muted); text-shadow: var(--text-shadow); }
  .live-pill { display: inline-flex; align-items: center; gap: 5px; font-size: 10px; font-weight: 700; color: #a7f3d0; }
  .live-dot { width: 6px; height: 6px; border-radius: 50%; background: #34d399; box-shadow: 0 0 6px #34d399; }

  .clock-card { background: var(--panel-bg); border: 1px solid var(--border-glow); border-radius: 20px; padding: 14px 24px; text-align: right; display: flex; flex-direction: column; justify-content: center; }
  .clock-time { font-size: 31px; font-weight: 700; letter-spacing: 1.5px; text-shadow: var(--text-shadow); }
  .clock-date { font-size: 12px; color: var(--accent-bright); margin-top: 2px; text-shadow: var(--text-shadow); }

  .glass-card { background: var(--panel-bg); border: 1px solid var(--border-glow); border-radius: 20px; padding: 16px 18px; }
  .metrics-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; max-width: 720px; }
  .metric-top { display: flex; align-items: center; gap: 12px; margin-bottom: 6px; }
  .metric-icon { width: 38px; height: 38px; border-radius: 12px; background: var(--accent-soft); border: 1px solid var(--border-glow); display: flex; align-items: center; justify-content: center; }
  .metric-label { font-size: 11px; color: var(--text-muted); letter-spacing: 1.2px; font-weight: 600; text-shadow: var(--text-shadow); }
  .metric-val { font-size: 22px; font-weight: 700; text-shadow: var(--text-shadow); }
  .sparkline { width: 100%; height: 38px; display: block; }

  .apps-panel { max-width: 720px; }
  .panel-header { display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px; font-size: 14px; font-weight: 600; text-shadow: var(--text-shadow); }
  .panel-header a { font-size: 12px; color: var(--accent-bright); cursor: pointer; }

  .apps-grid { display: grid; grid-template-columns: repeat(6, 1fr); gap: 10px; }
  .app-tile { position: relative; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 8px; padding: 13px 6px; border-radius: 16px; background: var(--tile-bg); border: 1px solid var(--border-glow); cursor: pointer; text-align: center; transition: background 0.16s ease, border-color 0.16s ease; }
  .app-tile:hover { background: var(--accent-soft); border-color: var(--border-strong); }
  .app-badge { width: 38px; height: 38px; border-radius: 12px; display: flex; align-items: center; justify-content: center; font-weight: 800; font-size: 15px; color: #fff; }
  .app-icon-img { width: 38px; height: 38px; border-radius: 12px; object-fit: cover; }
  .app-tile span { font-size: 11.5px; color: #ffffff; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 88px; text-shadow: var(--text-shadow); }
  .del-badge { position: absolute; top: 5px; right: 6px; font-size: 11px; color: #fca5a5; background: rgba(15, 10, 28, 0.72); border-radius: 6px; padding: 1px 5px; cursor: pointer; }

  .bottom-grid { display: grid; grid-template-columns: 1fr 1.25fr 1.15fr; gap: 14px; margin-top: auto; }
  .card-title { display: flex; align-items: center; gap: 8px; font-size: 13px; font-weight: 600; margin-bottom: 10px; color: #fff; text-shadow: var(--text-shadow); }

  .power-btn { width: 100%; display: flex; align-items: center; gap: 10px; padding: 10px 13px; border-radius: 12px; border: 1px solid var(--border-glow); background: var(--tile-bg); color: #f8fafc; font-size: 12px; font-weight: 500; cursor: pointer; margin-bottom: 8px; text-shadow: var(--text-shadow); transition: all 0.16s ease; }
  .power-btn:hover { background: var(--accent-soft); border-color: var(--border-strong); }
  .power-btn.danger:hover { background: rgba(225, 29, 72, 0.34); border-color: #fb7185; }

  .theme-chip-row { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 10px; }
  .theme-chip { display: inline-flex; align-items: center; gap: 8px; padding: 9px 15px; border-radius: 14px; border: 1px solid var(--border-glow); background: var(--tile-bg); color: #fff; font-size: 12.5px; font-weight: 600; cursor: pointer; text-shadow: var(--text-shadow); transition: all 0.16s ease; }
  .theme-chip:hover { border-color: var(--border-strong); transform: translateY(-1px); }
  .theme-chip.active-theme { background: var(--accent-soft); border-color: var(--border-strong); box-shadow: 0 0 18px var(--bg-glow-1); }
  .theme-swatch { width: 11px; height: 11px; border-radius: 50%; box-shadow: 0 0 8px currentColor; }

  .sys-table { width: 100%; font-size: 12px; border-collapse: collapse; text-shadow: var(--text-shadow); }
  .sys-table td { padding: 4px 0; }
  .sys-table td:first-child { color: var(--text-muted); }
  .sys-table td:last-child { color: #fff; font-weight: 500; }

  .quote-card-main { display: flex; flex-direction: column; justify-content: space-between; min-height: 110px; }
  .quote-card-main p { font-family: var(--quote-font); font-size: 20px; line-height: 1.35; font-style: italic; font-weight: 600; color: #ffffff; text-shadow: var(--text-shadow); }

  .search-toolbar { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
  .task-toolbar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; justify-content: space-between; margin-bottom: 10px; }
  .task-filter-input { padding: 9px 13px; border-radius: 12px; border: 1px solid var(--border-glow); background: rgba(10, 7, 22, 0.58); color: #fff; font-size: 12.5px; outline: none; min-width: 220px; user-select: text; }
  .task-filter-input:focus { border-color: var(--border-strong); }
  .sort-btn { padding: 8px 14px; border-radius: 12px; border: 1px solid var(--border-glow); background: var(--tile-bg); color: #f8fafc; font-size: 12px; font-weight: 500; cursor: pointer; text-shadow: var(--text-shadow); white-space: nowrap; }
  .sort-btn.active { background: var(--accent-soft); border-color: var(--border-strong); color: #fff; }

  .table-scroll { max-height: 440px; overflow-y: auto; border-radius: 14px; border: 1px solid rgba(255,255,255,0.08); }
  .monitor-table { width: 100%; border-collapse: collapse; font-size: 12px; }
  .monitor-table th { text-align: left; padding: 9px 12px; color: var(--accent-bright); border-bottom: 1px solid var(--border-glow); font-weight: 600; position: sticky; top: 0; background: rgba(12, 8, 24, 0.92); }
  .monitor-table td { padding: 8px 12px; border-bottom: 1px solid rgba(255, 255, 255, 0.08); color: #f8fafc; text-shadow: var(--text-shadow); }

  .kill-btn { padding: 4px 10px; border-radius: 8px; border: 1px solid rgba(251, 113, 133, 0.55); background: rgba(225, 29, 72, 0.34); color: #fecdd3; font-size: 11px; cursor: pointer; }
  .kill-btn:hover { background: rgba(225, 29, 72, 0.65); }

  .form-row { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; align-items: center; }
  .note-area { width: 100%; min-height: 85px; margin-top: 8px; padding: 10px 12px; border-radius: 12px; border: 1px solid var(--border-glow); background: rgba(10, 7, 22, 0.58); color: #fff; font-size: 12.5px; resize: vertical; outline: none; user-select: text; }

  .slider-wrap { display: flex; align-items: center; gap: 12px; margin-top: 12px; }
  .slider-wrap input[type="range"] { width: 240px; accent-color: var(--accent); cursor: pointer; }

  .gallery-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(155px, 1fr)); gap: 10px; margin-top: 12px; }
  .gallery-card { background: var(--tile-bg); border: 1px solid var(--border-glow); border-radius: 14px; padding: 8px; display: flex; flex-direction: column; gap: 6px; }
  .gallery-thumb { width: 100%; height: 80px; border-radius: 10px; object-fit: cover; }
  .gallery-title { font-size: 11.5px; color: #fff; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .gallery-meta { font-size: 10px; color: var(--accent-bright); }
  .gallery-btns { display: flex; gap: 5px; flex-wrap: wrap; }

  .modal-backdrop { position: fixed; inset: 0; background: rgba(5, 3, 12, 0.78); display: none; align-items: center; justify-content: center; z-index: 1000; }
  .modal-backdrop.open { display: flex; }
  .modal-box { width: 450px; max-width: 92vw; background: rgba(16, 10, 32, 0.96); border: 1px solid var(--border-strong); border-radius: 22px; padding: 22px; }
  .modal-box h3 { font-size: 16px; margin-bottom: 8px; }
  .modal-box p { font-size: 12.5px; color: var(--text-muted); margin-bottom: 14px; }
  .place-list { display: flex; flex-direction: column; gap: 7px; max-height: 250px; overflow-y: auto; margin-top: 10px; }
  .place-item { display: flex; justify-content: space-between; align-items: center; padding: 10px 12px; border-radius: 12px; background: var(--tile-bg); border: 1px solid var(--border-glow); cursor: pointer; font-size: 12.5px; }
  .place-item:hover { border-color: var(--border-strong); background: var(--accent-soft); }
  .modal-actions { display: flex; gap: 10px; justify-content: flex-end; margin-top: 14px; }
  .modal-btn { padding: 9px 18px; border-radius: 12px; border: 1px solid var(--border-glow); background: var(--tile-bg); color: #fff; font-size: 12.5px; cursor: pointer; }
  .modal-btn.confirm { background: var(--accent); font-weight: 600; }

  .toast { position: fixed; bottom: 20px; right: 24px; padding: 11px 18px; border-radius: 14px; background: rgba(14, 9, 28, 0.92); border: 1px solid var(--border-strong); color: #fff; font-size: 13px; opacity: 0; pointer-events: none; transition: opacity 0.2s ease; z-index: 999; }
  .toast.show { opacity: 1; }
</style>
</head>
<body>

<div class="bg-layer" id="bgLayer"></div>
<div class="glass-tint" id="glassTint"></div>

<div class="app-shell">
  <aside class="sidebar">
    <div>
      <div class="brand">
        <div class="moon-emblem" id="brandLogoBox">
          <svg width="40" height="40" viewBox="0 0 32 32" fill="none">
            <path d="M25.5 19.2A10.8 10.8 0 0 1 12.8 6.5a10.8 10.8 0 1 0 12.7 12.7Z" fill="#f3e8ff"/>
          </svg>
        </div>
        <h1 id="sidebarBrandTitle">CHAND</h1>
        <span>Launcher</span>
      </div>

      <nav class="nav-list">
        <div class="nav-item active" onclick="switchTab('overview', this)">
          <svg viewBox="0 0 24 24" fill="none" stroke-width="2"><path d="M3 10.5L12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1v-9.5Z"/></svg>
          <span id="navOverview">Genel Bakış</span>
        </div>
        <div class="nav-item" onclick="switchTab('apps', this)">
          <svg viewBox="0 0 24 24" fill="none" stroke-width="2"><rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/></svg>
          <span id="navApps">Uygulamalar</span>
        </div>
        <div class="nav-item" onclick="switchTab('processes', this)">
          <svg viewBox="0 0 24 24" fill="none" stroke-width="2"><path d="M4 6h16M4 12h16M4 18h10"/><circle cx="19" cy="18" r="2"/></svg>
          <span id="navProcesses">Süreçler</span>
        </div>
        <div class="nav-item" onclick="switchTab('system', this)">
          <svg viewBox="0 0 24 24" fill="none" stroke-width="2"><rect x="2" y="4" width="20" height="14" rx="2"/><path d="M8 21h8M12 18v3"/></svg>
          <span id="navSystem">Sistem &amp; İzleme</span>
        </div>
        <div class="nav-item" onclick="switchTab('settings', this)">
          <svg viewBox="0 0 24 24" fill="none" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.2a1.7 1.7 0 0 0-1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.2a1.7 1.7 0 0 0 1.5-1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.2a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l.1.1a1.7 1.7 0 0 0-.3 1.8V9c0 .7.4 1.3 1.5 1.5H21a2 2 0 1 1 0 4h-.2c-.7 0-1.3.4-1.4 1.5Z"/></svg>
          <span id="navSettings">Ayarlar</span>
        </div>
        <div class="nav-item" onclick="switchTab('theme', this)">
          <svg viewBox="0 0 24 24" fill="none" stroke-width="2"><path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z"/></svg>
          <span id="navTheme">Yüklediklerim</span>
        </div>
      </nav>
    </div>

    <div class="sidebar-bottom">
      <div class="uptime-box">
        <span class="uptime-lbl" id="uptimeLabel">Açık Kalma Süresi</span>
        <span class="uptime-val" id="uptimeValue">--</span>
        <span class="uptime-sub" id="bootAtSub"></span>
      </div>
      <div class="version-bar">
        <span>CHAND Launcher<br><small>Version 1.0.0</small></span>
        <span class="status-dot"></span>
      </div>
    </div>
  </aside>

  <main class="main-area">
    <header class="topbar">
      <div class="search-box">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#e9d5ff" stroke-width="2.2"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>
        <input id="searchInput" type="text" placeholder="Uygulama ara..." oninput="filterApps(this.value)" />
        <span class="kbd-badge">Ctrl + K</span>
      </div>
      <div class="window-controls">
        <button class="win-btn" onclick="pywebview.api.minimize_window()">─</button>
        <button class="win-btn" onclick="pywebview.api.toggle_maximize()">□</button>
        <button class="win-btn close" onclick="openExitModal()">✕</button>
      </div>
    </header>

    <section id="tab-overview" class="tab-view active">
      <div class="hero-row">
        <div class="welcome-box">
          <div class="avatar-ring">
            <div class="avatar-inner" id="heroAvatarBox">
              <svg width="46" height="46" viewBox="0 0 32 32" fill="none">
                <path d="M25.5 19.2A10.8 10.8 0 0 1 12.8 6.5a10.8 10.8 0 1 0 12.7 12.7Z" fill="#f3e8ff"/>
              </svg>
            </div>
          </div>
          <div class="welcome-text">
            <div class="sub" id="welcomeSub">Tekrar hoş geldin,</div>
            <h2 id="userNameTitle">CHAND ✦</h2>
            <div class="desc" id="greetingDescText"></div>
          </div>
        </div>

        <div class="hero-widgets">
          <div class="weather-card" id="weatherWidget" onclick="openWeatherModal()">
            <div class="weather-top">
              <span id="weatherIcon" style="font-size:26px;">🌤️</span>
              <div style="text-align:right;min-width:0;">
                <div class="weather-temp" id="weatherTemp">--°C</div>
                <div class="weather-cond" id="weatherCondLabel"></div>
                <div class="weather-loc" id="weatherCityLabel">Konum seç</div>
              </div>
            </div>
            <div class="weather-meta">
              <span class="live-pill"><span class="live-dot"></span><span id="weatherLiveLabel">Open-Meteo</span></span>
              <span id="weatherDetailMeta">--</span>
            </div>
          </div>

          <div class="clock-card">
            <div class="clock-time" id="clockTime">00:00</div>
            <div class="clock-date" id="clockDate">...</div>
          </div>
        </div>
      </div>

      <div class="metrics-grid">
        <div class="glass-card">
          <div class="metric-top">
            <div class="metric-icon">🔲</div>
            <div><div class="metric-label">CPU</div><div class="metric-val" id="cpuVal">0%</div></div>
          </div>
          <svg class="sparkline" viewBox="0 0 200 40" preserveAspectRatio="none"><path id="cpuPath" fill="none" stroke="#e9d5ff" stroke-width="2.4" stroke-linecap="round" d="M0,25 L200,25" /></svg>
        </div>

        <div class="glass-card">
          <div class="metric-top">
            <div class="metric-icon">🎞️</div>
            <div><div class="metric-label">RAM</div><div class="metric-val" id="ramVal">0%</div></div>
          </div>
          <svg class="sparkline" viewBox="0 0 200 40" preserveAspectRatio="none"><path id="ramPath" fill="none" stroke="#c084fc" stroke-width="2.4" stroke-linecap="round" d="M0,25 L200,25" /></svg>
        </div>

        <div class="glass-card">
          <div class="metric-top">
            <div class="metric-icon">💾</div>
            <div><div class="metric-label">DISK</div><div class="metric-val" id="diskVal">0%</div></div>
          </div>
          <svg class="sparkline" viewBox="0 0 200 40" preserveAspectRatio="none"><path id="diskPath" fill="none" stroke="#f0abfc" stroke-width="2.4" stroke-linecap="round" d="M0,25 L200,25" /></svg>
        </div>
      </div>

      <div class="glass-card apps-panel">
        <div class="panel-header">
          <span id="myAppsLabel">✦ Uygulamalarım</span>
          <a id="viewAllLink" onclick="switchTab('apps', document.querySelectorAll('.nav-item')[1])">Tümünü Gör →</a>
        </div>
        <div class="apps-grid" id="quickAppsGrid">
          <div class="app-tile" data-name="discord" onclick="openApp('discord', 'Discord')"><div class="app-badge" style="background:linear-gradient(135deg,#5865F2,#404EED);">D</div><span>Discord</span></div>
          <div class="app-tile" data-name="spotify" onclick="openApp('spotify', 'Spotify')"><div class="app-badge" style="background:linear-gradient(135deg,#1ED760,#15803D);">S</div><span>Spotify</span></div>
          <div class="app-tile" data-name="vscode" onclick="openApp('vscode', 'VS Code')"><div class="app-badge" style="background:linear-gradient(135deg,#0098FF,#0066B8);">VS</div><span>VS Code</span></div>
          <div class="app-tile" data-name="steam" onclick="openApp('steam', 'Steam')"><div class="app-badge" style="background:linear-gradient(135deg,#2a475e,#171a21);">ST</div><span>Steam</span></div>
          <div class="app-tile" data-name="youtube" onclick="openApp('youtube', 'YouTube')"><div class="app-badge" style="background:linear-gradient(135deg,#FF0033,#B91C1C);">▶</div><span>YouTube</span></div>
          <div class="app-tile" data-name="chrome" onclick="openApp('chrome', 'Chrome')"><div class="app-badge" style="background:linear-gradient(135deg,#F59E0B,#DC2626);">C</div><span>Chrome</span></div>
        </div>
      </div>

      <div class="bottom-grid">
        <div class="glass-card">
          <div class="card-title" id="quickPowerTitle">⚡ Hızlı Erişim</div>
          <button class="power-btn" id="restartBtn" onclick="openPowerModal('restart')">🔄 Bilgisayarı Yeniden Başlat</button>
          <button class="power-btn danger" id="shutdownBtn" onclick="openPowerModal('shutdown')">⏻ Bilgisayarı Kapat</button>
        </div>

        <div class="glass-card">
          <div class="card-title" id="sysInfoTitle">ℹ️ Sistem Bilgileri</div>
          <table class="sys-table">
            <tr><td id="lblOs">İşletim Sistemi</td><td id="infoOs">: ...</td></tr>
            <tr><td id="lblCpu">İşlemci</td><td id="infoCpu">: ...</td></tr>
            <tr><td id="lblRam">RAM</td><td id="infoRam">: ...</td></tr>
            <tr><td id="lblNet">Ağ Hızı</td><td id="infoNet">: ↓0 / ↑0 KB/s</td></tr>
          </table>
        </div>

        <div class="glass-card quote-card-main">
          <div class="card-title" id="quoteCardTitle">❝ Tema Sözü</div>
          <p id="themeQuoteText"></p>
          <span id="mainQuoteAuthor" style="text-align:right;font-size:11px;font-weight:600;color:var(--accent-bright);"></span>
        </div>
      </div>
    </section>

    <section id="tab-apps" class="tab-view">
      <div class="glass-card">
        <div class="panel-header"><span id="appsTabTitle">💠 Uygulamalar ve Kısayollar</span></div>
        <div class="apps-grid" id="allAppsGrid" style="grid-template-columns: repeat(4, 1fr);">
          <div class="app-tile" data-name="discord" onclick="openApp('discord', 'Discord')"><div class="app-badge" style="background:linear-gradient(135deg,#5865F2,#404EED);">D</div><span>Discord</span></div>
          <div class="app-tile" data-name="spotify" onclick="openApp('spotify', 'Spotify')"><div class="app-badge" style="background:linear-gradient(135deg,#1ED760,#15803D);">S</div><span>Spotify</span></div>
          <div class="app-tile" data-name="vscode" onclick="openApp('vscode', 'VS Code')"><div class="app-badge" style="background:linear-gradient(135deg,#0098FF,#0066B8);">VS</div><span>Visual Studio Code</span></div>
          <div class="app-tile" data-name="steam" onclick="openApp('steam', 'Steam')"><div class="app-badge" style="background:linear-gradient(135deg,#2a475e,#171a21);">ST</div><span>Steam</span></div>
          <div class="app-tile" data-name="youtube" onclick="openApp('youtube', 'YouTube')"><div class="app-badge" style="background:linear-gradient(135deg,#FF0033,#B91C1C);">▶</div><span>YouTube</span></div>
          <div class="app-tile" data-name="chrome" onclick="openApp('chrome', 'Chrome')"><div class="app-badge" style="background:linear-gradient(135deg,#F59E0B,#DC2626);">C</div><span>Google Chrome</span></div>
          <div class="app-tile" data-name="github" onclick="openApp('github', 'GitHub')"><div class="app-badge" style="background:linear-gradient(135deg,#334155,#0f172a);">GH</div><span>GitHub</span></div>
          <div class="app-tile" data-name="terminal" onclick="openApp('terminal', 'Terminal')"><div class="app-badge" style="background:linear-gradient(135deg,#9333ea,#4c1d95);">&gt;_</div><span>Terminal</span></div>
          <div class="app-tile" data-name="taskmgr" onclick="openApp('taskmgr', 'Task Manager')"><div class="app-badge" style="background:linear-gradient(135deg,#0ea5e9,#0369a1);">GY</div><span id="appTaskmgrLabel">Görev Yöneticisi</span></div>
          <div class="app-tile" data-name="snipping" onclick="openApp('snipping', 'Snipping')"><div class="app-badge" style="background:linear-gradient(135deg,#ec4899,#9d174d);">✂</div><span id="appSnippingLabel">Ekran Alıntısı</span></div>
        </div>

        <div class="form-row">
          <input id="newAppName" class="task-filter-input" style="min-width:160px;" type="text" placeholder="App name..." />
          <input id="newAppTarget" class="task-filter-input" style="min-width:250px;" type="text" placeholder="C:\...\App.exe or https://..." />
          <button class="sort-btn active" id="addShortcutBtn" onclick="addCustomAppUI()">+ Add</button>
        </div>
      </div>

      <div class="glass-card">
        <div class="panel-header"><span id="fileSearchTitle">📁 PC Dosya Arama ve Açma</span></div>
        <div class="search-toolbar">
          <input id="pcFileQuery" class="task-filter-input" style="flex:1;min-width:200px;" type="text" placeholder="download" onkeydown="if(event.key==='Enter') searchPcFilesUI()" />
          <select id="pcFileScope" class="task-filter-input" style="min-width:210px;">
            <option value="user" id="scopeUser">Masaüstü / İndirilenler / Belgeler</option>
            <option value="downloads" id="scopeDownloads">İndirilenler</option>
            <option value="desktop" id="scopeDesktop">Masaüstü</option>
            <option value="documents" id="scopeDocuments">Belgeler</option>
            <option value="drive_c" id="scopeDriveC">C: Sürücüsü</option>
          </select>
          <button class="sort-btn active" id="fileSearchBtn" onclick="searchPcFilesUI()">Ara</button>
        </div>
        <div class="table-scroll" style="max-height:320px;margin-top:12px;">
          <table class="monitor-table">
            <thead><tr><th id="thFile">Dosya</th><th id="thKind">Tür</th><th id="thPath">Yol</th><th id="thSize">Boyut</th><th id="thAction">İşlem</th></tr></thead>
            <tbody id="pcFileResultsBody"></tbody>
          </table>
        </div>
      </div>
    </section>

    <section id="tab-processes" class="tab-view">
      <div class="glass-card">
        <div class="task-toolbar">
          <div class="card-title" style="margin:0;"><span id="procTabTitle">📊 Çalışan Uygulamalar ve Süreçler</span> (<span id="procCount">0</span>)</div>
          <div style="display:flex; gap:6px; flex-wrap:wrap; align-items:center;">
            <input id="procFilter" class="task-filter-input" type="text" placeholder="..." oninput="renderProcessTable()" />
            <button id="heavyOnlyBtn" class="sort-btn" onclick="toggleHeavyFilter()">Yüksek Kaynak</button>
            <button id="sortRamBtn" class="sort-btn active" onclick="setSort('ram')">RAM</button>
            <button id="sortCpuBtn" class="sort-btn" onclick="setSort('cpu')">CPU</button>
            <button id="sortNameBtn" class="sort-btn" onclick="setSort('name')">Name</button>
          </div>
        </div>
        <div class="table-scroll" style="max-height:540px;">
          <table class="monitor-table">
            <thead><tr><th id="thProcName">Uygulama / Süreç</th><th>PID</th><th>CPU</th><th>RAM</th><th id="thProcAction">İşlem</th></tr></thead>
            <tbody id="procTableBody"></tbody>
          </table>
        </div>
      </div>
    </section>

    <section id="tab-system" class="tab-view">
      <div class="metrics-grid" style="max-width:100%;">
        <div class="glass-card"><div class="card-title" id="sysCardCpu">🔲 İşlemci</div><p style="font-size:13px;color:var(--text-muted);"><span id="sysCoresLbl">Çekirdek</span>: <b id="sysCores" style="color:#fff;">-</b> | <span id="sysLoadLbl">Yük</span>: <b id="sysCpuDetail" style="color:var(--accent-bright);">0%</b></p></div>
        <div class="glass-card"><div class="card-title" id="sysCardMem">🎞️ Bellek ve Ağ</div><p style="font-size:13px;color:var(--text-muted);">RAM: <b id="sysRamDetail" style="color:#fff;">-</b> | <span id="sysNetLbl">Ağ</span>: <b id="sysNetDetail" style="color:var(--accent-bright);">-</b></p></div>
        <div class="glass-card"><div class="card-title" id="sysCardAlert">🛡️ Güvenlik ve Kaynak Alarmları</div><div id="alertsList" style="font-size:12.5px;color:#f8fafc;">-</div></div>
      </div>

      <div class="glass-card">
        <div class="panel-header"><span id="historyTitle">🕒 Geçmiş Kullanım Kayıtları</span></div>
        <div class="table-scroll">
          <table class="monitor-table">
            <thead><tr><th id="thHistTime">Zaman</th><th id="thHistApp">Uygulama</th><th>PID</th><th>CPU</th><th>RAM</th><th id="thHistNet">Ağ</th></tr></thead>
            <tbody id="historyTableBody"></tbody>
          </table>
        </div>
      </div>
    </section>

    <section id="tab-settings" class="tab-view">
      <div class="glass-card">
        <div class="card-title">🌐 Dil / Language</div>
        <div class="form-row" style="margin-top:4px;">
          <button id="langBtn-tr" class="sort-btn active" onclick="changeLanguageUI('tr')">Türkçe</button>
          <button id="langBtn-en" class="sort-btn" onclick="changeLanguageUI('en')">English</button>
          <button id="langBtn-fr" class="sort-btn" onclick="changeLanguageUI('fr')">Français</button>
          <button id="langBtn-ja" class="sort-btn" onclick="changeLanguageUI('ja')">日本語</button>
        </div>
      </div>

      <div class="glass-card">
        <div class="card-title" id="profileCardTitle">👤 Profil, Karşılama, Tema Sözü &amp; Not</div>
        <div class="form-row" style="margin-top:4px;">
          <input id="profileUserInput" class="task-filter-input" style="min-width:160px;" type="text" placeholder="CHAND" />
          <input id="greetingDescInput" class="task-filter-input" style="min-width:220px;" type="text" placeholder="..." />
          <input id="themeQuoteInput" class="task-filter-input" style="min-width:220px;" type="text" placeholder="..." />
        </div>
        <textarea id="quickNoteInput" class="note-area" placeholder="..."></textarea>
        <div class="form-row">
          <button class="sort-btn active" id="saveAllBtn" onclick="saveProfileAndNoteUI()">Kaydet</button>
        </div>
      </div>

      <div class="glass-card">
        <div class="card-title" id="avatarCardTitle">🖼️ Profil Fotoğrafı</div>
        <div class="form-row">
          <button class="sort-btn active" id="changeAvatarBtn" onclick="changeAvatarPhoto()">Değiştir</button>
          <button class="sort-btn" id="resetAvatarBtn" onclick="resetAvatarPhoto()">Sıfırla</button>
        </div>
      </div>
    </section>

    <section id="tab-theme" class="tab-view">
      <div class="glass-card" id="clipboardDropZone" tabindex="0" style="outline:none;">
        <div class="panel-header">
          <span id="clipboardTitle">📋 Pano Görselleri</span>
          <button class="sort-btn" id="clipboardClearBtn" onclick="clearSessionClips()">Temizle</button>
        </div>
        <div id="clipboardClipsGrid" class="gallery-grid" style="margin-top:6px;"></div>
      </div>

      <div class="glass-card">
        <div class="card-title" id="themeCardTitle">📌 Renk Teması &amp; Arka Plan</div>
        <div class="theme-chip-row">
          <button id="themeBtn-green" class="theme-chip" onclick="applyTheme('green', true, false)"><span class="theme-swatch" style="background:#10b981;color:#10b981;"></span><span id="themeLbl-green">Yeşil</span></button>
          <button id="themeBtn-blue" class="theme-chip" onclick="applyTheme('blue', true, false)"><span class="theme-swatch" style="background:#3b82f6;color:#3b82f6;"></span><span id="themeLbl-blue">Mavi</span></button>
          <button id="themeBtn-pink" class="theme-chip" onclick="applyTheme('pink', true, false)"><span class="theme-swatch" style="background:#ec4899;color:#ec4899;"></span><span id="themeLbl-pink">Pembe</span></button>
          <button id="themeBtn-purple" class="theme-chip" onclick="applyTheme('purple', true, false)"><span class="theme-swatch" style="background:#a855f7;color:#a855f7;"></span><span id="themeLbl-purple">Mor</span></button>
          <button id="themeBtn-tohka" class="theme-chip" onclick="applyTheme('tohka', true, false)"><span class="theme-swatch" style="background:#7e22ce;color:#7e22ce;"></span><span id="themeLbl-tohka">Koyu Mor</span></button>
        </div>

        <div class="slider-wrap">
          <span style="font-size:12.5px;"><span id="opacityLbl">Cam Koyuluğu</span>: <b id="opacityLabel">%42</b></span>
          <input id="glassOpacitySlider" type="range" min="5" max="75" value="42" oninput="onOpacityChange(this.value)" onchange="saveOpacityValue(this.value)" />
        </div>

        <div class="form-row">
          <button class="sort-btn active" id="saveArchiveBtn" onclick="saveImageToArchiveUI()">+ Arşive Kaydet</button>
          <button class="sort-btn" id="pickBgBtn" onclick="changeBackgroundImage()">+ Arka Plan Seç</button>
          <button class="sort-btn" id="recolorBgBtn" onclick="reapplyAutoColorFromBg()">Renk Al</button>
          <button class="sort-btn" id="resetBgBtn" onclick="resetBackgroundImage()">Sıfırla</button>
        </div>
      </div>

      <div class="glass-card">
        <div class="panel-header"><span>🗂️ <span id="savedGalleryTitle">Kayıtlı Görsellerim</span> (<span id="savedCountLabel">0</span>)</span></div>
        <div class="gallery-grid" id="mediaGalleryGrid"></div>
      </div>
    </section>
  </main>
</div>

<div class="modal-backdrop" id="weatherModal">
  <div class="modal-box">
    <h3 id="weatherModalTitle">🌍 Canlı Hava Durumu — İl / İlçe / Şehir</h3>
    <p id="weatherModalDesc">Şehir veya ilçe yaz; tek sonuç varsa otomatik seçilir, istersen anlık konumunu kullan.</p>
    <div class="search-toolbar">
      <input id="weatherSearchInput" class="task-filter-input" style="flex:1;min-width:0;" type="text" placeholder="Paris, Tokyo, London..." onkeydown="if(event.key==='Enter') searchWeatherPlacesUI()" />
      <button class="sort-btn active" id="weatherSearchBtn" onclick="searchWeatherPlacesUI()">Ara</button>
    </div>
    <div class="form-row" style="margin-top:8px;">
      <button class="sort-btn" id="weatherGeoBtn" onclick="detectAndRefreshWeather()">📍 Anlık Konum</button>
      <button class="sort-btn" id="weatherRefreshBtn" onclick="refreshWeather(true).then(() => showToast('OK'))">↻ Yenile</button>
    </div>
    <div class="place-list" id="weatherPlaceList"></div>
    <div class="modal-actions">
      <button class="modal-btn" id="weatherCloseBtn" onclick="closeWeatherModal()">Kapat</button>
    </div>
  </div>
</div>

<div class="modal-backdrop" id="confirmModal">
  <div class="modal-box">
    <h3 id="modalTitle">Onay</h3>
    <p id="modalDesc">...</p>
    <div class="modal-actions">
      <button class="modal-btn" id="modalCancelBtn" onclick="closeConfirmModal()">Vazgeç</button>
      <button class="modal-btn confirm" id="modalConfirmBtn">Onayla</button>
    </div>
  </div>
</div>

<div id="toast" class="toast"></div>

<script>
  const defaultMoonSvg = `<svg width="40" height="40" viewBox="0 0 32 32" fill="none"><path d="M25.5 19.2A10.8 10.8 0 0 1 12.8 6.5a10.8 10.8 0 1 0 12.7 12.7Z" fill="#f3e8ff"/></svg>`;
  const defaultHeroSvg = `<svg width="46" height="46" viewBox="0 0 32 32" fill="none"><path d="M25.5 19.2A10.8 10.8 0 0 1 12.8 6.5a10.8 10.8 0 1 0 12.7 12.7Z" fill="#f3e8ff"/></svg>`;

  const THEME_NAMES = {
    tr: { green: "Yeşil", blue: "Mavi", pink: "Pembe", purple: "Mor", tohka: "Koyu Mor" },
    en: { green: "Green", blue: "Blue", pink: "Pink", purple: "Purple", tohka: "Deep Purple" },
    fr: { green: "Vert", blue: "Bleu", pink: "Rose", purple: "Violet", tohka: "Violet foncé" },
    ja: { green: "緑", blue: "青", pink: "ピンク", purple: "紫", tohka: "ダークパープル" }
  };

  const WEATHER_DESC = {
    tr: { clear: "Güneşli", cloudy: "Bulutlu", fog: "Sisli", rain: "Yağmurlu", snow: "Karlı", storm: "Fırtınalı" },
    en: { clear: "Sunny", cloudy: "Cloudy", fog: "Foggy", rain: "Rainy", snow: "Snowy", storm: "Stormy" },
    fr: { clear: "Ensoleillé", cloudy: "Nuageux", fog: "Brouillard", rain: "Pluvieux", snow: "Neigeux", storm: "Orageux" },
    ja: { clear: "晴れ", cloudy: "曇り", fog: "霧", rain: "雨", snow: "雪", storm: "雷雨" }
  };

  const I18N = {
    tr: {
      locale: "tr-TR", overview: "Genel Bakış", apps: "Uygulamalar", processes: "Süreçler", system: "Sistem & İzleme", settings: "Ayarlar", theme: "Yüklediklerim",
      uptimeLbl: "Açık Kalma Süresi", bootAtLbl: "Açılış", dUnit: "g", hUnit: "s", mUnit: "dk",
      welcome: "Tekrar hoş geldin,", search: "Uygulama ara...", myApps: "✦ Uygulamalarım", viewAll: "Tümünü Gör →",
      quickPower: "⚡ Hızlı Erişim", restart: "🔄 Bilgisayarı Yeniden Başlat", shutdown: "⏻ Bilgisayarı Kapat",
      sysInfo: "ℹ️ Sistem Bilgileri", lblOs: "İşletim Sistemi", lblCpu: "İşlemci", lblRam: "RAM", lblNet: "Ağ Hızı", quoteCard: "❝ Tema Sözü",
      appsTab: "💠 Uygulamalar ve Kısayollar", taskmgr: "Görev Yöneticisi", snipping: "Ekran Alıntısı", addShortcut: "+ Ekle",
      fileSearchTitle: "📁 PC Dosya Arama ve Açma", searchBtn: "Ara", thFile: "Dosya", thKind: "Tür", thPath: "Yol", thSize: "Boyut", thAction: "İşlem",
      scopeUser: "Masaüstü / İndirilenler / Belgeler", scopeDownloads: "İndirilenler", scopeDesktop: "Masaüstü", scopeDocuments: "Belgeler", scopeDriveC: "C: Sürücüsü",
      openBtn: "Aç", folderBtn: "Klasör",
      procTabTitle: "📊 Çalışan Uygulamalar ve Süreçler", procFilter: "Süreç veya uygulama filtrele...", heavyBtn: "Yüksek Kaynak", sortName: "İsim",
      thProcName: "Uygulama / Süreç", thProcAction: "İşlem", killBtn: "Kapat",
      sysCardCpu: "🔲 İşlemci", sysCoresLbl: "Çekirdek", sysLoadLbl: "Yük", sysCardMem: "🎞️ Bellek ve Ağ", sysNetLbl: "Ağ",
      sysCardAlert: "🛡️ Güvenlik ve Kaynak Alarmları", alertClean: "Aktif sistem veya kaynak alarmı yok.",
      alertCpu: "CPU yüksek", alertRam: "RAM yüksek", alertDisk: "Disk yüksek",
      historyTitle: "🕒 Geçmiş Kullanım Kayıtları", thHistTime: "Zaman", thHistApp: "Uygulama", thHistNet: "Ağ",
      profileCard: "👤 Profil, Karşılama, Tema Sözü & Not", saveAll: "Kaydet",
      avatarCard: "🖼️ Profil Fotoğrafı", changeAvatar: "Değiştir", resetAvatar: "Sıfırla",
      themeCard: "📌 Renk Teması & Arka Plan", opacityLbl: "Cam Koyuluğu", saveArchive: "+ Arşive Kaydet", pickBg: "+ Arka Plan Seç",
      recolorBg: "Renk Al", resetBg: "Sıfırla", savedGallery: "Kayıtlı Görsellerim",
      weatherPick: "Konum seç", weatherNotFound: "Bulunamadı", weatherModalTitle: "🌍 Canlı Hava Durumu — İl / İlçe / Şehir",
      weatherModalDesc: "İl, ilçe veya şehir yaz; istersen anlık konumunu algıla veya yenile.",
      weatherGeo: "📍 Anlık Konum", weatherRefresh: "↻ Yenile", weatherClose: "Kapat", humLbl: "Nem", windLbl: "Rüzgar",
      clipboardTitle: "📋 Pano Görselleri (Ctrl+V)", clearBtn: "Temizle", clipboardEmpty: "Buraya tıklayıp Ctrl+V ile görsel yapıştır.",
      modalCancel: "Vazgeç", modalConfirm: "Onayla", exitTitle: "Çıkış", exitDesc: "Ayarlar kaydedilip CHAND Launcher kapatılsın mı?",
      restartTitle: "Yeniden Başlat", restartDesc: "3 saniye içinde yeniden başlatılsın mı?",
      shutdownTitle: "Kapat", shutdownDesc: "3 saniye içinde kapatılsın mı?", killTitle: "Süreci Sonlandır", killDesc: "işlemini kapatmak istiyor musun?"
    },
    en: {
      locale: "en-US", overview: "Overview", apps: "Apps", processes: "Processes", system: "System & Monitor", settings: "Settings", theme: "My Uploads",
      uptimeLbl: "PC Uptime", bootAtLbl: "Booted", dUnit: "d", hUnit: "h", mUnit: "m",
      welcome: "Welcome back,", search: "Search apps...", myApps: "✦ My Apps", viewAll: "View All →",
      quickPower: "⚡ Quick Power", restart: "🔄 Restart PC", shutdown: "⏻ Shut Down PC",
      sysInfo: "ℹ️ System Info", lblOs: "OS", lblCpu: "CPU", lblRam: "RAM", lblNet: "Network", quoteCard: "❝ Theme Quote",
      appsTab: "💠 Apps & Shortcuts", taskmgr: "Task Manager", snipping: "Snipping Tool", addShortcut: "+ Add",
      fileSearchTitle: "📁 PC File Search & Open", searchBtn: "Search", thFile: "File", thKind: "Type", thPath: "Path", thSize: "Size", thAction: "Action",
      scopeUser: "Desktop / Downloads / Documents", scopeDownloads: "Downloads", scopeDesktop: "Desktop", scopeDocuments: "Documents", scopeDriveC: "C: Drive",
      openBtn: "Open", folderBtn: "Folder",
      procTabTitle: "📊 Running Apps & Processes", procFilter: "Filter process...", heavyBtn: "High Usage", sortName: "Name",
      thProcName: "App / Process", thProcAction: "Action", killBtn: "End",
      sysCardCpu: "🔲 Processor", sysCoresLbl: "Cores", sysLoadLbl: "Load", sysCardMem: "🎞️ Memory & Net", sysNetLbl: "Net",
      sysCardAlert: "🛡️ Alerts", alertClean: "No active system alerts.",
      alertCpu: "High CPU", alertRam: "High RAM", alertDisk: "High Disk",
      historyTitle: "🕒 Usage History", thHistTime: "Time", thHistApp: "App", thHistNet: "Net",
      profileCard: "👤 Profile, Greeting, Quote & Note", saveAll: "Save",
      avatarCard: "🖼️ Avatar", changeAvatar: "Change", resetAvatar: "Reset",
      themeCard: "📌 Theme & Wallpaper", opacityLbl: "Glass Opacity", saveArchive: "+ Archive", pickBg: "+ Wallpaper",
      recolorBg: "Auto Color", resetBg: "Reset", savedGallery: "Saved Images",
      weatherPick: "Pick location", weatherNotFound: "Not found", weatherModalTitle: "🌍 Live Weather — City / District",
      weatherModalDesc: "Type a city or district, or detect and refresh your current location.",
      weatherGeo: "📍 Current Location", weatherRefresh: "↻ Refresh", weatherClose: "Close", humLbl: "Hum", windLbl: "Wind",
      clipboardTitle: "📋 Clipboard (Ctrl+V)", clearBtn: "Clear", clipboardEmpty: "Click here and press Ctrl+V.",
      modalCancel: "Cancel", modalConfirm: "Confirm", exitTitle: "Exit", exitDesc: "Save settings and close CHAND Launcher?",
      restartTitle: "Restart PC", restartDesc: "Restart in 3 seconds?",
      shutdownTitle: "Shut Down", shutdownDesc: "Shut down in 3 seconds?", killTitle: "End Process", killDesc: "Terminate this process?"
    },
    fr: {
      locale: "fr-FR", overview: "Aperçu", apps: "Applications", processes: "Processus", system: "Système & Suivi", settings: "Paramètres", theme: "Mes imports",
      uptimeLbl: "Activité PC", bootAtLbl: "Démarrage", dUnit: "j", hUnit: "h", mUnit: "m",
      welcome: "Bon retour,", search: "Rechercher...", myApps: "✦ Mes apps", viewAll: "Tout voir →",
      quickPower: "⚡ Alimentation", restart: "🔄 Redémarrer", shutdown: "⏻ Éteindre",
      sysInfo: "ℹ️ Infos Système", lblOs: "Système", lblCpu: "Processeur", lblRam: "RAM", lblNet: "Réseau", quoteCard: "❝ Citation",
      appsTab: "💠 Apps & Raccourcis", taskmgr: "Gestionnaire", snipping: "Capture", addShortcut: "+ Ajouter",
      fileSearchTitle: "📁 Recherche & Ouverture PC", searchBtn: "Chercher", thFile: "Fichier", thKind: "Type", thPath: "Chemin", thSize: "Taille", thAction: "Action",
      scopeUser: "Bureau / Téléchargements / Docs", scopeDownloads: "Téléchargements", scopeDesktop: "Bureau", scopeDocuments: "Documents", scopeDriveC: "Disque C:",
      openBtn: "Ouvrir", folderBtn: "Dossier",
      procTabTitle: "📊 Processus actifs", procFilter: "Filtrer...", heavyBtn: "Charge élevée", sortName: "Nom",
      thProcName: "Processus", thProcAction: "Action", killBtn: "Arrêter",
      sysCardCpu: "🔲 Processeur", sysCoresLbl: "Cœurs", sysLoadLbl: "Charge", sysCardMem: "🎞️ Mémoire & Réseau", sysNetLbl: "Réseau",
      sysCardAlert: "🛡️ Alertes", alertClean: "Aucune alerte active.",
      alertCpu: "CPU élevé", alertRam: "RAM élevée", alertDisk: "Disque plein",
      historyTitle: "🕒 Historique", thHistTime: "Heure", thHistApp: "App", thHistNet: "Réseau",
      profileCard: "👤 Profil, Salutation & Note", saveAll: "Enregistrer",
      avatarCard: "🖼️ Avatar", changeAvatar: "Changer", resetAvatar: "Réinitialiser",
      themeCard: "📌 Thème & Fond", opacityLbl: "Opacité", saveArchive: "+ Archive", pickBg: "+ Fond",
      recolorBg: "Couleur auto", resetBg: "Réinitialiser", savedGallery: "Images enregistrées",
      weatherPick: "Choisir lieu", weatherNotFound: "Introuvable", weatherModalTitle: "🌍 Météo en direct — Ville / Canton",
      weatherModalDesc: "Entrez une ville ou détectez/actualisez votre position.",
      weatherGeo: "📍 Position actuelle", weatherRefresh: "↻ Actualiser", weatherClose: "Fermer", humLbl: "Hum", windLbl: "Vent",
      clipboardTitle: "📋 Presse-papiers (Ctrl+V)", clearBtn: "Effacer", clipboardEmpty: "Cliquez ici et faites Ctrl+V.",
      modalCancel: "Annuler", modalConfirm: "Confirmer", exitTitle: "Quitter", exitDesc: "Enregistrer et fermer CHAND Launcher ?",
      restartTitle: "Redémarrer", restartDesc: "Redémarrer dans 3 secondes ?",
      shutdownTitle: "Éteindre", shutdownDesc: "Éteindre dans 3 secondes ?", killTitle: "Arrêter", killDesc: "Arrêter ce processus ?"
    },
    ja: {
      locale: "ja-JP", overview: "概要", apps: "アプリ", processes: "プロセス", system: "システム監視", settings: "設定", theme: "アップロード",
      uptimeLbl: "PC稼働時間", bootAtLbl: "起動", dUnit: "日", hUnit: "時間", mUnit: "分",
      welcome: "おかえりなさい、", search: "アプリを検索...", myApps: "✦ マイアプリ", viewAll: "すべて見る →",
      quickPower: "⚡ 電源操作", restart: "🔄 再起動", shutdown: "⏻ シャットダウン",
      sysInfo: "ℹ️ システム情報", lblOs: "OS", lblCpu: "CPU", lblRam: "RAM", lblNet: "通信速度", quoteCard: "❝ テーマ名言",
      appsTab: "💠 アプリとショートカット", taskmgr: "タスクマネージャー", snipping: "切り取り領域", addShortcut: "+ 追加",
      fileSearchTitle: "📁 PCファイル検索と開く", searchBtn: "検索", thFile: "ファイル", thKind: "種類", thPath: "パス", thSize: "サイズ", thAction: "操作",
      scopeUser: "デスクトップ / ダウンロード / 書類", scopeDownloads: "ダウンロード", scopeDesktop: "デスクトップ", scopeDocuments: "ドキュメント", scopeDriveC: "C: ドライブ",
      openBtn: "開く", folderBtn: "フォルダ",
      procTabTitle: "📊 実行中のプロセス", procFilter: "プロセスを検索...", heavyBtn: "高負荷", sortName: "名前",
      thProcName: "プロセス", thProcAction: "操作", killBtn: "終了",
      sysCardCpu: "🔲 プロセッサ", sysCoresLbl: "コア数", sysLoadLbl: "負荷", sysCardMem: "🎞️ メモリと通信", sysNetLbl: "通信",
      sysCardAlert: "🛡️ アラート", alertClean: "異常はありません。",
      alertCpu: "CPU高負荷", alertRam: "RAM高負荷", alertDisk: "容量不足",
      historyTitle: "🕒 使用履歴", thHistTime: "時刻", thHistApp: "アプリ", thHistNet: "通信",
      profileCard: "👤 プロフィール・名言・メモ", saveAll: "保存",
      avatarCard: "🖼️ アバター", changeAvatar: "変更", resetAvatar: "リセット",
      themeCard: "📌 テーマと壁紙", opacityLbl: "不透明度", saveArchive: "+ 保存", pickBg: "+ 壁紙",
      recolorBg: "自動色", resetBg: "リセット", savedGallery: "保存済み画像",
      weatherPick: "場所を選択", weatherNotFound: "見つかりません", weatherModalTitle: "🌍 ライブ天気 — 都市・地域",
      weatherModalDesc: "都市を入力するか、現在地の検出と更新を行ってください。",
      weatherGeo: "📍 現在地", weatherRefresh: "↻ 更新", weatherClose: "閉じる", humLbl: "湿度", windLbl: "風",
      clipboardTitle: "📋 クリップボード (Ctrl+V)", clearBtn: "クリア", clipboardEmpty: "ここをクリックして Ctrl+V で貼り付け。",
      modalCancel: "キャンセル", modalConfirm: "確認", exitTitle: "終了", exitDesc: "設定を保存して CHAND Launcher を閉じますか？",
      restartTitle: "再起動", restartDesc: "3秒後に再起動しますか？",
      shutdownTitle: "シャットダウン", shutdownDesc: "3秒後に終了しますか？", killTitle: "プロセス終了", killDesc: "このプロセスを終了しますか？"
    }
  };

  function escapeHtml(str) {
    return String(str ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function getFileKindLabel(fileName) {
    const ext = (fileName.split('.').pop() || '').toLowerCase();
    const map = { mp4: 'Video', mkv: 'Video', avi: 'Video', mov: 'Video', json: 'JSON', csv: 'CSV', pdf: 'PDF', png: 'IMG', jpg: 'IMG', jpeg: 'IMG', webp: 'IMG', gif: 'GIF', exe: 'EXE', msi: 'MSI', zip: 'ZIP', rar: 'RAR', '7z': '7Z', py: 'PY', js: 'JS', html: 'HTML', md: 'MD', txt: 'TXT' };
    return map[ext] || (ext ? ext.toUpperCase() : 'FILE');
  }

  const cpuHistory = Array(20).fill(12);
  const ramHistory = Array(20).fill(42);
  const diskHistory = Array(20).fill(65);
  let pendingModalCallback = null;
  let latestProcesses = [];
  let latestAlerts = [];
  let latestFileResults = [];
  let latestUptimeSec = 0;
  let latestBootAt = '';
  let currentSort = 'ram';
  let heavyOnlyFilter = false;
  let customAppsList = [];
  let sessionClipboardImages = [];
  let weatherCache = { city: '', ts: 0, data: null };
  let weatherCandidates = [];
  let currentLang = 'tr';
  let currentThemeName = 'purple';
  let currentThemeQuote = '';
  let autoBgColorEnabled = true;
  let glassOpacityPct = 42;
  let currentBgUri = '';
  let currentAvatarUri = '';
  let characterMediaMap = {};
  let savedImagesList = [];

  const themes = {
    green: { label: "Yeşil", font: "'Trebuchet MS', Georgia, sans-serif", accent: '#10b981', bright: '#a7f3d0', soft: 'rgba(16, 185, 129, 0.24)', border: 'rgba(167, 243, 208, 0.30)', strong: 'rgba(167, 243, 208, 0.62)', glow1: 'rgba(16, 185, 129, 0.26)', glow2: 'rgba(5, 150, 105, 0.16)', grad: 'linear-gradient(135deg, rgba(5, 18, 15, 0.48) 0%, rgba(10, 46, 38, 0.42) 55%, rgba(16, 74, 60, 0.36) 100%)' },
    blue: { label: "Mavi", font: "'Segoe UI', Georgia, sans-serif", accent: '#3b82f6', bright: '#bfdbfe', soft: 'rgba(59, 130, 246, 0.24)', border: 'rgba(191, 219, 254, 0.30)', strong: 'rgba(191, 219, 254, 0.62)', glow1: 'rgba(59, 130, 246, 0.26)', glow2: 'rgba(29, 78, 216, 0.16)', grad: 'linear-gradient(135deg, rgba(6, 12, 26, 0.48) 0%, rgba(12, 32, 68, 0.42) 55%, rgba(20, 56, 114, 0.36) 100%)' },
    pink: { label: "Pembe", font: "Georgia, 'Palatino Linotype', serif", accent: '#ec4899', bright: '#fbcfe8', soft: 'rgba(236, 72, 153, 0.24)', border: 'rgba(251, 207, 232, 0.30)', strong: 'rgba(251, 207, 232, 0.62)', glow1: 'rgba(236, 72, 153, 0.26)', glow2: 'rgba(190, 24, 93, 0.16)', grad: 'linear-gradient(135deg, rgba(20, 6, 18, 0.48) 0%, rgba(58, 12, 44, 0.42) 55%, rgba(98, 18, 68, 0.36) 100%)' },
    purple: { label: "Mor", font: "Georgia, 'Trebuchet MS', sans-serif", accent: '#a855f7', bright: '#e9d5ff', soft: 'rgba(168, 85, 247, 0.24)', border: 'rgba(216, 180, 254, 0.28)', strong: 'rgba(243, 232, 255, 0.62)', glow1: 'rgba(168, 85, 247, 0.26)', glow2: 'rgba(126, 34, 206, 0.16)', grad: 'linear-gradient(135deg, rgba(10, 6, 22, 0.48) 0%, rgba(28, 12, 56, 0.42) 55%, rgba(52, 16, 88, 0.36) 100%)' },
    tohka: { label: "Koyu Mor", font: "Georgia, 'Palatino Linotype', serif", accent: '#9333ea', bright: '#f3e8ff', soft: 'rgba(147, 51, 234, 0.25)', border: 'rgba(233, 213, 255, 0.32)', strong: 'rgba(243, 232, 255, 0.66)', glow1: 'rgba(147, 51, 234, 0.28)', glow2: 'rgba(168, 85, 247, 0.18)', grad: 'linear-gradient(135deg, rgba(12, 5, 24, 0.48) 0%, rgba(42, 12, 74, 0.42) 55%, rgba(74, 20, 118, 0.36) 100%)' }
  };

  function formatUptime(sec) {
    const d = I18N[currentLang] || I18N.tr;
    const days = Math.floor(sec / 86400);
    const hours = Math.floor((sec % 86400) / 3600);
    const mins = Math.floor((sec % 3600) / 60);
    if (days > 0) return `${days}${d.dUnit} ${hours}${d.hUnit} ${mins}${d.mUnit}`;
    return `${hours}${d.hUnit} ${mins}${d.mUnit}`;
  }

  function renderUptime() {
    const d = I18N[currentLang] || I18N.tr;
    const el = document.getElementById('uptimeValue');
    if (el) el.textContent = formatUptime(latestUptimeSec);
    const sub = document.getElementById('bootAtSub');
    if (sub) sub.textContent = latestBootAt ? `${d.bootAtLbl}: ${latestBootAt}` : '';
  }

  function weatherCodeInfo(code) {
    const w = WEATHER_DESC[currentLang] || WEATHER_DESC.tr;
    if (code === 0) return { icon: '☀️', text: w.clear };
    if ([1, 2, 3].includes(code)) return { icon: '⛅', text: w.cloudy };
    if ([45, 48].includes(code)) return { icon: '🌫️', text: w.fog };
    if ([51, 53, 55, 61, 63, 65, 80, 81, 82].includes(code)) return { icon: '🌧️', text: w.rain };
    if ([71, 73, 75, 77, 85, 86].includes(code)) return { icon: '❄️', text: w.snow };
    if ([95, 96, 99].includes(code)) return { icon: '⛈️', text: w.storm };
    return { icon: '🌤️', text: w.cloudy };
  }

  function renderWeatherCache() {
    const d = I18N[currentLang] || I18N.tr;
    const tempEl = document.getElementById('weatherTemp');
    const condEl = document.getElementById('weatherCondLabel');
    const cityEl = document.getElementById('weatherCityLabel');
    const iconEl = document.getElementById('weatherIcon');
    const metaEl = document.getElementById('weatherDetailMeta');
    if (!weatherCache.data) {
      tempEl.textContent = '--°C';
      condEl.textContent = '';
      cityEl.textContent = d.weatherPick;
      metaEl.textContent = '--';
      return;
    }
    const info = weatherCodeInfo(weatherCache.data.code);
    iconEl.textContent = info.icon;
    tempEl.textContent = `${weatherCache.data.temp}°C`;
    condEl.textContent = info.text;
    cityEl.textContent = weatherCache.data.city;
    const hum = weatherCache.data.humidity != null ? `${d.humLbl} %${weatherCache.data.humidity}` : '';
    const wind = weatherCache.data.wind_kmh != null ? `${d.windLbl} ${weatherCache.data.wind_kmh}km/h` : '';
    metaEl.textContent = [hum, wind, weatherCache.data.observed_at].filter(Boolean).join(' · ');
  }

  function openWeatherModal() {
    document.getElementById('weatherModal').classList.add('open');
    document.getElementById('weatherSearchInput').focus();
  }

  function closeWeatherModal() {
    document.getElementById('weatherModal').classList.remove('open');
  }

  async function detectAndRefreshWeather() {
    if (!window.pywebview) return;
    showToast('...');
    const res = await pywebview.api.detect_current_location();
    if (!res || !res.ok) { showToast(res?.msg || 'Konum algılanamadı.'); return; }
    weatherCache.ts = 0;
    await refreshWeather(true);
    closeWeatherModal();
    showToast(res.place?.name || 'OK');
  }

  async function selectWeatherPlace(idx) {
    const place = weatherCandidates[idx];
    if (!place || !window.pywebview) return;
    await pywebview.api.save_weather_location(place);
    closeWeatherModal();
    weatherCache.ts = 0;
    await refreshWeather(true);
    showToast(`${place.name}`);
  }

  async function searchWeatherPlacesUI() {
    const q = (document.getElementById('weatherSearchInput').value || '').trim();
    if (q.length < 2 || !window.pywebview) return;
    const res = await pywebview.api.search_weather_locations(q, currentLang);
    weatherCandidates = (res && res.results) || [];
    const listEl = document.getElementById('weatherPlaceList');
    if (!weatherCandidates.length) {
      listEl.innerHTML = `<div class="place-item"><span>${escapeHtml((I18N[currentLang] || I18N.tr).weatherNotFound)}</span></div>`;
      return;
    }
    if (weatherCandidates.length === 1) {
      await selectWeatherPlace(0);
      return;
    }
    listEl.innerHTML = weatherCandidates.map((p, i) => {
      const sub = [p.admin1, p.country].filter(Boolean).join(', ');
      return `<div class="place-item" onclick="selectWeatherPlace(${i})"><div><b>${escapeHtml(p.name)}</b><br><small style="color:var(--text-muted);">${escapeHtml(sub)}</small></div><span class="kbd-badge">${escapeHtml(p.country_code || '')}</span></div>`;
    }).join('');
  }

  function renderAlerts() {
    const d = I18N[currentLang] || I18N.tr;
    const box = document.getElementById('alertsList');
    if (!latestAlerts.length) { box.textContent = d.alertClean; return; }
    box.innerHTML = latestAlerts.map(a => {
      const label = a.level === 'warn' ? d.alertCpu : a.level === 'ram' ? d.alertRam : d.alertDisk;
      return `<div>• <b>${escapeHtml(label)}</b>: ${a.val}%</div>`;
    }).join('');
  }

  function applyLanguageTexts() {
    const d = I18N[currentLang] || I18N.tr;
    const tNames = THEME_NAMES[currentLang] || THEME_NAMES.tr;
    const setText = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
    setText('navOverview', d.overview); setText('navApps', d.apps); setText('navProcesses', d.processes);
    setText('navSystem', d.system); setText('navSettings', d.settings); setText('navTheme', d.theme);
    setText('uptimeLabel', d.uptimeLbl);
    setText('welcomeSub', d.welcome); document.getElementById('searchInput').placeholder = d.search;
    setText('myAppsLabel', d.myApps); setText('viewAllLink', d.viewAll);
    setText('quickPowerTitle', d.quickPower); setText('restartBtn', d.restart); setText('shutdownBtn', d.shutdown);
    setText('sysInfoTitle', d.sysInfo); setText('lblOs', d.lblOs); setText('lblCpu', d.lblCpu); setText('lblRam', d.lblRam); setText('lblNet', d.lblNet);
    setText('quoteCardTitle', d.quoteCard); setText('appsTabTitle', d.appsTab); setText('appTaskmgrLabel', d.taskmgr); setText('appSnippingLabel', d.snipping);
    setText('addShortcutBtn', d.addShortcut); setText('fileSearchTitle', d.fileSearchTitle); setText('fileSearchBtn', d.searchBtn);
    setText('thFile', d.thFile); setText('thKind', d.thKind); setText('thPath', d.thPath); setText('thSize', d.thSize); setText('thAction', d.thAction);
    setText('scopeUser', d.scopeUser); setText('scopeDownloads', d.scopeDownloads); setText('scopeDesktop', d.scopeDesktop); setText('scopeDocuments', d.scopeDocuments); setText('scopeDriveC', d.scopeDriveC);
    setText('procTabTitle', d.procTabTitle); document.getElementById('procFilter').placeholder = d.procFilter;
    setText('heavyOnlyBtn', d.heavyBtn); setText('sortNameBtn', d.sortName); setText('thProcName', d.thProcName); setText('thProcAction', d.thProcAction);
    setText('sysCardCpu', d.sysCardCpu); setText('sysCoresLbl', d.sysCoresLbl); setText('sysLoadLbl', d.sysLoadLbl);
    setText('sysCardMem', d.sysCardMem); setText('sysNetLbl', d.sysNetLbl); setText('sysCardAlert', d.sysCardAlert);
    setText('historyTitle', d.historyTitle); setText('thHistTime', d.thHistTime); setText('thHistApp', d.thHistApp); setText('thHistNet', d.thHistNet);
    setText('profileCardTitle', d.profileCard); setText('saveAllBtn', d.saveAll);
    setText('avatarCardTitle', d.avatarCard); setText('changeAvatarBtn', d.changeAvatar); setText('resetAvatarBtn', d.resetAvatar);
    setText('themeCardTitle', d.themeCard); setText('opacityLbl', d.opacityLbl);
    setText('themeLbl-green', tNames.green); setText('themeLbl-blue', tNames.blue); setText('themeLbl-pink', tNames.pink);
    setText('themeLbl-purple', tNames.purple); setText('themeLbl-tohka', tNames.tohka);
    setText('saveArchiveBtn', d.saveArchive); setText('pickBgBtn', d.pickBg); setText('recolorBgBtn', d.recolorBg); setText('resetBgBtn', d.resetBg);
    setText('savedGalleryTitle', d.savedGallery); setText('weatherSearchBtn', d.searchBtn);
    setText('weatherGeoBtn', d.weatherGeo); setText('weatherRefreshBtn', d.weatherRefresh);
    setText('weatherModalTitle', d.weatherModalTitle); setText('weatherModalDesc', d.weatherModalDesc); setText('weatherCloseBtn', d.weatherClose);
    setText('clipboardTitle', d.clipboardTitle); setText('clipboardClearBtn', d.clearBtn);
    setText('modalCancelBtn', d.modalCancel); setText('modalConfirmBtn', d.modalConfirm);

    ['tr', 'en', 'fr', 'ja'].forEach(code => {
      const btn = document.getElementById('langBtn-' + code);
      if (btn) btn.classList.toggle('active', code === currentLang);
    });
    updateClock(); renderUptime(); renderFileResultsTable(); renderProcessTable(); renderAlerts(); renderSessionClips(); renderWeatherCache();
  }

  async function changeLanguageUI(lang) {
    currentLang = ['tr', 'en', 'fr', 'ja'].includes(lang) ? lang : 'tr';
    applyLanguageTexts();
    if (window.pywebview) {
      await pywebview.api.save_language_pref(currentLang);
      if (weatherCache.data) await refreshWeather(true);
    }
  }

  async function refreshWeather(force = false) {
    if (!window.pywebview) return;
    const now = Date.now();
    if (!force && weatherCache.data && (now - weatherCache.ts) < 15 * 60 * 1000) return;
    const d = I18N[currentLang] || I18N.tr;
    const res = await pywebview.api.get_weather_by_city("", currentLang);
    if (!res || !res.ok) {
      weatherCache.data = null;
      document.getElementById('weatherTemp').textContent = '--°C';
      document.getElementById('weatherCondLabel').textContent = '';
      document.getElementById('weatherCityLabel').textContent = res && res.code === 'no_city' ? d.weatherPick : d.weatherNotFound;
      document.getElementById('weatherDetailMeta').textContent = '--';
      return;
    }
    weatherCache = { city: res.city, ts: now, data: res };
    renderWeatherCache();
  }

  function renderSessionClips() {
    const grid = document.getElementById('clipboardClipsGrid');
    if (!grid) return;
    const d = I18N[currentLang] || I18N.tr;
    if (!sessionClipboardImages.length) {
      grid.innerHTML = `<p style="font-size:12px;color:var(--text-muted);">${escapeHtml(d.clipboardEmpty)}</p>`;
      return;
    }
    grid.innerHTML = sessionClipboardImages.map(clip => `
      <div class="gallery-card">
        <img class="gallery-thumb" src="${clip.uri}" alt="${escapeHtml(clip.label)}" />
        <div class="gallery-title">${escapeHtml(clip.label)}</div>
        <div class="gallery-btns">
          <button class="sort-btn" style="padding:4px 7px;font-size:10.5px;" onclick="applyClipAsBg('${escapeHtml(clip.id)}')">BG</button>
          <button class="kill-btn" style="padding:4px 7px;font-size:10.5px;" onclick="removeSessionClip('${escapeHtml(clip.id)}')">✕</button>
        </div>
      </div>
    `).join('');
  }

  function applyClipAsBg(clipId) { const clip = sessionClipboardImages.find(c => c.id === clipId); if (!clip) return; currentBgUri = clip.uri; autoBgColorEnabled = true; syncVisualAppearance('OK'); }
  function removeSessionClip(clipId) { sessionClipboardImages = sessionClipboardImages.filter(c => c.id !== clipId); renderSessionClips(); }
  function clearSessionClips() { sessionClipboardImages = []; renderSessionClips(); }

  document.addEventListener('paste', (e) => {
    const items = e.clipboardData?.items;
    if (!items) return;
    for (const item of items) {
      if (item.type && item.type.startsWith('image/')) {
        const file = item.getAsFile();
        if (!file) continue;
        const reader = new FileReader();
        reader.onload = () => {
          sessionClipboardImages.unshift({ id: 'clip_' + Date.now() + '_' + Math.random().toString(36).slice(2, 6), label: 'Clipboard', uri: String(reader.result || '') });
          renderSessionClips(); showToast('Ctrl+V OK');
        };
        reader.readAsDataURL(file);
      }
    }
  });

  function applyQuoteTexts() { document.getElementById('themeQuoteText').textContent = currentThemeQuote || ''; document.getElementById('themeQuoteInput').value = currentThemeQuote || ''; }
  function markActiveThemeButton() { Object.keys(themes).forEach(k => { const btn = document.getElementById('themeBtn-' + k); if (btn) btn.classList.toggle('active-theme', k === currentThemeName); }); }
  function clampByte(n) { return Math.max(0, Math.min(255, Math.round(n))); }
  function applyGlassOpacityCss() { const alpha = (glassOpacityPct / 100).toFixed(2); document.documentElement.style.setProperty('--bg-base', `rgba(8, 6, 16, ${alpha})`); document.getElementById('opacityLabel').textContent = `%${glassOpacityPct}`; document.getElementById('glassOpacitySlider').value = glassOpacityPct; }
  function onOpacityChange(val) { glassOpacityPct = Math.max(5, Math.min(75, Number(val) || 42)); applyGlassOpacityCss(); }
  async function saveOpacityValue(val) { onOpacityChange(val); if (window.pywebview) await pywebview.api.save_glass_opacity(glassOpacityPct); }

  function extractPaletteFromDataUri(dataUri, callback) {
    if (!dataUri) { callback(null); return; }
    const img = new Image();
    img.onload = () => {
      try {
        const canvas = document.createElement('canvas'); const size = 48; canvas.width = size; canvas.height = size;
        const ctx = canvas.getContext('2d'); ctx.drawImage(img, 0, 0, size, size);
        const pixels = ctx.getImageData(0, 0, size, size).data;
        let rSum = 0, gSum = 0, bSum = 0, totalWeight = 0, bestScore = -1, bestRgb = [168, 85, 247];
        for (let i = 0; i < pixels.length; i += 4) {
          if (pixels[i + 3] < 128) continue;
          const r = pixels[i], g = pixels[i + 1], b = pixels[i + 2];
          const maxC = Math.max(r, g, b), minC = Math.min(r, g, b);
          const sat = maxC === 0 ? 0 : (maxC - minC) / maxC;
          const lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
          const weight = 0.25 + sat * 1.75;
          rSum += r * weight; gSum += g * weight; bSum += b * weight; totalWeight += weight;
          const score = sat * 1.4 + (lum > 0.18 && lum < 0.88 ? 0.5 : 0.1);
          if (score > bestScore) { bestScore = score; bestRgb = [r, g, b]; }
        }
        if (!totalWeight) { callback(null); return; }
        const avgR = clampByte(rSum / totalWeight), avgG = clampByte(gSum / totalWeight), avgB = clampByte(bSum / totalWeight);
        const mixR = clampByte(bestRgb[0] * 0.65 + avgR * 0.35), mixG = clampByte(bestRgb[1] * 0.65 + avgG * 0.35), mixB = clampByte(bestRgb[2] * 0.65 + avgB * 0.35);
        const brightR = clampByte(mixR + (255 - mixR) * 0.58), brightG = clampByte(mixG + (255 - mixG) * 0.58), brightB = clampByte(mixB + (255 - mixB) * 0.58);
        const darkR = clampByte(mixR * 0.22), darkG = clampByte(mixG * 0.22), darkB = clampByte(mixB * 0.22);
        callback({
          accent: `rgb(${mixR}, ${mixG}, ${mixB})`, bright: `rgb(${brightR}, ${brightG}, ${brightB})`,
          soft: `rgba(${mixR}, ${mixG}, ${mixB}, 0.25)`, border: `rgba(${brightR}, ${brightG}, ${brightB}, 0.32)`,
          strong: `rgba(${brightR}, ${brightG}, ${brightB}, 0.66)`, glow1: `rgba(${mixR}, ${mixG}, ${mixB}, 0.28)`,
          glow2: `rgba(${mixR}, ${mixG}, ${mixB}, 0.16)`,
          grad: `linear-gradient(135deg, rgba(${darkR}, ${darkG}, ${darkB}, 0.48) 0%, rgba(${clampByte(mixR * 0.35)}, ${clampByte(mixG * 0.35)}, ${clampByte(mixB * 0.35)}, 0.40) 58%, rgba(${clampByte(mixR * 0.48)}, ${clampByte(mixG * 0.48)}, ${clampByte(mixB * 0.48)}, 0.32) 100%)`
        });
      } catch (err) { callback(null); }
    };
    img.onerror = () => callback(null);
    img.src = dataUri;
  }

  function applyPaletteToCss(palette, fontFamily) {
    const root = document.documentElement.style;
    root.setProperty('--accent', palette.accent); root.setProperty('--accent-bright', palette.bright); root.setProperty('--accent-soft', palette.soft);
    root.setProperty('--border-glow', palette.border); root.setProperty('--border-strong', palette.strong);
    root.setProperty('--bg-glow-1', palette.glow1); root.setProperty('--bg-glow-2', palette.glow2); root.setProperty('--bg-gradient', palette.grad);
    if (fontFamily) root.setProperty('--quote-font', fontFamily);
    applyGlassOpacityCss();
    document.getElementById('cpuPath').setAttribute('stroke', palette.bright);
    document.getElementById('ramPath').setAttribute('stroke', palette.accent);
    document.getElementById('diskPath').setAttribute('stroke', palette.bright);
    applyQuoteTexts();
    renderBackgroundLayer(palette.glow1, palette.glow2, palette.grad);
  }

  function renderBackgroundLayer(glow1, glow2, grad) {
    const t = themes[currentThemeName] || themes.purple;
    const layers = [`radial-gradient(circle at 78% 28%, ${glow1 || t.glow1}, transparent 46%)`, `radial-gradient(circle at 22% 82%, ${glow2 || t.glow2}, transparent 50%)`];
    if (currentBgUri) layers.push(`url('${currentBgUri}')`);
    layers.push(grad || t.grad);
    document.getElementById('bgLayer').style.backgroundImage = layers.join(', ');
  }

  function renderAvatarPhotos() {
    const brandBox = document.getElementById('brandLogoBox'); const heroBox = document.getElementById('heroAvatarBox');
    if (currentAvatarUri) { brandBox.innerHTML = `<img src="${currentAvatarUri}" alt="Logo" />`; heroBox.innerHTML = `<img src="${currentAvatarUri}" alt="Avatar" />`; }
    else { brandBox.innerHTML = defaultMoonSvg; heroBox.innerHTML = defaultHeroSvg; }
  }

  function renderMediaGallery() {
    const grid = document.getElementById('mediaGalleryGrid'); document.getElementById('savedCountLabel').textContent = savedImagesList.length;
    if (!savedImagesList.length) { grid.innerHTML = ''; return; }
    grid.innerHTML = savedImagesList.map(item => `
      <div class="gallery-card"><img class="gallery-thumb" src="${item.uri}" alt="${escapeHtml(item.label)}" /><div class="gallery-title">${escapeHtml(item.label)}</div><div class="gallery-meta">${escapeHtml(item.tag || 'GENEL')}</div><div class="gallery-btns"><button class="sort-btn" style="padding:4px 7px;font-size:10.5px;" onclick="useGalleryItem('${escapeHtml(item.id)}', 'bg')">BG</button><button class="sort-btn" style="padding:4px 7px;font-size:10.5px;" onclick="useGalleryItem('${escapeHtml(item.id)}', 'avatar')">Avatar</button><button class="kill-btn" style="padding:4px 7px;font-size:10.5px;" onclick="deleteSavedImageUI('${escapeHtml(item.id)}')">✕</button></div></div>
    `).join('');
  }

  function renderFileResultsTable() {
    const body = document.getElementById('pcFileResultsBody'); if (!body) return; const d = I18N[currentLang] || I18N.tr;
    body.innerHTML = latestFileResults.map(r => `<tr><td>${escapeHtml(r.name)}</td><td><span class="kbd-badge">${escapeHtml(getFileKindLabel(r.name))}</span></td><td title="${escapeHtml(r.path)}" style="max-width:260px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(r.path)}</td><td>${r.size_kb} KB</td><td style="display:flex;gap:5px;"><button class="sort-btn" style="padding:3px 8px;" data-path="${encodeURIComponent(r.path)}" onclick="openPcFileFromBtn(this, false)">${escapeHtml(d.openBtn)}</button><button class="sort-btn" style="padding:3px 8px;" data-path="${encodeURIComponent(r.path)}" onclick="openPcFileFromBtn(this, true)">${escapeHtml(d.folderBtn)}</button></td></tr>`).join('');
  }

  async function openPcFileFromBtn(btn, revealFolder) { const encoded = btn?.dataset?.path || ''; if (!encoded) return; await openPcFileUI(decodeURIComponent(encoded), revealFolder); }
  async function searchPcFilesUI() { const q = document.getElementById('pcFileQuery').value; const scope = document.getElementById('pcFileScope').value; if (!window.pywebview) return; const res = await pywebview.api.search_pc_files(q, scope); if (res && res.msg) showToast(res.msg); latestFileResults = (res && res.results) || []; renderFileResultsTable(); }
  async function openPcFileUI(filePath, revealFolder) { if (!window.pywebview) return; const res = await pywebview.api.open_pc_file(filePath, revealFolder); if (res && res.msg) showToast(res.msg); }
  async function saveImageToArchiveUI() { if (!window.pywebview) return; const t = themes[currentThemeName] || themes.purple; const res = await pywebview.api.save_image_to_archive(t.label); if (res && res.ok) { savedImagesList = res.saved_images || []; renderMediaGallery(); } if (res && res.msg) showToast(res.msg); }
  async function deleteSavedImageUI(imageId) { if (!window.pywebview) return; const res = await pywebview.api.delete_saved_image(imageId); if (res && res.ok) { savedImagesList = res.saved_images || []; renderMediaGallery(); } if (res && res.msg) showToast(res.msg); }
  async function useGalleryItem(mediaId, mode) { if (!window.pywebview) return; const res = await pywebview.api.apply_gallery_media(mediaId, mode); if (res && res.ok) { currentBgUri = res.bg_uri || currentBgUri; currentAvatarUri = res.avatar_uri || currentAvatarUri; if (res.character_media) characterMediaMap = res.character_media; renderAvatarPhotos(); syncVisualAppearance(res.msg); } }

  function syncVisualAppearance(notifyLabel = "") {
    markActiveThemeButton(); const t = themes[currentThemeName] || themes.purple;
    if (autoBgColorEnabled && currentBgUri) { extractPaletteFromDataUri(currentBgUri, (extracted) => { applyPaletteToCss(extracted || t, t.font); if (notifyLabel) showToast(notifyLabel); }); }
    else { applyPaletteToCss(t, t.font); if (notifyLabel) showToast(notifyLabel); }
  }

  async function changeAvatarPhoto() { if (!window.pywebview) return; const res = await pywebview.api.choose_avatar_image(currentThemeName); if (res && res.ok) { currentAvatarUri = res.avatar_uri || ''; if (res.character_media) characterMediaMap = res.character_media; if (res.saved_images) { savedImagesList = res.saved_images; renderMediaGallery(); } renderAvatarPhotos(); } if (res && res.msg) showToast(res.msg); }
  async function resetAvatarPhoto() { if (!window.pywebview) return; const res = await pywebview.api.clear_avatar_image(currentThemeName); if (res && res.ok) { currentAvatarUri = ''; if (res.character_media) characterMediaMap = res.character_media; renderAvatarPhotos(); } if (res && res.msg) showToast(res.msg); }
  async function changeBackgroundImage() { if (!window.pywebview) return; const res = await pywebview.api.choose_background_image(currentThemeName); if (res && res.ok) { currentBgUri = res.bg_uri || ''; autoBgColorEnabled = true; if (res.character_media) characterMediaMap = res.character_media; if (res.saved_images) { savedImagesList = res.saved_images; renderMediaGallery(); } syncVisualAppearance(res.msg); } else if (res && res.msg) { showToast(res.msg); } }
  function reapplyAutoColorFromBg() { if (!currentBgUri) return; autoBgColorEnabled = true; if (window.pywebview) pywebview.api.save_theme_pref(currentThemeName, true, false); syncVisualAppearance("OK"); }
  async function resetBackgroundImage() { if (!window.pywebview) return; const res = await pywebview.api.clear_background_image(currentThemeName); if (res && res.ok) { currentBgUri = ''; autoBgColorEnabled = false; if (res.character_media) characterMediaMap = res.character_media; syncVisualAppearance(res.msg); } }
  async function applyTheme(name, persist = true, useAutoBg = false) { currentThemeName = themes[name] ? name : 'purple'; autoBgColorEnabled = Boolean(useAutoBg); const t = themes[currentThemeName]; if (persist && window.pywebview) await pywebview.api.save_theme_pref(currentThemeName, autoBgColorEnabled, false); syncVisualAppearance(persist ? `${(THEME_NAMES[currentLang] || THEME_NAMES.tr)[currentThemeName] || t.label}` : ""); }

  async function saveProfileAndNoteUI() {
    const userVal = document.getElementById('profileUserInput').value; const descVal = document.getElementById('greetingDescInput').value; const quoteVal = document.getElementById('themeQuoteInput').value; const noteVal = document.getElementById('quickNoteInput').value;
    if (!window.pywebview) return;
    const res = await pywebview.api.save_profile_prefs(userVal, descVal, noteVal, quoteVal);
    if (res && res.ok) { currentThemeQuote = res.theme_quote || ''; applyProfileTexts(res.username, res.greeting_desc); applyQuoteTexts(); showToast(res.msg); }
  }

  function applyProfileTexts(username, greetingDesc) {
    const u = username || "CHAND"; const d = greetingDesc || "";
    document.getElementById('sidebarBrandTitle').textContent = u; document.getElementById('userNameTitle').textContent = `${u} ✦`; document.getElementById('greetingDescText').textContent = d;
    document.getElementById('mainQuoteAuthor').textContent = u ? `- ${u}` : '';
    document.getElementById('profileUserInput').value = u; document.getElementById('greetingDescInput').value = d;
  }

  function renderCustomApps() {
    const container = document.getElementById('allAppsGrid'); container.querySelectorAll('.custom-tile').forEach(el => el.remove());
    customAppsList.forEach(app => {
      const tile = document.createElement('div'); tile.className = 'app-tile custom-tile'; tile.setAttribute('data-name', (app.name || '').toLowerCase()); tile.onclick = () => openApp(app.id, app.name);
      const iconHtml = app.icon_uri
        ? `<img class="app-icon-img" src="${app.icon_uri}" alt="" />`
        : `<div class="app-badge" style="background:${escapeHtml(app.color)};">${escapeHtml(app.badge)}</div>`;
      tile.innerHTML = `<span class="del-badge" onclick="event.stopPropagation(); removeCustomAppUI('${escapeHtml(app.id)}')">✕</span>${iconHtml}<span>${escapeHtml(app.name)}</span>`;
      container.appendChild(tile);
    });
  }

  async function addCustomAppUI() { const nameEl = document.getElementById('newAppName'); const targetEl = document.getElementById('newAppTarget'); if (!window.pywebview) return; const res = await pywebview.api.add_custom_app(nameEl.value, targetEl.value); showToast(res.msg); if (res.ok) { customAppsList = res.apps || []; renderCustomApps(); nameEl.value = ''; targetEl.value = ''; } }
  async function removeCustomAppUI(appId) { if (!window.pywebview) return; const res = await pywebview.api.remove_custom_app(appId); customAppsList = res.apps || []; renderCustomApps(); showToast(res.msg); }
  function setSort(mode) { currentSort = mode; ['sortRamBtn', 'sortCpuBtn', 'sortNameBtn'].forEach(id => document.getElementById(id).classList.remove('active')); const mapId = { ram: 'sortRamBtn', cpu: 'sortCpuBtn', name: 'sortNameBtn' }; if (mapId[mode]) document.getElementById(mapId[mode]).classList.add('active'); renderProcessTable(); }
  function toggleHeavyFilter() { heavyOnlyFilter = !heavyOnlyFilter; document.getElementById('heavyOnlyBtn').classList.toggle('active', heavyOnlyFilter); renderProcessTable(); }

  function renderProcessTable() {
    const d = I18N[currentLang] || I18N.tr; const q = (document.getElementById('procFilter')?.value || '').trim().toLowerCase();
    let rows = latestProcesses.filter(p => (!q || p.name.toLowerCase().includes(q) || String(p.pid).includes(q)) && (!heavyOnlyFilter || p.ram_mb >= 200 || p.cpu >= 5));
    if (currentSort === 'ram') rows.sort((a, b) => b.ram_mb - a.ram_mb); else if (currentSort === 'cpu') rows.sort((a, b) => b.cpu - a.cpu); else rows.sort((a, b) => a.name.localeCompare(b.name));
    document.getElementById('procTableBody').innerHTML = rows.map(p => `<tr><td>${escapeHtml(p.name)}</td><td>${p.pid}</td><td>${p.cpu}%</td><td>${p.ram_mb} MB</td><td><button class="kill-btn" onclick="askTerminateProc(${p.pid}, '${escapeHtml(p.name)}')">${escapeHtml(d.killBtn)}</button></td></tr>`).join('');
  }

  function openConfirmModal(title, desc, onConfirm) { pendingModalCallback = onConfirm; document.getElementById('modalTitle').textContent = title; document.getElementById('modalDesc').textContent = desc; document.getElementById('confirmModal').classList.add('open'); }
  function closeConfirmModal() { pendingModalCallback = null; document.getElementById('confirmModal').classList.remove('open'); }
  document.getElementById('modalConfirmBtn').onclick = async () => { const fn = pendingModalCallback; closeConfirmModal(); if (fn) await fn(); };

  function openExitModal() { const d = I18N[currentLang] || I18N.tr; openConfirmModal(d.exitTitle, d.exitDesc, async () => { if (window.pywebview) await pywebview.api.close_window(); }); }
  function askTerminateProc(pid, name) { const d = I18N[currentLang] || I18N.tr; openConfirmModal(d.killTitle, `${name} (PID: ${pid}) — ${d.killDesc}`, async () => { if (!window.pywebview) return; const res = await pywebview.api.kill_process(pid); showToast(res.msg); refreshStats(); }); }
  function showToast(msg) { const el = document.getElementById('toast'); el.textContent = msg; el.classList.add('show'); setTimeout(() => el.classList.remove('show'), 2400); }
  function switchTab(tabId, navEl) { document.querySelectorAll('.tab-view').forEach(v => v.classList.remove('active')); document.getElementById('tab-' + tabId).classList.add('active'); if (navEl) { document.querySelectorAll('.nav-item').forEach(n => n.classList.remove('active')); navEl.classList.add('active'); } }
  function filterApps(query) { const q = query.trim().toLowerCase(); document.querySelectorAll('.app-tile').forEach(tile => { tile.style.display = (tile.getAttribute('data-name') || '').includes(q) ? 'flex' : 'none'; }); }
  document.addEventListener('keydown', (e) => { if (e.ctrlKey && e.key.toLowerCase() === 'k') { e.preventDefault(); document.getElementById('searchInput').focus(); } });

  function updateClock() { const now = new Date(); const locale = (I18N[currentLang] || I18N.tr).locale; document.getElementById('clockTime').textContent = new Intl.DateTimeFormat(locale, { hour: '2-digit', minute: '2-digit' }).format(now); document.getElementById('clockDate').textContent = new Intl.DateTimeFormat(locale, { day: 'numeric', month: 'long', weekday: 'long' }).format(now); }
  function renderLine(lineId, data) { const step = 200 / (data.length - 1); const pts = data.map((v, i) => `${i === 0 ? 'M' : 'L'}${(i * step).toFixed(1)},${(36 - (Math.min(100, Math.max(0, v)) / 100) * 30).toFixed(1)}`); document.getElementById(lineId).setAttribute('d', pts.join(' ')); }

  async function refreshStats() {
    if (!window.pywebview) return;
    try {
      const s = await pywebview.api.get_system_stats();
      latestUptimeSec = Number(s.uptime_sec || 0); latestBootAt = s.boot_at || ''; renderUptime();
      document.getElementById('cpuVal').textContent = s.cpu + '%'; document.getElementById('ramVal').textContent = s.ram + '%'; document.getElementById('diskVal').textContent = s.disk + '%';
      const netText = `↓${s.dl_kbps} / ↑${s.ul_kbps} KB/s`;
      document.getElementById('infoNet').textContent = ': ' + netText; document.getElementById('sysNetDetail').textContent = netText;
      document.getElementById('sysCores').textContent = s.cores; document.getElementById('sysCpuDetail').textContent = s.cpu + '%';
      document.getElementById('sysRamDetail').textContent = `${s.ram_used_gb} GB / ${s.ram_total_gb} GB`; document.getElementById('procCount').textContent = s.process_count || 0;
      cpuHistory.push(s.cpu); cpuHistory.shift(); ramHistory.push(s.ram); ramHistory.shift(); diskHistory.push(s.disk); diskHistory.shift();
      renderLine('cpuPath', cpuHistory); renderLine('ramPath', ramHistory); renderLine('diskPath', diskHistory);
      latestProcesses = s.processes || []; renderProcessTable();
      document.getElementById('historyTableBody').innerHTML = (s.history || []).slice(0, 14).map(h => `<tr><td>${escapeHtml(h.time)}</td><td>${escapeHtml(h.name)}</td><td>${h.pid}</td><td>${escapeHtml(h.cpu)}</td><td>${escapeHtml(h.ram)}</td><td>${escapeHtml(h.net)}</td></tr>`).join('');
      latestAlerts = s.alerts || []; renderAlerts();
    } catch (e) {}
  }

  async function loadSystemInfo() {
    if (!window.pywebview) return;
    const info = await pywebview.api.get_system_info();
    document.getElementById('infoOs').textContent = ': ' + info.os; document.getElementById('infoCpu').textContent = ': ' + info.cpu_name; document.getElementById('infoRam').textContent = ': ' + info.ram_total;
    const cfg = await pywebview.api.get_config();
    if (cfg) {
      currentLang = cfg.language || 'tr'; currentBgUri = cfg.bg_uri || ''; currentAvatarUri = cfg.avatar_uri || '';
      currentThemeName = themes[cfg.theme] ? cfg.theme : 'purple'; currentThemeQuote = cfg.theme_quote || '';
      autoBgColorEnabled = cfg.auto_bg_color !== undefined ? Boolean(cfg.auto_bg_color) : Boolean(currentBgUri);
      glassOpacityPct = Number(cfg.glass_opacity || 42); characterMediaMap = cfg.character_media || {};
      savedImagesList = cfg.saved_images || [];
      applyLanguageTexts(); applyProfileTexts(cfg.username || info.user || "CHAND", cfg.greeting_desc || "");
      applyQuoteTexts(); applyGlassOpacityCss(); renderAvatarPhotos(); renderMediaGallery(); renderSessionClips(); syncVisualAppearance("");
      customAppsList = cfg.custom_apps || []; renderCustomApps();
      if (cfg.note) document.getElementById('quickNoteInput').value = cfg.note;
    }
  }

  async function openApp(id, label) { showToast(label); if (window.pywebview) { const res = await pywebview.api.launch_app(id); if (res && res.msg) showToast(res.msg); } }
  function openPowerModal(action) { const d = I18N[currentLang] || I18N.tr; openConfirmModal(action === 'restart' ? d.restartTitle : d.shutdownTitle, action === 'restart' ? d.restartDesc : d.shutdownDesc, async () => { if (window.pywebview) { await pywebview.api.power_action(action); } }); }

  updateClock(); setInterval(updateClock, 1000);
  window.addEventListener('pywebviewready', async () => {
    await loadSystemInfo(); refreshStats(); await refreshWeather(true);
    setInterval(refreshStats, 2200); setInterval(() => refreshWeather(false), 15 * 60 * 1000);
  });
</script>
</body>
</html>
"""


def main():
    api = LauncherAPI()
    window = webview.create_window(
        title="CHAND Launcher", html=HTML_TEMPLATE, js_api=api,
        width=1260, height=720, frameless=True, easy_drag=False,
        transparent=False, background_color="#090614",
    )
    api.set_window(window)

    def on_closing():
        api._save_config()

    window.events.closing += on_closing
    webview.start(debug=False)


if __name__ == "__main__":
    main()