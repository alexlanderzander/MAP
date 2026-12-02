"""Read individual buildings from the official Berlin LoD2 tile archives."""

import math
from pathlib import Path
from xml.etree import ElementTree as ET
import zipfile


CORE = "{http://www.opengis.net/citygml/1.0}"
BLDG = "{http://www.opengis.net/citygml/building/1.0}"
GML = "{http://www.opengis.net/gml}"
CRS = "urn:adv:crs:ETRS89_UTM33*DE_DHHN2016_NH"


def buildings(path):
    with zipfile.ZipFile(path) as archive:
        members = [name for name in archive.namelist()
                   if Path(name).suffix.lower() in (".gml", ".xml")]
        if len(members) != 1:
            raise ValueError(f"{path}: expected one CityGML document")
        with archive.open(members[0]) as source:
            events = ET.iterparse(source, events=("start", "end"))
            _, root = next(events)
            for event, member in events:
                if event == "end" and member.tag == CORE + "cityObjectMember":
                    building = member.find(BLDG + "Building")
                    if building is not None:
                        yield building
                    root.remove(member)
            envelope = root.find(GML + "boundedBy/" + GML + "Envelope")
            if envelope is None or envelope.get("srsName") != CRS:
                raise ValueError(f"{path}: unexpected CityGML coordinate reference system")


def ground_polygons(building):
    for surface in building.iter(BLDG + "GroundSurface"):
        yield from surface.iter(GML + "Polygon")


def rings(polygon):
    for role in ("exterior", "interior"):
        for boundary in polygon.findall(GML + role):
            position_list = boundary.find(".//" + GML + "posList")
            if position_list is None:
                raise ValueError("Berlin LoD2 ring lacks a gml:posList")
            coordinates = list(map(float, position_list.text.split()))
            if len(coordinates) < 12 or len(coordinates) % 3 or not all(map(math.isfinite, coordinates)):
                raise ValueError("Invalid 3D ring")
            iterator = iter(coordinates)
            points = list(zip(iterator, iterator, iterator))
            yield points[:-1] if points[0] == points[-1] else points


def geographic_tiles(manifest, cache, bounds):
    west, south, east, north = bounds
    for tile in manifest["tiles"]:
        left, bottom, right, top = tile["bounds"]
        if west < right and east > left and south < top and north > bottom:
            if tile["buildings"]:
                yield cache / (tile["id"] + ".zip")
