import sys
import xml.etree.ElementTree as ET

path = sys.argv[1]
tree = ET.parse(path)
root = tree.getroot()
print("root:", root.tag, "children:", len(list(root)))
