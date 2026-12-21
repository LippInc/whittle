import sys
from xml.dom import minidom
doc = minidom.parse(sys.argv[1])
print('parsed', doc.documentElement.tagName)
