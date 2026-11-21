#!/usr/bin/env python3
"""Read an XMP sidecar's fields with the stdlib XML parser (fast; no exiftool). Stdlib only, and imports no
other module of the package, so intake.py and gallery.py can both use it (gallery imports intake, so intake
never imports gallery: tests/test_cli.py)."""
import xml.etree.ElementTree as ET

NS_RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
XMP_WANT = {
    ("http://ns.adobe.com/lightroom/1.0/", "hierarchicalSubject"): "tags",
    ("http://purl.org/dc/elements/1.1/", "subject"): "subject",  # the dc:Subject leaves (Undo restores them)
    ("http://ns.adobe.com/photoshop/1.0/", "City"): "city",
    ("http://ns.adobe.com/photoshop/1.0/", "State"): "state",
    ("http://ns.adobe.com/photoshop/1.0/", "Country"): "country",
    ("http://ns.adobe.com/exif/1.0/", "DateTimeOriginal"): "date",
    ("http://ns.adobe.com/tiff/1.0/", "Orientation"): "orient",
    ("http://iptc.org/std/Iptc4xmpExt/2008-02-29/", "Event"): "event",
    ("http://www.digikam.org/ns/1.0/", "PickLabel"): "pick",
    ("http://ns.adobe.com/xap/1.0/", "Rating"): "rating",  # XMP-xmp:Rating, 0-5 stars: >= 5 a favorite (owner.py)
    ("http://www.digikam.org/ns/1.0/", "TagsList"): "tagslist",
    ("http://ns.google.com/photos/1.0/camera/", "BurstID"): "burst_id",  # XMP-GCamera:BurstID, if a tool wrote it
    ("http://ns.adobe.com/exif/1.0/", "GPSLatitude"): "gpslat",  # tag wrote them: My places, never sent to the page
    ("http://ns.adobe.com/exif/1.0/", "GPSLongitude"): "gpslon",
}
LISTS = {"tags", "tagslist", "subject"}


def _split(tag):
    if tag.startswith("{"):
        ns, _, local = tag[1:].partition("}")
        return ns, local
    return "", tag


def read_xmp(path):
    """{tags, subject, tagslist, city, state, country, date, orient, event, pick, rating} from an XMP sidecar (a path, or
    a binary file object)."""
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError, ValueError):
        return {}
    out = {}
    for d in root.iter(f"{{{NS_RDF}}}Description"):
        for k, v in d.attrib.items():
            name = XMP_WANT.get(_split(k))
            if name:
                out[name] = [v] if name in LISTS else v
        for ch in d:
            name = XMP_WANT.get(_split(ch.tag))
            if not name:
                continue
            lis = [li.text or "" for li in ch.iter(f"{{{NS_RDF}}}li")]
            if name in LISTS:
                out[name] = lis or ([ch.text.strip()] if (ch.text or "").strip() else [])
            else:
                out[name] = (lis[0] if lis else (ch.text or "")).strip()
    return out


def events(path):
    """The events a sidecar puts its file in, as the gallery reads them: its Event| tags, else
    XMP-iptcExt:Event."""
    d = read_xmp(path)
    ev = {t[6:] for t in d.get("tags", []) if t and t.startswith("Event|")}
    return ev or ({d["event"].strip()} if (d.get("event") or "").strip() else set())
