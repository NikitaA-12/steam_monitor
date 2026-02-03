"""
Steam Download Monitor v2.0 (2026)
Скрипт для мониторинга скорости загрузки игр в Steam в фоне.
"""
import os
import re
import sys
import time
import logging
from datetime import datetime
from pathlib import Path
from typing import Optional, Dict, Tuple
import threading

if sys.platform == "win32":
    import winreg

try:
    import psutil
except ImportError:
    psutil = None  

class SteamDownloadMonitor:
    """Мониторинг загрузок Steam"""

    def __init__(self):
        self.steam_path: Optional[Path] = None
        self.steamapps_path: Optional[Path] = None
        self.log_file: Optional[Path] = None
        self.current_downloads: Dict = {}
        self.last_position: int = 0
        self.last_known_game: Optional[str] = None
        self.setup_logging()

    def setup_logging(self):
        """Настройка логирования в файл и консоль"""
        logging.basicConfig(
            level=logging.INFO,
            format='[%(asctime)s] %(message)s',
            datefmt='%H:%M:%S',
            handlers=[
                logging.FileHandler("steam_monitor.log"),
                logging.StreamHandler()
            ]
        )
        self.logger = logging.getLogger(__name__)

    def find_steam_path(self) -> Optional[Path]:
        """Находит путь установки Steam"""
        if sys.platform == "win32":
            try:
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam")
                steam_path = Path(winreg.QueryValueEx(key, "SteamPath")[0])
                winreg.CloseKey(key)
                if steam_path.exists():
                    self.steam_path = steam_path
                    self.steamapps_path = steam_path / "steamapps"
                    return steam_path
            except Exception as e:
                self.logger.warning(f"Реестр не найден: {e}")

        default_paths = {
            "win32": [
                Path(os.environ.get("ProgramFiles(x86)", "")) / "Steam",
                Path("C:/Program Files (x86)/Steam")
            ],
            "linux": [
                Path.home() / ".steam/steam",
                Path.home() / ".local/share/Steam"
            ],
            "darwin": [
                Path.home() / "Library/Application Support/Steam"
            ]
        }.get(sys.platform, [])

        for path in default_paths:
            if path.exists():
                self.steam_path = path
                self.steamapps_path = path / "steamapps" if sys.platform == "win32" else path / "SteamApps"
                return path

        self.logger.error("Steam не найден.")
        return None

    def find_log_file(self) -> Optional[Path]:
        """Находит файл логов Steam"""
        if not self.steam_path:
            return None

        log_paths = [self.steam_path / "logs" / "content_log.txt"]

        if sys.platform in ["linux", "darwin"]:
            log_paths.append(Path.home() / ".steam/steam/logs/content_log.txt")

        for p in log_paths:
            if p.exists():
                self.log_file = p
                return p

        if psutil:
            for proc in psutil.process_iter(['name', 'pid']):
                if 'steam' in proc.info['name'].lower():
                    for f in proc.open_files():
                        if 'content_log.txt' in f.path.lower():
                            self.log_file = Path(f.path)
                            return self.log_file

        self.logger.warning("Лог не найден.")
        return None

    def get_app_name(self, app_id: str) -> Optional[str]:
        """Получает имя игры из appmanifest_APPID.acf"""
        if not self.steamapps_path:
            return None

        manifest = self.steamapps_path / f"appmanifest_{app_id}.acf"
        if not manifest.exists():
            return None

        try:
            with open(manifest, 'r', encoding='utf-8') as f:
                for line in f:
                    match = re.match(r'^\s*"name"\s*"(.+)"$', line.strip())
                    if match:
                        return match.group(1)
        except Exception as e:
            self.logger.warning(f"Ошибка парсинга manifest: {e}")
        return None

    def parse_log_line(self, line: str) -> Tuple[Optional[str], Optional[float], Optional[str]]:
        """Парсит строку лога (актуально для 2026)"""
        app_id = None
        speed_mb = None
        status = 'unknown'

        app_match = re.search(r'\[AppID (\d+)\] (Downloading|Download complete|state changed : (\w+))', line, re.IGNORECASE)
        if app_match:
            app_id = app_match.group(1)
            state = app_match.group(2).lower()
            if 'downloading' in state:
                status = 'downloading'
            elif 'complete' in state or 'finished' in state:
                status = 'finished'
            elif 'paused' in state:
                status = 'paused'

        rate_match = re.search(r'Current download rate: ([\d.]+) Mbps', line)
        if rate_match:
            speed_mbps = float(rate_match.group(1))
            speed_mb = speed_mbps / 8  
            if speed_mb > 0:
                status = 'downloading'
            else:
                status = 'paused' if app_id else 'no active'

        stats_match = re.search(r'(\d+) Bytes, (\d+) sec \(([\d.]+) Mbps\)', line)
        if stats_match:
            bytes_ = int(stats_match.group(1))
            sec = int(stats_match.group(2))
            if sec > 0:
                speed_mbps = float(stats_match.group(3))
                speed_mb = speed_mbps / 8

        game_name = self.get_app_name(app_id) if app_id else None

        return game_name, speed_mb, status

    def monitor_downloads(self):
        """Мониторит лог в цикле"""
        if not self.log_file or not self.log_file.exists():
            self.logger.error("Лог не найден. Мониторинг невозможен.")
            return

        end_time = time.time() + 300  
        while time.time() < end_time:
            try:
                with open(self.log_file, 'r', encoding='utf-8', errors='ignore') as f:
                    f.seek(self.last_position)
                    new_lines = f.readlines()
                    self.last_position = f.tell()

                    for line in new_lines:
                        game, speed, status = self.parse_log_line(line)
                        if game:
                            self.current_downloads[game] = {'speed': speed or 0.0, 'status': status}
                            self.last_known_game = game

                if self.current_downloads:
                    for game, info in self.current_downloads.items():
                        speed_str = f"{info['speed']:.2f} MB/s"
                        self.logger.info(f"Игра: {game} | Скорость: {speed_str} | Статус: {info['status'].capitalize()}")
                else:
                    msg = f"Нет активных загрузок" + (f". Последняя: {self.last_known_game}" if self.last_known_game else "")
                    self.logger.info(msg)

            except Exception as e:
                self.logger.error(f"Ошибка мониторинга: {e}")

            time.sleep(60) 

        self.logger.info("Мониторинг завершен")

    def start_monitoring(self):
        """Запускает мониторинг в фоне"""
        if not self.find_steam_path() or not self.find_log_file():
            return

        thread = threading.Thread(target=self.monitor_downloads, daemon=True)
        thread.start()
        self.logger.info("Мониторинг запущен в фоне...")

def main():
    monitor = SteamDownloadMonitor()
    monitor.start_monitoring()

    try:
        time.sleep(310)  
    except KeyboardInterrupt:
        print("\nПрервано")

if __name__ == "__main__":
    main()

