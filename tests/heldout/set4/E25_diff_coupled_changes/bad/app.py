import configparser
from pathlib import Path

settings = configparser.ConfigParser()
settings.read(Path(__file__).with_name("settings.ini"), encoding="utf-8")
port = int(settings["server"]["listen_port"])
print(f"listening on {port} (v2)")
