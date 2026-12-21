import configparser
import sys

settings = configparser.ConfigParser()
settings.read(sys.argv[1], encoding="utf-8")
print("loaded", len(settings.sections()), "sections")
