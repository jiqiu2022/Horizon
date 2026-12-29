"""Add the posts of the later feed files to the first one, skipping repeats, then delete the later files."""
import os
import sys
import xml.etree.ElementTree as ET

first, *pages = sys.argv[1:]
if os.path.exists(first):
    tree = ET.parse(first)
    channel = tree.getroot().find("channel")
    seen = {i.findtext("link") for i in channel.findall("item")}
    for page in filter(os.path.exists, pages):
        for item in ET.parse(page).iterfind("channel/item"):
            if item.findtext("link") not in seen:
                seen.add(item.findtext("link"))
                channel.append(item)
    tree.write(first + ".tmp", encoding="utf-8", xml_declaration=True)
    os.replace(first + ".tmp", first)
for page in filter(os.path.exists, pages):
    os.remove(page)
