"""IFC4 export through FreeCAD, with explicit units, stable identities and source/host semantics."""

import json
import math
import uuid

from tetragon.wall_arcs import host_for

# A fixture's IFC4 class and predefined type (models.Fixture; FreeCAD's IfcType is
# freecad_native.FIXTURE_IFC): kitchen casework is furniture, a hob a cooker, the rest
# sanitary terminals. A user-defined type is named by its ObjectType.
FIXTURE_CLASSES = {
    "counter": ("IfcFurniture", "USERDEFINED", "Kitchen counter"),
    "tall_unit": ("IfcFurniture", "USERDEFINED", "Kitchen tall unit"),
    "sink": ("IfcSanitaryTerminal", "SINK", None),
    "hob": ("IfcElectricAppliance", "ELECTRICCOOKER", None),
    "wc": ("IfcSanitaryTerminal", "TOILETPAN", None),
    "basin": ("IfcSanitaryTerminal", "WASHHANDBASIN", None),
    "bath": ("IfcSanitaryTerminal", "BATH", None),
    "shower": ("IfcSanitaryTerminal", "SHOWER", None),
}
# Fixtures whose curved faces (bowls, rings, rounded corners) FreeCAD facets too coarsely.
CURVED_FIXTURES = {"sink", "hob", "wc", "basin", "bath", "shower"}


def export_geometry_snapshot(doc, objects, path, preferences, exporter):
    """Give IFC spatial containment and finished solids, without construction links.

    Arch.pruneIncluded treats shape dependencies as contained components and drops
    cutters such as floors and walls. A separate document preserves the live model
    while keeping every physical element in the IFC inventory.
    """
    import Arch
    import FreeCAD as App

    snapshot = App.newDocument("TetragonIFCSnapshot")
    object_set = set(objects.values())
    copies = {}
    try:
        for source in doc.Objects:
            kind = getattr(source, "IfcType", "")
            if kind in ("Site", "Building", "Building Storey"):
                factory = {
                    "Site": Arch.makeSite,
                    "Building": Arch.makeBuilding,
                    "Building Storey": Arch.makeFloor,
                }[kind]
                target = factory(name=source.Name)
            elif source in object_set:
                target = snapshot.addObject("Part::Feature", source.Name)
                target.Shape = source.Shape.copy()
                target.addProperty("App::PropertyString", "IfcType")
                target.IfcType = kind
                target.addProperty("App::PropertyMap", "IfcData")
            else:
                continue
            target.Label = source.Label
            target.IfcData = dict(source.IfcData)
            copies[source.Name] = target
        for source in doc.Objects:
            if source.Name in copies and hasattr(source, "Group"):
                copies[source.Name].Group = [
                    copies[o.Name] for o in source.Group if o.Name in copies
                ]
        snapshot.recompute()
        exporter.export(
            [o for o in copies.values() if o.IfcType == "Site"],
            str(path),
            preferences={**preferences, "STORE_UID": False},
        )
        for source in objects.values():
            saved = copies[source.Name].Shape
            if abs(saved.Volume - source.Shape.Volume) > 1e-4 or not saved.isValid():
                raise RuntimeError("IFC snapshot changed source geometry")
    finally:
        App.closeDocument(snapshot.Name)
        App.setActiveDocument(doc.Name)


def arched_outline(width, height, rise, segments=24):
    """A round-headed opening's closed outline (x across, y up, from its sill), the head as
    `segments` chords of the circle that rises `rise` over its spring line to `height`."""
    radius = width * width / (8 * rise) + rise / 2
    centre = height - radius
    spring = centre + math.sqrt(max(0.0, radius * radius - width * width / 4))
    start = math.atan2(spring - centre, width / 2)
    head = [
        (
            width / 2 + radius * math.cos(start + (math.pi - 2 * start) * k / segments),
            centre + radius * math.sin(start + (math.pi - 2 * start) * k / segments),
        )
        for k in range(1, segments)
    ]
    corners = [(0.0, 0.0), (width, 0.0), (width, spring)]
    return [*corners, *head, (0.0, spring), (0.0, 0.0)]


def renovation_status(model, product, spec):
    """IFC4's renovation status of a phased model's element, as Revit and ArchiCAD exchange
    it: Status in its class's common property set (Pset_WallCommon, Pset_DoorCommon, ...),
    the set made if the exporter left none."""
    import ifcopenshell.api.pset
    import ifcopenshell.util.element

    name = f"Pset_{product.is_a()[3:]}Common"
    found = ifcopenshell.util.element.get_psets(product).get(name)
    pset = model.by_id(found["id"]) if found else None
    if pset is None:
        pset = ifcopenshell.api.pset.add_pset(model, product=product, name=name)
    status = "NEW" if spec.get("phase_created") == "new" else "EXISTING"
    ifcopenshell.api.pset.edit_pset(model, pset=pset, properties={"Status": status})


