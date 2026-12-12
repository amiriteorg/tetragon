"""A3 sheets at an exact scale, using OCC sections and TechDraw hidden-line projections."""

import html


class CroppedObject:
    """An element's shape as a view's crop region left it, its solids keeping their places:
    Parts lists (index among the element's own solids, the part of that solid inside the
    region) and Count is how many solids the element has (solid_parts reads them)."""

    def __init__(self, parts, count, shape=None):
        import Part

        self.Parts, self.Count = parts, count
        self.Shape = shape if shape is not None else Part.makeCompound([s for _, s in parts])


def solid_parts(obj):
    """An element's solids, each with its index among the element's own, and how many it has:
    as built, or as a crop region left them (CroppedObject). Drawings that style a solid by
    its index (a dormer's parts, a window's frame and glass) read them so."""
    parts = getattr(obj, "Parts", None)
    if parts is not None:
        return parts, obj.Count
    solids = obj.Shape.Solids
    return list(enumerate(solids)), len(solids)


def cropped(objects, drawing):
    """The elements as a view's crop region (Crop View) leaves them, and whether it left any
    out or cut any: those inside as they are, those across its edge cut at it solid by solid,
    those outside left out. Without Crop View, as they are."""
    from tetragon.view_tools import crop_axes, crop_region

    region = crop_region(drawing)
    if region is None or not objects:
        return objects, False
    import Part

    from tetragon.freecad_native import vector

    boxes = {id: obj.Shape.BoundBox for id, obj in objects.items()}
    low = [min(getattr(b, f"{c}Min") for b in boxes.values()) - 1000 for c in "XYZ"]
    high = [max(getattr(b, f"{c}Max") for b in boxes.values()) + 1000 for c in "XYZ"]
    a, b = crop_axes(drawing)
    low[a], low[b], high[a], high[b] = region
    box = Part.makeBox(*(top - bottom for bottom, top in zip(low, high, strict=True)), vector(low))
    out, cut = {}, False
    for id, obj in objects.items():
        bounds = boxes[id]
        lows = (bounds.XMin, bounds.YMin, bounds.ZMin)
        highs = (bounds.XMax, bounds.YMax, bounds.ZMax)
        if any(highs[i] <= low[i] or lows[i] >= high[i] for i in range(3)):
            cut = True
            continue
        if all(lows[i] >= low[i] and highs[i] <= high[i] for i in range(3)):
            out[id] = obj
            continue
        cut = True
        solids = obj.Shape.Solids
        if not solids:  # faces or a shell: cut whole
            shape = obj.Shape.common(box)
            if not shape.isNull() and shape.Faces:
                out[id] = CroppedObject([], 0, shape)
            continue
        parts = []
        for index, solid in enumerate(solids):
            part = solid.common(box)
            if not part.isNull() and part.Solids:
                parts.append((index, part.Solids[0] if len(part.Solids) == 1 else part))
        if parts:
            out[id] = CroppedObject(parts, len(solids))
    if not out:
        raise ValueError(f"The crop region of {drawing['title']} holds none of the model")
    return out, cut


