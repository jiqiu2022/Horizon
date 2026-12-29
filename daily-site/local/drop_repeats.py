"""Remove posts from the first feed that are also in the second.

The two Linux.do feeds use different profiles, and Horizon only merges repeats within one profile.
"""
import os
import sys
import xml.etree.ElementTree as ET

top, news = sys.argv[1:]
if os.path.exists(top) and os.path.exists(news):
    seen = {i.findtext("link") for i in ET.parse(news).iterfind("channel/item")}
    tree = ET.parse(top)
    channel = tree.getroot().find("channel")
    for item in channel.findall("item"):
        if item.findtext("link") in seen:
            channel.remove(item)
    tree.write(top + ".tmp", encoding="utf-8", xml_declaration=True)
    os.replace(top + ".tmp", top)
