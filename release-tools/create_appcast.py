"""Generate a Sparkle feed for a signed Mac delivery asset."""
import argparse
from pathlib import Path
import re
import subprocess
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

SPARKLE = "http://www.andymatuschak.org/xml-namespaces/sparkle"
ET.register_namespace("sparkle", SPARKLE)
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("archive", type=Path)
parser.add_argument("version")
parser.add_argument("build", type=int)
parser.add_argument("url")
parser.add_argument("output", type=Path)
parser.add_argument("--sign-tool", type=Path, default=Path("dist/sparkle-2.10.1/bin/sign_update"))
args = parser.parse_args()
url = urlparse(args.url)
if url.scheme != "https" and not (url.scheme == "http" and url.hostname == "127.0.0.1"):
    parser.error("Use an HTTPS update URL or loopback for the isolated upgrade test.")
if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", args.version) or args.build < 1:
    parser.error("Invalid version or build number.")
key = ["--account", "com.madsgao.lingganku"]
signature = subprocess.check_output([args.sign_tool, *key, "-p", args.archive], text=True).strip()
subprocess.run([args.sign_tool, *key, "--verify", args.archive, signature], check=True)
feed = ET.Element("rss", version="2.0")
channel = ET.SubElement(feed, "channel")
ET.SubElement(channel, "title").text = "SparKeeps for Mac"
item = ET.SubElement(channel, "item")
ET.SubElement(item, "title").text = args.version
ET.SubElement(item, f"{{{SPARKLE}}}version").text = str(args.build)
ET.SubElement(item, f"{{{SPARKLE}}}shortVersionString").text = args.version
ET.SubElement(item, f"{{{SPARKLE}}}minimumSystemVersion").text = "13.0"
ET.SubElement(item, "enclosure", {
    "url": args.url, "length": str(args.archive.stat().st_size),
    "type": "application/octet-stream", f"{{{SPARKLE}}}edSignature": signature,
})
ET.indent(feed)
ET.ElementTree(feed).write(args.output, encoding="utf-8", xml_declaration=True)