def export_ifc(doc, objects, project, path, phased=False):
    """`phased`: the model is a phased project's proposal (tetragon.phasing), so each element
    carries IFC4's renovation status, Pset_<Class>Common.Status: EXISTING or NEW."""
    import ifcopenshell
    from ifcopenshell import guid
    from importers import exportIFC

    def identity(name):
        return guid.compress(uuid.uuid5(uuid.NAMESPACE_URL, f"tetragon:{project['id']}:{name}").hex)

    # Identities are metadata: writing them leaves every shape as it is, so objects that were
    # up to date stay so. Neither FreeCAD's exporter, which recomputes the document after
    # storing identities, nor the sheets' recompute then builds the whole model again.
    current = [obj for obj in doc.Objects if "Touched" not in obj.State]
    for obj in doc.Objects:
        if hasattr(obj, "IfcData"):
            stable = (
                getattr(obj, "TetragonId", None)
                or getattr(obj, "TetragonStoreyId", None)
                or obj.Name
            )
            obj.IfcData = {**obj.IfcData, "IfcUID": identity(stable)}
    for obj in current:
        obj.purgeTouched()
    preferences = exportIFC.getPreferences()
    preferences.update(
        {
            "SCHEMA": "IFC4",
            "SCALE_FACTOR": 0.001,
            "IFC_UNIT": "metre",
            "FORCE_BREP": True,
            # FreeCAD 1.1.4 macOS ships an IfcOpenShell BREP serializer that aborts on
            # even a box; 26.3's IfcOpenShell 0.9 has none (ifcopenshell.geom.serialise).
            # FreeCAD's native faceted BREP path preserves our planar solids.
            "SERIALIZE": False,
            "STORE_UID": True,
            "FULL_PARAMETRIC": False,
            "GET_STANDARD": False,
        }
    )
    sites = [obj for obj in doc.Objects if getattr(obj, "IfcType", "") == "Site"]
    # Trimming and capping make one element's shape depend on another's, which the exporter
    # would take for containment and leave the trimming or capping element out; so do a
    # roof's links to the dormers that open it.
    exported_elements = [s for s in project["elements"] if s["id"] in objects]
    if (
        len(exported_elements) < len(project["elements"])
        or any(
            getattr(obj, "TrimBy", []) or getattr(obj, "CapBy", []) or getattr(obj, "BaseBy", [])
            for obj in objects.values()
        )
        or any(spec["kind"] == "dormer" for spec in exported_elements)
    ):
        export_geometry_snapshot(doc, objects, path, preferences, exportIFC)
    else:
        exportIFC.export(sites, str(path), preferences=preferences)
    for obj in current:
        obj.purgeTouched()
    if not path.is_file():
        raise RuntimeError("FreeCAD IFC export produced no file; install IfcOpenShell in FreeCAD")
    model = ifcopenshell.open(str(path))
    context = next(
        c
        for c in model.by_type("IfcGeometricRepresentationContext")
        if c.ContextType == "Model" and not c.is_a("IfcGeometricRepresentationSubContext")
    )
    owner = model.by_type("IfcOwnerHistory")[0]
    specs = {e["id"]: e for e in project["elements"]}
    levels = {s["id"]: s["elevation_mm"] for s in project["storeys"]}

    def placement():
        point = model.createIfcCartesianPoint((0.0, 0.0, 0.0))
        return model.createIfcLocalPlacement(
            None, model.createIfcAxis2Placement3D(point, None, None)
        )

    def retessellated(spec):
        return (
            spec.get("profile_voids")
            or spec.get("gutter_outlets")
            or spec.get("arch_rise_mm")
            or spec.get("fixture_type") in CURVED_FIXTURES
        )

    def void(spec, host, bottom, product, voided):
        """An opening's IfcOpeningElement in `voided`, the element of its host wall (record
        `host`, its base `bottom` mm up), filled by `product`."""
        dx, dy = host["end"][0] - host["start"][0], host["end"][1] - host["start"][1]
        length = math.hypot(dx, dy)
        dx, dy = dx / length, dy / length
        origin = (
            (host["start"][0] + spec["offset_mm"] * dx) / 1000,
            (host["start"][1] + spec["offset_mm"] * dy) / 1000,
            (bottom + spec["sill_mm"]) / 1000,
        )
        if spec.get("arch_rise_mm"):
            # An arched door's void follows its head (as the FreeCAD wall's cut): the
            # outline in the wall's plane, extruded through the wall's thickness.
            through = (host["thickness_mm"] + 2) / 1000
            profile = model.createIfcArbitraryClosedProfileDef(
                "AREA",
                None,
                model.createIfcPolyline(
                    [
                        model.createIfcCartesianPoint(point)
                        for point in arched_outline(
                            spec["width_mm"] / 1000,
                            spec["height_mm"] / 1000,
                            spec["arch_rise_mm"] / 1000,
                        )
                    ]
                ),
            )
            solid_position = model.createIfcAxis2Placement3D(
                model.createIfcCartesianPoint(
                    (origin[0] - dy * through / 2, origin[1] + dx * through / 2, origin[2])
                ),
                model.createIfcDirection((dy, -dx, 0.0)),
                model.createIfcDirection((dx, dy, 0.0)),
            )
            depth = through
        else:
            profile_position = model.createIfcAxis2Placement2D(
                model.createIfcCartesianPoint((spec["width_mm"] / 2000, 0.0)), None
            )
            profile = model.createIfcRectangleProfileDef(
                "AREA",
                None,
                profile_position,
                spec["width_mm"] / 1000,
                (host["thickness_mm"] + 2) / 1000,
            )
            solid_position = model.createIfcAxis2Placement3D(
                model.createIfcCartesianPoint(origin),
                model.createIfcDirection((0.0, 0.0, 1.0)),
                model.createIfcDirection((dx, dy, 0.0)),
            )
            depth = spec["height_mm"] / 1000
        solid = model.createIfcExtrudedAreaSolid(
            profile,
            solid_position,
            model.createIfcDirection((0.0, 0.0, 1.0)),
            depth,
        )
        shape = model.createIfcShapeRepresentation(context, "Body", "SweptSolid", [solid])
        representation = model.createIfcProductDefinitionShape(None, None, [shape])
        opening = model.create_entity(
            "IfcOpeningElement",
            GlobalId=identity(spec["id"] + "/void"),
            OwnerHistory=owner,
            Name=spec["id"] + " opening",
            ObjectPlacement=placement(),
            Representation=representation,
            PredefinedType="OPENING",
        )
        model.createIfcRelVoidsElement(
            identity(spec["id"] + "/voids"), owner, None, None, voided, opening
        )
        model.createIfcRelFillsElement(
            identity(spec["id"] + "/fills"), owner, None, None, opening, product
        )
        product.OverallHeight = spec["height_mm"] / 1000
        product.OverallWidth = spec["width_mm"] / 1000

    def tessellated(solids):
        """A faceted body of FreeCAD solids: tessellated in mm, written in metres."""
        import Part

        vertices, triangles = Part.makeCompound(solids).tessellate(0.1)
        points = model.createIfcCartesianPointList3D(
            [(v.x / 1000, v.y / 1000, v.z / 1000) for v in vertices]
        )
        faces = model.createIfcTriangulatedFaceSet(
            points, None, True, [tuple(i + 1 for i in t) for t in triangles], None
        )
        body = model.createIfcShapeRepresentation(context, "Body", "Tessellation", [faces])
        return model.createIfcProductDefinitionShape(None, None, [body])

    def dormer_parts(spec, assembly):
        """A dormer as an assembly of its parts: its front and cheeks as walls, its roof, and
        the window filling a void in its front; and the opening it fills in its host roof."""
        from tetragon.dormers import FRONT, LEFT_CHEEK, PARTS, RIGHT_CHEEK, ROOF, window_record
        from tetragon.freecad_native import dormer_geometry

        id, host = spec["id"], specs[spec["host"]]
        geometry = dormer_geometry(spec, host, levels[host["storey"]])
        solids = objects[id].Shape.Solids
        assembly.ObjectType = "Dormer"
        assembly.PredefinedType = "USERDEFINED"

        def part(ifc_class, key, name, shapes, material, **attributes):
            product = model.create_entity(
                ifc_class,
                GlobalId=identity(f"{id}/{key}"),
                OwnerHistory=owner,
                Name=f"{id} {name}",
                ObjectPlacement=placement(),
                Representation=tessellated(shapes),
                **attributes,
            )
            model.createIfcRelAssociatesMaterial(
                identity(f"{id}/{key}/material"),
                owner,
                None,
                None,
                [product],
                model.createIfcMaterial(material, None, None),
            )
            return product

        cladding = spec["material"]
        front = part("IfcWall", "front", "front", [solids[FRONT]], cladding)
        parts = [
            front,
            part("IfcWall", "left-cheek", "left cheek", [solids[LEFT_CHEEK]], cladding),
            part("IfcWall", "right-cheek", "right cheek", [solids[RIGHT_CHEEK]], cladding),
            part(
                "IfcRoof",
                "roof",
                "roof",
                [solids[ROOF]],
                spec["roof_material"],
                PredefinedType={
                    "gable": "GABLE_ROOF",
                    "hip": "HIP_ROOF",
                    "shed": "SHED_ROOF",
                    "flat": "FLAT_ROOF",
                }[spec["roof_type"]],
            ),
        ]
        window = window_record(spec)
        if window and solids[PARTS:]:
            glazing = part("IfcWindow", "window", "window", solids[PARTS:], window["material"])
            wall = geometry["front"]
            void(window, wall, levels[host["storey"]] + wall["base_mm"], glazing, front)
            parts.append(glazing)
        model.createIfcRelAggregates(identity(f"{id}/parts"), owner, None, None, assembly, parts)
        # The opening it fills in its host roof: a prism standing through the roof's slab.
        foot = geometry["foot"]
        drop = host["thickness_mm"] * math.hypot(1, geometry["slope"])
        z = min(p[2] for p in foot) - drop - 10
        height = max(p[2] for p in foot) + 10 - z
        profile = model.createIfcArbitraryClosedProfileDef(
            "AREA",
            None,
            model.createIfcPolyline(
                [model.createIfcCartesianPoint((x / 1000, y / 1000)) for x, y, _ in foot + foot[:1]]
            ),
        )
        solid = model.createIfcExtrudedAreaSolid(
            profile,
            model.createIfcAxis2Placement3D(
                model.createIfcCartesianPoint((0.0, 0.0, z / 1000)), None, None
            ),
            model.createIfcDirection((0.0, 0.0, 1.0)),
            height / 1000,
        )
        shape = model.createIfcShapeRepresentation(context, "Body", "SweptSolid", [solid])
        opening = model.create_entity(
            "IfcOpeningElement",
            GlobalId=identity(id + "/void"),
            OwnerHistory=owner,
            Name=id + " opening",
            ObjectPlacement=placement(),
            Representation=model.createIfcProductDefinitionShape(None, None, [shape]),
            PredefinedType="OPENING",
        )
        model.createIfcRelVoidsElement(
            identity(id + "/voids"), owner, None, None, model.by_guid(identity(host["id"])), opening
        )
        model.createIfcRelFillsElement(
            identity(id + "/fills"), owner, None, None, opening, assembly
        )

    from ifcopenshell.util.element import remove_deep2

    # The faceted bodies FreeCAD wrote for the elements tessellated below are deleted first,
    # while the file is as FreeCAD wrote it. Deleted once the properties had been added, each
    # took about a second (15 bodies, 16 s); the file and its numbering are the same.
    for spec in exported_elements:
        if retessellated(spec) or spec["kind"] == "dormer":
            product = model.by_guid(identity(spec["id"]))
            old_representation = product.Representation
            product.Representation = None
            remove_deep2(model, old_representation)
        if spec["kind"] == "dormer":
            # An assembly of its parts (dormer_parts), each with its own body.
            import ifcopenshell.api.root

            ifcopenshell.api.root.reassign_class(
                model, product=product, ifc_class="IfcElementAssembly"
            )
        if spec["kind"] == "wall" and spec.get("curtain"):
            # Revit's curtain wall exports as IfcCurtainWall (tetragon.curtain).
            import ifcopenshell.api.root

            product = model.by_guid(identity(spec["id"]))
            if not product.is_a("IfcCurtainWall"):
                ifcopenshell.api.root.reassign_class(
                    model, product=product, ifc_class="IfcCurtainWall"
                )
        if spec["kind"] == "fixture":
            # FreeCAD writes furniture as an IfcFurnishingElement, and every class's first
            # predefined type (a WC a BATH, a hob a DISHWASHER).
            import ifcopenshell.api.root

            ifc_class, predefined, object_type = FIXTURE_CLASSES[spec["fixture_type"]]
            product = model.by_guid(identity(spec["id"]))
            if not product.is_a(ifc_class):
                product = ifcopenshell.api.root.reassign_class(
                    model, product=product, ifc_class=ifc_class
                )
            product.PredefinedType, product.ObjectType = predefined, object_type
    for spec in exported_elements:
        product = model.by_guid(identity(spec["id"]))
        if retessellated(spec):
            # FreeCAD's faceted-BREP fallback scales to metres before applying its
            # default tessellation=1. Thin curved rainwater details need an explicit
            # CAD-unit tolerance; tessellate in mm, then convert the coordinates.
            vertices, triangles = objects[spec["id"]].Shape.tessellate(0.1)
            points = model.createIfcCartesianPointList3D(
                [(v.x / 1000, v.y / 1000, v.z / 1000) for v in vertices]
            )
            faces = model.createIfcTriangulatedFaceSet(
                points, None, True, [tuple(i + 1 for i in t) for t in triangles], None
            )
            body = model.createIfcShapeRepresentation(context, "Body", "Tessellation", [faces])
            product.Representation = model.createIfcProductDefinitionShape(None, None, [body])
            product.ObjectPlacement = placement()
        properties = [
            model.createIfcPropertySingleValue(
                name, None, model.create_entity("IfcText", value), None
            )
            for name, value in {
                "ElementId": spec["id"],
                "EvidenceStatus": spec["evidence"]["status"],
                "SourceIds": json.dumps(spec["evidence"]["source_ids"]),
                "EvidenceNote": spec["evidence"]["note"],
                "Parameters": json.dumps(spec, ensure_ascii=False),
                "ProductReference": json.dumps(spec.get("product"), ensure_ascii=False),
            }.items()
        ]
        pset = model.createIfcPropertySet(
            identity(spec["id"] + "/evidence"), owner, "Tetragon_Evidence", None, properties
        )
        model.createIfcRelDefinesByProperties(
            identity(spec["id"] + "/properties"), owner, None, None, [product], pset
        )
        if phased:
            renovation_status(model, product, spec)
        material = model.createIfcMaterial(spec["material"], None, None)
        if spec["kind"] == "balcony":
            product.ObjectType = "Balcony assembly — inspired design"
            if spec.get("construction", "steel") == "concrete":
                # The slab and the railing standing on it, each in its own material.
                slab = model.createIfcMaterial(spec["deck_material"], None, "Concrete")
                material = model.createIfcMaterialConstituentSet(
                    "Concrete balcony",
                    None,
                    [
                        model.createIfcMaterialConstituent("Slab", None, slab, None, "Slab"),
                        model.createIfcMaterialConstituent(
                            "Railing", None, material, None, "Railing"
                        ),
                    ],
                )
        model.createIfcRelAssociatesMaterial(
            identity(spec["id"] + "/material"), owner, None, None, [product], material
        )
        if spec["kind"] in ("window", "door"):
            host = host_for(specs, spec, through=True)  # a void through a curved wall's bulge
            bottom = levels[host["storey"]] + host["base_mm"]
            void(spec, host, bottom, product, model.by_guid(identity(spec["host"])))
        if spec["kind"] == "dormer":
            dormer_parts(spec, product)
    for storey in project["storeys"]:
        entity = model.by_guid(identity("storey_" + storey["id"]))
        entity.Elevation = storey["elevation_mm"] / 1000
        # FreeCAD 26.3 gives each storey an ElementQuantities set whose Height is 0.
        for relation in entity.IsDefinedBy or ():
            for quantity in getattr(relation.RelatingPropertyDefinition, "Quantities", None) or ():
                if quantity.is_a("IfcQuantityLength") and quantity.Name == "Height":
                    quantity.LengthValue = storey["height_mm"] / 1000
    site = project["site"]
    if site["origin_easting_m"] is not None:
        crs = model.create_entity(
            "IfcProjectedCRS",
            Name="EPSG:25832",
            GeodeticDatum="ETRS89",
            VerticalDatum=site["vertical_datum"] if site["vertical_datum"] != "unknown" else None,
        )
        # north_angle_deg is clockwise from local +Y to true/grid north.
        angle = math.radians(site["north_angle_deg"])
        model.create_entity(
            "IfcMapConversion",
            SourceCRS=context,
            TargetCRS=crs,
            Eastings=site["origin_easting_m"],
            Northings=site["origin_northing_m"],
            OrthogonalHeight=site["origin_elevation_m"],
            XAxisAbscissa=math.cos(angle),
            XAxisOrdinate=math.sin(angle),
            Scale=1.0,
        )
    model.write(str(path))
    return {
        "schema": "IFC4",
        "units": "metres",
        "elements": len(objects),
        "openings": len(model.by_type("IfcOpeningElement")),
        "storeys": len(model.by_type("IfcBuildingStorey")),
        "georeferenced": site["origin_easting_m"] is not None,
    }