def drawing_svg(objects, drawing, project_name, project=None, styles=None, occluders=None):
    """`styles`: the elements a phase filter overrides (tetragon.phasing.styles); an
    architectural drawing draws them halftone or dashed, demolished ones hidden by
    `occluders` (the building as it stood); an outline drawing draws them as it draws all.
    An oblique section or elevation (tetragon.oblique) is drawn as the axis view of its
    turned frame."""
    from tetragon.oblique import straightened

    shapes = [o.Shape for o in (occluders or {}).values()]
    objects, drawing, project, shapes = straightened(objects, drawing, project or {}, shapes)
    objects, partial = cropped(objects, drawing)
    if drawing.get("detail") == "architectural":
        from tetragon.architectural_drawings import sheet

        return sheet(objects, drawing, project, partial=partial, styles=styles, occluders=shapes)
    import FreeCAD as App
    import Part
    import TechDraw

    from tetragon.freecad_native import vector

    shapes = [o.Shape for o in objects.values()]
    if not shapes:
        raise ValueError("Cannot draw an empty model")
    compound = Part.makeCompound(shapes)
    bb = compound.BoundBox
    axis, scale, pos, sign = (drawing[k] for k in ("axis", "scale", "position_mm", "direction"))
    if drawing["kind"] == "elevation":
        # Explicit right/up/toward-viewer axes avoid TechDraw's rotated default facade basis.
        matrix = App.Matrix()
        if axis == "x":
            matrix.A11, matrix.A12, matrix.A13 = 0, sign, 0
            matrix.A21, matrix.A22, matrix.A23 = 0, 0, 1
            matrix.A31, matrix.A32, matrix.A33 = sign, 0, 0
        else:
            matrix.A11, matrix.A12, matrix.A13 = -sign, 0, 0
            matrix.A21, matrix.A22, matrix.A23 = 0, 0, 1
            matrix.A31, matrix.A32, matrix.A33 = 0, sign, 0
        transformed = compound.copy()
        transformed.transformShape(matrix)
        bounds = transformed.BoundBox
        xmin, ymin, xmax, ymax = bounds.XMin, -bounds.YMax, bounds.XMax, -bounds.YMin
        content = TechDraw.projectToSVG(transformed, vector((0, 0, 1)), "ShowHiddenLines")
        content = content.replace('stroke-width="1.0"', f'stroke-width="{0.18 * scale}"')
    else:
        span = max(abs(v) for v in [bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax]) + 10000
        if axis == "x":
            pts = [(pos, -span, -span), (pos, span, -span), (pos, span, span), (pos, -span, span)]

            def project(p):
                return sign * p.y, -p.z
        elif axis == "y":
            pts = [(-span, pos, -span), (span, pos, -span), (span, pos, span), (-span, pos, span)]

            def project(p):
                return -sign * p.x, -p.z
        else:
            pts = [(-span, -span, pos), (span, -span, pos), (span, span, pos), (-span, span, pos)]

            def project(p):
                return p.x, -p.y

        plane = Part.Face(Part.makePolygon([vector(p) for p in pts + pts[:1]]))
        paths, coordinates = [], []
        for shape in shapes:
            for edge in shape.section(plane).Edges:
                points = [project(p) for p in edge.discretize(Deflection=0.2)]
                if len(points) < 2:
                    continue
                coordinates.extend(points)
                d = "M " + " L ".join(f"{x:.4f},{y:.4f}" for x, y in points)
                paths.append(f'<path d="{d}"/>')
        if not coordinates:
            raise ValueError(f"Drawing {drawing['id']}: cut plane does not intersect the building")
        xmin, xmax = min(p[0] for p in coordinates), max(p[0] for p in coordinates)
        ymin, ymax = min(p[1] for p in coordinates), max(p[1] for p in coordinates)
        content = (
            f'<g fill="none" stroke="#17252a" stroke-width="{0.35 * scale}">'
            + "".join(paths)
            + "</g>"
        )
    width, height = (xmax - xmin) / scale, (ymax - ymin) / scale
    if width > 370 or height > 220:
        raise ValueError(
            f"Drawing {drawing['id']} does not fit A3 at 1:{scale}; choose a larger scale denominator"
        )
    left, top = (420 - width) / 2, 20 + (220 - height) / 2
    title = html.escape(drawing["title"])
    name = html.escape(project_name)
    # The title block's corner holds the sheet number, as a numbered architectural sheet does.
    number = html.escape(drawing.get("sheet_number") or "TETRAGON")
    if len(project_name) > 70 or len(drawing["title"]) > 70:
        raise ValueError("Sheet project name and drawing title must each fit within 70 characters")
    label = html.escape(
        f"{drawing['kind'].upper()} · {axis.upper()} = {pos:g} mm · {drawing['id']}"
    )
    bar_mm = 5000 if scale >= 50 else 1000
    bar_width = min(80, bar_mm / scale)
    bar_mm = bar_width * scale
    dim_y = top + height + 7
    # Where the view lies on the paper, which tetragon.dxf reads to write it at full size.
    frame = f"{left:.6f} {top:.6f} {scale:g} {xmin:.6f} {ymin:.6f}"
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="420mm" height="297mm" viewBox="0 0 420 297" data-view-frame="{frame}">
<title>{name} — {title}</title>
<rect width="420" height="297" fill="white"/>
<g fill="none" stroke="#24343b" stroke-width="0.25"><rect x="10" y="10" width="400" height="277"/><path d="M10 252H410 M300 252V287"/></g>
<g transform="translate({left:.6f},{top:.6f}) scale({1 / scale:.9f}) translate({-xmin:.6f},{-ymin:.6f})">{content}</g>
<g fill="none" stroke="#57656c" stroke-width="0.18"><path d="M{left} {dim_y - 2}v4 M{left + width} {dim_y - 2}v4 M{left} {dim_y}h{width}"/></g>
<g font-family="sans-serif" fill="#24343b">
<text x="210" y="{dim_y - 1.5}" text-anchor="middle" font-size="2.8">{xmax - xmin:.0f} mm overall</text>
<text x="16" y="261" font-size="4.5">{name}</text>
<text x="16" y="269" font-size="4">{title}</text>
<text x="16" y="277" font-size="2.6">{label}</text>
<text x="16" y="283" font-size="2.6" fill="#57656c">Model-derived geometry · verify source dimensions and project evidence before construction</text>
<text x="307" y="261" font-size="4.5">{number}</text>
<text x="307" y="269" font-size="3.2">A3 · 1:{scale} · millimetres</text>
<text x="307" y="283" font-size="2.5">0</text><text x="{307 + bar_width}" y="283" font-size="2.5" text-anchor="end">{bar_mm / 1000:g} m</text>
</g><path d="M307 274v4 M307 276h{bar_width} M{307 + bar_width} 274v4" stroke="#24343b" stroke-width="0.35" fill="none"/>
</svg>'''
