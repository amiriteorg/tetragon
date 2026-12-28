"""Bundled Blender entry point. Receives geometry and verified local assets, never scripts."""

import json
import math
import random
import sys
import time
import zlib
from pathlib import Path

try:
    import bpy
    from mathutils import Vector
except ImportError:  # pure-Python helper tests outside Blender
    bpy = None
    Vector = None


def material(name, color, roughness=0.65, metal=0):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (*color, 1)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metal
    return mat


def standing_seams(mat, spacing=0.5, height=0.03, shade=0.55):
    """Standing seams on a sheet-metal roof or spire: a ridge every `spacing` metres along the
    face's metre UVs (u across the fall line, v down it), `height` tall in bump, each throwing a
    dark line on one side as a 25-38 mm seam does in low sun, so a copper or zinc roof reads as
    sheets, not one cast surface, from the street."""
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    wave = nodes.new("ShaderNodeTexWave")
    wave.wave_type, wave.bands_direction, wave.wave_profile = "BANDS", "X", "SAW"
    # Blender's banded wave repeats every 2 pi / (20 x scale) units along its axis.
    wave.inputs["Scale"].default_value = 2 * math.pi / (20 * spacing)
    wave.inputs["Distortion"].default_value = 0.0
    links.new(nodes.new("ShaderNodeTexCoord").outputs["UV"], wave.inputs["Vector"])
    ridge = nodes.new("ShaderNodeMapRange")
    ridge.inputs["From Min"].default_value, ridge.inputs["From Max"].default_value = 0.9, 0.975
    links.new(wave.outputs["Fac"], ridge.inputs["Value"])
    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Distance"].default_value = height
    links.new(ridge.outputs["Result"], bump.inputs["Height"])
    if bsdf.inputs["Normal"].is_linked:
        links.new(bsdf.inputs["Normal"].links[0].from_socket, bump.inputs["Normal"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    colour = bsdf.inputs["Base Color"]
    if colour.is_linked:
        base = colour.links[0].from_socket
    else:
        rgb = nodes.new("ShaderNodeRGB")
        rgb.outputs[0].default_value = colour.default_value[:]
        base = rgb.outputs[0]
    line = nodes.new("ShaderNodeMix")
    line.data_type = "RGBA"
    line.blend_type = "MULTIPLY"
    links.new(ridge.outputs["Result"], line.inputs[0])
    links.new(base, line.inputs[6])
    line.inputs[7].default_value = (shade, shade, shade, 1.0)
    links.new(line.outputs[2], colour)
    mat["TetragonStandingSeams"] = spacing


def textured(name, colors, width, height, mortar, bump_depth):
    mat = material(name, colors[0])
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    coord = nodes.new("ShaderNodeTexCoord")
    brick = nodes.new("ShaderNodeTexBrick")
    links.new(coord.outputs["UV"], brick.inputs["Vector"])
    for key, value in [
        ("Scale", 1),
        ("Mortar Size", mortar),
        ("Mortar Smooth", 0.001),
        ("Brick Width", width),
        ("Row Height", height),
    ]:
        brick.inputs[key].default_value = value
    brick.inputs["Color1"].default_value = (*colors[0], 1)
    brick.inputs["Color2"].default_value = (*colors[1], 1)
    brick.inputs["Mortar"].default_value = (*colors[2], 1)
    links.new(brick.outputs["Color"], bsdf.inputs["Base Color"])
    noise = nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 160
    noise.inputs["Detail"].default_value = 3
    links.new(coord.outputs["UV"], noise.inputs["Vector"])
    fine = nodes.new("ShaderNodeBump")
    fine.inputs["Strength"].default_value = 0.32
    fine.inputs["Distance"].default_value = 0.001
    links.new(noise.outputs["Fac"], fine.inputs["Height"])
    bump = nodes.new("ShaderNodeBump")
    bump.invert = True
    bump.inputs["Strength"].default_value = 0.65
    bump.inputs["Distance"].default_value = bump_depth
    links.new(brick.outputs["Fac"], bump.inputs["Height"])
    links.new(fine.outputs["Normal"], bump.inputs["Normal"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    if name.startswith("Clay"):
        brick.offset = 0
        separate = nodes.new("ShaderNodeSeparateXYZ")
        links.new(coord.outputs["UV"], separate.inputs[0])
        frequency = nodes.new("ShaderNodeMath")
        frequency.operation = "MULTIPLY"
        frequency.inputs[1].default_value = 2 * math.pi / width
        links.new(separate.outputs["X"], frequency.inputs[0])
        wave = nodes.new("ShaderNodeMath")
        wave.operation = "SINE"
        links.new(frequency.outputs[0], wave.inputs[0])
        curve = nodes.new("ShaderNodeBump")
        curve.inputs["Strength"].default_value = 0.7
        curve.inputs["Distance"].default_value = 0.018
        links.new(wave.outputs[0], curve.inputs["Height"])
        links.new(bump.outputs["Normal"], curve.inputs["Normal"])
        links.new(curve.outputs["Normal"], bsdf.inputs["Normal"])
    mat["TetragonMeanColor"] = [(a + b) / 2 for a, b in zip(colors[0], colors[1], strict=True)]
    return mat


def grain(mat, mottle=0.05, scale=0.8, bump=0.3):
    """Illustrative surface grain in metre UVs: low-frequency mottling of the swatch
    and a fine sand bump. The swatch feeds the "Tetragon tint" node, so tint() keeps
    the grain."""
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    coord = nodes.new("ShaderNodeTexCoord")
    tint_node = nodes.new("ShaderNodeRGB")
    tint_node.name = "Tetragon tint"
    tint_node.outputs[0].default_value = bsdf.inputs["Base Color"].default_value[:]
    patches = nodes.new("ShaderNodeTexNoise")
    patches.inputs["Scale"].default_value = scale
    patches.inputs["Detail"].default_value = 6
    links.new(coord.outputs["UV"], patches.inputs["Vector"])
    shade = nodes.new("ShaderNodeMapRange")
    shade.inputs["From Min"].default_value = 0.3
    shade.inputs["From Max"].default_value = 0.7
    shade.inputs["To Min"].default_value = 1 - mottle
    shade.inputs["To Max"].default_value = 1 + mottle
    links.new(patches.outputs["Fac"], shade.inputs["Value"])
    mix = nodes.new("ShaderNodeVectorMath")
    mix.operation = "SCALE"
    links.new(tint_node.outputs[0], mix.inputs[0])
    links.new(shade.outputs["Result"], mix.inputs["Scale"])
    links.new(mix.outputs["Vector"], bsdf.inputs["Base Color"])
    if bump:
        sand = nodes.new("ShaderNodeTexNoise")
        sand.inputs["Scale"].default_value = 350
        links.new(coord.outputs["UV"], sand.inputs["Vector"])
        node = nodes.new("ShaderNodeBump")
        node.inputs["Strength"].default_value = bump
        node.inputs["Distance"].default_value = 0.0004
        links.new(sand.outputs["Fac"], node.inputs["Height"])
        links.new(node.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def galvanised(name):
    """Hot-dip galvanised steel: metallic zinc, spangle cells varying the roughness,
    and dull and bright patches. Illustrative, not a manufacturer finish."""
    mat = grain(material(name, (0.40, 0.42, 0.41), 0.4, 1.0), mottle=0.08, scale=1.5, bump=0)
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    coord = nodes.new("ShaderNodeTexCoord")
    spangle = nodes.new("ShaderNodeTexVoronoi")
    spangle.inputs["Scale"].default_value = 60
    links.new(coord.outputs["UV"], spangle.inputs["Vector"])
    rough = nodes.new("ShaderNodeMapRange")
    rough.inputs["To Min"].default_value = 0.28
    rough.inputs["To Max"].default_value = 0.5
    links.new(spangle.outputs["Color"], rough.inputs["Value"])
    links.new(rough.outputs["Result"], nodes.get("Principled BSDF").inputs["Roughness"])
    return mat


def frosted(name):
    """Frosted (matteret) glass: light passes but scatters, so the panel reads light and
    milky, not clear, tinted white/light blue. Illustrative, not a manufacturer finish."""
    mat = material(name, (0.76, 0.88, 1.0), 0.45)
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    # Half the light passes: at 0.8 the panel showed mostly what lies behind it and read grey,
    # not white/light blue (measured in balcony renders).
    bsdf.inputs["Transmission Weight"].default_value = 0.55
    bsdf.inputs["IOR"].default_value = 1.52
    return mat


def flatten_banding(image, window):
    """A linear copy of an albedo with its row-to-row, then column-to-column, tone evened out:
    each pixel scaled by the mean over the image of a moving average `window` pixels wide (a
    course, say) over its own. Joints and each unit's tone stay; stripes from courses lighter or
    darker than their neighbours go."""
    import numpy

    width, height = image.size
    pixels = numpy.empty(width * height * 4, numpy.float32)
    image.pixels.foreach_get(pixels)
    rgba = pixels.reshape(height, width, 4).astype(numpy.float64)
    rgb = rgba[..., :3]
    if not image.is_float:
        rgb[:] = numpy.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    window |= 1  # odd, so the average centres on its own row
    weights = numpy.ones(window) / window

    def even(profile):
        # A circular moving average: the map tiles, so its ends meet.
        wrapped = numpy.pad(profile, window, mode="wrap")
        smooth = numpy.convolve(wrapped, weights, mode="same")[window:-window]
        return profile.mean() / numpy.maximum(smooth, 1e-6)

    luminance = rgb @ numpy.array([0.2126, 0.7152, 0.0722])
    rgb *= even(luminance.mean(axis=1))[:, None, None]
    luminance = rgb @ numpy.array([0.2126, 0.7152, 0.0722])
    rgb *= even(luminance.mean(axis=0))[None, :, None]
    result = bpy.data.images.new(image.name + " / even", width, height, float_buffer=True)
    result.colorspace_settings.name = "Linear Rec.709"
    result.pixels.foreach_set(rgba.astype(numpy.float32).ravel())
    result.pack()
    return result


def flatten_tone(image, window):
    """A linear copy of an albedo with its patchy tone evened out: each pixel scaled by the
    image's mean luminance over a local mean about it, `window` (rows, columns) pixels across.
    Patches of darker or lighter units, which line up into diagonal bands when the map repeats,
    go; detail finer than the window (each unit's tone, the joints) stays. The local mean is
    three box averages each way, each the window over the square root of 3 across: the spread
    of one box the window across, but with a Gaussian's soft edges, so a lone dark unit leaves
    no square halo and the joint pattern no hatching."""
    import numpy

    width, height = image.size
    pixels = numpy.empty(width * height * 4, numpy.float32)
    image.pixels.foreach_get(pixels)
    rgba = pixels.reshape(height, width, 4).astype(numpy.float64)
    rgb = rgba[..., :3]
    if not image.is_float:
        rgb[:] = numpy.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)

    def average(values, size):
        # A circular moving mean `size` (odd) rows tall, from a running sum: the map tiles, so
        # its ends meet.
        reach = size // 2
        rows = len(values)
        total = numpy.cumsum(values[numpy.arange(-reach - 1, rows + reach) % rows], axis=0)
        return (total[size:] - total[:-size]) / size

    rows, columns = (max(1, round(span / 3**0.5)) | 1 for span in window)
    luminance = rgb @ numpy.array([0.2126, 0.7152, 0.0722])
    local = luminance
    for _ in range(3):
        local = average(average(local, rows).T, columns).T
    rgb *= (luminance.mean() / numpy.maximum(local, 1e-6))[..., None]
    result = bpy.data.images.new(image.name + " / even tone", width, height, float_buffer=True)
    result.colorspace_settings.name = "Linear Rec.709"
    result.pixels.foreach_set(rgba.astype(numpy.float32).ravel())
    result.pack()
    return result


def scan_tones(image):
    """Linear brick, lighter brick and joint colours of a scanned brick: the mean colours of
    the pixels around its 35th and 75th and below its 8th luminance percentiles."""
    import numpy

    pixels = numpy.empty(len(image.pixels), numpy.float32)
    image.pixels.foreach_get(pixels)
    rgb = pixels.reshape(-1, 4)[:: max(1, len(pixels) // 4 // 65536), :3].astype(numpy.float64)
    if not image.is_float:
        rgb = numpy.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    luminance = rgb @ numpy.array([0.2126, 0.7152, 0.0722])
    p = numpy.percentile(luminance, [3, 8, 30, 40, 70, 80])
    return [
        [float(v) for v in rgb[(luminance >= low) & (luminance <= high)].mean(axis=0)]
        for low, high in ((p[2], p[3]), (p[4], p[5]), (p[0], p[1]))
    ]


def mean_color(mat):
    """Scene-linear mean of a material's albedo: recorded for procedural textures,
    measured (subsampled) for a scanned albedo."""
    if "TetragonMeanColor" not in mat:
        node = mat.node_tree.nodes.get("Tetragon albedo")
        if not node:
            return None
        import numpy

        image = node.image
        pixels = numpy.empty(len(image.pixels), numpy.float32)
        image.pixels.foreach_get(pixels)
        rgb = pixels.reshape(-1, 4)[:: max(1, len(pixels) // 4 // 65536), :3]
        if not image.is_float:
            rgb = numpy.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
        mat["TetragonMeanColor"] = [float(v) for v in rgb.mean(axis=0)]
    return list(mat["TetragonMeanColor"])


def tint(mat, rgb, keep_texture=False, chroma=False):
    """Apply a scene-linear swatch. Grain keeps its mottling; with keep_texture, a
    texture keeps its light and dark detail: the swatch times the texture's luminance
    over its mean luminance, so the hue is the swatch's however dark the texture is.
    With chroma (0..1) too, the swatch times the texture over its mean colour, channel by
    channel, blended that far from the luminance ratio: the texture keeps that share of its hue
    variation (yellow and grey bricks, lichen) and its mean is still the swatch. Otherwise the
    colour is flat, as before."""
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    if nodes.get("Tetragon tint"):
        nodes["Tetragon tint"].outputs[0].default_value = (*rgb, 1)
        return
    mean = mean_color(mat) if keep_texture and bsdf.inputs["Base Color"].links else None
    if mean and chroma:
        scale = nodes.get("Tetragon texture tint")
        if not scale:
            texture = bsdf.inputs["Base Color"].links[0].from_socket
            hue = nodes.new("ShaderNodeVectorMath")
            hue.operation = "DIVIDE"
            links.new(texture, hue.inputs[0])
            hue.inputs[1].default_value = [max(v, 1e-4) for v in mean]
            luminance = nodes.new("ShaderNodeRGBToBW")
            links.new(texture, luminance.inputs[0])
            tone = nodes.new("ShaderNodeMath")
            tone.operation = "DIVIDE"
            links.new(luminance.outputs[0], tone.inputs[0])
            tone.inputs[1].default_value = max(
                0.2126 * mean[0] + 0.7152 * mean[1] + 0.0722 * mean[2], 1e-4
            )
            level = nodes.new("ShaderNodeMix")
            level.name = "Tetragon texture level"
            level.data_type = "RGBA"
            level.inputs[0].default_value = chroma
            links.new(tone.outputs[0], level.inputs[6])
            links.new(hue.outputs["Vector"], level.inputs[7])
            scale = nodes.new("ShaderNodeVectorMath")
            scale.name = "Tetragon texture tint"
            scale.operation = "MULTIPLY"
            links.new(level.outputs[2], scale.inputs[0])
            links.new(scale.outputs["Vector"], bsdf.inputs["Base Color"])
        scale.inputs[1].default_value = rgb
        return
    if mean:
        scale = nodes.get("Tetragon texture tint")
        if not scale:
            luminance = nodes.new("ShaderNodeRGBToBW")
            links.new(bsdf.inputs["Base Color"].links[0].from_socket, luminance.inputs[0])
            level = nodes.new("ShaderNodeMath")
            level.name = "Tetragon texture level"
            level.operation = "DIVIDE"
            links.new(luminance.outputs[0], level.inputs[0])
            # Rec. 709 luminance, as Blender's default colour management weighs it.
            level.inputs[1].default_value = max(
                0.2126 * mean[0] + 0.7152 * mean[1] + 0.0722 * mean[2], 1e-4
            )
            scale = nodes.new("ShaderNodeVectorMath")
            scale.name = "Tetragon texture tint"
            scale.operation = "SCALE"
            links.new(level.outputs[0], scale.inputs["Scale"])
            links.new(scale.outputs["Vector"], bsdf.inputs["Base Color"])
        scale.inputs[0].default_value = rgb
        return
    for link in list(bsdf.inputs["Base Color"].links):
        links.remove(link)
    bsdf.inputs["Base Color"].default_value = (*rgb, 1)


def image_material(name, spec, directory, photoreal=False, role=None):
    """Scanned PBR maps in metre UVs; normal/roughness/height are data, not colour."""
    mat = material(name, (0.5, 0.5, 0.5))
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    coord = nodes.new("ShaderNodeTexCoord")
    mapping = nodes.new("ShaderNodeVectorMath")
    mapping.operation = "MULTIPLY"
    mapping.inputs[1].default_value = (1 / spec["repeat_m"][0], 1 / spec["repeat_m"][1], 1)
    links.new(coord.outputs["UV"], mapping.inputs[0])
    maps = {}
    for channel in ("albedo", "normal", "roughness", "displacement"):
        if not spec.get(channel):
            continue
        node = nodes.new("ShaderNodeTexImage")
        node.image = bpy.data.images.load(
            str(directory / "assets" / spec[channel]), check_existing=True
        )
        node.image.colorspace_settings.name = "sRGB" if channel == "albedo" else "Non-Color"
        node.image.pack()
        node.image.filepath = "//assets/" + spec[channel]
        node.extension = "REPEAT"
        links.new(mapping.outputs["Vector"], node.inputs["Vector"])
        maps[channel] = node
    maps["albedo"].name = "Tetragon albedo"
    albedo_out = maps["albedo"].outputs["Color"]
    rough_out = maps["roughness"].outputs["Color"] if "roughness" in maps else None
    disp_out = maps["displacement"].outputs["Color"] if "displacement" in maps else None

    if photoreal and role == "plaster":
        # Dual-scale rotated UV anti-tiling erases 1.5 m grid repetition on broad facades, and
        # damping macro blotches keeps fine mineral render grain without raw-concrete camo spots.
        alt_map = nodes.new("ShaderNodeMapping")
        alt_map.inputs["Scale"].default_value = (
            0.58 / spec["repeat_m"][0],
            0.58 / spec["repeat_m"][1],
            1.0,
        )
        alt_map.inputs["Rotation"].default_value = (0.0, 0.0, 0.646)
        alt_map.inputs["Location"].default_value = (0.37, 0.71, 0.0)
        links.new(coord.outputs["UV"], alt_map.inputs["Vector"])
        geom = nodes.new("ShaderNodeNewGeometry")
        mask_noise = nodes.new("ShaderNodeTexNoise")
        mask_noise.inputs["Scale"].default_value = 0.28
        mask_noise.inputs["Detail"].default_value = 3.0
        mask_noise.inputs["Roughness"].default_value = 0.55
        links.new(geom.outputs["Position"], mask_noise.inputs["Vector"])
        mask = nodes.new("ShaderNodeMapRange")
        mask.interpolation_type = "SMOOTHSTEP"
        mask.inputs["From Min"].default_value = 0.34
        mask.inputs["From Max"].default_value = 0.66
        links.new(mask_noise.outputs["Fac"], mask.inputs["Value"])

        alt_albedo = nodes.new("ShaderNodeTexImage")
        alt_albedo.image = maps["albedo"].image
        alt_albedo.extension = "REPEAT"
        links.new(alt_map.outputs["Vector"], alt_albedo.inputs["Vector"])
        blend_rgb = nodes.new("ShaderNodeMix")
        blend_rgb.data_type = "RGBA"
        links.new(mask.outputs["Result"], blend_rgb.inputs[0])
        links.new(albedo_out, blend_rgb.inputs[6])
        links.new(alt_albedo.outputs["Color"], blend_rgb.inputs[7])
        mean = mean_color(mat)
        damp = nodes.new("ShaderNodeMix")
        damp.data_type = "RGBA"
        damp.inputs[0].default_value = 0.46
        links.new(blend_rgb.outputs[2], damp.inputs[6])
        damp.inputs[7].default_value = (*mean, 1.0)
        albedo_out = damp.outputs[2]

        if "roughness" in maps:
            alt_r = nodes.new("ShaderNodeTexImage")
            alt_r.image = maps["roughness"].image
            alt_r.extension = "REPEAT"
            links.new(alt_map.outputs["Vector"], alt_r.inputs["Vector"])
            blend_r = nodes.new("ShaderNodeMix")
            blend_r.data_type = "FLOAT"
            links.new(mask.outputs["Result"], blend_r.inputs[0])
            links.new(rough_out, blend_r.inputs[2])
            links.new(alt_r.outputs["Color"], blend_r.inputs[3])
            remap_r = nodes.new("ShaderNodeMapRange")
            remap_r.inputs["To Min"].default_value = 0.76
            remap_r.inputs["To Max"].default_value = 0.94
            links.new(blend_r.outputs[0], remap_r.inputs["Value"])
            rough_out = remap_r.outputs["Result"]
        if "displacement" in maps:
            alt_d = nodes.new("ShaderNodeTexImage")
            alt_d.image = maps["displacement"].image
            alt_d.extension = "REPEAT"
            links.new(alt_map.outputs["Vector"], alt_d.inputs["Vector"])
            blend_d = nodes.new("ShaderNodeMix")
            blend_d.data_type = "FLOAT"
            links.new(mask.outputs["Result"], blend_d.inputs[0])
            links.new(disp_out, blend_d.inputs[2])
            links.new(alt_d.outputs["Color"], blend_d.inputs[3])
            disp_out = blend_d.outputs[0]

    if photoreal and role == "deck":
        # Rich oiled Cumaru hardwood tone (scanned teak_veneer reads slightly pale in noon sun).
        rich = nodes.new("ShaderNodeVectorMath")
        rich.operation = "MULTIPLY"
        links.new(albedo_out, rich.inputs[0])
        rich.inputs[1].default_value = (0.76, 0.64, 0.52)
        albedo_out = rich.outputs["Vector"]

    links.new(albedo_out, bsdf.inputs["Base Color"])
    if rough_out is not None:
        if photoreal and role == "paving":
            geom = nodes.new("ShaderNodeNewGeometry")
            wear = nodes.new("ShaderNodeTexNoise")
            wear.inputs["Scale"].default_value = 0.16
            wear.inputs["Detail"].default_value = 4.0
            wear.inputs["Roughness"].default_value = 0.6
            links.new(geom.outputs["Position"], wear.inputs["Vector"])
            w_range = nodes.new("ShaderNodeMapRange")
            w_range.inputs["From Min"].default_value = 0.28
            w_range.inputs["From Max"].default_value = 0.72
            w_range.inputs["To Min"].default_value = 0.48
            w_range.inputs["To Max"].default_value = 0.90
            links.new(wear.outputs["Fac"], w_range.inputs["Value"])
            mix_r = nodes.new("ShaderNodeMix")
            mix_r.data_type = "FLOAT"
            mix_r.inputs[0].default_value = 0.55
            links.new(rough_out, mix_r.inputs[2])
            links.new(w_range.outputs["Result"], mix_r.inputs[3])
            links.new(mix_r.outputs[0], bsdf.inputs["Roughness"])
        elif photoreal and role == "deck":
            remap_r = nodes.new("ShaderNodeMapRange")
            remap_r.inputs["To Min"].default_value = 0.34
            remap_r.inputs["To Max"].default_value = 0.56
            links.new(rough_out, remap_r.inputs["Value"])
            links.new(remap_r.outputs["Result"], bsdf.inputs["Roughness"])
            bsdf.inputs["Coat Weight"].default_value = 0.24
            bsdf.inputs["Coat Roughness"].default_value = 0.30
        else:
            links.new(rough_out, bsdf.inputs["Roughness"])
    normal = None
    if "normal" in maps:
        node = nodes.new("ShaderNodeNormalMap")
        node.inputs["Strength"].default_value = (
            1.22 if photoreal and role == "paving" else 0.95 if photoreal else 0.8
        )
        links.new(maps["normal"].outputs["Color"], node.inputs["Color"])
        normal = node.outputs["Normal"]
    if disp_out is not None:
        node = nodes.new("ShaderNodeBump")
        node.inputs["Distance"].default_value = (
            spec["bump_m"] * 1.65
            if photoreal and role == "paving"
            else spec["bump_m"] * 1.45
            if photoreal and role == "plaster"
            else spec["bump_m"]
        )
        node.inputs["Strength"].default_value = (
            0.78 if photoreal and role == "paving" else 0.55 if photoreal else 0.4
        )
        links.new(disp_out, node.inputs["Height"])
        if normal:
            links.new(normal, node.inputs["Normal"])
        normal = node.outputs["Normal"]
    if photoreal and role == "plaster":
        # Fine lime-render mineral sand grain + subtle hand-trowel undulation.
        geom = nodes.new("ShaderNodeNewGeometry")
        sand = nodes.new("ShaderNodeTexNoise")
        sand.inputs["Scale"].default_value = 260.0
        sand.inputs["Detail"].default_value = 5.0
        sand.inputs["Roughness"].default_value = 0.65
        links.new(geom.outputs["Position"], sand.inputs["Vector"])
        sand_bump = nodes.new("ShaderNodeBump")
        sand_bump.inputs["Distance"].default_value = 0.00055
        sand_bump.inputs["Strength"].default_value = 0.38
        links.new(sand.outputs["Fac"], sand_bump.inputs["Height"])
        if normal:
            links.new(normal, sand_bump.inputs["Normal"])
        trowel = nodes.new("ShaderNodeTexNoise")
        trowel.inputs["Scale"].default_value = 0.85
        trowel.inputs["Detail"].default_value = 2.0
        links.new(geom.outputs["Position"], trowel.inputs["Vector"])
        trowel_bump = nodes.new("ShaderNodeBump")
        trowel_bump.inputs["Distance"].default_value = 0.0009
        trowel_bump.inputs["Strength"].default_value = 0.20
        links.new(trowel.outputs["Fac"], trowel_bump.inputs["Height"])
        links.new(sand_bump.outputs["Normal"], trowel_bump.inputs["Normal"])
        normal = trowel_bump.outputs["Normal"]
    bevel = nodes.new("ShaderNodeBevel")
    bevel.inputs["Radius"].default_value = 0.0012
    bevel.samples = 2 if photoreal else 4
    if normal:
        links.new(normal, bevel.inputs["Normal"])
    links.new(bevel.outputs["Normal"], bsdf.inputs["Normal"])
    mat["TetragonRepeatMetres"] = spec["repeat_m"]
    return mat


class PhotorealAssetLib:
    """Reusable CC0 Poly Haven 3D model & 2K PBR texture library with Blender Collection GPU
    instancing. Loads each glTF model once into an unlinked template collection, normalizes its
    origin to bottom-centre `(0, 0, 0)`, upgrades scanned leaf cards with alpha-preserving backlit
    translucency, and places lightweight collection instances anywhere in the scene."""

    def __init__(self, root_dir):
        self.root = Path(root_dir)
        self.manifest = json.loads((self.root / "manifest.json").read_text())
        self._templates = {}
        self._imported = {}

    def texture_spec(self, key):
        spec = self.manifest.get("textures", {}).get(key)
        if not spec:
            return None
        return dict(spec)

    def load_pbr_material(self, name, key, photoreal=True, role=None, displacement_m=0.0):
        spec = self.texture_spec(key)
        if not spec:
            return None
        mat = material(name, (0.5, 0.5, 0.5))
        nodes, links = mat.node_tree.nodes, mat.node_tree.links
        bsdf = nodes.get("Principled BSDF")
        coord = nodes.new("ShaderNodeTexCoord")
        mapping = nodes.new("ShaderNodeVectorMath")
        mapping.operation = "MULTIPLY"
        mapping.inputs[1].default_value = (1 / spec["repeat_m"][0], 1 / spec["repeat_m"][1], 1)
        links.new(coord.outputs["UV"], mapping.inputs[0])
        maps = {}
        for channel in ("albedo", "normal", "roughness", "displacement"):
            rel = spec.get(channel)
            if not rel:
                continue
            path = self.root / rel
            if not path.is_file():
                continue
            node = nodes.new("ShaderNodeTexImage")
            node.image = bpy.data.images.load(str(path), check_existing=True)
            node.image.colorspace_settings.name = "sRGB" if channel == "albedo" else "Non-Color"
            node.image.pack()
            node.extension = "REPEAT"
            links.new(mapping.outputs["Vector"], node.inputs["Vector"])
            maps[channel] = node
        if "albedo" not in maps:
            return None
        maps["albedo"].name = "Tetragon albedo"
        albedo_out = maps["albedo"].outputs["Color"]
        rough_out = maps["roughness"].outputs["Color"] if "roughness" in maps else None
        disp_out = maps["displacement"].outputs["Color"] if "displacement" in maps else None

        if photoreal and role in ("plaster", "asphalt", "paving"):
            # Dual-scale / orthogonal-rotated UV anti-tiling erases grid repetition on broad
            # facades, streets & granite plazas.
            alt_map = nodes.new("ShaderNodeMapping")
            scale_k = 1.0 if role == "paving" else (0.63 if role == "asphalt" else 0.57)
            alt_map.inputs["Scale"].default_value = (
                scale_k / spec["repeat_m"][0],
                scale_k / spec["repeat_m"][1],
                1.0,
            )
            alt_map.inputs["Rotation"].default_value = (
                0.0,
                0.0,
                math.pi / 2 if role == "paving" else (0.785 if role == "asphalt" else 0.646),
            )
            alt_map.inputs["Location"].default_value = (0.37, 0.71, 0.0)
            links.new(coord.outputs["UV"], alt_map.inputs["Vector"])
            geom = nodes.new("ShaderNodeNewGeometry")
            mask_n = nodes.new("ShaderNodeTexNoise")
            mask_n.inputs["Scale"].default_value = (
                0.085 if role == "paving" else (0.14 if role == "asphalt" else 0.25)
            )
            mask_n.inputs["Detail"].default_value = 3.5
            links.new(geom.outputs["Position"], mask_n.inputs["Vector"])
            mask = nodes.new("ShaderNodeMapRange")
            mask.interpolation_type = "SMOOTHSTEP"
            mask.inputs["From Min"].default_value = 0.34
            mask.inputs["From Max"].default_value = 0.66
            links.new(mask_n.outputs["Fac"], mask.inputs["Value"])
            alt_rgb = nodes.new("ShaderNodeTexImage")
            alt_rgb.image = maps["albedo"].image
            alt_rgb.extension = "REPEAT"
            links.new(alt_map.outputs["Vector"], alt_rgb.inputs["Vector"])
            blend = nodes.new("ShaderNodeMix")
            blend.data_type = "RGBA"
            links.new(mask.outputs["Result"], blend.inputs[0])
            links.new(albedo_out, blend.inputs[6])
            links.new(alt_rgb.outputs["Color"], blend.inputs[7])
            albedo_out = blend.outputs[2]
            if rough_out is not None and role in ("plaster", "asphalt"):
                rm = nodes.new("ShaderNodeMapRange")
                if role == "asphalt":
                    rm.inputs["To Min"].default_value = 0.52
                    rm.inputs["To Max"].default_value = 0.90
                else:
                    rm.inputs["To Min"].default_value = 0.74
                    rm.inputs["To Max"].default_value = 0.94
                links.new(rough_out, rm.inputs["Value"])
                rough_out = rm.outputs["Result"]

        if photoreal and role == "asphalt":
            # Calibrate scanned asphalt to weathered Danish bitumen + tire-track sheen patches.
            geom_a = nodes.new("ShaderNodeNewGeometry")
            tone_a = nodes.new("ShaderNodeVectorMath")
            tone_a.operation = "MULTIPLY"
            links.new(albedo_out, tone_a.inputs[0])
            tone_a.inputs[1].default_value = (0.48, 0.50, 0.52)
            albedo_out = tone_a.outputs["Vector"]
            if rough_out is not None:
                worn = nodes.new("ShaderNodeTexNoise")
                worn.inputs["Scale"].default_value = 0.12
                worn.inputs["Detail"].default_value = 4.0
                links.new(geom_a.outputs["Position"], worn.inputs["Vector"])
                w_m = nodes.new("ShaderNodeMapRange")
                w_m.inputs["From Min"].default_value = 0.30
                w_m.inputs["From Max"].default_value = 0.70
                w_m.inputs["To Min"].default_value = 0.46
                w_m.inputs["To Max"].default_value = 0.88
                links.new(worn.outputs["Fac"], w_m.inputs["Value"])
                mix_ar = nodes.new("ShaderNodeMix")
                mix_ar.data_type = "FLOAT"
                mix_ar.inputs[0].default_value = 0.45
                links.new(rough_out, mix_ar.inputs[2])
                links.new(w_m.outputs["Result"], mix_ar.inputs[3])
                rough_out = mix_ar.outputs[0]

        links.new(albedo_out, bsdf.inputs["Base Color"])
        if rough_out is not None:
            if role == "tile":
                rm = nodes.new("ShaderNodeMapRange")
                rm.inputs["To Min"].default_value = 0.60
                rm.inputs["To Max"].default_value = 0.84
                links.new(rough_out, rm.inputs["Value"])
                links.new(rm.outputs["Result"], bsdf.inputs["Roughness"])
            else:
                links.new(rough_out, bsdf.inputs["Roughness"])
        normal = None
        if "normal" in maps:
            nmap = nodes.new("ShaderNodeNormalMap")
            nmap.inputs["Strength"].default_value = 1.0
            links.new(maps["normal"].outputs["Color"], nmap.inputs["Color"])
            normal = nmap.outputs["Normal"]
        if disp_out is not None and displacement_m > 0:
            mat.displacement_method = "BOTH"
            disp = nodes.new("ShaderNodeDisplacement")
            disp.inputs["Midlevel"].default_value = 0.5
            disp.inputs["Scale"].default_value = displacement_m
            links.new(disp_out, disp.inputs["Height"])
            links.new(
                disp.outputs["Displacement"], nodes.get("Material Output").inputs["Displacement"]
            )
        elif disp_out is not None:
            bump = nodes.new("ShaderNodeBump")
            bump.inputs["Distance"].default_value = spec["bump_m"]
            bump.inputs["Strength"].default_value = 0.55
            links.new(disp_out, bump.inputs["Height"])
            if normal:
                links.new(normal, bump.inputs["Normal"])
            normal = bump.outputs["Normal"]
        if role == "plaster":
            geom = nodes.new("ShaderNodeNewGeometry")
            sand = nodes.new("ShaderNodeTexNoise")
            sand.inputs["Scale"].default_value = 240.0
            sand.inputs["Detail"].default_value = 5.0
            links.new(geom.outputs["Position"], sand.inputs["Vector"])
            sb = nodes.new("ShaderNodeBump")
            sb.inputs["Distance"].default_value = 0.0005
            sb.inputs["Strength"].default_value = 0.34
            links.new(sand.outputs["Fac"], sb.inputs["Height"])
            if normal:
                links.new(normal, sb.inputs["Normal"])
            normal = sb.outputs["Normal"]
        bevel = nodes.new("ShaderNodeBevel")
        bevel.inputs["Radius"].default_value = 0.0012
        bevel.samples = 2
        if normal:
            links.new(normal, bevel.inputs["Normal"])
        links.new(bevel.outputs["Normal"], bsdf.inputs["Normal"])
        mat["TetragonRepeatMetres"] = spec["repeat_m"]
        if role:
            mat["TetragonRole"] = role
        return mat

    @staticmethod
    def _enhance_leaf_translucency(mat, strength=0.28, grass_harmonize=False):
        if not mat or not mat.use_nodes or mat.get("TetragonLeafEnhanced"):
            return
        nodes, links = mat.node_tree.nodes, mat.node_tree.links
        bsdf = nodes.get("Principled BSDF")
        out = nodes.get("Material Output")
        if not bsdf or not out:
            return
        alpha_in = bsdf.inputs["Alpha"]
        col_in = bsdf.inputs["Base Color"]
        if not col_in.links:
            return
        mat["TetragonLeafEnhanced"] = True
        col_sock = col_in.links[0].from_socket
        if grass_harmonize:
            # Harmonize scanned grass tufts into sunlit emerald Danish turf (no dark speckles).
            lift = nodes.new("ShaderNodeVectorMath")
            lift.operation = "MULTIPLY"
            links.new(col_sock, lift.inputs[0])
            lift.inputs[1].default_value = (0.95, 1.38, 0.85)
            links.new(lift.outputs["Vector"], col_in)
            col_sock = lift.outputs["Vector"]
        trans = nodes.new("ShaderNodeBsdfTranslucent")
        tint_t = nodes.new("ShaderNodeVectorMath")
        tint_t.operation = "MULTIPLY"
        links.new(col_sock, tint_t.inputs[0])
        tint_t.inputs[1].default_value = (1.28, 1.38, 0.85)
        links.new(tint_t.outputs["Vector"], trans.inputs["Color"])
        mix_lt = nodes.new("ShaderNodeMixShader")
        mix_lt.inputs["Fac"].default_value = strength
        links.new(bsdf.outputs["BSDF"], mix_lt.inputs[1])
        links.new(trans.outputs["BSDF"], mix_lt.inputs[2])
        if alpha_in.links:
            alpha_sock = alpha_in.links[0].from_socket
            links.remove(alpha_in.links[0])
            alpha_in.default_value = 1.0
            transp = nodes.new("ShaderNodeBsdfTransparent")
            cut = nodes.new("ShaderNodeMixShader")
            links.new(alpha_sock, cut.inputs["Fac"])
            links.new(transp.outputs["BSDF"], cut.inputs[1])
            links.new(mix_lt.outputs["Shader"], cut.inputs[2])
            links.new(cut.outputs["Shader"], out.inputs["Surface"])
        else:
            links.new(mix_lt.outputs["Shader"], out.inputs["Surface"])

    def _import_asset(self, asset_id):
        if asset_id in self._imported:
            return self._imported[asset_id]
        spec = self.manifest.get("models", {}).get(asset_id)
        if not spec:
            self._imported[asset_id] = []
            return []
        gltf_path = self.root / spec["gltf"]
        if not gltf_path.is_file():
            self._imported[asset_id] = []
            return []
        before = set(bpy.data.objects)
        before_imgs = set(bpy.data.images)
        # Import into an empty scene of its own: the importer selects, deselects and updates
        # every object of the scene it imports into, which takes seconds per asset once the
        # model and its context stand in the render scene.
        staging = bpy.data.scenes.new("Tetragon asset import")
        try:
            with bpy.context.temp_override(scene=staging, view_layer=staging.view_layers[0]):
                bpy.ops.import_scene.gltf(filepath=str(gltf_path))
                bpy.context.view_layer.update()
            added = [o for o in bpy.data.objects if o not in before]
            meshes = []
            for o in added:
                if o.type == "MESH":
                    mat_w = o.matrix_world.copy()
                    pts = [mat_w @ Vector(c) for c in o.bound_box]
                    meshes.append((o, mat_w, pts))
        finally:
            for o in list(staging.collection.all_objects):
                for coll in list(o.users_collection):
                    coll.objects.unlink(o)
            for coll in list(staging.collection.children):
                staging.collection.children.unlink(coll)
            bpy.data.scenes.remove(staging)
        for img in set(bpy.data.images) - before_imgs:
            try:
                img.pack()
            except RuntimeError:
                pass
        mesh_objs = {o for o, _, _ in meshes}
        for o in added:
            if o not in mesh_objs:
                bpy.data.objects.remove(o, do_unlink=True)
        for o, mat_w, _ in meshes:
            o.parent = None
            o.matrix_world = mat_w
            for coll in list(o.users_collection):
                coll.objects.unlink(o)
        self._imported[asset_id] = meshes
        return meshes

    def load_collection(self, asset_id, keep_meshes=None, leaf_translucency=0.28):
        key = (asset_id, tuple(sorted(keep_meshes)) if keep_meshes else None)
        if key in self._templates:
            return self._templates[key]
        imported = self._import_asset(asset_id)
        if not imported:
            self._templates[key] = (None, None)
            return None, None
        keep_set = set(keep_meshes) if keep_meshes else None
        kept = [
            (o, mat_w, pts)
            for o, mat_w, pts in imported
            if keep_set is None or any(o.name == k or o.name.startswith(k + ".") for k in keep_set)
        ]
        if not kept:
            self._templates[key] = (None, None)
            return None, None
        tmpl = bpy.data.collections.new(f"PhotorealLib::{asset_id}")
        all_pts = [p for _, _, pts in kept for p in pts]
        lo = Vector(
            (min(p.x for p in all_pts), min(p.y for p in all_pts), min(p.z for p in all_pts))
        )
        hi = Vector(
            (max(p.x for p in all_pts), max(p.y for p in all_pts), max(p.z for p in all_pts))
        )
        offset = Vector(((lo.x + hi.x) / 2.0, (lo.y + hi.y) / 2.0, lo.z))
        size = (hi.x - lo.x, hi.y - lo.y, hi.z - lo.z)
        for src, mat_w, _ in kept:
            o = src.copy()
            o.parent = None
            o.matrix_world = mat_w.copy()
            o.location -= offset
            tmpl.objects.link(o)
            for slot in o.material_slots:
                m = slot.material
                if m and any(
                    w in m.name.lower()
                    for w in ("leaf", "leaves", "shrub", "grass", "foliage", "plant", "celandine")
                ):
                    if (
                        "pot" not in m.name.lower()
                        and "dirt" not in m.name.lower()
                        and "pebble" not in m.name.lower()
                        and "ground" not in m.name.lower()
                    ):
                        is_grass = "grass" in asset_id or "grass" in m.name.lower()
                        self._enhance_leaf_translucency(
                            m, leaf_translucency, grass_harmonize=is_grass
                        )
        self._templates[key] = (tmpl, size)
        return tmpl, size

    def instance(
        self, asset_id, name, location, rotation_z=0.0, scale=1.0, collection=None, keep_meshes=None
    ):
        tmpl, size = self.load_collection(asset_id, keep_meshes=keep_meshes)
        if tmpl is None:
            return None, None
        inst = bpy.data.objects.new(name, None)
        inst.instance_type = "COLLECTION"
        inst.instance_collection = tmpl
        inst.location = location
        inst.rotation_euler = (0.0, 0.0, rotation_z)
        inst.scale = (scale, scale, scale) if isinstance(scale, (int, float)) else scale
        if collection is not None:
            collection.objects.link(inst)
        return inst, size


def add_roof_3d_details(cad, context, terracotta_mats, mats):
    """Add Cycles 3D micro-displacement subdivision to terracotta clay tile roofs and
    automatically sweep 3D half-round terracotta ridge & hip tiles (`rygningssten` / `gratsten`),
    weathered zinc valley flashings (`skotrende`), dark-slate turret zinc hip seams, and
    half-round patinated zinc eave gutters (`tagrende`) along geometrically detected roof creases."""
    ridge_mat = next(iter(terracotta_mats), None) or mats.get("tile")
    if ridge_mat is not None:
        r_mat = material("Illustrative 3D ridge tiles", (0.24, 0.068, 0.030), 0.68)
        r_mat["TetragonRole"] = "tile"
        albedo = ridge_mat.node_tree.nodes.get("Tetragon texture tint")
        if albedo is not None:
            rgb = (
                albedo.inputs[1].default_value
                if albedo.operation == "MULTIPLY"
                else albedo.inputs[0].default_value
            )
            r_mat.node_tree.nodes.get("Principled BSDF").inputs["Base Color"].default_value = (
                rgb[0] * 0.80,
                rgb[1] * 0.78,
                rgb[2] * 0.76,
                1.0,
            )
    else:
        r_mat = material("Illustrative 3D ridge tiles", (0.24, 0.068, 0.030), 0.68)
    zinc_mat = mats.get("zinc") or material(
        "Illustrative roof zinc", (0.28, 0.30, 0.32), 0.56, 0.35
    )

    def qpt(v, step=0.05):
        return (round(v.x / step), round(v.y / step), round(v.z / step))

    # Collect all upward-facing sloped roof edges grouped by quantized endpoints to detect
    # convex ridges/hips (both horizontal & diagonal) and concave valleys across all roof meshes.
    edge_map = {}
    horiz_ridges = []
    eave_segs = []
    for obj in list(cad.objects):
        mat = obj.active_material
        if mat is None or mat.get("TetragonRole") != "tile":
            continue
        is_terracotta = mat in terracotta_mats
        if is_terracotta:
            sub = obj.modifiers.new("Roof Micro-Displacement", "SUBSURF")
            sub.subdivision_type = "SIMPLE"
            sub.levels = 0
            sub.render_levels = 6
        mesh = obj.data
        mw = obj.matrix_world
        verts_w = [mw @ v.co for v in mesh.vertices]
        for poly in mesh.polygons:
            n = (mw.to_3x3() @ poly.normal).normalized()
            if not (0.20 < n.z < 0.97):
                continue
            pts = [verts_w[i] for i in poly.vertices]
            centroid = sum(pts, Vector((0, 0, 0))) / len(pts)
            out_xy = Vector((n.x, n.y, 0.0))
            if out_xy.length > 1e-4:
                out_xy.normalize()
            for i in range(len(pts)):
                a, b = pts[i], pts[(i + 1) % len(pts)]
                length = (b - a).length
                if length < 0.35:
                    continue
                qa, qb = qpt(a), qpt(b)
                ekey = (qa, qb) if qa < qb else (qb, qa)
                edge_map.setdefault(ekey, []).append((a, b, n, centroid, is_terracotta))
                if length >= 0.6 and abs(b.z - a.z) <= 0.08:
                    mz = (a.z + b.z) * 0.5
                    if is_terracotta and mz > centroid.z + 0.30:
                        horiz_ridges.append((a, b))
                    elif mz < centroid.z - 0.30:
                        eave_segs.append((a, b, out_xy))

    terra_ridges = []
    slate_hips = []
    valley_segs = []
    for entries in edge_map.values():
        if len(entries) < 2:
            continue
        # Compare distinct-normal adjacent roof faces meeting along this edge.
        a0, b0, n0, c0, t0 = entries[0]
        partner = next((e for e in entries[1:] if n0.dot(e[2]) < 0.94), None)
        if partner is None:
            continue
        _, _, n1, c1, t1 = partner
        mid = (a0 + b0) * 0.5
        n_avg = n0 + n1
        if n_avg.length < 1e-4:
            continue
        n_avg.normalize()
        to_faces = ((c0 + c1) * 0.5) - mid
        if to_faces.dot(n_avg) < -0.015:
            # Convex ridge or sloped hip edge.
            if t0 or t1:
                terra_ridges.append((a0, b0))
            else:
                slate_hips.append((a0, b0))
        elif to_faces.dot(n_avg) > 0.015:
            # Concave roof valley crease (`skotrende`).
            valley_segs.append((a0, b0))

    terra_ridges.extend(horiz_ridges)

    def dedup(segs, tol=0.22):
        kept = []
        for item in segs:
            a, b = item[0], item[1]
            mid = (a + b) * 0.5
            if any(
                ((k[0] + k[1]) * 0.5 - mid).length < tol
                and abs((k[1] - k[0]).length - (b - a).length) < 0.45
                for k in kept
            ):
                continue
            kept.append(item)
        return kept

    # 1. Sleek overlapping 3D half-round terracotta ridge & hip tiles (`rygningssten` & `gratsten`).
    rv, rf = [], []
    for a, b in dedup(terra_ridges):
        axis = b - a
        total = axis.length
        if total < 0.55:
            continue
        dir_v = axis.normalized()
        is_horiz = abs(dir_v.z) < 0.12
        n_tiles = max(2, int(round(total / 0.36)))
        r0 = 0.076 if is_horiz else 0.066
        r1 = 0.088 if is_horiz else 0.076
        z_lift = 0.035 if is_horiz else 0.028
        for i in range(n_tiles):
            p0 = a + dir_v * (total * i / n_tiles) + Vector((0, 0, z_lift))
            p1 = a + dir_v * (total * (i + 1) / n_tiles) + Vector((0, 0, z_lift))
            _append_tube(rv, rf, p0, p1, r0, r1, segs=10)
    if rf:
        r_obj = mesh_object("Illustrative 3D terracotta ridge tiles", rv, rf, r_mat, context)
        for poly in r_obj.data.polygons:
            poly.use_smooth = True

    # 2. Zinc valleys (`skotrende`), dark-slate turret zinc hip seams, and eave gutters only if
    # the CAD model does not already supply explicit zinc rainwater gutters!
    has_cad_gutters = any(
        o.active_material is not None
        and o.active_material.get("TetragonRole") == "zinc"
        and ("gut_" in o.name.lower() or "gutter" in o.name.lower())
        for o in cad.objects
    )
    zv, zf = [], []
    for a, b in dedup(valley_segs, tol=0.18):
        _append_tube(
            zv, zf, a + Vector((0, 0, 0.018)), b + Vector((0, 0, 0.018)), 0.052, 0.052, segs=6
        )
    for a, b in dedup(slate_hips, tol=0.18):
        _append_tube(
            zv, zf, a + Vector((0, 0, 0.016)), b + Vector((0, 0, 0.016)), 0.028, 0.028, segs=6
        )
    if not has_cad_gutters:
        for a, b, out_xy in dedup(eave_segs, tol=0.14):
            shift = out_xy * 0.048 + Vector((0, 0, -0.042))
            _append_tube(zv, zf, a + shift, b + shift, 0.056, 0.056, segs=8)
    if zf:
        z_obj = mesh_object(
            "Illustrative 3D roof zinc gutters and flashings", zv, zf, zinc_mat, context
        )
        for poly in z_obj.data.polygons:
            poly.use_smooth = True


def inward_positive(pos_reach, neg_reach):
    """True when a pane's room lies on its normal's side, from ray reaches (m) out of each side
    taken at the same heights (a miss within 12 m counts 99). The room side is the one whose
    farthest reach is shorter: at a balcony door's mid-height the handrail stands nearer than
    the room's back wall, but above the railing it is open air (sampling mid-height alone
    built the room boxes out on the balconies)."""
    return max(pos_reach) < max(neg_reach)


def twilight_interior_scale(sun_elevation_deg):
    """Smooth attenuation of lit-room emission below +2 deg sun elevation so twilight
    auto-exposure (+4..+8 EV at blue hour) leaves lit windows warm amber instead of clipping
    to pure white. Daylight (>= 2 deg or unset) keeps emission unchanged (1.0)."""
    if sun_elevation_deg is None or sun_elevation_deg >= 2.0:
        return 1.0
    drop = 2.0 - float(sun_elevation_deg)
    return max(0.001, 2.0 ** (-1.0 * drop))


def sill_lamp_emission(lights_on):
    """The windowsills' opal table lamps' emission: off by day, lit when rooms have their
    lights on (RenderOptions.lights_on), as at dusk."""
    return 3.2 if lights_on > 0 else 0.0


def apply_twilight_interior_scale(sun_elevation_deg):
    """Update every tagged lit-interior material's emission strength for the current sun
    elevation (called when building interiors and whenever a series shot changes the sun)."""
    scale = twilight_interior_scale(sun_elevation_deg)
    for mat in bpy.data.materials:
        base = mat.get("TetragonBaseEmission")
        if base is None or not mat.use_nodes:
            continue
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        if bsdf is not None:
            bsdf.inputs["Emission Strength"].default_value = float(base) * scale
    return scale


def build_window_interiors(
    cad,
    context,
    scene,
    seed,
    lib=None,
    lights_on=0.0,
    floodlights=False,
    ground=0.0,
    room_brightness=1.0,
    sun_elevation_deg=None,
    plain_ids=(),
    open_ids=(),
):
    """Automatically build real 3D recessed Scandinavian room interiors & matte-white window
    reveals behind every glass pane in the CAD model, and disable opaque glass shadows so real
    Cycles sunlight pours through the dark mullions onto bright white reveals, proud windowsills,
    wooden floors, framed artwork, and subtle windowsill plants/lamps (no curtains or blinds).
    The windows of `plain_ids` (RenderOptions.plain_interior_ids: a stair's or a hall's) get the
    room box only, unfurnished; every other window is furnished as before. The windows of
    `open_ids` (RenderOptions.open_window_ids: an interior view's) get no room box: the view
    looks out through them from the room itself."""
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    rng = random.Random(seed * 41 + 7)
    reveal_mat = material("Illustrative interior white reveal", (0.58, 0.56, 0.53), 0.86)
    sill_mat = material("Illustrative interior white sill", (0.64, 0.62, 0.58), 0.40)
    ceil_mat = material("Illustrative interior ceiling", (0.52, 0.50, 0.47), 0.88)
    floor_mat = material("Illustrative interior oak floor", (0.14, 0.085, 0.045), 0.48)
    frame_mat = material("Illustrative interior art frame", (0.06, 0.05, 0.04), 0.52)
    twilight_scale = twilight_interior_scale(sun_elevation_deg)
    opal_mat = material("Illustrative interior opal lamp", (0.98, 0.90, 0.74), 0.25)
    opal_mat["TetragonBaseEmission"] = sill_lamp_emission(lights_on)
    opal_bsdf = opal_mat.node_tree.nodes.get("Principled BSDF")
    opal_bsdf.inputs["Emission Color"].default_value = (1.0, 0.84, 0.58, 1.0)
    opal_bsdf.inputs["Emission Strength"].default_value = (
        sill_lamp_emission(lights_on) * twilight_scale
    )
    wall_mats = [
        material(f"Illustrative interior wall {i}", c, 0.90)
        for i, c in enumerate(
            [
                (0.54, 0.52, 0.48),  # sunlit historic Scandinavian lime plaster
                (0.14, 0.095, 0.062),  # dark historic oak-paneled council room
                (0.30, 0.34, 0.32),  # muted Nordic sage-grey parlor
                (0.46, 0.40, 0.31),  # warm aged ochre-sand plaster
                (0.16, 0.20, 0.24),  # deep slate-blue archive study
                (0.12, 0.12, 0.115),  # deeply shadowed interior corridor
            ]
        )
    ]
    art_mats = [
        material(f"Illustrative interior canvas {i}", c, 0.85)
        for i, c in enumerate(
            [
                (0.54, 0.50, 0.44),  # warm linen minimalist
                (0.20, 0.26, 0.30),  # muted Nordic slate-blue
                (0.38, 0.28, 0.20),  # warm terracotta ochre
            ]
        )
    ]
    # Varied interior luminance so rooms break up uniform window rows (-2.5 to -5.5 EV vs sun),
    # scaled by room_brightness (RenderOptions; 1 keeps these).
    for i, wm in enumerate(wall_mats):
        wbsdf = wm.node_tree.nodes.get("Principled BSDF")
        wbsdf.inputs["Emission Color"].default_value = wbsdf.inputs["Base Color"].default_value[:]
        wbsdf.inputs["Emission Strength"].default_value = (
            room_brightness * (0.028, 0.005, 0.012, 0.022, 0.007, 0.003)[i]
        )
    ceil_bsdf = ceil_mat.node_tree.nodes.get("Principled BSDF")
    ceil_bsdf.inputs["Emission Color"].default_value = (0.65, 0.62, 0.58, 1.0)
    ceil_bsdf.inputs["Emission Strength"].default_value = 0.014 * room_brightness

    # A room with its lights on: a warm (about 2700 K) ceiling light that fills the room box,
    # so the window glows at dusk, bright against the sky. RenderOptions.lights_on is the
    # share of rooms lit; their pick has its own seed, so the rooms themselves don't change.
    lit_mat = material("Illustrative interior ceiling light", (0.9, 0.86, 0.8), 0.6)
    lit_mat["TetragonBaseEmission"] = 20.0
    lit_bsdf = lit_mat.node_tree.nodes.get("Principled BSDF")
    # 2700 K, scaled by twilight_interior_scale so blue hour's auto-exposure leaves lit rooms
    # warm amber instead of clipping to pure white.
    lit_bsdf.inputs["Emission Color"].default_value = (1.0, 0.56, 0.24, 1.0)
    lit_bsdf.inputs["Emission Strength"].default_value = 20.0 * twilight_scale
    lit_wall = material("Illustrative interior lit wall", (0.55, 0.50, 0.44), 0.9)
    lit_wall["TetragonBaseEmission"] = 2.0
    lit_wall_bsdf = lit_wall.node_tree.nodes.get("Principled BSDF")
    lit_wall_bsdf.inputs["Emission Color"].default_value = (1.0, 0.58, 0.28, 1.0)
    lit_wall_bsdf.inputs["Emission Strength"].default_value = 2.0 * twilight_scale
    lit_rng = random.Random(seed * 59 + 3)
    all_mats = [
        reveal_mat,
        sill_mat,
        ceil_mat,
        floor_mat,
        frame_mat,
        opal_mat,
        *wall_mats,
        *art_mats,
        lit_wall,
        lit_mat,
    ]
    lit_rooms = 0
    verts, faces, mat_ids = [], [], []
    potted_keep = ("potted_plant_04_pot", "potted_plant_04_dirt", "potted_plant_04_plant")

    def add_quad(p0, p1, p2, p3, m_idx):
        off = len(verts)
        verts.extend([tuple(p0), tuple(p1), tuple(p2), tuple(p3)])
        faces.append((off, off + 1, off + 2, off + 3))
        mat_ids.append(m_idx)

    def add_box(center, right_v, in_v, hx, hy, hz, m_idx):
        up_v = Vector((0, 0, 1))
        c0 = center
        pts_b = [
            c0 + right_v * (sx * hx) + in_v * (sy * hy) + up_v * (sz * hz)
            for sz in (-1, 1)
            for sy in (-1, 1)
            for sx in (-1, 1)
        ]
        off = len(verts)
        verts.extend(tuple(p) for p in pts_b)
        for q in (
            (0, 2, 3, 1),
            (4, 5, 7, 6),
            (0, 1, 5, 4),
            (2, 6, 7, 3),
            (0, 4, 6, 2),
            (1, 3, 7, 5),
        ):
            faces.append(tuple(off + i for i in q))
            mat_ids.append(m_idx)

    def hits_interior(pt):
        h_up = scene.ray_cast(depsgraph, pt, Vector((0, 0, 1)), distance=2.6)[0]
        h_dn = scene.ray_cast(depsgraph, pt, Vector((0, 0, -1)), distance=3.2)[0]
        return (1 if h_up else 0) + (1 if h_dn else 0)

    win_idx = 0
    facade_spots = []  # (window centre, its inward direction) for the floodlights
    for obj in list(cad.objects):
        if obj.active_material is None or obj.active_material.get("TetragonRole") != "glass":
            continue
        if obj.get("TetragonElementId") in open_ids:
            continue  # an interior view's window: the room it lights is the real one
        # Keep shadow rays active so architectural glass uses Light-Path attenuated shadow
        # transmission (preventing blazing white sun-blown room boxes behind sunlit panes!).
        obj.visible_shadow = True
        mesh = obj.data
        if not mesh.polygons:
            continue
        mw = obj.matrix_world
        best = max(mesh.polygons, key=lambda p: p.area)
        n = (mw.to_3x3() @ best.normal).normalized()
        if abs(n.z) > 0.45:
            continue
        pts = [mw @ v.co for v in mesh.vertices]
        c = sum(pts, Vector((0, 0, 0))) / len(pts)
        up = Vector((0, 0, 1))
        right = n.cross(up).normalized()
        us = [(p - c).dot(right) for p in pts]
        vs = [(p - c).dot(up) for p in pts]
        hw = (max(us) - min(us)) * 0.5
        hh = (max(vs) - min(vs)) * 0.5
        if hw < 0.14 or hh < 0.18:
            continue
        s_pos = hits_interior(c + n * 0.45)
        s_neg = hits_interior(c - n * 0.45)
        if s_pos == s_neg:

            def reach(d, z, c=c):
                o = Vector((c.x, c.y, z))
                hit = scene.ray_cast(depsgraph, o + d * 0.15, d, distance=12.0)
                return (hit[1] - o).length if hit[0] else 99.0

            # Mid-height and above any railing (see inward_positive).
            heights = (c.z, c.z + 0.6 * hh)
            in_dir = (
                n
                if inward_positive([reach(n, z) for z in heights], [reach(-n, z) for z in heights])
                else -n
            )
        else:
            in_dir = n if s_pos > s_neg else -n

        z0 = c.z - hh
        z1 = c.z + hh
        facade_spots.append((c.copy(), in_dir.copy(), z0))
        # Bulletproof 5-ray + back-corner interior clamp: ensures interior room boxes NEVER
        # poke through narrow turrets, corner oriels, open-arcade belfries, or sloped roofs!
        rw_chk = max(0.08, hw - 0.04)
        sample_pts = (
            c,
            c + right * rw_chk + up * (hh * 0.65),
            c - right * rw_chk + up * (hh * 0.65),
            c + right * rw_chk - up * (hh * 0.65),
            c - right * rw_chk - up * (hh * 0.65),
        )
        avail_depth = 4.5
        for sp in sample_pts:
            bh = scene.ray_cast(depsgraph, sp + in_dir * 0.18, in_dir, distance=avail_depth)
            if bh[0]:
                avail_depth = min(avail_depth, (bh[1] - sp).length)
        depth = min(4.20, avail_depth - 0.18)
        # Shrink depth if either back corner leaves the enclosing floor/ceiling slab volume.
        while depth >= 0.45:
            p_l = c - right * (rw_chk * 0.9) + in_dir * depth
            p_r = c + right * (rw_chk * 0.9) + in_dir * depth
            if hits_interior(p_l) > 0 and hits_interior(p_r) > 0:
                break
            depth -= 0.45
        if depth < 0.45:
            win_idx += 1
            continue
        d0 = 0.040
        d1 = min(0.24, depth * 0.35)
        rw = max(0.08, hw - 0.02)
        rh_bot = z0 + 0.02
        rh_top = z1 - 0.02

        def pt(ru, rz, rd, c=c, right=right, in_dir=in_dir):
            return Vector((c.x, c.y, 0.0)) + right * ru + in_dir * rd + Vector((0, 0, rz))

        # Matte-white interior jambs/head + crisp satin-white interior windowsill ledge (`vindueskarm`).
        add_quad(
            pt(-rw, rh_bot, d0),
            pt(rw, rh_bot, d0),
            pt(rw, rh_bot, d1 + 0.04),
            pt(-rw, rh_bot, d1 + 0.04),
            1,
        )
        add_quad(
            pt(-rw, rh_top, d1), pt(rw, rh_top, d1), pt(rw, rh_top, d0), pt(-rw, rh_top, d0), 0
        )
        add_quad(
            pt(-rw, rh_bot, d1), pt(-rw, rh_top, d1), pt(-rw, rh_top, d0), pt(-rw, rh_bot, d0), 0
        )
        add_quad(pt(rw, rh_bot, d0), pt(rw, rh_top, d0), pt(rw, rh_top, d1), pt(rw, rh_bot, d1), 0)

        # Recessed Nordic room box strictly within opening footprint (never pokes out corner piers).
        w_m = 6 + rng.randrange(len(wall_mats))
        lit = lights_on > 0 and lit_rng.random() < lights_on
        lit_rooms += lit
        if lit:
            w_m = len(all_mats) - 2
        bw = rw
        bz0 = rh_bot - 0.12
        bz1 = rh_top + 0.14
        add_quad(
            pt(-bw, bz0, depth), pt(bw, bz0, depth), pt(bw, bz1, depth), pt(-bw, bz1, depth), w_m
        )
        add_quad(pt(-bw, bz0, d1), pt(-bw, bz0, depth), pt(-bw, bz1, depth), pt(-bw, bz1, d1), w_m)
        add_quad(pt(bw, bz0, depth), pt(bw, bz0, d1), pt(bw, bz1, d1), pt(bw, bz1, depth), w_m)
        add_quad(
            pt(-bw, bz1, d1),
            pt(bw, bz1, d1),
            pt(bw, bz1, depth),
            pt(-bw, bz1, depth),
            len(all_mats) - 1 if lit else 2,
        )
        add_quad(pt(-bw, bz0, depth), pt(bw, bz0, depth), pt(bw, bz0, d1), pt(-bw, bz0, d1), 3)

        # A stair's or hall's window (plain_ids): the box above, unfurnished. Its furnishing's
        # random draws are still made, so every other room stays as it was.
        furnish = obj.get("TetragonElementId") not in plain_ids
        deco_box = add_box if furnish else (lambda *a, **k: None)
        deco_quad = add_quad if furnish else (lambda *a, **k: None)
        # Subtle lived-in Scandinavian room details (no curtains or blinds!):
        # 1. Framed minimalist art on the back wall (~42% of wider windows).
        if rw >= 0.34 and rng.random() < 0.42:
            aw = min(0.32, rw * 0.55)
            ah = min(0.38, hh * 0.45)
            ac_z = (rh_bot + rh_top) * 0.5 + rng.uniform(-0.08, 0.10)
            ac_u = rng.uniform(-rw * 0.25, rw * 0.25)
            deco_box(pt(ac_u, ac_z, depth - 0.02), right, in_dir, aw + 0.025, 0.018, ah + 0.025, 4)
            deco_quad(
                pt(ac_u - aw, ac_z - ah, depth - 0.042),
                pt(ac_u + aw, ac_z - ah, depth - 0.042),
                pt(ac_u + aw, ac_z + ah, depth - 0.042),
                pt(ac_u - aw, ac_z + ah, depth - 0.042),
                6 + len(wall_mats) + rng.randrange(len(art_mats)),
            )

        # 2. Sunlit windowsill life: photo-scanned small ceramic plant or Danish opal table lamp (~42%).
        if rw >= 0.28 and hh <= 1.05 and rng.random() < 0.42:
            sill_u = rng.choice((-1.0, 1.0)) * min(rw * 0.52, rw - 0.14)
            sill_pt = pt(sill_u, rh_bot + 0.005, 0.15)
            if lib is not None and rng.random() < 0.65:
                plant = lib.instance if furnish else (lambda *a, **k: None)
                plant(
                    "potted_plant_04",
                    f"Illustrative windowsill plant {win_idx}",
                    tuple(sill_pt),
                    rotation_z=rng.uniform(0, 2 * math.pi),
                    scale=rng.uniform(0.88, 1.12),
                    collection=context,
                    keep_meshes=potted_keep,
                )
            else:
                # Minimalist Danish opal mushroom/dome table lamp silhouette on the bright sill.
                deco_box(pt(sill_u, rh_bot + 0.09, 0.15), right, in_dir, 0.032, 0.032, 0.085, 1)
                deco_box(pt(sill_u, rh_bot + 0.22, 0.15), right, in_dir, 0.085, 0.085, 0.060, 5)

        # 3. Minimalist Nordic pendant lamp hanging inside ~22% of rooms.
        if rw >= 0.30 and rng.random() < 0.22:
            p_d = rng.uniform(0.75, 1.20)
            p_u = rng.uniform(-rw * 0.22, rw * 0.22)
            p_z = bz1 - 0.34
            deco_box(pt(p_u, (bz1 + p_z) * 0.5, p_d), right, in_dir, 0.006, 0.006, 0.17, 4)
            deco_box(pt(p_u, p_z, p_d), right, in_dir, 0.13, 0.13, 0.085, 5)
        win_idx += 1

    if faces:
        room_obj = mesh_object(
            "Illustrative 3D window interiors", verts, faces, all_mats[0], context
        )
        for m in all_mats[1:]:
            room_obj.data.materials.append(m)
        room_obj.data.polygons.foreach_set("material_index", mat_ids)
        room_obj["TetragonLitRooms"] = lit_rooms
    scene["TetragonLitRooms"] = lit_rooms
    uplights, washers = (
        floodlight_facades(context, facade_spots, ground, scene, depsgraph, seed=seed)
        if floodlights and facade_spots
        else ([], [])
    )
    towers = tower_floodlights(cad, context, ground, seed=seed) if floodlights else []
    scene["TetragonFloodlights"] = len(uplights)
    scene["TetragonWashers"] = len(washers)
    scene["TetragonTowerLights"] = len(towers)
    lamps = [*uplights, *washers, *towers]
    if lamps:
        # Floodlights light the walls, not the glass or the rooms behind it: a floodlit
        # facade's windows stay dark unless their room is lit.
        unlit = [o for o in cad.objects if o.name.endswith(" / glass")]
        unlit += [o for o in context.objects if o.name == "Illustrative 3D window interiors"]
        receivers = bpy.data.collections.new("Tetragon floodlight receivers")
        for obj in unlit:
            receivers.objects.link(obj)
        for entry in receivers.collection_objects:  # each member's link state
            entry.light_linking.link_state = "EXCLUDE"
        for lamp in lamps:
            lamp.light_linking.receiver_collection = receivers
        scene["TetragonFloodlightExcluded"] = len(unlit)
    scene["TetragonWindowsFound"] = len(facade_spots)


TOWER_WALL_ROLES = ("brick", "stone", "plaster", "concrete")


def tower_floodlights(cad, collection, ground, seed=0):
    """Towers lit at night, as a city hall's or a church's is. The building's walls (brick,
    stone, plaster, concrete) that rise well above its eaves, their tops more than 1.8 times
    the eaves' height over the street and 15 m above the eaves, are gathered by plan into
    towers 3 to 25 m across: merlons, chimneys and finials are narrower. The eaves are the
    walls' 80th-percentile top. Each tower gets a narrow warm spot at each face, standing on
    the roof below (found by a ray cast down) 5 m out from the face and aimed at the face two
    thirds of the way up its rise above the eaves, and a narrower one at the spire 16 m over
    the shaft. The lamps show neither to the camera nor in reflections. Returns the lights
    placed."""
    walls = []
    for obj in cad.objects:
        if obj.type != "MESH":
            continue
        role = obj.name.rsplit(" / ", 1)[-1].split(".")[0]
        if role not in TOWER_WALL_ROLES:
            continue
        corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
        walls.append([f(c[i] for c in corners) for f in (min, max) for i in range(3)])
    if len(walls) < 4:
        return []
    tops = sorted(w[5] for w in walls)
    eave = tops[int(0.8 * (len(tops) - 1))]
    rise = eave - ground
    tall = [w for w in walls if w[5] - ground > max(1.8 * rise, rise + 15.0)]
    # Gather the tall walls into towers: plans that overlap or lie within 2 m of each other.
    towers = []
    for w in tall:
        box = [w[0], w[1], w[3], w[4], w[5]]
        merged = True
        while merged:
            merged = False
            for t in towers:
                if (
                    box[0] - 2 <= t[2]
                    and t[0] - 2 <= box[2]
                    and box[1] - 2 <= t[3]
                    and t[1] - 2 <= box[3]
                ):
                    towers.remove(t)
                    box = [min(box[0], t[0]), min(box[1], t[1]), max(box[2], t[2]),
                           max(box[3], t[3]), max(box[4], t[4])]  # fmt: skip
                    merged = True
                    break
        towers.append(box)
    rng = random.Random(seed * 83 + 13)
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    scene = bpy.context.scene
    placed = []
    for x0, y0, x1, y1, top in towers:
        if max(x1 - x0, y1 - y0) > 25.0 or min(x1 - x0, y1 - y0) < 3.0:
            continue  # a block, not a tower; or a merlon, a chimney, a finial
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        aim_z = eave + (top - eave) * 2 / 3
        faces = [((x1, cy), (1, 0)), ((x0, cy), (-1, 0)), ((cx, y1), (0, 1)), ((cx, y0), (0, -1))]
        for (fx, fy), (nx, ny) in faces:
            px, py = fx + nx * 5.0, fy + ny * 5.0
            hit, point, *_ = scene.ray_cast(
                depsgraph, Vector((px, py, top + 1.0)), Vector((0, 0, -1)), distance=top + 50.0
            )
            base = Vector((px, py, (point.z if hit else eave) + 0.5))
            target = Vector((fx, fy, aim_z))
            spot = bpy.data.lights.new(f"Illustrative tower floodlight {len(placed) + 1}", "SPOT")
            spot.energy = 14000.0 * ((target - base).length / 14.0) ** 2 * rng.uniform(0.92, 1.08)
            spot.color = (1.0, 0.74 + rng.uniform(-0.02, 0.02), 0.48)
            spot.spot_size = math.radians(30.0)
            spot.spot_blend = 0.6
            spot.shadow_soft_size = 0.2
            lamp = bpy.data.objects.new(spot.name, spot)
            lamp.location = base
            lamp.visible_camera = lamp.visible_glossy = False  # no dots on the slates
            lamp.rotation_euler = (target - base).to_track_quat("-Z", "Y").to_euler()
            collection.objects.link(lamp)
            placed.append(lamp)
            # And the spire above it: a narrow beam from the same place, 16 m over the shaft.
            spire = Vector((cx, cy, top + 16.0))
            beam = bpy.data.lights.new(f"Illustrative spire floodlight {len(placed) + 1}", "SPOT")
            beam.energy = 20000.0 * ((spire - base).length / 14.0) ** 2 * rng.uniform(0.92, 1.08)
            beam.color = spot.color
            beam.spot_size, beam.spot_blend, beam.shadow_soft_size = math.radians(22.0), 0.7, 0.2
            up = bpy.data.objects.new(beam.name, beam)
            up.location = base
            up.visible_camera = up.visible_glossy = False
            up.rotation_euler = (spire - base).to_track_quat("-Z", "Y").to_euler()
            collection.objects.link(up)
            placed.append(up)
    return placed


def floodlight_facades(
    collection, spots, ground, scene, depsgraph, spacing=4.5, seed=0, wash_spacing=8.0
):
    """Facade floodlighting, as a city hall or a church is lit at night: warm (3000 K) spot
    lights in the ground just outside the walls, below ground-floor windows at least `spacing`
    metres apart, each aimed up the wall it stands at. `spots` holds (window centre, inward
    direction, sill height) for every window found. Each light stands on whatever lies 1.6 m in
    front of its window (a raised terrace, a step, the pavement), found by a ray cast down
    from there, and never below `ground`, the street's level.

    The beams are wide and fully blended, so neighbours overlap into one wash instead of a row
    of hard V-shaped cones, and no two are quite alike: energy, beam, tilt, a slight turn
    along the wall and the lamp's colour vary a little, seeded by `seed`, as real fittings
    and their aiming do.

    Uplights at the foot of a wall fade within a storey or two, so the facade is also washed
    from across the street, as civic buildings are: wide warm spots `wash_spacing` metres
    apart, 8 m up and up to 14 m out, aimed at the wall 12 m above the street. Each stands
    where a ray cast out from the wall finds open air, so a courtyard wall gets one only if
    the courtyard is wide enough (5 m or more), and none stands inside another building.
    Returns the uplights' and the washers' lamps."""
    rng = random.Random(seed * 71 + 5)
    placed, washers, uplights = [], [], []
    for centre, inward, bottom in sorted(spots, key=lambda s: (s[0].x, s[0].y)):
        if bottom > ground + 3.5:
            continue
        front = centre - inward * 1.6
        hit, point, *_ = scene.ray_cast(depsgraph, front, Vector((0, 0, -1)), distance=40.0)
        floor = max(point.z if hit else ground, ground)
        base = Vector((front.x, front.y, floor + 0.2))
        if any((base - q).length < spacing for q in placed):
            continue
        placed.append(base)
        beam = bpy.data.lights.new(f"Illustrative facade floodlight {len(placed)}", "SPOT")
        beam.energy = 2600.0 * rng.uniform(0.82, 1.18)
        beam.color = (1.0, 0.80 + rng.uniform(-0.03, 0.03), 0.58 + rng.uniform(-0.05, 0.04))
        beam.spot_size = math.radians(rng.uniform(70.0, 84.0))
        beam.spot_blend = 1.0
        beam.shadow_soft_size = 0.12
        light = bpy.data.objects.new(beam.name, beam)
        light.location = base
        along = inward.cross(Vector((0, 0, 1)))
        along = along.normalized() if along.length > 1e-6 else Vector((0, 0, 0))
        tilt, turn = rng.uniform(0.12, 0.24), rng.uniform(-0.06, 0.06)
        aim = (Vector((0, 0, 1)) + inward * tilt + along * turn).normalized()
        light.rotation_euler = aim.to_track_quat("-Z", "Y").to_euler()
        collection.objects.link(light)
        uplights.append(light)

        wall = Vector((centre.x, centre.y, ground))
        if any((wall - q).length < wash_spacing for q, _ in washers):
            continue
        hit, point, *_ = scene.ray_cast(
            depsgraph, Vector((front.x, front.y, ground + 8.0)), -inward, distance=16.0
        )
        out = min(14.0, 1.6 + (point - Vector((front.x, front.y, ground + 8.0))).length - 1.5)
        out = out if hit else 14.0
        if out < 5.0:
            continue
        washer = bpy.data.lights.new(f"Illustrative facade washer {len(washers) + 1}", "SPOT")
        washer.energy = 11000.0 * rng.uniform(0.9, 1.1)
        washer.color = (1.0, 0.72 + rng.uniform(-0.02, 0.02), 0.45 + rng.uniform(-0.03, 0.03))
        washer.spot_size = math.radians(95.0)  # overlapping, so corners and gaps fill
        washer.spot_blend = 0.9
        washer.shadow_soft_size = 0.25
        lamp = bpy.data.objects.new(washer.name, washer)
        lamp.location = wall - inward * out + Vector((0, 0, 8.0))
        lamp.visible_camera = False
        target = wall + Vector((0, 0, 12.0))
        lamp.rotation_euler = (target - lamp.location).to_track_quat("-Z", "Y").to_euler()
        collection.objects.link(lamp)
        washers.append((wall, lamp))
    return uplights, [lamp for _, lamp in washers]


def build_ortho_ground(image_path, extent_m, bounds, ground, collection, street_collar_m=14.0,
                       delight=0.0):  # fmt: skip
    """Lay a model-aligned georeferenced orthophoto plane outside the immediate building + street
    corridor so foreground 3D asphalt, kerbs & paving stay razor-sharp while distant surroundings
    match real Danish aerial context. `street_collar_m` None: one plane over its whole extent,
    for a scene with no 3D street (the studio context), the building standing on it."""
    path = Path(image_path)
    if not path.is_file():
        return
    ex0, ey0, ex1, ey1 = extent_m
    if street_collar_m is None:
        strips = [(ex0, ey0, ex1, ey1)]
    else:
        bx0, by0, _, bx1, by1, _ = bounds
        ix0 = max(ex0, bx0 - street_collar_m)
        iy0 = max(ey0, by0 - street_collar_m)
        ix1 = min(ex1, bx1 + street_collar_m)
        iy1 = min(ey1, by1 + street_collar_m)
        strips = [
            (ex0, ey0, ex1, iy0),  # south strip
            (ex0, iy1, ex1, ey1),  # north strip
            (ex0, iy0, ix0, iy1),  # west strip
            (ix1, iy0, ex1, iy1),  # east strip
        ]
    verts, faces, uvs = [], [], []
    z = ground - 0.025
    for sx0, sy0, sx1, sy1 in strips:
        if sx1 - sx0 < 0.1 or sy1 - sy0 < 0.1:
            continue
        off = len(verts)
        corners = [(sx0, sy0), (sx1, sy0), (sx1, sy1), (sx0, sy1)]
        for cx, cy in corners:
            verts.append((cx, cy, z))
            uvs.append(((cx - ex0) / max(ex1 - ex0, 1e-6), (cy - ey0) / max(ey1 - ey0, 1e-6)))
        faces.append((off, off + 1, off + 2, off + 3))
    if not faces:
        return
    mat = material("Illustrative georeferenced ortho ground", (0.5, 0.5, 0.5), 0.90)
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    tex = nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(str(path), check_existing=True)
    tex.image.colorspace_settings.name = "sRGB"
    tex.image.pack()
    tex.extension = "EXTEND"
    coord = nodes.new("ShaderNodeTexCoord")
    links.new(coord.outputs["UV"], tex.inputs["Vector"])
    colour = tex.outputs["Color"]
    if delight > 0:
        # De-lit (RenderOptions.ortho_ground_delight): 0.4^s * photo^(1 - s/2), saturation
        # raised by 0.3 s, so the render's own sun and shadows light it.
        curve = nodes.new("ShaderNodeGamma")
        curve.inputs["Gamma"].default_value = 1.0 - 0.5 * delight
        links.new(colour, curve.inputs["Color"])
        scale = nodes.new("ShaderNodeVectorMath")
        scale.operation = "SCALE"
        scale.inputs["Scale"].default_value = 0.4**delight
        links.new(curve.outputs["Color"], scale.inputs[0])
        vivid = nodes.new("ShaderNodeHueSaturation")
        vivid.inputs["Saturation"].default_value = 1.0 + 0.3 * delight
        links.new(scale.outputs["Vector"], vivid.inputs["Color"])
        colour = vivid.outputs["Color"]
    links.new(colour, bsdf.inputs["Base Color"])
    mesh_object("Illustrative orthophoto ground", verts, faces, mat, collection, uvs=uvs)


def enhance_photoreal_material(mat, role, rgb=None):
    """Architectural micro-detail for photoreal renders: 3D sinusoidal Danish red clay pantiles
    (vingetegl) on warm terracotta roofs, natural slate grazing sheen on dark slate turrets,
    micro-textured satin powder-coat steel, satin painted window joinery and iBOND soffits."""
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    if bsdf is None or mat.get("TetragonPhotorealEnhanced"):
        return
    mat["TetragonPhotorealEnhanced"] = True

    def chain_normal(new_normal):
        n_in = bsdf.inputs["Normal"]
        if n_in.links and n_in.links[0].from_node.type == "BEVEL":
            links.new(new_normal, n_in.links[0].from_node.inputs["Normal"])
        else:
            links.new(new_normal, n_in)

    if role == "tile":
        swatch = rgb if rgb is not None else mean_color(mat)
        is_terracotta = bool(swatch and swatch[0] > swatch[1] * 1.35 and swatch[0] > 0.12)
        coord = nodes.new("ShaderNodeTexCoord")
        geom = nodes.new("ShaderNodeNewGeometry")
        if is_terracotta:
            # Danish clay pantile (vingetegl) S-wave vertical flutes + horizontal overlap courses.
            sep = nodes.new("ShaderNodeSeparateXYZ")
            links.new(coord.outputs["UV"], sep.inputs[0])
            freq1 = nodes.new("ShaderNodeMath")
            freq1.operation = "MULTIPLY"
            freq1.inputs[1].default_value = 2 * math.pi / 0.235
            links.new(sep.outputs["X"], freq1.inputs[0])
            sin1 = nodes.new("ShaderNodeMath")
            sin1.operation = "SINE"
            links.new(freq1.outputs[0], sin1.inputs[0])
            freq2 = nodes.new("ShaderNodeMath")
            freq2.operation = "MULTIPLY"
            freq2.inputs[1].default_value = 4 * math.pi / 0.235
            links.new(sep.outputs["X"], freq2.inputs[0])
            sin2 = nodes.new("ShaderNodeMath")
            sin2.operation = "SINE"
            links.new(freq2.outputs[0], sin2.inputs[0])
            w1 = nodes.new("ShaderNodeMath")
            w1.operation = "MULTIPLY"
            w1.inputs[1].default_value = 0.78
            links.new(sin1.outputs[0], w1.inputs[0])
            w2 = nodes.new("ShaderNodeMath")
            w2.operation = "MULTIPLY"
            w2.inputs[1].default_value = 0.22
            links.new(sin2.outputs[0], w2.inputs[0])
            flute = nodes.new("ShaderNodeMath")
            flute.operation = "ADD"
            links.new(w1.outputs[0], flute.inputs[0])
            links.new(w2.outputs[0], flute.inputs[1])
            flute_bump = nodes.new("ShaderNodeBump")
            flute_bump.inputs["Distance"].default_value = 0.015
            flute_bump.inputs["Strength"].default_value = 0.62
            links.new(flute.outputs[0], flute_bump.inputs["Height"])

            row_div = nodes.new("ShaderNodeMath")
            row_div.operation = "DIVIDE"
            row_div.inputs[1].default_value = 0.34
            links.new(sep.outputs["Y"], row_div.inputs[0])
            row_frac = nodes.new("ShaderNodeMath")
            row_frac.operation = "FRACT"
            links.new(row_div.outputs[0], row_frac.inputs[0])
            row_bump = nodes.new("ShaderNodeBump")
            row_bump.inputs["Distance"].default_value = 0.010
            row_bump.inputs["Strength"].default_value = 0.65
            links.new(row_frac.outputs[0], row_bump.inputs["Height"])
            links.new(flute_bump.outputs["Normal"], row_bump.inputs["Normal"])

            clay_grain = nodes.new("ShaderNodeTexNoise")
            clay_grain.inputs["Scale"].default_value = 140.0
            clay_grain.inputs["Detail"].default_value = 3.0
            links.new(geom.outputs["Position"], clay_grain.inputs["Vector"])
            grain_bump = nodes.new("ShaderNodeBump")
            grain_bump.inputs["Distance"].default_value = 0.0006
            grain_bump.inputs["Strength"].default_value = 0.25
            links.new(clay_grain.outputs["Fac"], grain_bump.inputs["Height"])
            links.new(row_bump.outputs["Normal"], grain_bump.inputs["Normal"])
            chain_normal(grain_bump.outputs["Normal"])

            # Kiln-fired per-tile terracotta colour variation, pantile trough shading & lap shadow.
            tiles = nodes.new("ShaderNodeTexBrick")
            tiles.offset = 0.0
            tiles.inputs["Scale"].default_value = 1.0
            tiles.inputs["Brick Width"].default_value = 0.235
            tiles.inputs["Row Height"].default_value = 0.34
            tiles.inputs["Mortar Size"].default_value = 0.014
            tiles.inputs["Mortar Smooth"].default_value = 0.010
            tiles.inputs["Color1"].default_value = (0.82, 0.77, 0.72, 1.0)
            tiles.inputs["Color2"].default_value = (1.10, 1.03, 0.96, 1.0)
            tiles.inputs["Mortar"].default_value = (0.36, 0.30, 0.26, 1.0)
            links.new(coord.outputs["UV"], tiles.inputs["Vector"])
            # Subtle concave trough shading so flutes read cleanly in both direct & grazing sun.
            trough = nodes.new("ShaderNodeMapRange")
            trough.inputs["From Min"].default_value = -1.0
            trough.inputs["From Max"].default_value = 1.0
            trough.inputs["To Min"].default_value = 0.80
            trough.inputs["To Max"].default_value = 1.06
            links.new(flute.outputs[0], trough.inputs["Value"])
            lap_sh = nodes.new("ShaderNodeMapRange")
            lap_sh.interpolation_type = "SMOOTHSTEP"
            lap_sh.inputs["From Min"].default_value = 0.0
            lap_sh.inputs["From Max"].default_value = 0.14
            lap_sh.inputs["To Min"].default_value = 0.68
            lap_sh.inputs["To Max"].default_value = 1.0
            links.new(row_frac.outputs[0], lap_sh.inputs["Value"])
            roof_patina = nodes.new("ShaderNodeTexNoise")
            roof_patina.inputs["Scale"].default_value = 0.45
            roof_patina.inputs["Detail"].default_value = 4.0
            links.new(geom.outputs["Position"], roof_patina.inputs["Vector"])
            pat_map = nodes.new("ShaderNodeMapRange")
            pat_map.inputs["From Min"].default_value = 0.25
            pat_map.inputs["From Max"].default_value = 0.75
            pat_map.inputs["To Min"].default_value = 0.86
            pat_map.inputs["To Max"].default_value = 1.08
            links.new(roof_patina.outputs["Fac"], pat_map.inputs["Value"])

            shade_a = nodes.new("ShaderNodeMath")
            shade_a.operation = "MULTIPLY"
            links.new(trough.outputs["Result"], shade_a.inputs[0])
            links.new(lap_sh.outputs["Result"], shade_a.inputs[1])
            shade_all = nodes.new("ShaderNodeMath")
            shade_all.operation = "MULTIPLY"
            links.new(shade_a.outputs[0], shade_all.inputs[0])
            links.new(pat_map.outputs["Result"], shade_all.inputs[1])

            col_in = bsdf.inputs["Base Color"]
            if col_in.links:
                base_sock = col_in.links[0].from_socket
            else:
                rgb_node = nodes.new("ShaderNodeRGB")
                rgb_node.outputs[0].default_value = col_in.default_value[:]
                base_sock = rgb_node.outputs[0]
            mul = nodes.new("ShaderNodeVectorMath")
            mul.operation = "MULTIPLY"
            links.new(base_sock, mul.inputs[0])
            links.new(tiles.outputs["Color"], mul.inputs[1])
            scaled = nodes.new("ShaderNodeVectorMath")
            scaled.operation = "SCALE"
            links.new(mul.outputs["Vector"], scaled.inputs[0])
            links.new(shade_all.outputs[0], scaled.inputs["Scale"])
            links.new(scaled.outputs["Vector"], col_in)

            r_noise = nodes.new("ShaderNodeTexNoise")
            r_noise.inputs["Scale"].default_value = 1.8
            links.new(geom.outputs["Position"], r_noise.inputs["Vector"])
            r_map = nodes.new("ShaderNodeMapRange")
            r_map.inputs["From Min"].default_value = 0.3
            r_map.inputs["From Max"].default_value = 0.7
            r_map.inputs["To Min"].default_value = 0.56
            r_map.inputs["To Max"].default_value = 0.76
            links.new(r_noise.outputs["Fac"], r_map.inputs["Value"])
            links.new(r_map.outputs["Result"], bsdf.inputs["Roughness"])
            bsdf.inputs["Coat Weight"].default_value = 0.0
        else:
            # Procedural staggered natural Welsh/Nordic roof slate: per-shingle colour shift,
            # stepped butt-edge shadow, per-shingle micro-normal tilt shimmer & grazing specular!
            col_in = bsdf.inputs["Base Color"]
            if col_in.links:
                base_sock = col_in.links[0].from_socket
            else:
                rgb_node = nodes.new("ShaderNodeRGB")
                rgb_node.outputs[0].default_value = col_in.default_value[:]
                base_sock = rgb_node.outputs[0]
            coord = nodes.new("ShaderNodeTexCoord")
            shingles = nodes.new("ShaderNodeTexBrick")
            shingles.offset = 0.5
            shingles.inputs["Scale"].default_value = 1.0
            shingles.inputs["Brick Width"].default_value = 0.36
            shingles.inputs["Row Height"].default_value = 0.22
            shingles.inputs["Mortar Size"].default_value = 0.010
            shingles.inputs["Mortar Smooth"].default_value = 0.15
            shingles.inputs["Color1"].default_value = (0.68, 0.72, 0.78, 1.0)
            shingles.inputs["Color2"].default_value = (1.24, 1.22, 1.18, 1.0)
            shingles.inputs["Mortar"].default_value = (0.32, 0.34, 0.36, 1.0)
            links.new(coord.outputs["UV"], shingles.inputs["Vector"])
            s_macro = nodes.new("ShaderNodeTexNoise")
            s_macro.inputs["Scale"].default_value = 0.32
            s_macro.inputs["Detail"].default_value = 5.0
            links.new(geom.outputs["Position"], s_macro.inputs["Vector"])
            s_scale = nodes.new("ShaderNodeMapRange")
            s_scale.inputs["From Min"].default_value = 0.25
            s_scale.inputs["From Max"].default_value = 0.75
            s_scale.inputs["To Min"].default_value = 0.70
            s_scale.inputs["To Max"].default_value = 1.14
            links.new(s_macro.outputs["Fac"], s_scale.inputs["Value"])
            s_tint = nodes.new("ShaderNodeMix")
            s_tint.data_type = "RGBA"
            s_tint.blend_type = "MULTIPLY"
            s_tint.inputs[0].default_value = 0.72
            links.new(base_sock, s_tint.inputs[6])
            links.new(shingles.outputs["Color"], s_tint.inputs[7])
            s_mul = nodes.new("ShaderNodeVectorMath")
            s_mul.operation = "SCALE"
            links.new(s_tint.outputs[2], s_mul.inputs[0])
            links.new(s_scale.outputs["Result"], s_mul.inputs["Scale"])
            links.new(s_mul.outputs["Vector"], col_in)
            # Per-shingle grazing roughness variance (0.28..0.68) so adjacent slates catch sun differently!
            s_rmap = nodes.new("ShaderNodeMapRange")
            s_rmap.inputs["From Min"].default_value = 0.65
            s_rmap.inputs["From Max"].default_value = 1.25
            s_rmap.inputs["To Min"].default_value = 0.28
            s_rmap.inputs["To Max"].default_value = 0.68
            links.new(shingles.outputs["Color"], s_rmap.inputs["Value"])
            links.new(s_rmap.outputs["Result"], bsdf.inputs["Roughness"])
            # Crisp shingle butt-edge step + subtle per-slate normal tilt bump!
            sh_inv = nodes.new("ShaderNodeMath")
            sh_inv.operation = "MULTIPLY_ADD"
            sh_inv.inputs[1].default_value = -0.65
            links.new(shingles.outputs["Fac"], sh_inv.inputs[0])
            links.new(shingles.outputs["Color"], sh_inv.inputs[2])
            sh_bump = nodes.new("ShaderNodeBump")
            sh_bump.inputs["Distance"].default_value = 0.008
            sh_bump.inputs["Strength"].default_value = 0.58
            links.new(sh_inv.outputs[0], sh_bump.inputs["Height"])
            chain_normal(sh_bump.outputs["Normal"])
            bsdf.inputs["Specular IOR Level"].default_value = 0.48
            bsdf.inputs["Coat Weight"].default_value = 0.06
            bsdf.inputs["Coat Roughness"].default_value = 0.34
    elif role == "brick":
        # Hand-molded kiln-fired Petersen Danish clinker brickwork: per-brick kiln-firing variance
        # (soot-charred dark clinkers to warm ochre-russet bricks), broad kiln-batch drift, subtle
        # basal mineral salt efflorescence wisps & porous mortar vs semi-vitreous clinker contrast!
        geom = nodes.new("ShaderNodeNewGeometry")
        coord = nodes.new("ShaderNodeTexCoord")
        col_in = bsdf.inputs["Base Color"]
        if col_in.links:
            base_sock = col_in.links[0].from_socket
        else:
            rgb_node = nodes.new("ShaderNodeRGB")
            rgb_node.outputs[0].default_value = col_in.default_value[:]
            base_sock = rgb_node.outputs[0]
        # Course-aligned per-brick kiln variance (240 x 65 mm Danish format).
        kiln = nodes.new("ShaderNodeTexBrick")
        kiln.offset = 0.5
        kiln.inputs["Scale"].default_value = 1.0
        kiln.inputs["Brick Width"].default_value = 0.24
        kiln.inputs["Row Height"].default_value = 0.065
        kiln.inputs["Mortar Size"].default_value = 0.011
        kiln.inputs["Mortar Smooth"].default_value = 0.20
        kiln.inputs["Color1"].default_value = (0.62, 0.55, 0.52, 1.0)  # dark soot-fired clinker
        kiln.inputs["Color2"].default_value = (
            1.22,
            1.12,
            0.98,
            1.0,
        )  # warm ochre-russet kiln brick
        kiln.inputs["Mortar"].default_value = (0.95, 0.94, 0.92, 1.0)
        links.new(coord.outputs["UV"], kiln.inputs["Vector"])
        k_mix = nodes.new("ShaderNodeMix")
        k_mix.data_type = "RGBA"
        k_mix.blend_type = "MULTIPLY"
        k_mix.inputs[0].default_value = 0.55
        links.new(base_sock, k_mix.inputs[6])
        links.new(kiln.outputs["Color"], k_mix.inputs[7])
        macro_a = nodes.new("ShaderNodeTexNoise")
        macro_a.inputs["Scale"].default_value = 0.14
        macro_a.inputs["Detail"].default_value = 4.0
        links.new(geom.outputs["Position"], macro_a.inputs["Vector"])
        macro_b = nodes.new("ShaderNodeTexNoise")
        macro_b.inputs["Scale"].default_value = 0.65
        macro_b.inputs["Detail"].default_value = 5.0
        links.new(geom.outputs["Position"], macro_b.inputs["Vector"])
        m_mix = nodes.new("ShaderNodeMix")
        m_mix.data_type = "FLOAT"
        m_mix.inputs[0].default_value = 0.45
        links.new(macro_a.outputs["Fac"], m_mix.inputs[2])
        links.new(macro_b.outputs["Fac"], m_mix.inputs[3])
        m_gain = nodes.new("ShaderNodeMapRange")
        m_gain.inputs["From Min"].default_value = 0.25
        m_gain.inputs["From Max"].default_value = 0.75
        m_gain.inputs["To Min"].default_value = 0.74
        m_gain.inputs["To Max"].default_value = 1.22
        links.new(m_mix.outputs[0], m_gain.inputs["Value"])
        b_scale = nodes.new("ShaderNodeVectorMath")
        b_scale.operation = "SCALE"
        links.new(k_mix.outputs[2], b_scale.inputs[0])
        links.new(m_gain.outputs["Result"], b_scale.inputs["Scale"])
        # Subtle patchy white salt efflorescence wisps in lower damp masonry band (Z = 1.0..3.2 m).
        sep_z = nodes.new("ShaderNodeSeparateXYZ")
        links.new(geom.outputs["Position"], sep_z.inputs[0])
        eff_z = nodes.new("ShaderNodeMapRange")
        eff_z.clamp = True
        eff_z.inputs["From Min"].default_value = 1.0
        eff_z.inputs["From Max"].default_value = 3.2
        eff_z.inputs["To Min"].default_value = 1.0
        eff_z.inputs["To Max"].default_value = 0.0
        links.new(sep_z.outputs["Z"], eff_z.inputs["Value"])
        eff_n = nodes.new("ShaderNodeTexNoise")
        eff_n.inputs["Scale"].default_value = 2.4
        eff_n.inputs["Detail"].default_value = 6.0
        links.new(geom.outputs["Position"], eff_n.inputs["Vector"])
        eff_m = nodes.new("ShaderNodeMapRange")
        eff_m.clamp = True
        eff_m.inputs["From Min"].default_value = 0.62
        eff_m.inputs["From Max"].default_value = 0.82
        eff_m.inputs["To Min"].default_value = 0.0
        eff_m.inputs["To Max"].default_value = 0.26
        links.new(eff_n.outputs["Fac"], eff_m.inputs["Value"])
        eff_fac = nodes.new("ShaderNodeMath")
        eff_fac.operation = "MULTIPLY"
        links.new(eff_z.outputs["Result"], eff_fac.inputs[0])
        links.new(eff_m.outputs["Result"], eff_fac.inputs[1])
        eff_mix = nodes.new("ShaderNodeMix")
        eff_mix.data_type = "RGBA"
        links.new(eff_fac.outputs[0], eff_mix.inputs[0])
        links.new(b_scale.outputs["Vector"], eff_mix.inputs[6])
        eff_mix.inputs[7].default_value = (0.52, 0.50, 0.46, 1.0)
        links.new(eff_mix.outputs[2], col_in)
        r_in = bsdf.inputs["Roughness"]
        if r_in.links:
            r_map = nodes.new("ShaderNodeMapRange")
            r_map.inputs["From Min"].default_value = 0.22
            r_map.inputs["From Max"].default_value = 0.85
            r_map.inputs["To Min"].default_value = 0.46
            r_map.inputs["To Max"].default_value = 0.95
            links.new(r_in.links[0].from_socket, r_map.inputs["Value"])
            links.new(r_map.outputs["Result"], r_in)
        else:
            r_in.default_value = 0.78
        bsdf.inputs["Specular IOR Level"].default_value = 0.44
    elif role == "zinc":
        # Two-tone oxidized Nordic patinated copper/zinc: crisp standing seams with dark seam
        # shadow channels, rain-streaked bronze-umber oxidation in crevices & chalky verdigris!
        geom = nodes.new("ShaderNodeNewGeometry")
        coord = nodes.new("ShaderNodeTexCoord")
        seam = nodes.new("ShaderNodeTexWave")
        seam.wave_type = "BANDS"
        seam.bands_direction = "X"
        seam.wave_profile = "SAW"
        # A seam every 0.5 m: the wave repeats every 2 pi / (20 x scale) units of the metre UVs.
        seam.inputs["Scale"].default_value = 2 * math.pi / (20 * 0.5)
        seam.inputs["Distortion"].default_value = 0.08
        links.new(coord.outputs["UV"], seam.inputs["Vector"])
        seam_ramp = nodes.new("ShaderNodeMapRange")
        seam_ramp.inputs["From Min"].default_value = 0.88
        seam_ramp.inputs["From Max"].default_value = 0.99
        seam_ramp.inputs["To Min"].default_value = 0.0
        seam_ramp.inputs["To Max"].default_value = 1.0
        links.new(seam.outputs["Fac"], seam_ramp.inputs["Value"])
        seam_bump = nodes.new("ShaderNodeBump")
        seam_bump.inputs["Distance"].default_value = 0.03  # 25-38 mm, as standing seams are
        seam_bump.inputs["Strength"].default_value = 0.72
        links.new(seam_ramp.outputs["Result"], seam_bump.inputs["Height"])
        chain_normal(seam_bump.outputs["Normal"])
        # Multi-tone bronze-to-verdigris chemical oxidation + dark seam shadow + crevice AO!
        col_in = bsdf.inputs["Base Color"]
        if col_in.links:
            base_sock = col_in.links[0].from_socket
        else:
            rgb_node = nodes.new("ShaderNodeRGB")
            rgb_node.outputs[0].default_value = col_in.default_value[:]
            base_sock = rgb_node.outputs[0]
        streak_vec = nodes.new("ShaderNodeVectorMath")
        streak_vec.operation = "MULTIPLY"
        streak_vec.inputs[1].default_value = (1.6, 1.6, 0.25)
        links.new(geom.outputs["Position"], streak_vec.inputs[0])
        ox_noise = nodes.new("ShaderNodeTexNoise")
        ox_noise.inputs["Scale"].default_value = 1.0
        ox_noise.inputs["Detail"].default_value = 6.0
        ox_noise.inputs["Roughness"].default_value = 0.62
        links.new(streak_vec.outputs["Vector"], ox_noise.inputs["Vector"])
        ao_node = nodes.new("ShaderNodeAmbientOcclusion")
        ao_node.samples = 3
        ao_node.inputs["Distance"].default_value = 0.8
        inv_ao = nodes.new("ShaderNodeMath")
        inv_ao.operation = "SUBTRACT"
        inv_ao.inputs[0].default_value = 1.0
        links.new(ao_node.outputs["AO"], inv_ao.inputs[1])
        ox_mask = nodes.new("ShaderNodeMapRange")
        ox_mask.inputs["From Min"].default_value = 0.45
        ox_mask.inputs["From Max"].default_value = 0.78
        ox_mask.inputs["To Min"].default_value = 0.0
        ox_mask.inputs["To Max"].default_value = 0.52
        links.new(ox_noise.outputs["Fac"], ox_mask.inputs["Value"])
        dark_seam = nodes.new("ShaderNodeMath")
        dark_seam.operation = "MULTIPLY"
        dark_seam.inputs[1].default_value = 0.7
        links.new(seam_ramp.outputs["Result"], dark_seam.inputs[0])
        ox_a = nodes.new("ShaderNodeMath")
        ox_a.operation = "MAXIMUM"
        links.new(ox_mask.outputs["Result"], ox_a.inputs[0])
        links.new(dark_seam.outputs[0], ox_a.inputs[1])
        ox_all = nodes.new("ShaderNodeMath")
        ox_all.operation = "MAXIMUM"
        links.new(ox_a.outputs[0], ox_all.inputs[0])
        links.new(inv_ao.outputs[0], ox_all.inputs[1])
        # Mix toward deep oxidized cuprite bronze-charcoal in crevices, seams & rain streaks!
        ox_mix = nodes.new("ShaderNodeMix")
        ox_mix.data_type = "RGBA"
        ox_mix.clamp_factor = True
        links.new(ox_all.outputs[0], ox_mix.inputs[0])
        links.new(base_sock, ox_mix.inputs[6])
        ox_mix.inputs[7].default_value = (0.085, 0.092, 0.076, 1.0)
        links.new(ox_mix.outputs[2], col_in)
        r_map = nodes.new("ShaderNodeMapRange")
        r_map.inputs["From Min"].default_value = 0.25
        r_map.inputs["From Max"].default_value = 0.75
        r_map.inputs["To Min"].default_value = 0.36
        r_map.inputs["To Max"].default_value = 0.80
        links.new(ox_noise.outputs["Fac"], r_map.inputs["Value"])
        links.new(r_map.outputs["Result"], bsdf.inputs["Roughness"])
        bsdf.inputs["Metallic"].default_value = 0.38
        bsdf.inputs["Specular IOR Level"].default_value = 0.50
    elif role == "metal" and rgb is not None and rgb[0] > rgb[2] * 1.8 and rgb[0] > 0.12:
        # Antiqued 24K gilded copper / chased bronze ornaments: warm specular gold highlights
        # with deep dark bronze-umber oxidation in recessed crevices!
        geom = nodes.new("ShaderNodeNewGeometry")
        col_in = bsdf.inputs["Base Color"]
        if col_in.links:
            base_sock = col_in.links[0].from_socket
        else:
            rgb_node = nodes.new("ShaderNodeRGB")
            rgb_node.outputs[0].default_value = col_in.default_value[:]
            base_sock = rgb_node.outputs[0]
        g_ao = nodes.new("ShaderNodeAmbientOcclusion")
        g_ao.samples = 3
        g_ao.inputs["Distance"].default_value = 0.45
        g_inv = nodes.new("ShaderNodeMath")
        g_inv.operation = "SUBTRACT"
        g_inv.inputs[0].default_value = 1.0
        links.new(g_ao.outputs["AO"], g_inv.inputs[1])
        g_mix = nodes.new("ShaderNodeMix")
        g_mix.data_type = "RGBA"
        g_mix.clamp_factor = True
        links.new(g_inv.outputs[0], g_mix.inputs[0])
        links.new(base_sock, g_mix.inputs[6])
        g_mix.inputs[7].default_value = (0.14, 0.08, 0.02, 1.0)
        links.new(g_mix.outputs[2], col_in)
        g_noise = nodes.new("ShaderNodeTexNoise")
        g_noise.inputs["Scale"].default_value = 12.0
        g_noise.inputs["Detail"].default_value = 5.0
        links.new(geom.outputs["Position"], g_noise.inputs["Vector"])
        r_map = nodes.new("ShaderNodeMapRange")
        r_map.inputs["From Min"].default_value = 0.3
        r_map.inputs["From Max"].default_value = 0.7
        r_map.inputs["To Min"].default_value = 0.18
        r_map.inputs["To Max"].default_value = 0.38
        links.new(g_noise.outputs["Fac"], r_map.inputs["Value"])
        links.new(r_map.outputs["Result"], bsdf.inputs["Roughness"])
        h_noise = nodes.new("ShaderNodeTexNoise")
        h_noise.inputs["Scale"].default_value = 120.0
        links.new(geom.outputs["Position"], h_noise.inputs["Vector"])
        h_bump = nodes.new("ShaderNodeBump")
        h_bump.inputs["Distance"].default_value = 0.0005
        h_bump.inputs["Strength"].default_value = 0.18
        links.new(h_noise.outputs["Fac"], h_bump.inputs["Height"])
        chain_normal(h_bump.outputs["Normal"])
        bsdf.inputs["Metallic"].default_value = 0.92
        bsdf.inputs["Coat Weight"].default_value = 0.12
        bsdf.inputs["Coat Roughness"].default_value = 0.20
    elif role == "metal" and bsdf.inputs["Metallic"].default_value < 0.8:
        # Powder-coated steel (RAL 7016): fine orange-peel micro-texture & satin rim sheen.
        geom = nodes.new("ShaderNodeNewGeometry")
        r_noise = nodes.new("ShaderNodeTexNoise")
        r_noise.inputs["Scale"].default_value = 28.0
        links.new(geom.outputs["Position"], r_noise.inputs["Vector"])
        r_map = nodes.new("ShaderNodeMapRange")
        r_map.inputs["From Min"].default_value = 0.3
        r_map.inputs["From Max"].default_value = 0.7
        r_map.inputs["To Min"].default_value = 0.25
        r_map.inputs["To Max"].default_value = 0.36
        links.new(r_noise.outputs["Fac"], r_map.inputs["Value"])
        links.new(r_map.outputs["Result"], bsdf.inputs["Roughness"])
        bsdf.inputs["Coat Weight"].default_value = 0.20
        bsdf.inputs["Coat Roughness"].default_value = 0.22
        peel = nodes.new("ShaderNodeTexNoise")
        peel.inputs["Scale"].default_value = 420.0
        links.new(geom.outputs["Position"], peel.inputs["Vector"])
        peel_bump = nodes.new("ShaderNodeBump")
        peel_bump.inputs["Distance"].default_value = 0.00018
        peel_bump.inputs["Strength"].default_value = 0.07
        links.new(peel.outputs["Fac"], peel_bump.inputs["Height"])
        chain_normal(peel_bump.outputs["Normal"])
    elif role == "joinery":
        geom = nodes.new("ShaderNodeNewGeometry")
        r_noise = nodes.new("ShaderNodeTexNoise")
        r_noise.inputs["Scale"].default_value = 18.0
        links.new(geom.outputs["Position"], r_noise.inputs["Vector"])
        r_map = nodes.new("ShaderNodeMapRange")
        r_map.inputs["From Min"].default_value = 0.3
        r_map.inputs["From Max"].default_value = 0.7
        r_map.inputs["To Min"].default_value = 0.22
        r_map.inputs["To Max"].default_value = 0.33
        links.new(r_noise.outputs["Fac"], r_map.inputs["Value"])
        links.new(r_map.outputs["Result"], bsdf.inputs["Roughness"])
        bsdf.inputs["Coat Weight"].default_value = 0.28
        bsdf.inputs["Coat Roughness"].default_value = 0.18
    elif role == "soffit":
        bsdf.inputs["Roughness"].default_value = 0.34
        bsdf.inputs["Metallic"].default_value = 0.06
        bsdf.inputs["Coat Weight"].default_value = 0.12
        bsdf.inputs["Coat Roughness"].default_value = 0.28
    elif role in ("stone", "concrete"):
        # Coarse crystalline Bornholm granite / dressed sandstone: salt-and-pepper feldspar
        # speckle, broad dressed-block drift, weathered horizontal ledges & mineral bump!
        geom = nodes.new("ShaderNodeNewGeometry")
        col_in = bsdf.inputs["Base Color"]
        if col_in.links:
            base_sock = col_in.links[0].from_socket
        else:
            rgb_node = nodes.new("ShaderNodeRGB")
            rgb_node.outputs[0].default_value = col_in.default_value[:]
            base_sock = rgb_node.outputs[0]
        speck = nodes.new("ShaderNodeTexVoronoi")
        speck.inputs["Scale"].default_value = 90.0
        links.new(geom.outputs["Position"], speck.inputs["Vector"])
        drift = nodes.new("ShaderNodeTexNoise")
        drift.inputs["Scale"].default_value = 0.75
        drift.inputs["Detail"].default_value = 5.0
        links.new(geom.outputs["Position"], drift.inputs["Vector"])
        sp_map = nodes.new("ShaderNodeMapRange")
        sp_map.inputs["From Min"].default_value = 0.0
        sp_map.inputs["From Max"].default_value = 1.0
        sp_map.inputs["To Min"].default_value = 0.82
        sp_map.inputs["To Max"].default_value = 1.16
        links.new(speck.outputs["Distance"], sp_map.inputs["Value"])
        dr_map = nodes.new("ShaderNodeMapRange")
        dr_map.inputs["From Min"].default_value = 0.25
        dr_map.inputs["From Max"].default_value = 0.75
        dr_map.inputs["To Min"].default_value = 0.84
        dr_map.inputs["To Max"].default_value = 1.14
        links.new(drift.outputs["Fac"], dr_map.inputs["Value"])
        comb = nodes.new("ShaderNodeMath")
        comb.operation = "MULTIPLY"
        links.new(sp_map.outputs["Result"], comb.inputs[0])
        links.new(dr_map.outputs["Result"], comb.inputs[1])
        st_scale = nodes.new("ShaderNodeVectorMath")
        st_scale.operation = "SCALE"
        links.new(base_sock, st_scale.inputs[0])
        links.new(comb.outputs[0], st_scale.inputs["Scale"])
        stone_col_out = st_scale.outputs["Vector"]
        if role == "stone":
            # Dressed granite flagstones (880 x 560 mm) on horizontal paving slabs, terraces,
            # and steps (Normal.Z > 0.85) with packed-dirt joints & per-slab shade variation.
            sep_n = nodes.new("ShaderNodeSeparateXYZ")
            links.new(geom.outputs["Normal"], sep_n.inputs[0])
            up_m = nodes.new("ShaderNodeMapRange")
            up_m.clamp = True
            up_m.inputs["From Min"].default_value = 0.82
            up_m.inputs["From Max"].default_value = 0.94
            links.new(sep_n.outputs["Z"], up_m.inputs["Value"])
            flags = nodes.new("ShaderNodeTexBrick")
            flags.offset = 0.5
            flags.inputs["Scale"].default_value = 1.0
            flags.inputs["Brick Width"].default_value = 0.88
            flags.inputs["Row Height"].default_value = 0.56
            flags.inputs["Mortar Size"].default_value = 0.015
            flags.inputs["Mortar Smooth"].default_value = 0.18
            flags.inputs["Color1"].default_value = (1.14, 1.13, 1.10, 1.0)
            flags.inputs["Color2"].default_value = (0.82, 0.80, 0.78, 1.0)
            flags.inputs["Mortar"].default_value = (0.26, 0.25, 0.23, 1.0)
            links.new(geom.outputs["Position"], flags.inputs["Vector"])
            f_mult = nodes.new("ShaderNodeMix")
            f_mult.data_type = "RGBA"
            f_mult.blend_type = "MULTIPLY"
            links.new(up_m.outputs["Result"], f_mult.inputs[0])
            links.new(stone_col_out, f_mult.inputs[6])
            links.new(flags.outputs["Color"], f_mult.inputs[7])
            stone_col_out = f_mult.outputs[2]
            j_inv = nodes.new("ShaderNodeMath")
            j_inv.operation = "SUBTRACT"
            j_inv.inputs[0].default_value = 1.0
            links.new(flags.outputs["Fac"], j_inv.inputs[1])
            j_h = nodes.new("ShaderNodeMath")
            j_h.operation = "MULTIPLY"
            links.new(up_m.outputs["Result"], j_h.inputs[0])
            links.new(j_inv.outputs[0], j_h.inputs[1])
            j_bump = nodes.new("ShaderNodeBump")
            j_bump.inputs["Distance"].default_value = 0.0045
            j_bump.inputs["Strength"].default_value = 0.75
            links.new(j_h.outputs[0], j_bump.inputs["Height"])
            chain_normal(j_bump.outputs["Normal"])
        links.new(stone_col_out, col_in)
        r_noise = nodes.new("ShaderNodeTexNoise")
        r_noise.inputs["Scale"].default_value = 3.5
        r_noise.inputs["Detail"].default_value = 6.0
        links.new(geom.outputs["Position"], r_noise.inputs["Vector"])
        r_map = nodes.new("ShaderNodeMapRange")
        r_map.inputs["From Min"].default_value = 0.3
        r_map.inputs["From Max"].default_value = 0.7
        r_map.inputs["To Min"].default_value = 0.58
        r_map.inputs["To Max"].default_value = 0.92
        links.new(r_noise.outputs["Fac"], r_map.inputs["Value"])
        links.new(r_map.outputs["Result"], bsdf.inputs["Roughness"])
        bsdf.inputs["Specular IOR Level"].default_value = 0.44
        # Fine crystalline granite/sandstone mineral tooth + coarse dressed stone relief
        tooth = nodes.new("ShaderNodeTexNoise")
        tooth.inputs["Scale"].default_value = 65.0
        tooth.inputs["Detail"].default_value = 8.0
        links.new(geom.outputs["Position"], tooth.inputs["Vector"])
        tooth_bump = nodes.new("ShaderNodeBump")
        tooth_bump.inputs["Distance"].default_value = 0.0024
        tooth_bump.inputs["Strength"].default_value = 0.42
        links.new(tooth.outputs["Fac"], tooth_bump.inputs["Height"])
        chain_normal(tooth_bump.outputs["Normal"])


def edge_highlights(mat, radius=0.001, samples=4):
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    bevel = nodes.new("ShaderNodeBevel")
    bevel.inputs["Radius"].default_value = radius
    bevel.samples = samples
    old = list(bsdf.inputs["Normal"].links)
    if old:
        links.new(old[0].from_socket, bevel.inputs["Normal"])
    links.new(bevel.outputs["Normal"], bsdf.inputs["Normal"])


def round_edges(mat, radius, samples=4):
    """Rounded edges at `radius`: widens a bevel already on the shading normal, if any."""
    links = mat.node_tree.nodes.get("Principled BSDF").inputs["Normal"].links
    if links and links[0].from_node.type == "BEVEL":
        node = links[0].from_node
        node.inputs["Radius"].default_value = max(node.inputs["Radius"].default_value, radius)
        node.samples = min(node.samples, samples)
        return
    edge_highlights(mat, radius, samples=samples)


def contact_shading(mat, strength, distance=0.4, samples=4):
    """Ambient occlusion darkens the albedo by up to `strength` within `distance` of other
    surfaces. Applied after tint(), around whatever colour feeds the BSDF."""
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    socket = nodes.get("Principled BSDF").inputs["Base Color"]
    if socket.links:
        colour = socket.links[0].from_socket
    else:
        swatch = nodes.new("ShaderNodeRGB")
        swatch.outputs[0].default_value = socket.default_value[:]
        colour = swatch.outputs[0]
    occlusion = nodes.new("ShaderNodeAmbientOcclusion")
    occlusion.samples = samples
    occlusion.inputs["Distance"].default_value = distance
    shade = nodes.new("ShaderNodeMapRange")
    shade.inputs["To Min"].default_value = 1 - strength
    links.new(occlusion.outputs["AO"], shade.inputs["Value"])
    scale = nodes.new("ShaderNodeVectorMath")
    scale.operation = "SCALE"
    links.new(colour, scale.inputs[0])
    links.new(shade.outputs["Result"], scale.inputs["Scale"])
    links.new(scale.outputs["Vector"], socket)


class Weathering:
    """Shader-node arithmetic for weathering: numbers set inputs, sockets link them. Every node
    is named "Tetragon weathering ..." so a scene shows what weathering added."""

    def __init__(self, mat, ao_samples=8):
        self.nodes, self.links = mat.node_tree.nodes, mat.node_tree.links
        self.ao_samples = ao_samples

    def feed(self, socket, value):
        if isinstance(value, bpy.types.NodeSocket):
            self.links.new(value, socket)
        elif value is not None:
            socket.default_value = value

    def add(self, kind, inputs=(), **settings):
        node = self.nodes.new(kind)
        node.name = "Tetragon weathering " + kind.removeprefix("ShaderNode")
        for key, value in settings.items():
            setattr(node, key, value)
        for key, value in inputs.items() if isinstance(inputs, dict) else enumerate(inputs):
            self.feed(node.inputs[key], value)
        return node

    def math(self, operation, a, b=0.0):
        return self.add("ShaderNodeMath", (a, b), operation=operation).outputs[0]

    def vector(self, operation, a, b=None):
        node = self.add("ShaderNodeVectorMath", operation=operation)
        self.feed(node.inputs[0], a)
        self.feed(node.inputs[3] if operation == "SCALE" else node.inputs[1], b)
        return node.outputs["Value" if operation in ("LENGTH", "DOT_PRODUCT") else "Vector"]

    def ramp(self, value, low, high, to_low=0.0, to_high=1.0):
        """Smooth step of value from [low, high] onto [to_low, to_high], clamped."""
        node = self.add("ShaderNodeMapRange", (value, low, high, to_low, to_high))
        node.interpolation_type = "SMOOTHSTEP"
        return node.outputs["Result"]

    def noise(self, vector, scale, detail=2.0, roughness=0.5):
        node = self.add("ShaderNodeTexNoise", {"Vector": vector, "Scale": scale})
        node.inputs["Detail"].default_value = detail
        node.inputs["Roughness"].default_value = roughness
        return node.outputs["Fac"]

    def mix(self, factor, a, b, blend="MIX"):
        node = self.add("ShaderNodeMix", data_type="RGBA", blend_type=blend, clamp_factor=True)
        for index, value in ((0, factor), (6, a), (7, b)):
            self.feed(node.inputs[index], value)
        return node.outputs[2]

    def shade(self, colour, factor, tone):
        """Darken colour towards colour * tone by factor (0..1)."""
        return self.mix(factor, colour, self.vector("MULTIPLY", colour, tone))

    def occlusion(self, distance, normal=None, samples=None):
        node = self.add("ShaderNodeAmbientOcclusion", {"Distance": distance, "Normal": normal})
        node.samples = self.ao_samples if samples is None else samples
        return node.outputs["AO"]


# Weathering acts on the existing fabric; the new balconies (metal, deck, frosted screens,
# soffits) and the painted joinery stay clean.
WEATHERED = ("brick", "plaster", "concrete", "stone", "tile", "zinc", "paving", "asphalt", "glass")


def weather(mat, amount, ground, north, photoreal=False):
    """Node weathering of an old courtyard by `amount` (0..1), around whatever colour feeds the
    BSDF: grime in crevices, rain streaks below ledges (an ambient occlusion looking upwards finds
    the shelter of sills, slabs and cornices), a splash zone at the foot of walls, tone variation
    keyed to each brick's, slate's or paver's own tone and broad patches that keep the swatch's
    mean, lichen on slates facing `north` (model x, y), zinc patina, grime in paving joints and
    along walls. Illustrative ageing, not a survey of the building's condition."""
    role = mat.get("TetragonRole")
    if role not in WEATHERED:
        return
    if role == "glass":
        if not mat.get("TetragonGlassPreset"):  # a preset varies its own rooms (glass_shader)
            interiors(mat, amount, photoreal=photoreal)
        return
    w = Weathering(mat, ao_samples=1 if photoreal else 8)
    bsdf = w.nodes.get("Principled BSDF")
    socket = bsdf.inputs["Base Color"]
    if socket.links:
        colour = socket.links[0].from_socket
    else:
        colour = w.add("ShaderNodeRGB").outputs[0]
        colour.default_value = socket.default_value[:]
    geometry = w.add("ShaderNodeNewGeometry")
    position, normal = geometry.outputs["Position"], geometry.outputs["Normal"]
    xyz = w.add("ShaderNodeSeparateXYZ", (position,)).outputs
    nz = w.math("ABSOLUTE", w.add("ShaderNodeSeparateXYZ", (normal,)).outputs["Z"])
    vertical = w.ramp(nz, 0.3, 0.7, 1.0, 0.0)
    # Tone variation keyed to the texture's own tone: each unit keeps one tone, which drifts
    # lighter or darker than its neighbours across the wall, so repeats of the tile differ.
    level = w.nodes.get("Tetragon texture level")
    albedo = w.nodes.get("Tetragon albedo")
    tone = None
    if level is not None:
        tone = w.add("ShaderNodeRGBToBW", (level.outputs[2],)).outputs[0]
    elif albedo is not None:
        mean = mean_color(mat)
        luminance = 0.2126 * mean[0] + 0.7152 * mean[1] + 0.0722 * mean[2]
        tone = w.math(
            "DIVIDE",
            w.add("ShaderNodeRGBToBW", (albedo.outputs["Color"],)).outputs[0],
            max(luminance, 1e-4),
        )
    if tone is not None:
        drift = w.math("SUBTRACT", w.noise(position, 0.45, 2.0), 0.5)
        spread = w.math("MULTIPLY", w.math("SUBTRACT", tone, 1.0), drift)
        gain = w.math("ADD", w.math("MULTIPLY", spread, 2.4 * amount), 1.0)
        colour = w.vector("SCALE", colour, gain)
    # Broad patches, lighter and darker about the mean, a little greyer where darker.
    patches = w.math("SUBTRACT", w.noise(position, 0.18, 3.0, 0.6), 0.5)
    colour = w.vector(
        "SCALE", colour, w.math("ADD", w.math("MULTIPLY", patches, 0.5 * amount), 1.0)
    )
    # Joints from the height map: darker mortar in brick, deep packed dirt in paving joints.
    bump = next((n for n in w.nodes if n.type == "BUMP" and n.inputs["Height"].links), None)
    if bump is not None and role in ("brick", "paving"):
        height = bump.inputs["Height"].links[0]
        # A scanned height map is low in the joints; a procedural brick's factor is high there.
        if height.from_node.type == "TEX_BRICK":
            joints = w.ramp(height.from_socket, 0.5, 0.9)
        else:
            joints = w.ramp(height.from_socket, 0.2, 0.45, 1.0, 0.0)
        j_strength = (
            0.88 if photoreal and role == "paving" else (0.72 if photoreal else 0.5)
        ) * amount
        j_tone = (0.28, 0.26, 0.23) if photoreal else (0.50, 0.49, 0.46)
        colour = w.shade(colour, w.math("MULTIPLY", joints, j_strength), j_tone)
    # Grime where surfaces meet: deep soot in corners, reveals, under cornices; gutter dirt along walls/kerbs.
    if photoreal:
        reach = 2.0 if role in ("paving", "asphalt") else 1.35
        crevice = w.math("SUBTRACT", 1.0, w.occlusion(reach))
        crevice_pow = w.ramp(crevice, 0.08, 0.85, 0.0, 1.0)
        colour = w.shade(
            colour,
            w.math(
                "MULTIPLY", crevice_pow, (1.25 if role in ("paving", "asphalt") else 1.15) * amount
            ),
            (0.24, 0.22, 0.19),
        )
    else:
        reach = 0.8 if role == "paving" else 0.3
        crevice = w.math("SUBTRACT", 1.0, w.occlusion(reach))
        colour = w.shade(
            colour,
            w.math("MULTIPLY", crevice, (1.1 if role == "paving" else 0.9) * amount),
            (0.62, 0.6, 0.56),
        )
    if role in ("brick", "plaster", "concrete", "stone", "zinc"):
        # Rain streaks & urban soot: broad + fine vertical runoff trails pouring down below every
        # cornice, balcony, window sill, corbel, and roof eave (upward shelter occlusion)!
        up = w.vector("NORMALIZE", w.vector("ADD", normal, (0.0, 0.0, 1.5)))
        shelter = w.ramp(
            w.occlusion(3.2 if photoreal else 1.5, up),
            0.92 if photoreal else 0.9,
            0.42 if photoreal else 0.55,
        )
        stretched = w.vector("MULTIPLY", position, (7.0, 7.0, 0.35))
        streaks = w.ramp(w.noise(stretched, 1.0, 3.0, 0.55), 0.48, 0.75)
        if photoreal:
            broad_v = w.vector("MULTIPLY", position, (2.1, 2.1, 0.18))
            broad_s = w.ramp(w.noise(broad_v, 1.0, 4.0, 0.60), 0.42, 0.72)
            streaks = w.math(
                "ADD", w.math("MULTIPLY", streaks, 0.55), w.math("MULTIPLY", broad_s, 0.65)
            )
        dirt = w.math(
            "ADD",
            w.math("MULTIPLY", streaks, 0.42 if photoreal else 0.25),
            w.math(
                "MULTIPLY",
                shelter,
                w.math(
                    "ADD",
                    w.math("MULTIPLY", streaks, 0.72 if photoreal else 0.5),
                    0.48 if photoreal else 0.35,
                ),
            ),
        )
        dirt = w.math(
            "MULTIPLY", w.math("MULTIPLY", dirt, vertical), (1.28 if photoreal else 0.9) * amount
        )
        soot_tone = (
            ((0.24, 0.21, 0.18) if role != "zinc" else (0.34, 0.36, 0.32))
            if photoreal
            else ((0.56, 0.53, 0.48) if role != "zinc" else (0.75, 0.78, 0.8))
        )
        colour = w.shade(colour, dirt, soot_tone)
        # Splash zone & rising damp: heavy mottled ground dirt + damp darkening up to 1.45 m in photoreal.
        splash_top = ground + (1.45 if photoreal else 0.6)
        splash = w.ramp(xyz["Z"], ground + 0.05, splash_top, 1.0, 0.0)
        splash = w.math(
            "MULTIPLY",
            splash,
            w.ramp(
                w.noise(position, 4.2 if photoreal else 6.0, 4.0 if photoreal else 3.0),
                0.28,
                0.72,
                0.45 if photoreal else 0.6,
                1.0,
            ),
        )
        colour = w.shade(
            colour,
            w.math(
                "MULTIPLY",
                w.math("MULTIPLY", splash, vertical),
                (1.35 if photoreal else 1.1) * amount,
            ),
            (0.28, 0.26, 0.22) if photoreal else (0.6, 0.58, 0.55),
        )
    if photoreal and role in ("paving", "asphalt", "stone", "concrete"):
        # Horizontal urban street grime, dried puddle stains, tire/foot traffic polish & moss!
        flat_top = w.ramp(nz, 0.55, 0.85, 0.0, 1.0)
        grime_macro = w.ramp(w.noise(position, 0.22, 5.0, 0.62), 0.36, 0.72, 0.0, 1.0)
        grime_fine = w.ramp(w.noise(position, 1.8, 5.0, 0.65), 0.40, 0.76, 0.0, 1.0)
        stain = w.math(
            "MULTIPLY",
            flat_top,
            w.math(
                "ADD", w.math("MULTIPLY", grime_macro, 0.65), w.math("MULTIPLY", grime_fine, 0.45)
            ),
        )
        stain_amt = w.math(
            "MULTIPLY", stain, (0.95 if role in ("paving", "asphalt") else 0.78) * amount
        )
        colour = w.shade(colour, stain_amt, (0.36, 0.34, 0.30))
        # Modulate surface roughness on stained/worn patches so grazing sunlight catches real sheen variation!
        r_in = bsdf.inputs["Roughness"]
        r_base = r_in.links[0].from_socket if r_in.links else None
        if r_base is not None:
            r_worn = w.ramp(grime_macro, 0.0, 1.0, 0.32, 0.92)
            r_mix = w.add("ShaderNodeMix")
            r_mix.data_type = "FLOAT"
            r_mix.clamp_factor = True
            w.feed(r_mix.inputs[0], w.math("MULTIPLY", flat_top, 0.48 * amount))
            w.feed(r_mix.inputs[2], r_base)
            w.feed(r_mix.inputs[3], r_worn)
            w.links.new(r_mix.outputs[0], r_in)
    if role == "tile":
        # Lichen: pale grey-green specks on slopes, mostly those facing north (or the shade).
        nxy = w.add("ShaderNodeSeparateXYZ", (normal,)).outputs
        flat = w.add("ShaderNodeCombineXYZ", (nxy["X"], nxy["Y"], 0.0)).outputs[0]
        facing = w.vector("DOT_PRODUCT", w.vector("NORMALIZE", flat), (north[0], north[1], 0.0))
        where = w.math("MULTIPLY", w.ramp(facing, -0.3, 0.9, 0.2, 1.0), w.ramp(nz, 0.15, 0.35))
        specks = w.math(
            "MULTIPLY",
            w.ramp(w.noise(position, 4.0, 6.0, 0.6), 0.52, 0.66),
            w.ramp(w.noise(position, 70.0, 2.0), 0.42, 0.62),
        )
        # Sparse and muted: a lichen as bright as 0.3 at 0.9 of the amount painted slate in a
        # khaki camouflage, which real slate roofs never show from the street.
        lichen = w.math("MULTIPLY", w.math("MULTIPLY", where, specks), 0.35 * amount)
        colour = w.mix(lichen, colour, (0.12, 0.125, 0.085, 1.0))
    if role == "zinc":
        # Patina: blue-grey zinc carbonate, bright and dull in long patches, rougher where dull,
        # about the zinc's own roughness (weathered zinc's 0.4: 0.3 .. 0.3 + 0.3 * amount).
        patina = w.noise(w.vector("MULTIPLY", position, (2.5, 2.5, 0.6)), 1.0, 3.0, 0.55)
        colour = w.vector(
            "SCALE", colour, w.ramp(patina, 0.3, 0.7, 1 - 0.3 * amount, 1 + 0.3 * amount)
        )
        if not photoreal:
            rough = round(bsdf.inputs["Roughness"].default_value - 0.1, 4)
            w.links.new(
                w.ramp(patina, 0.3, 0.7, rough + 0.3 * amount, rough), bsdf.inputs["Roughness"]
            )
    w.links.new(colour, socket)


def interiors(mat, amount, photoreal=False):
    """Varied rooms behind the glass, one per window object (its Object Info random value): the
    glass a little lighter or darker and a touch warmer or cooler, so the rooms seen through it
    differ, under the glass's own reflection. No curtains or blinds (client request, 2026-11-21).
    When photoreal is enabled, uses physically accurate thin-wall double-glazing with Light-Path
    shadow attenuation, crisp sky-reflecting float-glass clearcoat, and subtle historic glass wave."""
    w = Weathering(mat)
    bsdf = w.nodes.get("Principled BSDF")
    random = w.add("ShaderNodeObjectInfo").outputs["Random"]
    if photoreal:
        # Physically accurate historic double-glazing: deep low-E tint + crisp Fresnel sky/cloud
        # reflections + Light-Path attenuated shadow transmission (~28%) so direct summer sun
        # never blows interior room boxes out into flat bright white stickers!
        spread = 0.22 * min(1.0, 2 * amount)
        room = w.math(
            "ADD",
            w.math("MULTIPLY", w.math("FRACT", w.math("MULTIPLY", random, 13.0)), spread),
            0.76,
        )
        warmth = w.mix(
            w.math("FRACT", w.math("MULTIPLY", random, 7.0)),
            (1.04, 1.0, 0.96, 1),
            (0.95, 1.0, 1.04, 1),
        )
        tone = w.vector("MULTIPLY", (0.32, 0.37, 0.39), warmth)
        w.links.new(w.vector("SCALE", tone, room), bsdf.inputs["Base Color"])
        if "Thin Wall" in bsdf.inputs:
            bsdf.inputs["Thin Wall"].default_value = True
        bsdf.inputs["Transmission Weight"].default_value = 0.84
        bsdf.inputs["Roughness"].default_value = 0.006
        bsdf.inputs["IOR"].default_value = 1.54
        bsdf.inputs["Specular IOR Level"].default_value = 1.0
        bsdf.inputs["Coat Weight"].default_value = 1.0
        bsdf.inputs["Coat IOR"].default_value = 1.60
        bsdf.inputs["Coat Roughness"].default_value = 0.008
        geom = w.add("ShaderNodeNewGeometry")
        pos = geom.outputs["Position"]
        # Combine subtle hand-blown float-glass waviness with gentle per-window angular variation
        # so adjacent panes reflect subtly different slices of clouds, sky, and surroundings!
        wave_a = w.noise(pos, 0.72, detail=1.5, roughness=0.4)
        pane_tilt = w.add("ShaderNodeTexVoronoi", {"Vector": pos, "Scale": 1.35}).outputs["Color"]
        pane_h = w.add("ShaderNodeRGBToBW", (pane_tilt,)).outputs[0]
        comb_h = w.math("ADD", w.math("MULTIPLY", wave_a, 0.75), w.math("MULTIPLY", pane_h, 0.25))
        wave_bump = w.add(
            "ShaderNodeBump",
            {
                "Height": comb_h,
                "Distance": 0.0022,
                "Strength": 0.24,
            },
        )
        w.links.new(wave_bump.outputs["Normal"], bsdf.inputs["Normal"])
        w.links.new(wave_bump.outputs["Normal"], bsdf.inputs["Coat Normal"])
        # Light-Path architectural glass trick: shadow rays pass with ~28% transmission so rooms
        # stay naturally 3-5 EV darker than sunlit exterior masonry while still catching sunbeams!
        out_node = next((n for n in w.nodes if n.type == "OUTPUT_MATERIAL"), None)
        if out_node is not None:
            lp = w.add("ShaderNodeLightPath")
            transp = w.add("ShaderNodeBsdfTransparent")
            transp.inputs["Color"].default_value = (0.28, 0.30, 0.31, 1.0)
            sh_mix = w.add("ShaderNodeMixShader")
            w.links.new(lp.outputs["Is Shadow Ray"], sh_mix.inputs["Fac"])
            w.links.new(bsdf.outputs["BSDF"], sh_mix.inputs[1])
            w.links.new(transp.outputs["BSDF"], sh_mix.inputs[2])
            w.links.new(sh_mix.outputs["Shader"], out_node.inputs["Surface"])
        return

    spread = 0.45 * min(1.0, 2 * amount)
    room = w.math(
        "ADD", w.math("MULTIPLY", w.math("FRACT", w.math("MULTIPLY", random, 13.0)), spread), 0.8
    )
    warmth = w.mix(
        w.math("FRACT", w.math("MULTIPLY", random, 7.0)), (1.04, 1.0, 0.94, 1), (0.95, 1.0, 1.05, 1)
    )
    base_rgb = bsdf.inputs["Base Color"].default_value[:3]
    tone = w.vector("MULTIPLY", base_rgb, warmth)
    w.links.new(w.vector("SCALE", tone, room), bsdf.inputs["Base Color"])


# Glass presets (RenderOptions.glass_preset). A pane is a solid, so light crossing it passes two
# thin-wall faces: `transmittance` is the whole pane's, each face takes its square root. The
# coat stands for the reflections of a unit's inner faces; `shadow` is the share of sunlight a
# face lets through to the rooms (see interiors); `wave` the drawn glass's waviness.
GLASS_PRESETS = {
    "clear_single": dict(
        transmittance=0.88,
        tint=(0.95, 1.0, 0.965),
        coat=0.0,
        tilt_deg=0.6,
        pillow_mm=0.0,
        wave=1.0,
        shadow=0.45,
    ),
    "double_low_e": dict(
        transmittance=0.76,
        tint=(1.0, 1.0, 0.99),
        coat=0.6,
        tilt_deg=0.35,
        pillow_mm=1.5,
        wave=0.0,
        shadow=0.28,
    ),
    "reflective": dict(
        transmittance=0.5,
        tint=(0.86, 0.94, 1.0),
        coat=1.0,
        tilt_deg=0.25,
        pillow_mm=2.0,
        wave=0.0,
        shadow=0.16,
    ),
}


def tag_panes(obj, seed):
    """Give each pane of a glass object its own random value and coordinates across it, as
    point attributes: "tetragon_pane" (0..1) and "tetragon_pane_uv" (-1..1 from its centre to
    its edges, in the plane of its largest face). A pane is a connected piece of the mesh,
    vertices at one position joined (a CAD tessellation repeats an edge's points on each face
    it bounds), so a pane's two faces and its edges share one value. Returns the panes found."""
    import numpy

    mesh = obj.data
    count = len(mesh.vertices)
    if not count or not mesh.polygons:
        return 0
    co = numpy.empty(count * 3)
    mesh.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3) @ numpy.array(obj.matrix_world.to_3x3()).T + numpy.array(
        obj.matrix_world.translation
    )
    starts = numpy.empty(len(mesh.polygons), dtype=numpy.int64)
    totals = numpy.empty(len(mesh.polygons), dtype=numpy.int64)
    mesh.polygons.foreach_get("loop_start", starts)
    mesh.polygons.foreach_get("loop_total", totals)
    corners = numpy.empty(len(mesh.loops), dtype=numpy.int64)
    mesh.loops.foreach_get("vertex_index", corners)
    first = corners[starts]
    owner = numpy.repeat(numpy.arange(len(starts)), totals)
    edges = [numpy.stack([first[owner], corners], axis=1)]
    _, same = numpy.unique(numpy.round(co / 1e-4).astype(numpy.int64), axis=0, return_inverse=True)
    lead = numpy.full(same.max() + 1, count, dtype=numpy.int64)
    numpy.minimum.at(lead, same.ravel(), numpy.arange(count))
    edges.append(numpy.stack([lead[same.ravel()], numpy.arange(count)], axis=1))
    edges = numpy.concatenate(edges)
    label = numpy.arange(count)
    while True:
        low = numpy.minimum(label[edges[:, 0]], label[edges[:, 1]])
        nxt = label.copy()
        numpy.minimum.at(nxt, edges[:, 0], low)
        numpy.minimum.at(nxt, edges[:, 1], low)
        nxt = nxt[nxt]
        if numpy.array_equal(nxt, label):
            break
        label = nxt
    areas = numpy.empty(len(starts))
    normals = numpy.empty(len(starts) * 3)
    mesh.polygons.foreach_get("area", areas)
    mesh.polygons.foreach_get("normal", normals)
    normals = normals.reshape(-1, 3) @ numpy.array(obj.matrix_world.to_3x3()).T
    value = numpy.zeros(count, dtype=numpy.float32)
    across = numpy.zeros((count, 3), dtype=numpy.float32)
    panes = numpy.unique(label)
    pane_of_polygon = label[first]
    for pane in panes:
        members = numpy.nonzero(label == pane)[0]
        faces = numpy.nonzero(pane_of_polygon == pane)[0]
        if len(faces) == 0:
            continue
        n = normals[faces[numpy.argmax(areas[faces])]]
        n = n / (numpy.linalg.norm(n) or 1)
        right = (
            numpy.array([1.0, 0, 0])
            if abs(n[2]) > 0.9
            else numpy.cross([0.0, 0, 1], n) / numpy.linalg.norm(numpy.cross([0.0, 0, 1], n))
        )
        up = numpy.cross(n, right)
        points = co[members]
        s, t = points @ right, points @ up
        half_s = max((s.max() - s.min()) / 2, 1e-3)
        half_t = max((t.max() - t.min()) / 2, 1e-3)
        across[members, 0] = (s - (s.max() + s.min()) / 2) / half_s
        across[members, 1] = (t - (t.max() + t.min()) / 2) / half_t
        centre = numpy.round(points.mean(axis=0), 3)
        key = f"{seed}:{obj.name}:{centre[0]:.3f},{centre[1]:.3f},{centre[2]:.3f}"
        value[members] = zlib.crc32(key.encode()) / 2**32
    for name in ("tetragon_pane", "tetragon_pane_uv"):
        if name in mesh.attributes:
            mesh.attributes.remove(mesh.attributes[name])
    mesh.attributes.new("tetragon_pane", "FLOAT", "POINT").data.foreach_set("value", value)
    mesh.attributes.new("tetragon_pane_uv", "FLOAT_VECTOR", "POINT").data.foreach_set(
        "vector", across.ravel()
    )
    return len(panes)


class GlassNodes(Weathering):
    """Weathering's node arithmetic, its nodes named "Tetragon glass ..."."""

    def add(self, kind, inputs=(), **settings):
        node = super().add(kind, inputs, **settings)
        node.name = "Tetragon glass " + kind.removeprefix("ShaderNode")
        return node


def glass_shader(mat, preset, tilt_deg=None, pillow_mm=None):
    """Photoreal glazing of a GLASS_PRESETS preset on a glass material: thin-wall faces of the
    preset's tint and transmittance, fully transmissive (no diffuse share, which reads as
    paint), a coat for the unit's inner reflections, and each pane (tag_panes) tilted at random
    by up to `tilt_deg` and bowed `pillow_mm` at its centre, so neighbouring panes reflect
    different slices of the street and each pane's reflection bends across it. The rooms seen
    through it vary per window (Object Info), lighter or darker, warmer or cooler; shadow rays
    pass the preset's share of sunlight to them (interiors). No curtains or blinds."""
    spec = GLASS_PRESETS[preset]
    tilt = math.radians(spec["tilt_deg"] if tilt_deg is None else tilt_deg)
    pillow = (spec["pillow_mm"] if pillow_mm is None else pillow_mm) / 1000
    g = GlassNodes(mat)
    bsdf = g.nodes.get("Principled BSDF")
    random = g.add("ShaderNodeObjectInfo").outputs["Random"]
    room = g.math(
        "ADD", g.math("MULTIPLY", g.math("FRACT", g.math("MULTIPLY", random, 13.0)), 0.2), 0.86
    )
    warmth = g.mix(
        g.math("FRACT", g.math("MULTIPLY", random, 7.0)), (1.03, 1.0, 0.96, 1), (0.96, 1.0, 1.03, 1)
    )
    face = math.sqrt(spec["transmittance"])
    tone = g.vector("MULTIPLY", tuple(face * c for c in spec["tint"]), warmth)
    g.links.new(
        g.vector("MINIMUM", g.vector("SCALE", tone, room), (1.0, 1.0, 1.0)),
        bsdf.inputs["Base Color"],
    )
    bsdf.inputs["Thin Wall"].default_value = True
    bsdf.inputs["Transmission Weight"].default_value = 1.0
    bsdf.inputs["Metallic"].default_value = 0.0
    bsdf.inputs["Roughness"].default_value = 0.004
    bsdf.inputs["IOR"].default_value = 1.52
    bsdf.inputs["Specular IOR Level"].default_value = 0.5
    bsdf.inputs["Coat Weight"].default_value = spec["coat"]
    bsdf.inputs["Coat IOR"].default_value = 1.52
    bsdf.inputs["Coat Roughness"].default_value = 0.003
    normal = g.add("ShaderNodeNewGeometry").outputs["Normal"]
    if tilt:
        pane = g.add(
            "ShaderNodeAttribute", attribute_type="GEOMETRY", attribute_name="tetragon_pane"
        )
        dice = g.add(
            "ShaderNodeTexWhiteNoise", {"W": pane.outputs["Factor"]}, noise_dimensions="1D"
        )
        # Three angles in [-tilt, tilt]: the pane's normal leans up to about `tilt` any way.
        angles = g.vector(
            "SCALE", g.vector("SUBTRACT", dice.outputs["Color"], (0.5, 0.5, 0.5)), 2 * tilt
        )
        normal = g.add(
            "ShaderNodeVectorRotate",
            {"Vector": normal, "Rotation": angles},
            rotation_type="EULER_XYZ",
        ).outputs["Vector"]
    if pillow:
        across = g.add(
            "ShaderNodeAttribute", attribute_type="GEOMETRY", attribute_name="tetragon_pane_uv"
        ).outputs["Vector"]
        uv = g.add("ShaderNodeSeparateXYZ", (across,)).outputs
        # A paraboloid over the pane: 0 at its edges, 1 at its centre.
        bow = g.math(
            "MULTIPLY",
            g.math("SUBTRACT", 1.0, g.math("MULTIPLY", uv["X"], uv["X"])),
            g.math("SUBTRACT", 1.0, g.math("MULTIPLY", uv["Y"], uv["Y"])),
        )
        normal = g.add(
            "ShaderNodeBump", {"Strength": 1.0, "Distance": pillow, "Height": bow, "Normal": normal}
        ).outputs["Normal"]
    if spec["wave"]:
        position = g.add("ShaderNodeNewGeometry").outputs["Position"]
        normal = g.add(
            "ShaderNodeBump",
            {
                "Strength": 0.24 * spec["wave"],
                "Distance": 0.0022,
                "Height": g.noise(position, 0.72, detail=1.5, roughness=0.4),
                "Normal": normal,
            },
        ).outputs["Normal"]
    g.links.new(normal, bsdf.inputs["Normal"])
    g.links.new(normal, bsdf.inputs["Coat Normal"])
    out = next(n for n in g.nodes if n.type == "OUTPUT_MATERIAL")
    light_path = g.add("ShaderNodeLightPath")
    through = g.add("ShaderNodeBsdfTransparent")
    through.inputs["Color"].default_value = (spec["shadow"],) * 3 + (1.0,)
    mix = g.add("ShaderNodeMixShader")
    g.links.new(light_path.outputs["Is Shadow Ray"], mix.inputs["Fac"])
    g.links.new(bsdf.outputs["BSDF"], mix.inputs[1])
    g.links.new(through.outputs["BSDF"], mix.inputs[2])
    g.links.new(mix.outputs["Shader"], out.inputs["Surface"])
    mat["TetragonGlassPreset"] = preset


def overcast_sky(nodes, links, strength=1.0):
    """The CIE standard overcast sky (Moon and Spencer) as the world: radiance
    Lz (1 + 2 sin g) / 3 at elevation g, so the zenith is three times the horizon, a faintly
    cool white, and the ground below the horizon a tenth of the zenith. No sun."""
    coordinates = nodes.new("ShaderNodeTexCoord")
    direction = nodes.new("ShaderNodeVectorMath")
    direction.operation = "NORMALIZE"
    links.new(coordinates.outputs["Generated"], direction.inputs[0])
    z = nodes.new("ShaderNodeSeparateXYZ")
    links.new(direction.outputs["Vector"], z.inputs[0])
    up = nodes.new("ShaderNodeMath")
    up.operation = "MAXIMUM"
    up.inputs[1].default_value = 0.0
    links.new(z.outputs["Z"], up.inputs[0])
    gradient = nodes.new("ShaderNodeMapRange")  # (1 + 2 z) / 3 for z in 0..1
    gradient.inputs["From Min"].default_value = 0.0
    gradient.inputs["From Max"].default_value = 1.0
    gradient.inputs["To Min"].default_value = 1 / 3
    gradient.inputs["To Max"].default_value = 1.0
    links.new(up.outputs[0], gradient.inputs["Value"])
    above = nodes.new("ShaderNodeMath")
    above.operation = "GREATER_THAN"
    above.inputs[1].default_value = 0.0
    links.new(z.outputs["Z"], above.inputs[0])
    radiance = nodes.new("ShaderNodeMix")
    radiance.data_type = "FLOAT"
    radiance.inputs[2].default_value = 0.1
    links.new(above.outputs[0], radiance.inputs[0])
    links.new(gradient.outputs["Result"], radiance.inputs[3])
    background = nodes.get("Background")
    background.inputs["Color"].default_value = (0.93, 0.96, 1.0, 1.0)
    scale = nodes.new("ShaderNodeMath")
    scale.operation = "MULTIPLY"
    scale.inputs[1].default_value = strength
    links.new(radiance.outputs[0], scale.inputs[0])
    links.new(scale.outputs[0], background.inputs["Strength"])


def hdri_sun(image):
    """The sun in an equirectangular HDRI: the direction towards it in the image's own frame
    (Cycles: column u at the angle 2 pi (0.5 - u) from +X, rows from the nadir up), the luminance
    above which its disc and corona are clamped out (the 99th percentile 3-6 degrees from it, or
    the brightest clouds further out if higher), and the irradiance the clamp takes out, in
    scene-linear RGB, for a sun lamp to carry instead."""
    import numpy

    width, height = image.size
    pixels = numpy.empty(width * height * 4, numpy.float32)
    image.pixels.foreach_get(pixels)
    rgb = pixels.reshape(height, width, 4)[..., :3].astype(numpy.float64)
    luminance = rgb @ numpy.array([0.2126, 0.7152, 0.0722])
    row, col = numpy.unravel_index(numpy.argmax(luminance), luminance.shape)
    elevation = (row + 0.5) / height * math.pi - math.pi / 2
    azimuth = (0.5 - (col + 0.5) / width) * 2 * math.pi
    latitude = ((numpy.arange(height) + 0.5) / height * math.pi - math.pi / 2)[:, None]
    longitude = ((0.5 - (numpy.arange(width) + 0.5) / width) * 2 * math.pi)[None, :]
    cosine = numpy.sin(latitude) * math.sin(elevation) + numpy.cos(latitude) * math.cos(
        elevation
    ) * numpy.cos(longitude - azimuth)
    distance = numpy.degrees(numpy.arccos(numpy.clip(cosine, -1, 1)))
    ring = luminance[(distance >= 3) & (distance < 6)]
    outer = luminance[distance >= 8]
    p_ring = float(numpy.percentile(ring, 99)) if ring.size else 0.0
    p_outer = float(numpy.percentile(outer, 99.99)) if outer.size else float(luminance.max())
    threshold = max(p_ring, p_outer)
    keep = numpy.minimum(1, threshold / numpy.maximum(luminance, 1e-12))
    solid_angle = (2 * math.pi / width) * (math.pi / height) * numpy.cos(latitude)
    irradiance = (rgb * ((1 - keep) * solid_angle)[..., None]).sum(axis=(0, 1))
    # What the clamped sky alone casts on level ground: the measure clear_sky_sun scales to.
    above = numpy.maximum(numpy.sin(latitude), 0)
    sky_horizontal = (rgb * (keep * solid_angle * above)[..., None]).sum(axis=(0, 1))
    return dict(
        direction=Vector(
            (
                math.cos(elevation) * math.cos(azimuth),
                math.cos(elevation) * math.sin(azimuth),
                math.sin(elevation),
            )
        ),
        threshold=float(threshold),
        irradiance=[float(v) for v in irradiance],
        sky_horizontal=[float(v) for v in sky_horizontal],
    )


def luminance_of(rgb):
    """The luminance of a scene-linear (Rec. 709) RGB triple."""
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def clear_sky_sun(elevation_deg, sky_horizontal):
    """The direct sun a clear sky gives at this elevation, in the units of an HDRI whose sky
    alone casts `sky_horizontal` (scene-linear RGB) on level ground: the beam over the diffuse
    sky light of a clear day (Meinel's beam transmittance through Kasten and Young's air mass,
    Liu and Jordan's diffuse share) times that sky light, reddened as the air mass grows. For an
    HDRI whose own sun is hidden, in haze or cloud near the horizon, which hdri_sun can't find."""
    elevation = max(elevation_deg, 0.5)
    air_mass = 1 / (math.sin(math.radians(elevation)) + 0.50572 * (elevation + 6.07995) ** -1.6364)
    beam = 0.7 ** (air_mass**0.678)  # of the 1361 W/m2 at the top of the atmosphere
    # Liu and Jordan's clear-sky diffuse light, 1.6 times over for a city's haze.
    diffuse = max(1.6 * (0.271 - 0.294 * beam) * math.sin(math.radians(elevation)), 0.01)
    ratio = beam / diffuse
    # Red, green and blue thin out at about 0.09, 0.13 and 0.24 of their light per air mass.
    tint = [math.exp(-k * air_mass) for k in (0.09, 0.13, 0.24)]
    return [ratio * luminance_of(sky_horizontal) * t / luminance_of(tint) for t in tint]


def clamp_sky(nodes, links, colour, threshold):
    """The sky's colour with every pixel brighter than `threshold` scaled down to it."""
    luminance = nodes.new("ShaderNodeRGBToBW")
    links.new(colour, luminance.inputs[0])
    ratio = nodes.new("ShaderNodeMath")
    ratio.operation = "DIVIDE"
    ratio.inputs[0].default_value = threshold
    links.new(luminance.outputs[0], ratio.inputs[1])
    keep = nodes.new("ShaderNodeMath")
    keep.operation = "MINIMUM"
    keep.inputs[1].default_value = 1
    links.new(ratio.outputs[0], keep.inputs[0])
    scale = nodes.new("ShaderNodeVectorMath")
    scale.operation = "SCALE"
    links.new(colour, scale.inputs[0])
    links.new(keep.outputs[0], scale.inputs["Scale"])
    return scale.outputs["Vector"]


def sun_lamp(collection, direction, irradiance, angle_deg=0.53):
    """A sun lamp shining from `direction` (towards the sun) with this scene-linear RGB
    irradiance and the sun's apparent diameter, so its shadows are crisp."""
    peak = max(max(irradiance), 1e-6)
    data = bpy.data.lights.new("Summer sun - illustrative", "SUN")
    data.energy = peak
    data.color = [v / peak for v in irradiance]
    data.angle = math.radians(angle_deg)
    obj = bpy.data.objects.new("Summer sun - illustrative", data)
    obj.rotation_euler = Vector(direction).to_track_quat("Z", "Y").to_euler()
    collection.objects.link(obj)
    return obj


def street_reflections(world, directory, assets, options):
    """Glossy and mirror rays (glass, metal) see the pack's reflection HDRI, e.g. a street, at
    the environment's strength; camera, diffuse and shadow rays keep the world as it was (the
    sky and its light). The HDRI turns by reflection_rotation_deg."""
    name = (assets or {}).get("reflection_environment")
    if not name:
        raise ValueError("street_reflections: the asset pack has no reflection_environment")
    nodes, links = world.node_tree.nodes, world.node_tree.links
    street = nodes.new("ShaderNodeTexEnvironment")
    street.image = bpy.data.images.load(str(directory / "assets" / name))
    street.image.pack()
    street.image.filepath = "//assets/" + name
    coordinates = nodes.new("ShaderNodeTexCoord")
    mapping = nodes.new("ShaderNodeMapping")
    mapping.inputs["Rotation"].default_value[2] = math.radians(
        options.get("reflection_rotation_deg", 0)
    )
    links.new(coordinates.outputs["Generated"], mapping.inputs["Vector"])
    links.new(mapping.outputs["Vector"], street.inputs["Vector"])
    seen = nodes.new("ShaderNodeBackground")
    seen.name = "Reflected street"
    seen.inputs["Strength"].default_value = options.get("environment_strength", 1)
    links.new(street.outputs["Color"], seen.inputs["Color"])
    path = nodes.new("ShaderNodeLightPath")
    glossy = nodes.new("ShaderNodeMath")
    glossy.operation = "MAXIMUM"
    links.new(path.outputs["Is Glossy Ray"], glossy.inputs[0])
    links.new(path.outputs["Is Singular Ray"], glossy.inputs[1])
    mix = nodes.new("ShaderNodeMixShader")
    mix.name = "Street reflections"
    links.new(glossy.outputs["Value"], mix.inputs["Fac"])
    links.new(nodes.get("Background").outputs["Background"], mix.inputs[1])
    links.new(seen.outputs["Background"], mix.inputs[2])
    links.new(mix.outputs["Shader"], nodes.get("World Output").inputs["Surface"])
    world["TetragonReflectionHDRI"] = name


def haze_airlight_rgb(sun_elevation_deg, sky_kind="auto"):
    """Sky-matched linear horizon airlight RGB for Koschmieder aerial haze:
    overcast returns neutral cool grey, golden hour (0 <= sun_el < 10) warm amber-gold,
    daylight (sun_el >= 10 or unset) clean cool sky blue, and twilight (sun_el < 0) deep
    twilight blue scaled to Blender's physical twilight horizon radiance. `sky_kind="physical"`
    scales daylight/golden-hour radiance to match Blender's MULTIPLE_SCATTERING sky."""
    if sky_kind == "overcast":
        return (0.34, 0.36, 0.38)
    physical = sky_kind == "physical"
    if sun_elevation_deg is None or sun_elevation_deg >= 10.0:
        return (2.35, 3.45, 4.65) if physical else (0.62, 0.82, 1.08)
    el = float(sun_elevation_deg)
    if el < 0.0:
        scale = max(0.015, 2.0 ** (0.65 * el))
        return (round(0.10 * scale, 5), round(0.22 * scale, 5), round(0.52 * scale, 5))
    t = el / 10.0
    if physical:
        return (
            round(0.95 + t * (2.10 - 0.95), 5),
            round(0.62 + t * (1.85 - 0.62), 5),
            round(0.38 + t * (1.45 - 0.38), 5),
        )
    return (
        round(0.92 + t * (0.84 - 0.92), 5),
        round(0.58 + t * (0.74 - 0.58), 5),
        round(0.30 + t * (0.60 - 0.30), 5),
    )


def photo_finish(
    scene,
    vignette,
    bloom,
    saturation=1,
    distortion=0,
    dispersion=0,
    aerial_haze=0,
    film_grain=0,
    photoreal=False,
    visibility_km=None,
    airlight_rgb=None,
):
    """Compositor: physical aerial perspective haze (Koschmieder Depth pass when visibility_km
    is set, or legacy Cycles Mist pass), colour saturation, optical highlight bloom, lens
    distortion & chromatic aberration, radial vignetting, and subtle full-frame camera sensor
    micro-grain."""
    tree = bpy.data.node_groups.new("Tetragon photographic finish", "CompositorNodeTree")
    tree.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    nodes, links = tree.nodes, tree.links
    rl = nodes.new("CompositorNodeRLayers")
    image = rl.outputs["Image"]
    if visibility_km is not None and "Depth" in rl.outputs:
        # Koschmieder aerial perspective: T = exp(-3.912 * Z / (visibility_km * 1000.0)),
        # gated to geometry only (Cycles writes 1e10 to Depth on background/sky rays).
        beta = 3.912 / (float(visibility_km) * 1000.0)
        is_geo = nodes.new("ShaderNodeMath")
        is_geo.operation = "LESS_THAN"
        is_geo.inputs[1].default_value = 1e8
        links.new(rl.outputs["Depth"], is_geo.inputs[0])
        neg_tau = nodes.new("ShaderNodeMath")
        neg_tau.operation = "MULTIPLY"
        neg_tau.inputs[1].default_value = -beta
        links.new(rl.outputs["Depth"], neg_tau.inputs[0])
        trans = nodes.new("ShaderNodeMath")
        trans.operation = "EXPONENT"
        links.new(neg_tau.outputs[0], trans.inputs[0])
        veil = nodes.new("ShaderNodeMath")
        veil.operation = "SUBTRACT"
        veil.use_clamp = True
        veil.inputs[0].default_value = 1.0
        links.new(trans.outputs[0], veil.inputs[1])
        haze_fac = nodes.new("ShaderNodeMath")
        haze_fac.operation = "MULTIPLY"
        links.new(veil.outputs[0], haze_fac.inputs[0])
        links.new(is_geo.outputs[0], haze_fac.inputs[1])
        haze_mix = nodes.new("ShaderNodeMix")
        haze_mix.data_type = "RGBA"
        haze_mix.clamp_factor = True
        links.new(haze_fac.outputs[0], haze_mix.inputs[0])
        links.new(image, haze_mix.inputs[6])
        rgb = airlight_rgb if airlight_rgb is not None else (0.56, 0.74, 0.96)
        haze_mix.inputs[7].default_value = (rgb[0], rgb[1], rgb[2], 1.0)
        image = haze_mix.outputs[2]
    elif aerial_haze and "Mist" in rl.outputs:
        haze_amt = nodes.new("ShaderNodeMath")
        haze_amt.operation = "MULTIPLY"
        haze_amt.inputs[1].default_value = aerial_haze
        links.new(rl.outputs["Mist"], haze_amt.inputs[0])
        haze_mix = nodes.new("ShaderNodeMix")
        haze_mix.data_type = "RGBA"
        haze_mix.clamp_factor = True
        links.new(haze_amt.outputs[0], haze_mix.inputs[0])
        links.new(image, haze_mix.inputs[6])
        haze_mix.inputs[7].default_value = (0.64, 0.74, 0.88, 1.0)
        image = haze_mix.outputs[2]
    if saturation != 1:
        # HSV saturation: greys and whites have none, so they stay neutral.
        vivid = nodes.new("CompositorNodeHueSat")
        vivid.inputs["Saturation"].default_value = saturation
        links.new(image, vivid.inputs["Image"])
        image = vivid.outputs["Image"]
    if bloom:
        glare = nodes.new("CompositorNodeGlare")
        glare.inputs["Type"].default_value = "Bloom"
        glare.inputs["Quality"].default_value = "High"
        glare.inputs["Threshold"].default_value = 1.55 if photoreal else 1.0
        glare.inputs["Strength"].default_value = bloom
        links.new(image, glare.inputs["Image"])
        image = glare.outputs["Image"]
    if distortion or dispersion:
        lens = nodes.new("CompositorNodeLensdist")
        lens.inputs["Distortion"].default_value = distortion
        lens.inputs["Dispersion"].default_value = dispersion
        lens.inputs["Fit"].default_value = True
        links.new(image, lens.inputs["Image"])
        image = lens.outputs["Image"]
    if vignette:
        # Uniform coordinates run -1..1 across the width, 0 at the centre.
        coordinates = nodes.new("CompositorNodeImageCoordinates")
        links.new(image, coordinates.inputs["Image"])
        radius = nodes.new("ShaderNodeVectorMath")
        radius.operation = "LENGTH"
        links.new(coordinates.outputs["Uniform"], radius.inputs[0])
        falloff = nodes.new("ShaderNodeMapRange")
        falloff.interpolation_type = "SMOOTHERSTEP"
        falloff.inputs["From Min"].default_value = 0.45
        falloff.inputs["From Max"].default_value = 1.2
        falloff.inputs["To Min"].default_value = 1
        falloff.inputs["To Max"].default_value = 1 - vignette
        links.new(radius.outputs["Value"], falloff.inputs["Value"])
        darken = nodes.new("ShaderNodeMix")
        darken.data_type = "RGBA"
        darken.blend_type = "MULTIPLY"
        darken.inputs["Factor"].default_value = 1
        links.new(image, darken.inputs[6])
        links.new(falloff.outputs["Result"], darken.inputs[7])
        image = darken.outputs[2]
    if film_grain:
        # Subtle full-frame ISO 100-200 luminance micro-grain counters OIDN plastic smoothness.
        coords = nodes.new("CompositorNodeImageCoordinates")
        links.new(image, coords.inputs["Image"])
        grain_n = nodes.new("ShaderNodeTexNoise")
        grain_n.inputs["Scale"].default_value = 850.0
        grain_n.inputs["Detail"].default_value = 1.0
        links.new(coords.outputs["Normalized"], grain_n.inputs["Vector"])
        g_map = nodes.new("ShaderNodeMapRange")
        g_map.inputs["To Min"].default_value = 1.0 - film_grain
        g_map.inputs["To Max"].default_value = 1.0 + film_grain
        links.new(grain_n.outputs["Fac"], g_map.inputs["Value"])
        g_mul = nodes.new("ShaderNodeMix")
        g_mul.data_type = "RGBA"
        g_mul.blend_type = "MULTIPLY"
        g_mul.inputs["Factor"].default_value = 1.0
        links.new(image, g_mul.inputs[6])
        links.new(g_map.outputs["Result"], g_mul.inputs[7])
        image = g_mul.outputs[2]
    links.new(image, nodes.new("NodeGroupOutput").inputs[0])
    scene.compositing_node_group = tree


# Object pass indices for the look gates' mask (RenderOptions.gates): the sky is 0, the CAD
# model 1, the illustrative context 2 (neighbours, streets, trees, people, traffic, rooms),
# and each glass object of the model GATE_GLASS + its number, so windows can be told apart.
GATE_SUBJECT, GATE_CONTEXT, GATE_GLASS = 1, 2, 100


def gate_mask_output(scene, directory, cad, context):
    """Write the object index pass beside the render as mask.exr, from the compositor (a
    pass-through one when the render has no finish), for image_metrics: the pass indices of
    GATE_SUBJECT and the rest. Set up after the scene is saved, so its .blend has none of it;
    returns a function that takes it all down again after the render."""
    tagged, windows = [], 0
    for obj in cad.all_objects:
        mat = obj.active_material
        if mat is not None and mat.get("TetragonRole") == "glass":
            obj.pass_index = GATE_GLASS + windows % 32000
            windows += 1
        else:
            obj.pass_index = GATE_SUBJECT
        tagged.append(obj)
    for obj in context.all_objects:
        obj.pass_index = GATE_CONTEXT
        tagged.append(obj)
    layer = scene.view_layers[0]
    had_pass = layer.use_pass_object_index
    layer.use_pass_object_index = True
    tree = scene.compositing_node_group
    created = tree is None
    if created:
        tree = bpy.data.node_groups.new("Tetragon look-gate mask", "CompositorNodeTree")
        tree.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
        layers = tree.nodes.new("CompositorNodeRLayers")
        tree.links.new(layers.outputs["Image"], tree.nodes.new("NodeGroupOutput").inputs[0])
        scene.compositing_node_group = tree
    layers = next(n for n in tree.nodes if n.bl_idname == "CompositorNodeRLayers")
    added = []
    output = tree.nodes.new("CompositorNodeOutputFile")
    added.append(output)
    output.name = "Tetragon look-gate mask"
    output.directory = str(directory) + "/"
    output.file_name = "mask"
    output.save_as_render = False
    output.format.media_type = "MULTI_LAYER_IMAGE"
    output.format.file_format = "OPEN_EXR_MULTILAYER"
    output.format.exr_codec = "ZIP"
    output.file_output_items.new("FLOAT", "IndexOB")
    source = layers.outputs["Object Index"]
    lens = next((n for n in tree.nodes if n.bl_idname == "CompositorNodeLensdist"), None)
    if lens is not None:  # the image's lens distortion, so the mask lies on the image
        bend = tree.nodes.new("CompositorNodeLensdist")
        added.append(bend)
        for socket in lens.inputs:
            if socket.name not in ("Image", "Dispersion") and hasattr(socket, "default_value"):
                bend.inputs[socket.name].default_value = socket.default_value
        tree.links.new(source, bend.inputs["Image"])
        source = bend.outputs["Image"]
    tree.links.new(source, output.inputs["IndexOB"])

    def take_down():
        for obj in tagged:
            obj.pass_index = 0
        layer.use_pass_object_index = had_pass
        if created:
            scene.compositing_node_group = None
            bpy.data.node_groups.remove(tree)
        else:
            for node in added:
                tree.nodes.remove(node)

    return take_down


def metered_luma(rgb, index, weights):
    """The weighted median Y' of an 8-bit sRGB image (rgb as 0..1 floats) for exposure
    metering: each of sky, model (with its glass) and context weighs `weights[class]` in all,
    however much of the frame it fills; classes not in the frame give their weight up to those
    that are. Without an index, the plain median."""
    import numpy

    luma = (numpy.asarray(rgb, dtype=numpy.float64)[..., :3] @ [0.2126, 0.7152, 0.0722]).ravel()
    if index is None:
        return float(numpy.median(luma))
    index = numpy.rint(numpy.asarray(index)).astype(numpy.int64).ravel()
    classes = {
        "sky": index == 0,
        "subject": (index == GATE_SUBJECT) | (index >= GATE_GLASS),
        "context": index == GATE_CONTEXT,
    }
    weight = numpy.zeros(luma.shape)
    for name, members in classes.items():
        count = members.sum()
        if count and weights.get(name, 0) > 0:
            weight[members] = weights[name] / count
    if not weight.any():
        return float(numpy.median(luma))
    order = numpy.argsort(luma)
    cumulative = numpy.cumsum(weight[order])
    return float(luma[order][numpy.searchsorted(cumulative, cumulative[-1] / 2)])


AUTO_CONTRAST_START = "medium_high_contrast"  # agx_look "auto" before its probe chooses


def agx_look_name(look):
    """Blender's name for an AgX look ("auto" starts as AUTO_CONTRAST_START)."""
    look = AUTO_CONTRAST_START if look == "auto" else look
    return "AgX - " + look.replace("_", " ").title()


def chosen_contrast(trials, target_range, clip_ceiling):
    """agx_look "auto"'s choice among probe trials ({"look", "range", "clip_high", ...}, least
    contrast first): the first that reaches `target_range` without clipping past
    `clip_ceiling`; else the widest range of those that don't clip; else the first."""
    clean = [t for t in trials if clip_ceiling is None or t["clip_high"] <= clip_ceiling]
    reaching = [t for t in clean if t["range"] >= target_range]
    if reaching:
        return reaching[0]
    if clean:
        return max(clean, key=lambda t: t["range"])
    return trials[0]


def meter_exposure(scene, directory, cad, context, meter, base_ev, iterations=10):
    """Exposure metered on a probe render in this run (photoreal render packs, step 3): the
    scene rendered small (at most 480 pixels wide, 16 samples) through its own compositor
    finish, with the look-gate mask (gate_mask_output), then saved again and again with
    the scene's view transform, look and white balance at trial exposures, bisecting over
    the whole -8..8 EV (a sun below the horizon needs about +6) towards the EV whose
    metered_luma, weighted by meter["weights"], reads meter["target"]. Sets the scene's
    exposure and returns the record for the report. Cycles keeps its scene data (use_persistent_data) for the final render."""
    import OpenImageIO as oiio

    render = scene.render
    kept = (
        render.resolution_x,
        render.resolution_y,
        render.resolution_percentage,
        scene.cycles.samples,
    )
    width = min(480, render.resolution_x)
    height = max(1, round(render.resolution_y * width / render.resolution_x))
    render.resolution_x, render.resolution_y = width, height
    render.resolution_percentage = 100
    scene.cycles.samples = 16
    render.use_persistent_data = True
    probe = Path(directory) / "probe"
    probe.mkdir(exist_ok=True)
    take_down = gate_mask_output(scene, probe, cad, context)
    try:
        started = time.monotonic()
        bpy.ops.render.render(write_still=False)
        rendered = time.monotonic() - started
        masks = sorted(probe.glob("mask*.exr"))
        index = oiio.ImageBuf(str(masks[0])).get_pixels(oiio.FLOAT)[..., 0] if masks else None
        result = bpy.data.images["Render Result"]
        trial = probe / "trial.png"
        image_settings = render.image_settings
        image_settings.file_format = "PNG"

        def reads(ev):
            scene.view_settings.exposure = ev
            result.save_render(str(trial), scene=scene)
            rgb = oiio.ImageBuf(str(trial)).get_pixels(oiio.FLOAT)
            return metered_luma(rgb, index, meter["weights"])

        target = meter["target"]

        def solve():
            low, high = -8.0, 8.0
            if reads(low) >= target:
                return low, "dark"
            if reads(high) <= target:
                return high, "bright"
            for _ in range(iterations):
                middle = (low + high) / 2
                low, high = (middle, high) if reads(middle) < target else (low, middle)
            return (low + high) / 2, None

        contrast = None
        wanted = meter.get("contrast")
        if wanted:
            # agx_look "auto": each look metered to the target in turn, its probe measured.
            trials = []
            for name in wanted["looks"]:
                scene.view_settings.look = agx_look_name(name)
                look_ev, look_clamped = solve()
                look_metered = reads(look_ev)
                frame = image_metrics(oiio.ImageBuf(str(trial)).get_pixels(oiio.FLOAT))["frame"]
                trials.append({"look": name, "ev": round(look_ev, 3), "range": frame["range"],
                               "clip_high": frame["clip_high"], "clamped": look_clamped,
                               "_metered": look_metered})  # fmt: skip
            chosen = chosen_contrast(trials, wanted["range"], wanted["clip_high"])
            scene.view_settings.look = agx_look_name(chosen["look"])
            ev, clamped, metered = chosen["ev"], chosen["clamped"], chosen["_metered"]
            scene.view_settings.exposure = ev
            clean_trials = [{k: v for k, v in t.items() if k != "_metered"} for t in trials]
            contrast = {"look": chosen["look"], "target_range": wanted["range"],
                        "clip_high": wanted["clip_high"], "trials": clean_trials}  # fmt: skip
        else:
            ev, clamped = solve()
            metered = reads(ev)
    finally:
        take_down()
        render.resolution_x, render.resolution_y, render.resolution_percentage = kept[:3]
        scene.cycles.samples = kept[3]
        for leftover in probe.iterdir():
            leftover.unlink()
        probe.rmdir()
    return {
        "mode": "auto",
        "ev": round(ev, 3),
        "base_ev": base_ev,
        "target": target,
        "metered": round(metered, 4),
        "profile": meter.get("profile"),
        "weights": meter["weights"],
        "clamped": clamped,
        "probe": {"width": width, "height": height, "samples": 16, "render_s": round(rendered, 2)},
        "mask": index is not None,
        **({"contrast": contrast} if contrast else {}),
    }


def image_metrics(rgb, index=None):
    """Look-gate metrics of an 8-bit sRGB image, `rgb` (height, width, 3) as 0..1 floats in
    top-down rows: Rec. 709 luma (Y') mean and percentiles, clipped highlights (any channel at
    0.995 or more) and crushed shadows (Y' 0.02 or less), mean HSV saturation, Hasler and
    Suesstrunk's colourfulness M (on a 0-255 scale) and the pale share (brightest channel over
    0.75 at saturation under 0.12). With `index` (the object index pass, see GATE_SUBJECT),
    also the same tone statistics over all but the sky (ground), the shares of sky, model and
    glass, the model's own luma and clipping, and the glass:
    each window's mean Y' (windows of 24 pixels or more), the median window over the median of
    the model's other surfaces (ratio), the spread of window means left over a plane across
    the frame, in x and y (spread), and the share of windows whose own pixels vary by a standard
    deviation of 0.04 or more (structure). A window's pixels are those whose four neighbours
    are of the same window, clear of its frame's antialiased edge. Shares are fractions."""
    import numpy

    rgb = numpy.asarray(rgb, dtype=numpy.float64)[..., :3]
    luma = rgb @ numpy.array([0.2126, 0.7152, 0.0722])
    high, low = rgb.max(axis=-1), rgb.min(axis=-1)
    saturation = numpy.where(high > 0, (high - low) / numpy.maximum(high, 1e-9), 0.0)

    def r(value):
        return round(float(value), 4)

    def tones(chosen):
        """The tone statistics of the pixels `chosen` (a boolean mask, or all)."""
        c_rgb, c_luma, c_high = rgb[chosen], luma[chosen], high[chosen]
        c_sat = saturation[chosen]
        p5, p50, p95 = numpy.percentile(c_luma, (5, 50, 95))
        rg = 255 * (c_rgb[..., 0] - c_rgb[..., 1])
        yb = 255 * (0.5 * (c_rgb[..., 0] + c_rgb[..., 1]) - c_rgb[..., 2])
        colourfulness = math.hypot(rg.std(), yb.std()) + 0.3 * math.hypot(rg.mean(), yb.mean())
        return {
            "mean_luma": r(c_luma.mean()),
            "p5": r(p5),
            "p50": r(p50),
            "p95": r(p95),
            "range": r(p95 - p5),
            "clip_high": r((c_high >= 0.995).mean()),
            "clip_low": r((c_luma <= 0.02).mean()),
            "mean_saturation": r(c_sat.mean()),
            "colourfulness": round(float(colourfulness), 2),
            "pale": r(((c_high > 0.75) & (c_sat < 0.12)).mean()),
        }

    out = {"frame": tones(numpy.ones(luma.shape, dtype=bool))}
    if index is None:
        return out
    index = numpy.rint(numpy.asarray(index)).astype(numpy.int64)
    # The frame less its sky: what a view looking down shows, as the obliques the aerial
    # gates are calibrated on (look_gates.SOURCES).
    if (index != 0).sum() >= 100:
        out["ground"] = tones(index != 0)
    glass = index >= GATE_GLASS
    subject = glass | (index == GATE_SUBJECT)
    wall = index == GATE_SUBJECT
    out["shares"] = {
        "sky": r((index == 0).mean()),
        "subject": r(subject.mean()),
        "glass": r(glass.mean()),
    }
    if subject.any():
        out["subject"] = {
            "mean_luma": r(luma[subject].mean()),
            "clip_high": r((high[subject] >= 0.995).mean()),
        }
    inner = glass.copy()
    for axis in (0, 1):
        for shift in (1, -1):
            inner &= numpy.roll(index, shift, axis=axis) == index
    inner[[0, -1], :] = False
    inner[:, [0, -1]] = False
    if inner.any() and wall.sum() >= 100:
        ids, inverse = numpy.unique(index[inner], return_inverse=True)
        count = numpy.bincount(inverse)
        total = numpy.bincount(inverse, luma[inner])
        squares = numpy.bincount(inverse, luma[inner] ** 2)
        rows, columns = numpy.nonzero(inner)
        across = numpy.bincount(inverse, columns) / count / inner.shape[1]
        down = numpy.bincount(inverse, rows) / count / inner.shape[0]
        keep = count >= 24
        means = total[keep] / count[keep]
        stds = numpy.sqrt(numpy.maximum(squares[keep] / count[keep] - means**2, 0))
        glass_out = {"windows": int(keep.sum())}
        if keep.any():
            glass_out["ratio"] = r(numpy.median(means) / max(numpy.median(luma[wall]), 1e-6))
            glass_out["structure"] = r((stds >= 0.04).mean())
            glass_out["mean_luma"] = r(means.mean())
        if keep.sum() >= 3:
            # A plane across the frame (storeys mirror different heights of sky): what is
            # left is the variation from window to window.
            plane = numpy.stack([numpy.ones(keep.sum()), across[keep], down[keep]], axis=1)
            fit = numpy.linalg.lstsq(plane, means, rcond=None)[0]
            glass_out["spread"] = r(numpy.std(means - plane @ fit))
        out["glass"] = glass_out
    return out


def measure_render(directory, supersample):
    """image_metrics of the published render.png, with the mask.exr gate_mask_output wrote
    (taken at every supersample-th pixel to the render's size), which is then deleted."""
    import numpy

    masks = sorted(Path(directory).glob("mask*.exr"))
    try:
        import OpenImageIO as oiio

        rgb = oiio.ImageBuf(str(Path(directory) / "render.png")).get_pixels(oiio.FLOAT)
        index = None
        if masks:
            index = oiio.ImageBuf(str(masks[0])).get_pixels(oiio.FLOAT)[..., 0]
            index = index[::supersample, ::supersample]
            if index.shape != rgb.shape[:2]:
                index = None
    except ImportError:  # Blender without OpenImageIO: the whole frame only
        image = bpy.data.images.load(str(Path(directory) / "render.png"))
        width, height = image.size
        pixels = numpy.empty(width * height * 4, numpy.float32)
        image.pixels.foreach_get(pixels)
        rgb, index = pixels.reshape(height, width, 4)[::-1], None
        bpy.data.images.remove(image)
    finally:
        for mask in masks:
            mask.unlink()
    return image_metrics(rgb, index)


def downsample(source, target, factor):
    """Average factor x factor pixel blocks of an 8-bit sRGB PNG in linear light, so thin
    dark bars against the sky keep their weight; deletes the full-size source."""
    import numpy

    image = bpy.data.images.load(str(source))
    width, height = image.size
    pixels = numpy.empty(width * height * 4, numpy.float32)
    image.pixels.foreach_get(pixels)
    rgba = pixels.reshape(height, width, 4)
    rgb = rgba[..., :3]
    rgba[..., :3] = numpy.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    small = rgba.reshape(height // factor, factor, width // factor, factor, 4).mean(axis=(1, 3))
    rgb = small[..., :3]
    small[..., :3] = numpy.where(rgb <= 0.0031308, rgb * 12.92, 1.055 * rgb ** (1 / 2.4) - 0.055)
    result = bpy.data.images.new("Tetragon render", width // factor, height // factor)
    result.pixels.foreach_set(small.ravel())
    result.filepath_raw = str(target)
    result.file_format = "PNG"
    result.save()
    bpy.data.images.remove(image)
    bpy.data.images.remove(result)
    Path(source).unlink()


def stik(mat, pitch, on_end=False):
    """A copy of a brick material for a head arch (stik), whose bricks stand on end: a single
    row along the mesh's u, its joints across it at whole multiples of `pitch` and none along
    it. A scanned brick has no procedural rows to turn, so it gives None; with on_end, a
    procedural brick on end instead, in the scan's brick and joint tones (untinted)."""
    if not any(n.type == "TEX_BRICK" for n in mat.node_tree.nodes):
        albedo = mat.node_tree.nodes.get("Tetragon albedo")
        if not on_end or albedo is None:
            return None
        # A 54 mm brick and 12 mm joint at 66 mm, as the arch's own pitch is measured.
        custom = textured(
            mat.name + " / stik on end", scan_tones(albedo.image), pitch, 0.066, 0.01, 0.004
        )
        custom["TetragonRole"] = mat.get("TetragonRole")
        custom["TetragonFromScan"] = True
        mat = custom
    custom = mat if mat.get("TetragonFromScan") else mat.copy()
    custom.name = mat.name if mat.get("TetragonFromScan") else mat.name + " / stik"
    nodes, links = custom.node_tree.nodes, custom.node_tree.links
    for brick in [n for n in nodes if n.type == "TEX_BRICK"]:
        # Keep u and hold v at mid-row, so no course joint runs along the arch.
        separate = nodes.new("ShaderNodeSeparateXYZ")
        links.new(brick.inputs["Vector"].links[0].from_socket, separate.inputs[0])
        combine = nodes.new("ShaderNodeCombineXYZ")
        links.new(separate.outputs["X"], combine.inputs["X"])
        combine.inputs["Y"].default_value = brick.inputs["Row Height"].default_value / 2
        links.new(combine.outputs["Vector"], brick.inputs["Vector"])
        brick.offset = 0
        brick.inputs["Brick Width"].default_value = pitch
    return custom


def mesh_object(name, vertices, faces, mat, collection, uvs=None):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    obj.data.materials.append(mat)
    uv = mesh.uv_layers.new(name="Metre coordinates")
    uv.data.foreach_set("uv", metre_uvs(mesh, uvs).ravel())
    return obj


def metre_uvs(mesh, uvs=None):
    """Each loop's UV in metres, as a (loops, 2) float32 array: the CAD side's own per-vertex
    coordinates where it gives them (e.g. a head arch's, see stik), else the loop's vertex in
    an orthonormal basis of its polygon's plane. That basis preserves metres on diagonal walls
    and either roof slope: dropping X/Y compresses angled masonry, and scaling Y alone cannot
    correct a hip slope with a nonzero X component. Vectorised: a mesh of many polygons (a
    hedge's leaves, a lawn's blades) would take seconds polygon by polygon."""
    import numpy

    loops = len(mesh.loops)
    vertex_of = numpy.empty(loops, dtype=numpy.int32)
    mesh.loops.foreach_get("vertex_index", vertex_of)
    if uvs:
        return numpy.asarray(uvs, dtype=numpy.float32).reshape(-1, 2)[vertex_of]
    co = numpy.empty(len(mesh.vertices) * 3, dtype=numpy.float32)
    mesh.vertices.foreach_get("co", co)
    polygons = len(mesh.polygons)
    n = numpy.empty(polygons * 3, dtype=numpy.float32)
    mesh.polygons.foreach_get("normal", n)
    n = n.reshape(-1, 3).astype(numpy.float64)
    start = numpy.empty(polygons, dtype=numpy.int32)
    total = numpy.empty(polygons, dtype=numpy.int32)
    mesh.polygons.foreach_get("loop_start", start)
    mesh.polygons.foreach_get("loop_total", total)

    def unit(vectors):
        length = numpy.linalg.norm(vectors, axis=1, keepdims=True)
        return numpy.divide(vectors, length, out=numpy.zeros_like(vectors), where=length > 0)

    u = unit(numpy.stack([-n[:, 1], n[:, 0], numpy.zeros(polygons)], axis=1))
    u[(u[:, 0] < -1e-7) | ((numpy.abs(u[:, 0]) <= 1e-7) & (u[:, 1] < 0))] *= -1
    v = unit(numpy.cross(n, u))
    v[v[:, 2] < 0] *= -1
    level = numpy.abs(n[:, 2]) > 1 - 1e-7
    u[level], v[level] = (1, 0, 0), (0, 1, 0)
    # A mesh's loops are its polygons' runs, end to end in the order of their starts.
    order = numpy.argsort(start, kind="stable")
    polygon_of = numpy.repeat(order, total[order])
    p = co.reshape(-1, 3).astype(numpy.float64)[vertex_of]
    return numpy.stack(
        [(p * u[polygon_of]).sum(axis=1), (p * v[polygon_of]).sum(axis=1)], axis=1
    ).astype(numpy.float32)


def box(name, center, size, mat, collection):
    x, y, z = center
    a, b, c = (v / 2 for v in size)
    verts = [(x + i * a, y + j * b, z + k * c) for k in (-1, 1) for j in (-1, 1) for i in (-1, 1)]
    faces = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    return mesh_object(name, verts, faces, mat, collection)


def branch(a, b, r0, r1, mat, collection):
    axis = Vector(b) - Vector(a)
    bpy.ops.mesh.primitive_cone_add(
        vertices=16, radius1=r0, radius2=r1, depth=axis.length, location=(Vector(a) + Vector(b)) / 2
    )
    obj = bpy.context.object
    obj.name = "Illustrative tree branch"
    for polygon in obj.data.polygons:
        polygon.use_smooth = True
    obj.rotation_euler = axis.to_track_quat("Z", "Y").to_euler()
    for coll in list(obj.users_collection):
        coll.objects.unlink(obj)
    collection.objects.link(obj)
    obj.data.materials.append(mat)


def foliage(center, radius, count, rng, mats, collection):
    vertices, faces, material_ids = [], [], []
    for _ in range(count):
        while True:
            p = Vector([rng.uniform(-1, 1) for _ in range(3)])
            if p.length_squared < 1:
                break
        point = Vector(center) + Vector([p[i] * radius[i] for i in range(3)])
        size = rng.uniform(0.035, 0.085)
        u = Vector([rng.uniform(-1, 1) for _ in range(3)]).normalized() * size
        v = u.cross(Vector((0.2, 0.4, 1))).normalized() * size * 0.48
        offset = len(vertices)
        # Folded elliptical leaves retain a midrib and curved silhouette in close views.
        normal = u.cross(v).normalized() * size * 0.09
        vertices.append(tuple(point + normal))
        for i in range(8):
            a = i * math.pi / 4
            vertices.append(tuple(point + u * math.cos(a) + v * math.sin(a)))
        index = rng.randrange(len(mats))
        for i in range(8):
            faces.append((offset, offset + 1 + i, offset + 1 + (i + 1) % 8))
            material_ids.append(index)
    obj = mesh_object("Illustrative foliage", vertices, faces, mats[0], collection)
    for mat in mats[1:]:
        obj.data.materials.append(mat)
    obj.data.polygons.foreach_set("material_index", material_ids)
    obj.data.polygons.foreach_set("use_smooth", [True] * len(material_ids))


def leaf_material(name, color, roughness=0.40, translucency=0.28, photoreal=False):
    """Summer leaf material: waxy specular sheen on top, procedural world-space chlorophyll
    variation + subtle leaf-vein micro-bump, and backlit translucent sun glow when photoreal."""
    mat = material(name, color, roughness if photoreal else 0.75)
    if not photoreal:
        return mat
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    geom = nodes.new("ShaderNodeNewGeometry")
    # Organic crown-scale + leaf-scale chlorophyll hue/value variance so foliage never looks flat.
    v_noise = nodes.new("ShaderNodeTexNoise")
    v_noise.inputs["Scale"].default_value = 1.65
    v_noise.inputs["Detail"].default_value = 2.0
    links.new(geom.outputs["Position"], v_noise.inputs["Vector"])
    v_gain = nodes.new("ShaderNodeMapRange")
    v_gain.inputs["From Min"].default_value = 0.25
    v_gain.inputs["From Max"].default_value = 0.75
    v_gain.inputs["To Min"].default_value = 0.72
    v_gain.inputs["To Max"].default_value = 1.32
    links.new(v_noise.outputs["Fac"], v_gain.inputs["Value"])
    c_scale = nodes.new("ShaderNodeVectorMath")
    c_scale.operation = "SCALE"
    c_scale.inputs[0].default_value = color
    links.new(v_gain.outputs["Result"], c_scale.inputs["Scale"])
    links.new(c_scale.outputs["Vector"], bsdf.inputs["Base Color"])
    # Subtle waxy cuticle roughness variation (fast Metal GPU evaluation).
    vein = nodes.new("ShaderNodeTexNoise")
    vein.inputs["Scale"].default_value = 38.0
    vein.inputs["Detail"].default_value = 2.0
    links.new(geom.outputs["Position"], vein.inputs["Vector"])
    r_map = nodes.new("ShaderNodeMapRange")
    r_map.inputs["From Min"].default_value = 0.25
    r_map.inputs["From Max"].default_value = 0.75
    r_map.inputs["To Min"].default_value = max(0.24, roughness - 0.12)
    r_map.inputs["To Max"].default_value = min(0.68, roughness + 0.14)
    links.new(vein.outputs["Fac"], r_map.inputs["Value"])
    links.new(r_map.outputs["Result"], bsdf.inputs["Roughness"])
    bsdf.inputs["Specular IOR Level"].default_value = 0.56
    bsdf.inputs["Coat Weight"].default_value = 0.18
    bsdf.inputs["Coat Roughness"].default_value = 0.30
    trans = nodes.new("ShaderNodeBsdfTranslucent")
    trans.inputs["Color"].default_value = (
        min(1.0, color[0] * 1.45),
        min(1.0, color[1] * 1.55),
        min(1.0, color[2] * 0.80),
        1.0,
    )
    mix = nodes.new("ShaderNodeMixShader")
    mix.inputs["Fac"].default_value = translucency
    out = nodes.get("Material Output")
    links.new(bsdf.outputs["BSDF"], mix.inputs[1])
    links.new(trans.outputs["BSDF"], mix.inputs[2])
    links.new(mix.outputs["Shader"], out.inputs["Surface"])
    return mat


def balcony_context(balconies, collection, layout, mats, photoreal=False, lib=None):
    """Varied, optional dressing; every object is tagged separately from CAD. When `lib`
    (PhotorealAssetLib) is provided, places GPU-instanced photo-scanned teak/steel bistro sets
    and botanical terracotta potted plants inside the balcony footprint."""
    wood = material(
        "Illustrative oiled oak furniture", (0.28, 0.16, 0.075), 0.42 if photoreal else 0.48
    )
    if photoreal:
        wood.node_tree.nodes.get("Principled BSDF").inputs["Coat Weight"].default_value = 0.22
        wood.node_tree.nodes.get("Principled BSDF").inputs["Coat Roughness"].default_value = 0.30
    ceramics = [
        material("Illustrative planter " + str(i), color, 0.65 if photoreal else 0.75)
        for i, color in enumerate(
            [(0.28, 0.16, 0.11), (0.55, 0.52, 0.43), (0.10, 0.14, 0.12), (0.41, 0.25, 0.13)]
        )
    ]
    fabric = material("Illustrative linen cushions", (0.58, 0.55, 0.45), 0.9)
    soil = material("Illustrative pot soil", (0.025, 0.020, 0.012), 1)
    leaf = [
        leaf_material("Balcony leaf " + str(i), color, 0.42, 0.26, photoreal)
        for i, color in enumerate([(0.035, 0.10, 0.024), (0.075, 0.18, 0.04), (0.11, 0.23, 0.065)])
    ]
    silver = [
        leaf_material("Olive leaf " + str(i), color, 0.52, 0.22, photoreal)
        for i, color in enumerate([(0.14, 0.20, 0.095), (0.23, 0.30, 0.15), (0.28, 0.34, 0.20)])
    ]

    def cylinder(name, point, radius, depth, mat, top=None):
        bpy.ops.mesh.primitive_cone_add(
            vertices=40,
            radius1=radius,
            radius2=radius if top is None else top,
            depth=depth,
            location=point,
        )
        obj = bpy.context.object
        obj.name = "Illustrative " + name
        for coll in list(obj.users_collection):
            coll.objects.unlink(obj)
        collection.objects.link(obj)
        obj.data.materials.append(mat)
        bevel = obj.modifiers.new("Soft manufactured edges", "BEVEL")
        bevel.width, bevel.segments = 0.002, 2
        return obj

    by_id = {row["id"]: row for row in layout}
    summaries = []
    min_width = 1.5 if photoreal else 2.8
    for b in balconies:
        w, p = b["width_m"], b["projection_m"]
        setting = by_id.get(b["id"])
        if setting is None or w < min_width or p < 1.2:
            continue
        style = setting["style"]
        if style == "empty":
            summaries.append(dict(id=b["id"], style=style, objects=0))
            continue
        before = set(collection.objects)
        rng = random.Random(setting["seed"])
        angle = math.radians(b["rotation_deg"])
        c, s = math.cos(angle), math.sin(angle)

        def point(x, y, z, b=b, c=c, s=s):
            return (
                b["origin_m"][0] + c * x - s * y,
                b["origin_m"][1] + s * x + c * y,
                b["deck_elevation_m"] + z,
            )

        if lib is not None and photoreal:
            # Photo-scanned CC0 Nordic folding teak/steel café set & terracotta potted plants!
            compact = w < 2.8
            if style in ("bistro", "lounge") and not compact:
                # outdoor_table_chair_set_01 spans ~0.78 x 1.83 m; align its long axis along balcony width.
                lib.instance(
                    "outdoor_table_chair_set_01",
                    f"Illustrative balcony cafe {b['id']}",
                    point(min(1.05, w * 0.34), p * 0.56, 0.0),
                    rotation_z=angle + math.pi / 2 + rng.uniform(-0.08, 0.08),
                    scale=0.82,
                    collection=collection,
                )
                if setting["variation"] > 0.35:
                    lib.instance(
                        "potted_plant_02",
                        f"Illustrative balcony pot {b['id']}",
                        point(w - 0.36, p - 0.36, 0.0),
                        rotation_z=rng.uniform(0, 2 * math.pi),
                        scale=rng.uniform(0.75, 0.92),
                        collection=collection,
                    )
            elif style == "minimal":
                lib.instance(
                    "outdoor_table_chair_set_01",
                    f"Illustrative balcony chair {b['id']}",
                    point(0.42 if compact else 0.60, p * 0.56, 0.0),
                    rotation_z=angle + rng.uniform(-0.35, 0.35),
                    scale=0.84,
                    collection=collection,
                    keep_meshes=("outdoor_table_chair_set_01_chair_01",),
                )
                if setting["variation"] > 0.45:
                    lib.instance(
                        "potted_plant_02",
                        f"Illustrative balcony pot {b['id']}",
                        point(w - 0.34, p - 0.34, 0.0),
                        rotation_z=rng.uniform(0, 2 * math.pi),
                        scale=rng.uniform(0.68, 0.85),
                        collection=collection,
                    )
            elif style in ("plants", "herbs"):
                pid = (
                    "potted_plant_01"
                    if (setting["variation"] > 0.55 and not compact)
                    else "potted_plant_04"
                    if setting["variation"] < 0.28
                    else "potted_plant_02"
                )
                sc = (
                    rng.uniform(0.72, 0.88)
                    if pid == "potted_plant_01"
                    else rng.uniform(1.15, 1.40)
                    if pid == "potted_plant_04"
                    else rng.uniform(0.78, 0.96)
                )
                km = (
                    ("potted_plant_04_pot", "potted_plant_04_dirt", "potted_plant_04_plant")
                    if pid == "potted_plant_04"
                    else None
                )
                lib.instance(
                    pid,
                    f"Illustrative balcony plant {b['id']}.0",
                    point(0.36, p - 0.36, 0.0),
                    rotation_z=rng.uniform(0, 2 * math.pi),
                    scale=sc,
                    collection=collection,
                    keep_meshes=km,
                )
                if not compact or setting["variation"] > 0.65:
                    lib.instance(
                        "potted_plant_02",
                        f"Illustrative balcony plant {b['id']}.1",
                        point(w - 0.36, p - 0.36, 0.0),
                        rotation_z=rng.uniform(0, 2 * math.pi),
                        scale=rng.uniform(0.68, 0.86),
                        collection=collection,
                    )
            added = set(collection.objects) - before
            for obj in added:
                obj["TetragonBalconyId"] = b["id"]
                obj["StagingStyle"] = style
            summaries.append(dict(id=b["id"], style=style, objects=len(added)))
            continue

        def piece(name, x, y, z, size, mat, point=point, angle=angle):
            obj = box("Illustrative " + name, (0, 0, 0), size, mat, collection)
            obj.location = point(x, y, z)
            obj.rotation_euler.z = angle
            bevel = obj.modifiers.new("Rounded furniture edges", "BEVEL")
            bevel.width, bevel.segments = 0.003, 2
            return obj

        # A compact end zone avoids the study's middle doors and opposite-end stairs.
        compact = w < 2.8
        fx = (0.36 + rng.uniform(-0.04, 0.04)) if compact else (0.61 + rng.uniform(-0.06, 0.06))
        chairs = []
        if style == "bistro" and not compact:
            cylinder("bistro tabletop", point(fx, p * 0.52, 0.74), 0.27, 0.025, wood)
            cylinder("bistro pedestal", point(fx, p * 0.52, 0.36), 0.025, 0.72, mats["metal"])
            cylinder("bistro foot", point(fx, p * 0.52, 0.025), 0.18, 0.025, mats["metal"])
            chairs = [(max(0.27, p * 0.52 - 0.48), 1)]
            if setting["variation"] > 0.45 and p * 0.52 + 0.48 + 0.20 <= p - 0.07:
                chairs.append((p * 0.52 + 0.48, -1))
        elif style == "minimal":
            chairs = [(p * (0.58 if compact else 0.43), -1 if compact else 1)]
        for y, orientation in chairs:
            for i in range(4):
                piece("chair seat slat", fx, y - 0.15 + i * 0.10, 0.44, (0.43, 0.085, 0.018), wood)
            for dx in (-0.18, 0.18):
                for dy in (-0.15, 0.15):
                    piece("chair leg", fx + dx, y + dy, 0.22, (0.018, 0.018, 0.44), mats["metal"])
                piece(
                    "chair back upright",
                    fx + dx,
                    y - orientation * 0.18,
                    0.65,
                    (0.018, 0.018, 0.45),
                    mats["metal"],
                )
            for z in (0.69, 0.79):
                piece("chair back slat", fx, y - orientation * 0.18, z, (0.43, 0.025, 0.075), wood)
        if style == "lounge":
            for j in range(5):
                piece("bench seat slat", 0.58, 0.34 + j * 0.085, 0.43, (0.92, 0.075, 0.025), wood)
            for x in (0.20, 0.96):
                for y in (0.36, 0.65):
                    piece("bench leg", x, y, 0.21, (0.035, 0.035, 0.42), mats["metal"])
                piece("bench back", x, 0.32, 0.64, (0.025, 0.025, 0.5), mats["metal"])
            for z in (0.67, 0.79):
                piece("bench back slat", 0.58, 0.32, z, (0.92, 0.025, 0.09), wood)
            piece("linen seat cushion", 0.56, 0.50, 0.475, (0.71, 0.32, 0.065), fabric)
        pots = {
            "plants": [(0.28, p - 0.32)] if compact else [(0.30, 0.42), (0.84, 1.14)],
            "herbs": [(0.28, 0.38)] if compact else [(0.30, 0.40), (0.85, 0.45)],
            "lounge": [(0.28, 1.15)],
        }.get(style, [])
        for i, (px, py) in enumerate(pots):
            # Keep the pot and foliage envelope inside shallow balcony railings.
            px, py = max(0.28 if compact else 0.34, min(px, w - 0.30)), min(py, p - 0.32)
            height = rng.uniform(0.23, 0.39)
            radius = rng.uniform(0.11, 0.15) if compact else rng.uniform(0.12, 0.17)
            cylinder(
                "planter",
                point(px, py, height / 2),
                radius * 0.77,
                height,
                ceramics[rng.randrange(len(ceramics))],
                radius,
            )
            cylinder("pot soil", point(px, py, height - 0.01), radius * 0.92, 0.015, soil)
            tall = (style == "plants" and i == 1) or (
                compact and style == "plants" and setting["variation"] > 0.55
            )
            if tall:
                branch(
                    point(px, py, height),
                    point(px + 0.03, py, height + 0.65),
                    0.017,
                    0.006,
                    wood,
                    collection,
                )
                foliage(
                    point(px + 0.03, py, height + 0.62),
                    (0.22, 0.20, 0.43),
                    900,
                    rng,
                    silver,
                    collection,
                )
            else:
                scale = rng.uniform(0.15, 0.24)
                foliage(
                    point(px, py, height + scale * 0.7),
                    (scale, scale * 0.8, scale * 1.2),
                    650,
                    rng,
                    silver if style == "herbs" else leaf,
                    collection,
                )
        if style == "herbs":
            length = (0.48 if compact else 0.58) + 0.16 * setting["variation"]
            z = b["railing_height_m"]
            rx = min(0.59, w * 0.5) if compact else 0.59
            piece("rail planter", rx, p - 0.18, z - 0.12, (length, 0.20, 0.18), ceramics[2])
            piece("rail planter soil", rx, p - 0.18, z - 0.025, (length - 0.03, 0.17, 0.015), soil)
            for j, dx in enumerate((-0.20, 0.0, 0.20)):
                foliage(
                    point(rx + dx, p - 0.18, z + 0.05),
                    (0.15, 0.13, 0.11 + 0.04 * j),
                    300,
                    rng,
                    leaf,
                    collection,
                )
        added = set(collection.objects) - before
        for obj in added:
            obj["TetragonBalconyId"] = b["id"]
            obj["StagingStyle"] = style
        summaries.append(dict(id=b["id"], style=style, objects=len(added)))
    return summaries


def street_surfaces(pieces, bounds, ground, mats, collection, photoreal=False, lib=None):
    """The streets of tetragon.rendering.street_layout, one object per surface role: each
    piece's plan polygon at its top over `ground` (the pavement), with sides down to its bottom
    in its `sides` role (granite under raised surfaces), in the layout's metre UVs, so slab, sett
    and kerb courses follow each street and turn at a corner. The urban ground drops 20 mm under
    the lowest surface; the paving round the streets keeps its height. Illustrative finishes: a
    scanned paving stays on the urban ground, the pavement keeps its 600 x 600 slabs."""
    x0, y0, _, x1, y1, _ = bounds
    paving = mats.get("paving") or material("Illustrative grey pavement", (0.38, 0.39, 0.37), 0.9)
    slabs = textured(
        "Illustrative concrete pavement slabs",
        [(0.2, 0.2, 0.19), (0.27, 0.27, 0.25), (0.1, 0.1, 0.095)],
        0.6,
        0.6,
        0.006,
        0.003,
    )
    next(n for n in slabs.node_tree.nodes if n.type == "TEX_BRICK").offset = 0  # in a grid
    if photoreal:
        slabs["TetragonRole"] = "paving"
        s_nodes, s_links = slabs.node_tree.nodes, slabs.node_tree.links
        s_bsdf = s_nodes.get("Principled BSDF")
        s_geom = s_nodes.new("ShaderNodeNewGeometry")
        s_rn = s_nodes.new("ShaderNodeTexNoise")
        s_rn.inputs["Scale"].default_value = 0.8
        s_rn.inputs["Detail"].default_value = 4.0
        s_links.new(s_geom.outputs["Position"], s_rn.inputs["Vector"])
        s_rm = s_nodes.new("ShaderNodeMapRange")
        s_rm.inputs["From Min"].default_value = 0.3
        s_rm.inputs["From Max"].default_value = 0.7
        s_rm.inputs["To Min"].default_value = 0.66
        s_rm.inputs["To Max"].default_value = 0.92
        s_links.new(s_rn.outputs["Fac"], s_rm.inputs["Value"])
        s_links.new(s_rm.outputs["Result"], s_bsdf.inputs["Roughness"])
        # A used pavement, not a new one: broad dirt and damp mottling across the slabs (about
        # 0.72-1.06 of their tone), and now and then a dark stain or a trodden-in gum spot.
        # The tint (a paving swatch) keeps this light and dark detail.
        s_mottle = s_nodes.new("ShaderNodeTexNoise")
        s_mottle.inputs["Scale"].default_value = 0.35
        s_mottle.inputs["Detail"].default_value = 5.0
        s_links.new(s_geom.outputs["Position"], s_mottle.inputs["Vector"])
        s_dirt = s_nodes.new("ShaderNodeMapRange")
        s_dirt.inputs["From Min"].default_value = 0.3
        s_dirt.inputs["From Max"].default_value = 0.7
        s_dirt.inputs["To Min"].default_value = 0.72
        s_dirt.inputs["To Max"].default_value = 1.06
        s_links.new(s_mottle.outputs["Fac"], s_dirt.inputs["Value"])
        s_spots = s_nodes.new("ShaderNodeTexVoronoi")
        s_spots.inputs["Scale"].default_value = 7.0
        s_links.new(s_geom.outputs["Position"], s_spots.inputs["Vector"])
        s_spot = s_nodes.new("ShaderNodeMapRange")
        s_spot.inputs["From Min"].default_value = 0.025
        s_spot.inputs["From Max"].default_value = 0.06
        s_spot.inputs["To Min"].default_value = 0.55
        s_spot.inputs["To Max"].default_value = 1.0
        s_links.new(s_spots.outputs["Distance"], s_spot.inputs["Value"])
        s_rare = s_nodes.new("ShaderNodeMapRange")  # only some cells hold a spot
        s_rare.inputs["From Min"].default_value = 0.07
        s_rare.inputs["From Max"].default_value = 0.08
        s_rare.inputs["To Min"].default_value = 0.0
        s_rare.inputs["To Max"].default_value = 1.0
        s_links.new(s_spots.outputs["Color"], s_rare.inputs["Value"])
        s_stain = s_nodes.new("ShaderNodeMix")
        s_stain.data_type = "FLOAT"
        s_links.new(s_rare.outputs["Result"], s_stain.inputs[0])
        s_links.new(s_spot.outputs["Result"], s_stain.inputs[2])
        s_stain.inputs[3].default_value = 1.0
        s_wear = s_nodes.new("ShaderNodeMath")
        s_wear.operation = "MULTIPLY"
        s_links.new(s_dirt.outputs["Result"], s_wear.inputs[0])
        s_links.new(s_stain.outputs[0], s_wear.inputs[1])
        s_used = s_nodes.new("ShaderNodeVectorMath")
        s_used.operation = "SCALE"
        s_links.new(s_bsdf.inputs["Base Color"].links[0].from_socket, s_used.inputs[0])
        s_links.new(s_wear.outputs[0], s_used.inputs["Scale"])
        s_links.new(s_used.outputs["Vector"], s_bsdf.inputs["Base Color"])

    setts = None
    if photoreal:
        # 100% procedural zero-tiling hand-laid Danish granite Brosten cobblestones: organically
        # warped stone courses, Bornholm granite mineral colour variance, crystalline speckle,
        # pedestrian-polished crowns (Roughness 0.28..0.52) vs matte dusty sand joints (0.94)
        # and broad urban wear/dampness patches — infinite resolution at any zoom!
        setts = material("Procedural Danish granite setts / illustrative", (0.14, 0.14, 0.14), 0.55)
        setts["TetragonRole"] = "paving"
        sn, sl = setts.node_tree.nodes, setts.node_tree.links
        sbsdf = sn.get("Principled BSDF")
        s_geom = sn.new("ShaderNodeNewGeometry")
        # Subtle organic hand-laid course warp so stone rows aren't laser-straight CG grids.
        w_noise = sn.new("ShaderNodeTexNoise")
        w_noise.inputs["Scale"].default_value = 2.8
        w_noise.inputs["Detail"].default_value = 4.0
        sl.new(s_geom.outputs["Position"], w_noise.inputs["Vector"])
        w_mix = sn.new("ShaderNodeMix")
        w_mix.data_type = "VECTOR"
        w_mix.inputs[0].default_value = 0.016
        sl.new(s_geom.outputs["Position"], w_mix.inputs[4])
        sl.new(w_noise.outputs["Color"], w_mix.inputs[5])
        cob = sn.new("ShaderNodeTexBrick")
        cob.offset = 0.5
        cob.inputs["Scale"].default_value = 1.0
        cob.inputs["Brick Width"].default_value = 0.19
        cob.inputs["Row Height"].default_value = 0.125
        cob.inputs["Mortar Size"].default_value = 0.018
        cob.inputs["Mortar Smooth"].default_value = 0.22
        cob.inputs["Color1"].default_value = (0.175, 0.172, 0.166, 1.0)  # warm Bornholm grey-rose
        cob.inputs["Color2"].default_value = (
            0.078,
            0.086,
            0.096,
            1.0,
        )  # cool blue-charcoal granite
        cob.inputs["Mortar"].default_value = (0.024, 0.022, 0.020, 1.0)  # dark packed sand joint
        sl.new(w_mix.outputs[1], cob.inputs["Vector"])
        # Crystalline feldspar mineral sparkle + broad multi-scale plaza wear & damp patches.
        speck = sn.new("ShaderNodeTexVoronoi")
        speck.inputs["Scale"].default_value = 72.0
        sl.new(s_geom.outputs["Position"], speck.inputs["Vector"])
        sp_g = sn.new("ShaderNodeMapRange")
        sp_g.inputs["To Min"].default_value = 0.84
        sp_g.inputs["To Max"].default_value = 1.18
        sl.new(speck.outputs["Distance"], sp_g.inputs["Value"])
        patch_lg = sn.new("ShaderNodeTexNoise")
        patch_lg.inputs["Scale"].default_value = 0.055
        patch_lg.inputs["Detail"].default_value = 4.0
        sl.new(s_geom.outputs["Position"], patch_lg.inputs["Vector"])
        patch_md = sn.new("ShaderNodeTexNoise")
        patch_md.inputs["Scale"].default_value = 0.24
        patch_md.inputs["Detail"].default_value = 4.0
        sl.new(s_geom.outputs["Position"], patch_md.inputs["Vector"])
        pm = sn.new("ShaderNodeMix")
        pm.data_type = "FLOAT"
        pm.inputs[0].default_value = 0.45
        sl.new(patch_lg.outputs["Fac"], pm.inputs[2])
        sl.new(patch_md.outputs["Fac"], pm.inputs[3])
        p_gain = sn.new("ShaderNodeMapRange")
        p_gain.inputs["From Min"].default_value = 0.25
        p_gain.inputs["From Max"].default_value = 0.75
        p_gain.inputs["To Min"].default_value = 0.68
        p_gain.inputs["To Max"].default_value = 1.24
        sl.new(pm.outputs[0], p_gain.inputs["Value"])
        tot_g = sn.new("ShaderNodeMath")
        tot_g.operation = "MULTIPLY"
        sl.new(sp_g.outputs["Result"], tot_g.inputs[0])
        sl.new(p_gain.outputs["Result"], tot_g.inputs[1])
        s_mul = sn.new("ShaderNodeVectorMath")
        s_mul.operation = "SCALE"
        sl.new(cob.outputs["Color"], s_mul.inputs[0])
        sl.new(tot_g.outputs[0], s_mul.inputs["Scale"])
        sl.new(s_mul.outputs["Vector"], sbsdf.inputs["Base Color"])
        # Dramatic roughness contrast: pedestrian-polished granite tops vs matte dusty sand joints!
        crown_r = sn.new("ShaderNodeMapRange")
        crown_r.inputs["From Min"].default_value = 0.25
        crown_r.inputs["From Max"].default_value = 0.75
        crown_r.inputs["To Min"].default_value = 0.24
        crown_r.inputs["To Max"].default_value = 0.52
        sl.new(pm.outputs[0], crown_r.inputs["Value"])
        r_mix = sn.new("ShaderNodeMix")
        r_mix.data_type = "FLOAT"
        sl.new(cob.outputs["Fac"], r_mix.inputs[0])
        sl.new(crown_r.outputs["Result"], r_mix.inputs[2])
        r_mix.inputs[3].default_value = 0.95
        sl.new(r_mix.outputs[0], sbsdf.inputs["Roughness"])
        sbsdf.inputs["Specular IOR Level"].default_value = 0.56
        # Crisp recessed cobble joints (lean bump without Voronoi 4x overhead).
        c_inv = sn.new("ShaderNodeMath")
        c_inv.operation = "SUBTRACT"
        c_inv.inputs[0].default_value = 1.0
        sl.new(cob.outputs["Fac"], c_inv.inputs[1])
        cb = sn.new("ShaderNodeBump")
        cb.inputs["Distance"].default_value = 0.016
        cb.inputs["Strength"].default_value = 1.0
        sl.new(c_inv.outputs[0], cb.inputs["Height"])
        sl.new(cb.outputs["Normal"], sbsdf.inputs["Normal"])
        if mats.get("paving") is None or mats["paving"].get("TetragonRole") == "paving":
            paving = setts
    if setts is None:
        setts = textured(
            "Illustrative granite setts",
            [(0.16, 0.16, 0.155), (0.27, 0.265, 0.25), (0.06, 0.06, 0.055)],
            0.1,
            0.1,
            0.012,
            0.006,
        )
    # Kerb stones a metre long, one stone across: courses as wide as the kerb.
    kerb = textured(
        "Illustrative granite kerb",
        [(0.3, 0.3, 0.29), (0.38, 0.375, 0.355), (0.12, 0.12, 0.115)],
        1.0,
        0.3,
        0.004,
        0.002,
    )
    for mat in (setts, kerb):
        mat["TetragonRole"] = "paving"

    scanned_asphalt = (
        lib.load_pbr_material(
            "Scanned street asphalt / illustrative", "asphalt", photoreal=True, role="asphalt"
        )
        if photoreal and lib is not None
        else None
    )
    if scanned_asphalt is not None:
        asphalt_mat = scanned_asphalt
        # Layer broad weathered tarmac patches, glossy black bitumen tar-sealed road cracks &
        # worn wheel-track sheen so asphalt reads as real Copenhagen street surface!
        an, al = asphalt_mat.node_tree.nodes, asphalt_mat.node_tree.links
        absdf = an.get("Principled BSDF")
        a_geom = an.new("ShaderNodeNewGeometry")
        a_patch = an.new("ShaderNodeTexNoise")
        a_patch.inputs["Scale"].default_value = 0.10
        a_patch.inputs["Detail"].default_value = 5.0
        al.new(a_geom.outputs["Position"], a_patch.inputs["Vector"])
        a_gain = an.new("ShaderNodeMapRange")
        a_gain.inputs["From Min"].default_value = 0.25
        a_gain.inputs["From Max"].default_value = 0.75
        a_gain.inputs["To Min"].default_value = 0.68
        a_gain.inputs["To Max"].default_value = 1.24
        al.new(a_patch.outputs["Fac"], a_gain.inputs["Value"])
        a_mul = an.new("ShaderNodeVectorMath")
        a_mul.operation = "SCALE"
        al.new(absdf.inputs["Base Color"].links[0].from_socket, a_mul.inputs[0])
        al.new(a_gain.outputs["Result"], a_mul.inputs["Scale"])
        # Organic bitumen tar-sealed cracks (warped Voronoi DISTANCE_TO_EDGE ribbons!).
        tw_n = an.new("ShaderNodeTexNoise")
        tw_n.inputs["Scale"].default_value = 0.85
        tw_n.inputs["Detail"].default_value = 5.0
        al.new(a_geom.outputs["Position"], tw_n.inputs["Vector"])
        tw_mix = an.new("ShaderNodeMix")
        tw_mix.data_type = "VECTOR"
        tw_mix.inputs[0].default_value = 0.24
        al.new(a_geom.outputs["Position"], tw_mix.inputs[4])
        al.new(tw_n.outputs["Color"], tw_mix.inputs[5])
        tar_v = an.new("ShaderNodeTexVoronoi")
        tar_v.feature = "DISTANCE_TO_EDGE"
        tar_v.inputs["Scale"].default_value = 0.18
        al.new(tw_mix.outputs[1], tar_v.inputs["Vector"])
        tar_m = an.new("ShaderNodeMapRange")
        tar_m.clamp = True
        tar_m.inputs["From Min"].default_value = 0.0
        tar_m.inputs["From Max"].default_value = 0.007
        tar_m.inputs["To Min"].default_value = 1.0
        tar_m.inputs["To Max"].default_value = 0.0
        al.new(tar_v.outputs["Distance"], tar_m.inputs["Value"])
        tar_col = an.new("ShaderNodeMix")
        tar_col.data_type = "RGBA"
        al.new(tar_m.outputs["Result"], tar_col.inputs[0])
        al.new(a_mul.outputs["Vector"], tar_col.inputs[6])
        tar_col.inputs[7].default_value = (0.015, 0.016, 0.018, 1.0)
        al.new(tar_col.outputs[2], absdf.inputs["Base Color"])
        a_rmap = an.new("ShaderNodeMapRange")
        a_rmap.inputs["From Min"].default_value = 0.25
        a_rmap.inputs["From Max"].default_value = 0.75
        a_rmap.inputs["To Min"].default_value = 0.50
        a_rmap.inputs["To Max"].default_value = 0.90
        al.new(a_patch.outputs["Fac"], a_rmap.inputs["Value"])
        tar_r = an.new("ShaderNodeMix")
        tar_r.data_type = "FLOAT"
        al.new(tar_m.outputs["Result"], tar_r.inputs[0])
        al.new(a_rmap.outputs["Result"], tar_r.inputs[2])
        tar_r.inputs[3].default_value = 0.42  # matte enough not to mirror lamps at night
        al.new(tar_r.outputs[0], absdf.inputs["Roughness"])
        absdf.inputs["Specular IOR Level"].default_value = 0.48
        track_mat = asphalt_mat.copy()
        track_mat.name = "Scanned cycle track asphalt / illustrative"
        # Slightly lighter fine bitumen on cycle tracks.
        tn, tl = track_mat.node_tree.nodes, track_mat.node_tree.links
        tbsdf = tn.get("Principled BSDF")
        lift = tn.new("ShaderNodeVectorMath")
        lift.operation = "SCALE"
        lift.inputs["Scale"].default_value = 1.22
        tl.new(tbsdf.inputs["Base Color"].links[0].from_socket, lift.inputs[0])
        tl.new(lift.outputs["Vector"], tbsdf.inputs["Base Color"])
    else:
        track = material("Illustrative asphalt cycle track", (0.075, 0.075, 0.073), 0.92)
        asphalt = material("Illustrative asphalt", (0.055, 0.059, 0.06), 0.95)
        track_mat = grain(track, 0.12, 0.6, 0.4)
        asphalt_mat = grain(asphalt, 0.15, 0.5, 0.5)

    marking_mat = material("Illustrative road marking paint", (0.75, 0.75, 0.72), 0.55)
    if photoreal:
        # Weather thermoplastic road paint subtly so asphalt aggregate shows through.
        mn, ml = marking_mat.node_tree.nodes, marking_mat.node_tree.links
        mbsdf = mn.get("Principled BSDF")
        mgeom = mn.new("ShaderNodeNewGeometry")
        wear_n = mn.new("ShaderNodeTexNoise")
        wear_n.inputs["Scale"].default_value = 4.5
        wear_n.inputs["Detail"].default_value = 6.0
        wear_n.inputs["Roughness"].default_value = 0.7
        ml.new(mgeom.outputs["Position"], wear_n.inputs["Vector"])
        m_mix = mn.new("ShaderNodeMix")
        m_mix.data_type = "RGBA"
        m_mix.clamp_factor = True
        w_map = mn.new("ShaderNodeMapRange")
        w_map.inputs["From Min"].default_value = 0.42
        w_map.inputs["From Max"].default_value = 0.76
        w_map.inputs["To Min"].default_value = 0.08
        w_map.inputs["To Max"].default_value = 0.42
        ml.new(wear_n.outputs["Fac"], w_map.inputs["Value"])
        ml.new(w_map.outputs["Result"], m_mix.inputs[0])
        m_mix.inputs[6].default_value = (0.72, 0.72, 0.69, 1.0)
        m_mix.inputs[7].default_value = (0.14, 0.145, 0.15, 1.0)
        ml.new(m_mix.outputs[2], mbsdf.inputs["Base Color"])
        mbsdf.inputs["Roughness"].default_value = 0.74
        mb = mn.new("ShaderNodeBump")
        mb.inputs["Distance"].default_value = 0.002
        mb.inputs["Strength"].default_value = 0.35
        ml.new(wear_n.outputs["Fac"], mb.inputs["Height"])
        ml.new(mb.outputs["Normal"], mbsdf.inputs["Normal"])

    surfaces = {
        "ground": ("Illustrative urban ground paving", paving),
        "slabs": ("Illustrative pavement slabs", slabs),
        "setts": ("Illustrative granite setts", setts),
        "kerb": ("Illustrative granite kerb", kerb),
        "cycle_track": ("Illustrative cycle track", track_mat),
        "asphalt": ("Illustrative asphalt carriageway", asphalt_mat),
        "marking": ("Illustrative road markings", marking_mat),
    }
    low = min(piece["top_m"] for piece in pieces) - 0.02
    ground_span = max(200.0, max(x1 - x0, y1 - y0) + 900.0)
    box(
        "Illustrative urban ground",
        ((x0 + x1) / 2, (y0 + y1) / 2, ground + low - 0.15),
        (ground_span, ground_span, 0.30),
        paving,
        collection,
    )
    for role, (name, mat) in surfaces.items():
        group = [piece for piece in pieces if piece["role"] == role]
        if not group:
            continue
        vertices, faces, uvs, slots, indices = [], [], [], [mat], []
        for piece in group:
            top, bottom = ground + piece["top_m"], ground + piece["bottom_m"]
            ring, ring_uv = piece["polygon"], piece["uv"]
            faces.append(tuple(range(len(vertices), len(vertices) + len(ring))))
            vertices += [(x, y, top) for x, y in ring]
            uvs += [tuple(uv) for uv in ring_uv]
            indices.append(0)
            side = surfaces[piece["sides"]][1]
            if side not in slots:
                slots.append(side)
            for k in range(len(ring)):
                a, b = ring[k], ring[(k + 1) % len(ring)]
                ua, ub = ring_uv[k], ring_uv[(k + 1) % len(ring)]
                # Metres along the edge, from the top's coordinate that changes most along it.
                axis = 0 if abs(ub[0] - ua[0]) >= abs(ub[1] - ua[1]) else 1
                u0 = ua[axis]
                u1 = u0 + math.copysign(math.dist(a, b), ub[axis] - ua[axis])
                n = len(vertices)
                vertices += [(*a, bottom), (*b, bottom), (*b, top), (*a, top)]
                uvs += [(u0, bottom - top), (u1, bottom - top), (u1, 0), (u0, 0)]
                faces.append((n, n + 1, n + 2, n + 3))
                indices.append(slots.index(side))
        obj = mesh_object(name, vertices, faces, mat, collection, uvs)
        for extra in slots[1:]:
            obj.data.materials.append(extra)
        obj.data.polygons.foreach_set("material_index", indices)

    # Subtle cast-iron Danish kerb stormwater gully grates along road edges.
    if photoreal:
        iron = material("Illustrative cast iron drain", (0.06, 0.062, 0.064), 0.55, 0.72)
        for k_idx, piece in enumerate(pieces):
            if piece["role"] != "asphalt" or len(piece["polygon"]) < 4:
                continue
            ring = piece["polygon"]
            # Find the longest carriageway edge to space drains every 18 m near the gutter.
            edges = [(ring[i], ring[(i + 1) % len(ring)]) for i in range(len(ring))]
            edges.sort(key=lambda e: -math.dist(e[0], e[1]))
            (ax, ay), (bx, by) = edges[0]
            elen = math.dist((ax, ay), (bx, by))
            if elen < 12.0:
                continue
            dx, dy = (bx - ax) / elen, (by - ay) / elen
            # Inward normal toward polygon centroid.
            cx_r = sum(p[0] for p in ring) / len(ring)
            cy_r = sum(p[1] for p in ring) / len(ring)
            nx, ny = -dy, dx
            if (cx_r - ax) * nx + (cy_r - ay) * ny < 0:
                nx, ny = -nx, -ny
            ang = math.atan2(dy, dx)
            top_z = ground + piece["top_m"] + 0.004
            n_drains = max(2, int(elen // 18.0))
            for di in range(n_drains):
                t = (di + 0.5) / n_drains
                px = ax + (bx - ax) * t + nx * 0.24
                py = ay + (by - ay) * t + ny * 0.24
                g_obj = box(
                    f"Illustrative road gully {k_idx}.{di}",
                    (0, 0, 0),
                    (0.48, 0.32, 0.012),
                    iron,
                    collection,
                )
                g_obj.location = (px, py, top_z)
                g_obj.rotation_euler.z = ang
            # Round cast-iron manhole lids in the traffic lane, about every 35 m between the
            # gullies, 3 mm proud in a lighter, worn ring of patched asphalt.
            lid_iron = bpy.data.materials.get("Illustrative manhole iron") or material(
                "Illustrative manhole iron", (0.05, 0.05, 0.048), 0.5, 0.65
            )
            patch = bpy.data.materials.get("Illustrative manhole patch") or material(
                "Illustrative manhole patch", (0.085, 0.085, 0.082), 0.85
            )
            if not lid_iron.node_tree.nodes.get("Tetragon lid pattern"):
                l_nodes, l_links = lid_iron.node_tree.nodes, lid_iron.node_tree.links
                l_pattern = l_nodes.new("ShaderNodeTexChecker")
                l_pattern.name = "Tetragon lid pattern"
                l_pattern.inputs["Scale"].default_value = 18.0
                l_links.new(l_nodes.new("ShaderNodeNewGeometry").outputs["Position"],
                            l_pattern.inputs["Vector"])  # fmt: skip
                l_bump = l_nodes.new("ShaderNodeBump")
                l_bump.inputs["Distance"].default_value = 0.003
                l_bump.inputs["Strength"].default_value = 0.6
                l_links.new(l_pattern.outputs["Fac"], l_bump.inputs["Height"])
                l_links.new(l_bump.outputs["Normal"], l_nodes["Principled BSDF"].inputs["Normal"])
            for mi in range(int(elen // 35.0)):
                t = (mi + 0.75) / max(1, int(elen // 35.0))
                mx = ax + (bx - ax) * t + nx * 2.4
                my = ay + (by - ay) * t + ny * 2.4
                lv, lf = [], []
                _capped_tube(
                    lv, lf, (mx, my, top_z - 0.004), (mx, my, top_z - 0.001), 0.48, 0.48, 28
                )
                mesh_object(f"Illustrative manhole patch {k_idx}.{mi}", lv, lf, patch, collection)
                lv, lf = [], []
                _capped_tube(
                    lv, lf, (mx, my, top_z - 0.004), (mx, my, top_z + 0.002), 0.32, 0.32, 28
                )
                mesh_object(f"Illustrative manhole lid {k_idx}.{mi}", lv, lf, lid_iron, collection)


def street_context(
    bounds,
    balconies,
    collection,
    mats,
    terrain_elevation=None,
    detail=False,
    road=True,
    pieces=(),
    photoreal=False,
    lib=None,
    courtyard_ground="paving",
):
    """Illustrative urban foreground, kept outside the CAD collection.

    The road, kerb and pavement strip run in front of the facade the balconies face (their
    mean outward direction, snapped to the nearest axis; -Y without balconies). A courtyard
    (`road` false) is paved ground only, or asphalt with `courtyard_ground` "asphalt". With
    `pieces` (tetragon.rendering.street_layout), the streets along the named facades instead."""
    x0, y0, z0, x1, y1, _ = bounds
    ground = min(0, z0) if terrain_elevation is None else terrain_elevation
    if pieces:
        street_surfaces(pieces, bounds, ground, mats, collection, photoreal=photoreal, lib=lib)
        return
    dx = sum(-math.sin(math.radians(b["rotation_deg"])) for b in balconies)
    dy = sum(math.cos(math.radians(b["rotation_deg"])) for b in balconies) if balconies else -1
    facing_x = abs(dx) > abs(dy)
    sign = math.copysign(1, dx if facing_x else dy)
    # Distances in front of the foremost balcony facade, measured along the facing direction.
    facade = max(
        (sign * b["origin_m"][0 if facing_x else 1] for b in balconies),
        default=-y0,
    )
    start, end = (y0, y1) if facing_x else (x0, x1)

    def at(ahead, along):
        u = sign * (facade + ahead)
        return (u, along) if facing_x else (along, u)

    def span(length, depth):
        return (depth, length) if facing_x else (length, depth)

    paving = material("Illustrative grey pavement", (0.38, 0.39, 0.37), 0.9)
    asphalt = material("Illustrative asphalt", (0.055, 0.059, 0.06), 0.95)
    if detail:
        # 600 x 400 concrete slabs with joints and per-slab shade; grained asphalt.
        paving = textured(
            "Illustrative concrete paving",
            [(0.2, 0.2, 0.19), (0.27, 0.27, 0.25), (0.1, 0.1, 0.095)],
            0.6,
            0.4,
            0.006,
            0.003,
        )
        grain(asphalt, mottle=0.15, scale=0.5, bump=0.5)
    paving = mats.get("paving", paving)
    if not road and courtyard_ground == "asphalt":
        scanned = (
            lib.load_pbr_material(
                "Scanned courtyard asphalt / illustrative",
                "asphalt",
                photoreal=True,
                role="asphalt",
            )
            if photoreal and lib is not None
            else None
        )
        paving = scanned or asphalt
    kerb = material("Illustrative granite kerb", (0.33, 0.34, 0.32), 0.8)
    ground_span = max(200.0, max(x1 - x0, y1 - y0) + 900.0)
    box(
        "Illustrative urban ground",
        ((x0 + x1) / 2, (y0 + y1) / 2, ground - 0.16),
        (ground_span, ground_span, 0.30),
        paving,
        collection,
    )
    if not road:
        return
    box(
        "Illustrative street",
        (*at(6.4, (start + end) / 2), ground - 0.01),
        (*span(200, 7), 0.04),
        asphalt,
        collection,
    )
    # Metric paving joints and a raised granite kerb. No surveyed road boundary implied.
    for i in range(-16, int((end - start) / 0.6) + 17):
        along = start + i * 0.6
        for j in range(5):
            box(
                "Illustrative pavement slab",
                (*at(0.3 + j * 0.6, along), ground + 0.02),
                (0.594, 0.594, 0.045),
                paving,
                collection,
            )
        box(
            "Illustrative kerb",
            (*at(3.06, along), ground - 0.01),
            (*span(0.594, 0.15), 0.16),
            kerb,
            collection,
        )


def recoloured(mat, color, cache, scale=1.0):
    """A copy of a context finish in a neighbour's own colour (#rrggbb, sRGB, times `scale` in
    linear light): every stop of its seeded palette and every unlinked base tint set to it, so
    its weathering, tone and grain still vary it. One copy per finish, colour and scale."""
    key = (mat.name, color, scale)
    if key not in cache:
        rgb = tuple(v * scale for v in hex_linear(color))
        copy = mat.copy()
        copy.name = f"{mat.name} {color}" + (f" x{scale:g}" if scale != 1 else "")
        for node in copy.node_tree.nodes:
            if node.type == "VALTORGB" and node.label == "Tetragon palette":
                for stop in node.color_ramp.elements:
                    stop.color = (*rgb, 1)
            elif (
                node.type == "VECT_MATH"
                and node.operation == "SCALE"
                and not node.inputs[0].is_linked
            ):
                node.inputs[0].default_value = rgb
        cache[key] = copy
    return cache[key]


# ---- Real neighbours: the layout, in plain Python (seeded per building, tested outside Blender) --

NEIGHBOUR_FACADES = ("red_brick", "yellow_brick", "light_render", "dark_render")
# Copenhagen's 1900-1930 blocks in scene-linear light: red and yellow facing brick (the joints
# lighten them further), and a light and a dark lime render.
NEIGHBOUR_COLOURS = {
    "red_brick": (0.2, 0.05, 0.03),
    "yellow_brick": (0.42, 0.29, 0.135),
    "light_render": (0.5, 0.455, 0.37),
    "dark_render": (0.16, 0.145, 0.125),
}
NEIGHBOUR_ROOFS = {
    "tile": ((0.17, 0.048, 0.026), (0.13, 0.044, 0.028), (0.2, 0.062, 0.032), (0.11, 0.05, 0.036)),
    "slate": ((0.036, 0.04, 0.046), (0.05, 0.052, 0.056), (0.042, 0.045, 0.05)),
}


def facade_kind(swatch):
    """The facade a colour (#rrggbb, sRGB) reads as: a grey is a light or dark render, a warm
    colour red brick below a hue of 26 degrees and yellow brick above it."""
    r, g, b = (int(swatch[i : i + 2], 16) for i in (1, 3, 5))
    high, low = max(r, g, b), min(r, g, b)
    light = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255
    if high == 0 or (high - low) / high < 0.12:
        return "light_render" if light > 0.42 else "dark_render"
    if high != r:
        return "light_render" if light > 0.42 else "dark_render"
    hue = 60 * (g - b) / (high - low)
    return "red_brick" if hue < 26 else "yellow_brick"


def neighbour_style(building):
    """A neighbour's character, the same every render: its facade (ContextHints' material, else
    the kind its colour reads as, else drawn: red brick 42 %, yellow brick 28 %, light render
    20 %, dark render 10 %), its roof, ground floor (a shop for 55 %), storey heights,
    window size and frame colour, karnapper (40 %) and balconies (35 % of street faces, 55 % of
    yard faces). ContextHints' colour is the facade's exactly; a wall_color (a photo's mean,
    shade and haze in it) picks the kind and tints the kind's own colour a fifth of the way to it."""
    hints = building.get("hints") or {}
    rng = random.Random(f"{building['id']}:style")
    draws = [rng.random() for _ in range(8)]
    colour = hints.get("color")
    tint = building.get("wall_color")
    kind = hints.get("material") or (facade_kind(colour or tint) if colour or tint else None)
    if kind is None:
        kind = NEIGHBOUR_FACADES[(draws[0] >= 0.42) + (draws[0] >= 0.7) + (draws[0] >= 0.9)]
    roof = hints.get("roof")
    if roof is None and building.get("roof_color"):
        r, g, b = (int(building["roof_color"][i : i + 2], 16) for i in (1, 3, 5))
        roof = "tile" if r > g + 12 and r > b + 12 else "slate"
    roof = roof or ("tile" if draws[1] < 0.62 else "slate")
    shop = hints.get("shop_ground_floor")
    shop = draws[2] < 0.55 if shop is None else shop
    bays = hints.get("bays")
    bays = draws[3] < 0.4 if bays is None else bays
    return dict(
        kind=kind,
        colour=colour,
        tint=tint,
        roof=roof,
        roof_index=int(draws[5] * len(NEIGHBOUR_ROOFS[roof])),
        shop=shop,
        bays=bays,
        balcony_draw=draws[6],
        storeys=hints.get("storeys"),
        ground_floor=rng.uniform(3.4, 4.0) if shop else rng.uniform(3.0, 3.45),
        storey=rng.uniform(2.85, 3.15),
        plinth=rng.uniform(0.45, 0.8),
        pitch=rng.uniform(2.6, 3.2),
        window_w=rng.uniform(1.0, 1.25),
        window_h=rng.uniform(1.55, 1.85),
        reveal=rng.uniform(0.16, 0.24),
        dark_frames=rng.random() < 0.22,
        mullion=rng.random() < 0.8,
        transom=rng.random() < 0.7,
        cornice="corbel" if kind.endswith("brick") else "moulded",
        door=rng.randrange(4),
        upper_band=rng.random() < 0.5,
    )


def facade_rgb(style):
    """A neighbour's facade colour in scene-linear RGB (see neighbour_style)."""
    if style["colour"]:
        return hex_linear(style["colour"])
    own = NEIGHBOUR_COLOURS[style["kind"]]
    if style["tint"]:
        return tuple(0.8 * a + 0.2 * b for a, b in zip(own, hex_linear(style["tint"]), strict=True))
    return own


def storey_levels(style, ground, top):
    """The floor levels from the ground floor up, under a 0.7 m cornice zone: the style's
    ground floor, then equal storeys near its storey height (or ContextHints' storey count)."""
    height = top - ground
    gf = min(style["ground_floor"], max(height - 0.7, 2.4))
    rest = height - gf - 0.7
    if style.get("storeys"):
        upper = max(style["storeys"] - 1, 0)
        if upper and rest / upper < 2.4:
            upper = max(int(rest / 2.4), 0)
    else:
        upper = max(int(rest / style["storey"] + 0.5), 0)
    if upper and rest / upper < 2.4:
        upper -= 1
    storey = rest / upper if upper else 0.0
    return [ground] + [ground + gf + k * storey for k in range(upper)] + [top - 0.7]


def wall_pieces(length, z0, z1, openings):
    """A wall face from 0 to `length` along and z0 to z1 up, less the openings ((u0, u1, za, zb),
    not overlapping): the solid rectangles left, banded at every opening's top and bottom."""
    cuts = sorted({z0, z1} | {z for o in openings for z in o[2:] if z0 < z < z1})
    pieces = []
    for za, zb in zip(cuts, cuts[1:], strict=False):
        across = sorted((o[0], o[1]) for o in openings if o[2] <= za and o[3] >= zb)
        u = 0.0
        for u0, u1 in across:
            if u0 - u > 1e-6:
                pieces.append((u, u0, za, zb))
            u = max(u, u1)
        if length - u > 1e-6:
            pieces.append((u, length, za, zb))
    return pieces


def facade_plan(
    style, length, ground, top, street, seed, ends=(False, False), upper_only=False, levels_top=None
):
    """One dressed wall of a real neighbour, `length` m long from the ground to its eave (top):
    its window axes and openings, karnapper and balconies, downpipes and bands, all seeded.
    `street` faces get a shop ground floor (glazing per axis, a fascia, a shop door each two or
    three axes) or a house's (windows and an entrance door with a fanlight); yard faces a back
    door. `ends`: whether each end turns a free corner (else it meets a party wall).
    `upper_only` (a bay registered apart) keeps only the upper storeys' windows, on the storeys
    of a wall up to `levels_top` (its parent's eave). None for a wall too small to dress."""
    if length < 2.2 or top - ground < 3.5:
        return None
    rng = random.Random(seed)
    levels = storey_levels(style, ground, levels_top or top)
    floors = levels[:-1]
    margin = 0.35 if upper_only else max(0.85, style["pitch"] * 0.38)
    span = length - 2 * margin
    axes = int(span / style["pitch"] + 0.5) if span > style["window_w"] + 0.3 else 0
    if not axes and length >= style["window_w"] + 0.7:
        axes, margin, span = 1, (length - style["window_w"] - 0.4) / 2, style["window_w"] + 0.4
    pitch = span / axes if axes else 0.0
    width = min(style["window_w"], pitch - 0.45) if axes else 0.0
    centres = [margin + (i + 0.5) * pitch for i in range(axes)]
    plan = dict(
        levels=levels,
        centres=centres,
        width=width,
        openings=[],
        bays=[],
        balconies=[],
        fascias=[],
        pipes=[],
        bands=[] if upper_only else [levels[1] if len(levels) > 2 else None],
        plinth=None if upper_only else ground + style["plinth"],
    )
    plan["bands"] = [b for b in plan["bands"] if b is not None]
    if style["upper_band"] and len(floors) > 3 and not upper_only:
        plan["bands"].append(floors[-1])
    if width < 0.55:
        plan["centres"], centres = [], []
    # Karnapper on street faces of three storeys or more and three axes or more: one over the
    # middle axis, or two a fifth in from the ends; from the first floor to the eave.
    bay_axes = set()
    if street and style["bays"] and not upper_only and len(centres) >= 3 and len(floors) >= 3:
        if len(centres) < 6:
            bay_axes = {len(centres) // 2}
        else:
            k = max(1, round(len(centres) * 0.2))
            bay_axes = {k, len(centres) - 1 - k}
        depth = rng.uniform(0.55, 0.85)
        for i in sorted(bay_axes):
            half = width / 2 + 0.25 + depth
            plan["bays"].append(
                (centres[i] - half, centres[i] + half, depth, floors[1] - 0.35, top)
            )
    # Balconies: one or two axes clear of the karnapper and the ends, every upper storey.
    balcony_axes = set()
    share = 0.35 if street else 0.55
    free = [i for i in range(1, len(centres) - 1) if i not in bay_axes]
    if style["balcony_draw"] < share and free and len(floors) >= 2 and not upper_only:
        count = 1 if len(free) < 4 else 2
        picks = [free[len(free) // 2]] if count == 1 else [free[0], free[-1]]
        depth = rng.uniform(0.9, 1.1) if street else rng.uniform(1.0, 1.3)
        for i in picks:
            balcony_axes.add(i)
            for z in floors[1:]:
                plan["balconies"].append(
                    (centres[i] - width / 2 - 0.45, centres[i] + width / 2 + 0.45, z, depth)
                )
    # Upper storeys: a window per axis (a door on a balcony), none behind a karnap.
    for k, z in enumerate(floors[1:], start=1):
        nxt = levels[k + 1]
        sill = z + (0.8 if k == 1 else 0.85)
        head = min(sill + style["window_h"], nxt - 0.35)
        if head - sill < 0.9:
            continue
        for i, c in enumerate(centres):
            if i in bay_axes:
                continue
            kind, bottom = ("balcony_door", z + 0.05) if i in balcony_axes else ("window", sill)
            plan["openings"].append((kind, c - width / 2, c + width / 2, bottom, head))
    if upper_only:
        plan["pipes"] = []
        return plan
    if not centres:
        return _with_pipes(plan, length, ground, top, ends, rng)
    # The ground floor.
    gf_top = levels[1] if len(levels) > 2 else top - 0.7
    plinth = plan["plinth"]
    if street and style["shop"]:
        # Shops of two or three axes, each with its door in the middle and a signless fascia
        # over its glazing; the stair's entrance door at one axis.
        unit, units = [], []
        for i in range(len(centres)):
            unit.append(i)
            if len(unit) == (2 if rng.random() < 0.5 else 3) or i == len(centres) - 1:
                units.append(unit)
                unit = []
        entrance = rng.randrange(len(centres))
        head = gf_top - 0.75
        for unit in units:
            shop_door = unit[len(unit) // 2] if len(unit) > 1 else None
            for i in unit:
                c, half = centres[i], pitch / 2 - 0.28
                if i == entrance:
                    plan["openings"].append(("entrance", c - 0.62, c + 0.62, ground + 0.12, head))
                elif i == shop_door:
                    plan["openings"].append(("shop_door", c - 0.55, c + 0.55, ground + 0.1, head))
                else:
                    plan["openings"].append(("shop", c - half, c + half, plinth, head))
            u0 = centres[unit[0]] - pitch / 2 + 0.15
            u1 = centres[unit[-1]] + pitch / 2 - 0.15
            plan["fascias"].append((u0, u1, gf_top - 0.68, gf_top - 0.3))
    else:
        doors = max(1, int(length / 14.0)) if length >= 6.0 else 0
        picks = {int((k + 0.5) * len(centres) / doors) for k in range(doors)} if doors else set()
        sill = max(plinth + 0.45, ground + 1.05)
        head = min(sill + style["window_h"], gf_top - 0.35)
        for i, c in enumerate(centres):
            if i in picks:
                kind = "entrance" if street else "back_door"
                plan["openings"].append(
                    (kind, c - 0.6, c + 0.6, ground + 0.12, min(ground + 2.95, gf_top - 0.45))
                )
            elif head - sill >= 0.9:
                plan["openings"].append(("window", c - width / 2, c + width / 2, sill, head))
    return _with_pipes(plan, length, ground, top, ends, rng)


def _with_pipes(plan, length, ground, top, ends, rng):
    """Downpipes: by each free corner and at the start (where it meets its neighbour), and one
    between axes every 14-18 m along a long wall."""
    pipes = [0.3]
    if ends[1]:
        pipes.append(length - 0.3)
    centres = plan["centres"]
    if len(centres) >= 2:
        every = rng.uniform(14.0, 18.0)
        mids = [(a + b) / 2 for a, b in zip(centres, centres[1:], strict=False)]
        last = 0.3
        for u in mids:
            if u - last >= every and length - u >= 4.0:
                pipes.append(u)
                last = u
    taken = [(b[0] - 0.15, b[1] + 0.15) for b in plan["bays"]]
    taken += [(b[0] - 0.15, b[1] + 0.15) for b in plan["balconies"]]
    plan["pipes"] = [u for u in pipes if not any(a < u < b for a, b in taken)]
    return plan


def roof_plan(style, length, top, ridge, run, street, seed, centres=(), ends=(False, False)):
    """Dormers and skylights on one roof slope over a dressed wall, `run` m deep to its ridge
    line: dormers over every second window axis on most street slopes (half the yard ones),
    two metres or more from the ends; a few skylights between them. A free end (`ends`) is
    hipped, so nothing comes nearer it than its own depth up the slope (the hip runs in at 45
    degrees in plan); a party end is a gable. Each dormer (u0, u1, depth of its face into the
    slope, its height); each skylight (u0, u1, s0, s1) up the slope."""
    rise = ridge - top
    if rise < 1.8 or run < 1.5 or length < 6.0:
        return dict(dormers=[], skylights=[])
    rng = random.Random(seed)
    slope = rise / run

    def clear_of_hips(u0, u1, depth):
        return u0 >= (depth + 0.3 if ends[0] else 0.5) and u1 <= length - (
            depth + 0.3 if ends[1] else 0.5
        )

    dormers = []
    if rng.random() < (0.75 if street else 0.45) and rise >= 2.4:
        width = rng.uniform(1.3, 1.6)
        height = min(rng.uniform(1.45, 1.75), rise * 0.6)
        inset = rng.uniform(0.5, 0.8)
        back = (inset * slope + height) / slope + 0.25  # where its roof meets the slope
        axes = [c for c in centres if 2.0 <= c <= length - 2.0][::2] or (
            [length / 2] if length >= 8 else []
        )
        for c in axes:
            u0, u1 = c - width / 2, c + width / 2
            if (inset + 0.3) * slope + height < rise - 0.4 and clear_of_hips(u0, u1, back):
                dormers.append((u0, u1, inset, height))
    skylights = []
    across = 0.98 / math.sqrt(1 + slope * slope)  # a 0.98 m skylight's plan depth
    for _ in range(rng.randint(0, 3)):
        u = rng.uniform(1.5, length - 1.5)
        s0 = rng.uniform(0.9, max(0.9, run - 0.5 - across))
        clear = not any(d[0] - 0.8 < u < d[1] + 0.8 for d in dormers) and not any(
            s[0] - 0.8 < u < s[1] + 0.8 for s in skylights
        )
        if clear and s0 + across < run - 0.3 and clear_of_hips(u - 0.28, u + 0.28, s0 + across):
            skylights.append((u - 0.28, u + 0.28, s0, s0 + across))
    return dict(dormers=dormers, skylights=skylights)


def _ring_area(ring):
    return (
        sum(ring[i - 1][0] * ring[i][1] - ring[i][0] * ring[i - 1][1] for i in range(len(ring))) / 2
    )


def _segment_gap(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    t = (
        0.0
        if length < 1e-12
        else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length))
    )
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _touching(a, b, gap=0.5):
    """Whether two rings touch: a corner of either within `gap` of an edge of the other."""
    for ring, other in ((a, b), (b, a)):
        for p in ring:
            if any(_segment_gap(p, other[i - 1], other[i]) < gap for i in range(len(other))):
                return True
    return False


def _ring_box(ring, pad=0.0):
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    return (min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad)


def _boxes_meet(a, b):
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def bay_parts(buildings):
    """Bays registered as buildings of their own (GeoDanmark outlines a karnap apart): a small
    outline, under 35 m2 and under 1.8 m deep, touching a building three times its area or
    more along a party edge. Returns {its id: the parent's id}, so it is built as the parent's
    karnap (from its first floor, in its finish) rather than a box standing proud of it."""
    areas = {b["id"]: abs(_ring_area(b["ring"])) for b in buildings}
    boxes = {b["id"]: _ring_box(b["ring"], 0.5) for b in buildings}
    out = {}
    for b in buildings:
        ring, n = b["ring"], len(b["ring"])
        area = areas[b["id"]]
        longest = max(math.dist(ring[i], ring[(i + 1) % n]) for i in range(n))
        if area >= 35.0 or area / max(longest, 1e-6) >= 1.8 or not any(b["party"]):
            continue
        parents = [
            o
            for o in buildings
            if o["id"] != b["id"]
            and areas[o["id"]] >= 3 * area
            and _boxes_meet(boxes[o["id"]], boxes[b["id"]])
            and _touching(ring, o["ring"], 0.35)
        ]
        if parents:
            out[b["id"]] = max(parents, key=lambda o: areas[o["id"]])["id"]
    return out


def open_behind_bays(buildings, parts):
    """The buildings with the party flags behind their own registered bays (bay_parts) cleared:
    the wall behind a karnap is the parent's street wall, dressed below the karnap, not a
    party wall."""
    rings = {}
    for child, parent in parts.items():
        rings.setdefault(parent, []).append(next(b for b in buildings if b["id"] == child)["ring"])
    out = []
    for b in buildings:
        bays = rings.get(b["id"])
        if not bays:
            out.append(b)
            continue
        ring, n = b["ring"], len(b["ring"])
        party = list(b["party"])
        for i in range(n):
            a, c = ring[i], ring[(i + 1) % n]
            mid = ((a[0] + c[0]) / 2, (a[1] + c[1]) / 2)
            if party[i] and any(
                min(_segment_gap(mid, r[k - 1], r[k]) for k in range(len(r))) < 0.35 for r in bays
            ):
                party[i] = False
        out.append({**b, "party": party})
    return out


def street_faces(buildings, subject_box=None, only=None, rays=24, reach=150.0):
    """Which walls face a street rather than a yard, per building {id: [bool per ring edge]}:
    from a point a metre out from the wall's middle, rays in `rays` directions; a yard is
    walled in by its own block (the buildings touching it, and the subject if it touches them),
    so 75 % or more of the rays meet the block within `reach` m; a street opens onto other
    blocks or the distance. Party walls and walls under 2.2 m are neither (False). `only`
    (ids) limits the answer to those buildings; every building still walls in or blocks."""
    ids = [b["id"] for b in buildings]
    boxes = {b["id"]: _ring_box(b["ring"]) for b in buildings}
    parent = {i: i for i in ids}

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for k, a in enumerate(buildings):
        for b in buildings[k + 1 :]:
            if _boxes_meet(_ring_box(a["ring"], 0.5), boxes[b["id"]]) and _touching(
                a["ring"], b["ring"]
            ):
                parent[root(a["id"])] = root(b["id"])
    subject_blocks = set()
    obstacles = [(b["id"], boxes[b["id"]], b["ring"]) for b in buildings]
    if subject_box is not None:
        x0, y0, x1, y1 = subject_box
        ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        for b in buildings:
            if _boxes_meet(_ring_box(b["ring"], 0.6), (x0, y0, x1, y1)):
                subject_blocks.add(root(b["id"]))
        obstacles.append((None, (x0, y0, x1, y1), ring))
    directions = [
        (math.cos(2 * math.pi * k / rays), math.sin(2 * math.pi * k / rays)) for k in range(rays)
    ]

    def first(p, d):
        best, who = reach, False
        for owner, box, ring in obstacles:
            # Slab test against the box before its edges.
            t0, t1 = 0.0, best
            hit = True
            for axis in (0, 1):
                if abs(d[axis]) < 1e-12:
                    if not box[axis] <= p[axis] <= box[axis + 2]:
                        hit = False
                        break
                    continue
                ta, tb = (box[axis] - p[axis]) / d[axis], (box[axis + 2] - p[axis]) / d[axis]
                t0, t1 = max(t0, min(ta, tb)), min(t1, max(ta, tb))
                if t0 > t1:
                    hit = False
                    break
            if not hit:
                continue
            for i in range(len(ring)):
                (ax, ay), (bx, by) = ring[i - 1], ring[i]
                ex, ey = bx - ax, by - ay
                den = d[0] * ey - d[1] * ex
                if abs(den) < 1e-12:
                    continue
                t = ((ax - p[0]) * ey - (ay - p[1]) * ex) / den
                s = ((ax - p[0]) * d[1] - (ay - p[1]) * d[0]) / den
                if 1e-6 < t < best and 0.0 <= s <= 1.0:
                    best, who = t, owner
        return who

    out = {}
    for b in buildings:
        if only is not None and b["id"] not in only:
            continue
        ring, n = b["ring"], len(b["ring"])
        ccw = _ring_area(ring) > 0
        block = root(b["id"])
        flags = []
        for i in range(n):
            (ax, ay), (bx, by) = ring[i], ring[(i + 1) % n]
            length = math.hypot(bx - ax, by - ay)
            if b["party"][i] or length < 2.2:
                flags.append(False)
                continue
            tx, ty = (bx - ax) / length, (by - ay) / length
            nx, ny = (ty, -tx) if ccw else (-ty, tx)
            p = ((ax + bx) / 2 + nx, (ay + by) / 2 + ny)
            own = 0
            for d in directions:
                who = first(p, d)
                if who is not False and (
                    (who is None and block in subject_blocks)
                    or (who is not None and root(who) == block)
                ):
                    own += 1
            flags.append(own < 0.75 * rays)
        out[b["id"]] = flags
    return out


def massing_materials(ground, windows, photoreal=False):
    """Muted context finishes, subordinate to the subject: a light warm-grey render, each
    building a shade lighter or darker, and darker grey roofs. With windows, each building
    takes a muted facade colour (render, buff or yellow brick tones, all greyer than the
    subject's), its walls that are not party walls dark glass in light frames, and a darker
    plinth, so neighbours read as buildings rather than slabs."""

    def toned(name, rgb, roughness, spread):
        mat = material(name, rgb, roughness)
        nodes, links = mat.node_tree.nodes, mat.node_tree.links
        tone = nodes.new("ShaderNodeMapRange")
        tone.inputs["To Min"].default_value = 1 - spread
        tone.inputs["To Max"].default_value = 1 + spread
        links.new(nodes.new("ShaderNodeObjectInfo").outputs["Random"], tone.inputs["Value"])
        scale = nodes.new("ShaderNodeVectorMath")
        scale.operation = "SCALE"
        scale.inputs[0].default_value = rgb
        links.new(tone.outputs["Result"], scale.inputs["Scale"])
        links.new(scale.outputs["Vector"], nodes.get("Principled BSDF").inputs["Base Color"])
        return mat

    wall = toned("Context massing render - illustrative", (0.3, 0.285, 0.26), 0.9, 0.08)
    roof = toned("Context massing roof - illustrative", (0.09, 0.095, 0.1), 0.7, 0.12)
    if photoreal:
        # Authentic deep weathered Copenhagen historic roofs: dark natural slate, aged russet
        # Danish clay tiles, oxidized copper/zinc, and muted charcoal — never bright neon orange!
        roof["TetragonRole"] = "tile"
        r_nodes, r_links = roof.node_tree.nodes, roof.node_tree.links
        r_bsdf = r_nodes.get("Principled BSDF")
        r_info = next(n for n in r_nodes if n.type == "OBJECT_INFO")
        r_pal = r_nodes.new("ShaderNodeValToRGB")
        r_pal.label = "Tetragon palette"
        r_pal.color_ramp.interpolation = "CONSTANT"
        r_cols = [
            (0.055, 0.022, 0.014),  # deep weathered Danish russet clay tile
            (0.026, 0.030, 0.035),  # dark natural charcoal slate
            (0.044, 0.048, 0.054),  # medium weathered slate
            (0.034, 0.056, 0.048),  # deep patinated historic copper/zinc roof
            (0.048, 0.020, 0.013),  # aged dark red-brown clay
            (0.034, 0.036, 0.040),  # dark weathered bitumen/slate
        ]
        r_el = r_pal.color_ramp.elements
        r_el[0].color, r_el[1].position = (*r_cols[0], 1), 1 / len(r_cols)
        r_el[1].color = (*r_cols[1], 1)
        for idx_c, col in enumerate(r_cols[2:], start=2):
            r_el.new(idx_c / len(r_cols)).color = (*col, 1)
        r_links.new(r_info.outputs["Random"], r_pal.inputs["Fac"])
        r_scale = next(n for n in r_nodes if n.type == "VECT_MATH")
        r_links.new(r_pal.outputs["Color"], r_scale.inputs[0])
        r_geom = r_nodes.new("ShaderNodeNewGeometry")
        r_n = r_nodes.new("ShaderNodeTexNoise")
        r_n.inputs["Scale"].default_value = 3.5
        r_n.inputs["Detail"].default_value = 4.0
        r_links.new(r_geom.outputs["Position"], r_n.inputs["Vector"])
        # Macro roof weathering patches so large neighbour roofs never read as flat plastic planes.
        r_mac = r_nodes.new("ShaderNodeTexNoise")
        r_mac.inputs["Scale"].default_value = 0.22
        r_mac.inputs["Detail"].default_value = 4.0
        r_links.new(r_geom.outputs["Position"], r_mac.inputs["Vector"])
        r_mg = r_nodes.new("ShaderNodeMapRange")
        r_mg.inputs["From Min"].default_value = 0.25
        r_mg.inputs["From Max"].default_value = 0.75
        r_mg.inputs["To Min"].default_value = 0.76
        r_mg.inputs["To Max"].default_value = 1.18
        r_links.new(r_mac.outputs["Fac"], r_mg.inputs["Value"])
        r_ms = r_nodes.new("ShaderNodeVectorMath")
        r_ms.operation = "SCALE"
        r_links.new(r_scale.outputs["Vector"], r_ms.inputs[0])
        r_links.new(r_mg.outputs["Result"], r_ms.inputs["Scale"])
        r_links.new(r_ms.outputs["Vector"], r_bsdf.inputs["Base Color"])
        # Tile and slate courses: level saw-tooth bands about 0.31 m apart on every slope (a
        # Z-banded wave at scale 1 repeats every 2 pi / 20 m), over the weathered grain.
        r_w = r_nodes.new("ShaderNodeTexWave")
        r_w.wave_type = "BANDS"
        r_w.bands_direction = "Z"
        r_w.wave_profile = "SAW"
        r_w.inputs["Scale"].default_value = 1.0
        r_w.inputs["Distortion"].default_value = 0.4
        r_links.new(r_geom.outputs["Position"], r_w.inputs["Vector"])
        r_h = r_nodes.new("ShaderNodeMath")
        r_h.operation = "MULTIPLY_ADD"
        r_links.new(r_w.outputs["Fac"], r_h.inputs[0])
        r_h.inputs[1].default_value = 0.7
        r_links.new(r_n.outputs["Fac"], r_h.inputs[2])
        # Matte fired clay and slate: a lower specular keeps slopes from washing out pale
        # against the sky at grazing angles.
        r_bsdf.inputs["Specular IOR Level"].default_value = 0.3
        r_bsdf.inputs["Roughness"].default_value = 0.80
        r_b = r_nodes.new("ShaderNodeBump")
        r_b.inputs["Distance"].default_value = 0.02
        r_b.inputs["Strength"].default_value = 0.65
        r_links.new(r_h.outputs[0], r_b.inputs["Height"])
        r_links.new(r_b.outputs["Normal"], r_bsdf.inputs["Normal"])

    gable = wall
    if windows:
        gable = wall.copy()
        gable.name = "Context massing facade - illustrative"
        nodes, links = gable.node_tree.nodes, gable.node_tree.links
        palette = nodes.new("ShaderNodeValToRGB")
        palette.label = "Tetragon palette"
        palette.color_ramp.interpolation = "CONSTANT"
        colours = (
            [
                (0.115, 0.048, 0.032),  # classic Copenhagen weathered red-brown brick
                (0.165, 0.125, 0.078),  # warm historic yellow/ochre Copenhagen brick
                (0.135, 0.128, 0.116),  # weathered medium-grey lime render
                (0.175, 0.148, 0.115),  # aged warm Copenhagen sandstone plaster
                (0.095, 0.052, 0.038),  # deep aged burgundy-brown brick
                (0.145, 0.118, 0.088),  # muted weathered ochre-buff masonry
            ]
            if photoreal
            else [
                (0.36, 0.34, 0.3),  # light warm render
                (0.33, 0.29, 0.22),  # buff
                (0.3, 0.29, 0.27),  # grey render
                (0.31, 0.26, 0.18),  # yellow brick, greyed
                (0.42, 0.4, 0.36),  # pale render
                (0.26, 0.24, 0.21),  # grey-brown brick
            ]
        )
        elements = palette.color_ramp.elements
        elements[0].color, elements[1].position = (*colours[0], 1), 1 / len(colours)
        elements[1].color = (*colours[1], 1)
        for i, colour in enumerate(colours[2:], start=2):
            elements.new(i / len(colours)).color = (*colour, 1)
        info = next(n for n in nodes if n.type == "OBJECT_INFO")
        links.new(info.outputs["Random"], palette.inputs["Fac"])
        scale = next(n for n in nodes if n.type == "VECT_MATH")
        links.new(palette.outputs["Color"], scale.inputs[0])
        if photoreal:
            # Fine mineral render/masonry micro-grain + broad facade tonal drift on neighbours.
            gable["TetragonRole"] = "plaster"
            g_bsdf = nodes.get("Principled BSDF")
            g_geom = nodes.new("ShaderNodeNewGeometry")
            g_n = nodes.new("ShaderNodeTexNoise")
            g_n.inputs["Scale"].default_value = 24.0
            g_n.inputs["Detail"].default_value = 6.0
            links.new(g_geom.outputs["Position"], g_n.inputs["Vector"])
            # Broad weather variation modulates neighbour wall brightness naturally (±12%).
            g_var = nodes.new("ShaderNodeTexNoise")
            g_var.inputs["Scale"].default_value = 0.28
            g_var.inputs["Detail"].default_value = 3.0
            links.new(g_geom.outputs["Position"], g_var.inputs["Vector"])
            g_ramp = nodes.new("ShaderNodeValToRGB")
            g_ramp.color_ramp.elements[0].position = 0.25
            g_ramp.color_ramp.elements[0].color = (0.84, 0.82, 0.79, 1.0)
            g_ramp.color_ramp.elements[1].position = 0.78
            g_ramp.color_ramp.elements[1].color = (1.06, 1.05, 1.02, 1.0)
            links.new(g_var.outputs["Fac"], g_ramp.inputs[0])
            g_mul = nodes.new("ShaderNodeMix")
            g_mul.data_type = "RGBA"
            g_mul.blend_type = "MULTIPLY"
            g_mul.inputs[0].default_value = 1.0
            links.new(scale.outputs["Vector"], g_mul.inputs[6])
            links.new(g_ramp.outputs["Color"], g_mul.inputs[7])
            # Brick-toned neighbours (the palette's brick and masonry entries) get a stretcher
            # bond in metre UVs: 240 x 65 mm courses, each brick a little lighter or darker,
            # light lime mortar sunk 4 mm; the rendered ones (grey and beige) stay smooth.
            brickiness = nodes.new("ShaderNodeValToRGB")
            brickiness.color_ramp.interpolation = "CONSTANT"
            weights = (1.0, 1.0, 0.0, 0.0, 1.0, 0.0)
            b_el = brickiness.color_ramp.elements
            b_el[0].color, b_el[1].position = (weights[0],) * 3 + (1,), 1 / len(weights)
            b_el[1].color = (weights[1],) * 3 + (1,)
            for i, w_b in enumerate(weights[2:], start=2):
                b_el.new(i / len(weights)).color = (w_b,) * 3 + (1,)
            links.new(info.outputs["Random"], brickiness.inputs["Fac"])
            bricks = nodes.new("ShaderNodeTexBrick")
            bricks.offset = 0.5
            bricks.inputs["Scale"].default_value = 1.0
            bricks.inputs["Brick Width"].default_value = 0.24
            bricks.inputs["Row Height"].default_value = 0.065
            bricks.inputs["Mortar Size"].default_value = 0.011
            bricks.inputs["Mortar Smooth"].default_value = 0.2
            bricks.inputs["Bias"].default_value = 0.0
            links.new(nodes.new("ShaderNodeTexCoord").outputs["UV"], bricks.inputs["Vector"])
            for socket, gain in (("Color1", 1.07), ("Color2", 0.86)):
                shade = nodes.new("ShaderNodeVectorMath")
                shade.operation = "SCALE"
                links.new(g_mul.outputs[2], shade.inputs[0])
                shade.inputs["Scale"].default_value = gain
                links.new(shade.outputs["Vector"], bricks.inputs[socket])
            bricks.inputs["Mortar"].default_value = (0.43, 0.415, 0.385, 1.0)
            b_mix = nodes.new("ShaderNodeMix")
            b_mix.data_type = "RGBA"
            links.new(brickiness.outputs["Color"], b_mix.inputs[0])
            links.new(g_mul.outputs[2], b_mix.inputs[6])
            links.new(bricks.outputs["Color"], b_mix.inputs[7])
            links.new(b_mix.outputs[2], g_bsdf.inputs["Base Color"])
            joint = nodes.new("ShaderNodeMath")
            joint.operation = "MULTIPLY"
            links.new(bricks.outputs["Fac"], joint.inputs[0])
            links.new(brickiness.outputs["Color"], joint.inputs[1])
            height = nodes.new("ShaderNodeMath")
            height.operation = "MULTIPLY_ADD"
            links.new(joint.outputs[0], height.inputs[0])
            height.inputs[1].default_value = -0.7
            links.new(g_n.outputs["Fac"], height.inputs[2])
            g_b = nodes.new("ShaderNodeBump")
            g_b.inputs["Distance"].default_value = 0.006
            g_b.inputs["Strength"].default_value = 0.55
            links.new(height.outputs[0], g_b.inputs["Height"])
            links.new(g_b.outputs["Normal"], g_bsdf.inputs["Normal"])
        # Wall UVs run in metres along the wall (u) and up (v = z). Each neighbour, by its
        # object's random number, takes its own rhythm, so a street reads as different houses
        # rather than one barracks, in storeys marked by stone string courses: bays 2.7-3.5 m,
        # storeys 2.85-3.25 m, windows 36-50 % of a bay wide and 1.45-1.85 m tall with a stone
        # sill, over a ground floor 3.4-4.0 m tall that is a shopfront (glass under a dark
        # fascia) for two in three of them. A bump round each pane reads as its reveal.
        # Painted, not modelled: context stays subordinate to the subject.
        wall = gable.copy()
        wall.name = "Context massing facade with windows - illustrative"
        nodes, links = wall.node_tree.nodes, wall.node_tree.links
        uv = nodes.new("ShaderNodeSeparateXYZ")
        links.new(nodes.new("ShaderNodeTexCoord").outputs["UV"], uv.inputs[0])
        rnd = nodes.new("ShaderNodeObjectInfo").outputs["Random"]

        def op(operation, *values):
            node = nodes.new("ShaderNodeMath")
            node.operation = operation
            for i, value in enumerate(values):
                if isinstance(value, int | float):
                    node.inputs[i].default_value = value
                else:
                    links.new(value, node.inputs[i])
            return node.outputs[0]

        def pick(low, high, salt):  # this building's value in [low, high]
            share = op("FRACT", op("MULTIPLY", rnd, salt))
            return op("MULTIPLY_ADD", share, high - low, low)

        def within(value, low, high):
            return op("MULTIPLY", op("GREATER_THAN", value, low), op("LESS_THAN", value, high))

        def both(*masks):
            out = masks[0]
            for mask in masks[1:]:
                out = op("MULTIPLY", out, mask)
            return out

        bay = pick(2.7, 3.5, 1.0)
        storey = pick(2.85, 3.25, 7.31)
        width = pick(0.36, 0.5, 13.7)  # of the bay
        tall = pick(1.45, 1.85, 3.97)
        shop_floor = pick(3.4, 4.0, 5.53)
        shop = op("LESS_THAN", pick(0.0, 1.0, 9.17), 0.67)
        house = op("SUBTRACT", 1.0, shop)
        z = op("SUBTRACT", uv.outputs["Y"], ground)
        across = op("FRACT", op("DIVIDE", uv.outputs["X"], bay))  # 0-1 across each bay
        half = op("MULTIPLY", width, 0.5)
        inset = op("DIVIDE", 0.06, bay)  # a 60 mm frame, as a share of the bay
        left, right = op("SUBTRACT", 0.5, half), op("ADD", 0.5, half)
        pane_l, pane_r = op("ADD", left, inset), op("SUBTRACT", right, inset)
        upper = op("GREATER_THAN", z, shop_floor)
        rise = op(
            "MULTIPLY", op("FRACT", op("DIVIDE", op("SUBTRACT", z, shop_floor), storey)), storey
        )
        head = op("ADD", tall, 0.85)
        frames = both(upper, within(across, left, right), within(rise, 0.85, head))
        panes = both(
            upper, within(across, pane_l, pane_r), within(rise, 0.91, op("SUBTRACT", head, 0.06))
        )
        sills = both(
            upper,
            within(across, op("SUBTRACT", left, inset), op("ADD", right, inset)),
            within(rise, 0.77, 0.85),
        )
        # The ground floor: a shopfront and its fascia, or a house's windows.
        g_head = op("ADD", tall, 0.95)
        g_frames = both(house, within(across, left, right), within(z, 0.95, g_head))
        g_panes = both(
            house, within(across, pane_l, pane_r), within(z, 1.01, op("SUBTRACT", g_head, 0.06))
        )
        fascia = both(
            shop, within(z, op("SUBTRACT", shop_floor, 0.62), op("SUBTRACT", shop_floor, 0.18))
        )
        shopfront = both(
            shop, within(across, 0.07, 0.93), within(z, 0.35, op("SUBTRACT", shop_floor, 0.75))
        )
        glass = op("MAXIMUM", op("MAXIMUM", panes, g_panes), shopfront)
        # A stone string course under each storey and a deeper one over the ground floor, as
        # Copenhagen's blocks have, so the facade reads in storeys, not as a grid of holes.
        courses = op(
            "MAXIMUM",
            both(upper, within(rise, op("SUBTRACT", storey, 0.12), storey)),
            within(z, op("SUBTRACT", shop_floor, 0.16), op("ADD", shop_floor, 0.06)),
        )

        bsdf = nodes.get("Principled BSDF")
        colour, rough = bsdf.inputs["Base Color"].links[0].from_socket, 0.9
        for mask, tone, value in (
            (op("LESS_THAN", z, 0.4), (0.13, 0.13, 0.125, 1), 0.85),  # plinth
            (courses, (0.5, 0.48, 0.43, 1), 0.7),  # string courses
            (sills, (0.6, 0.58, 0.54, 1), 0.6),  # stone sills
            (op("MAXIMUM", frames, g_frames), (0.55, 0.54, 0.5, 1), 0.5),  # frames
            (fascia, (0.03, 0.032, 0.036, 1), 0.4),  # shop fascia
            (glass, (0.07, 0.08, 0.09, 1), 0.07),  # glass, reflecting the sky
        ):
            mix = nodes.new("ShaderNodeMix")
            mix.data_type = "RGBA"
            links.new(mask, mix.inputs[0])
            links.new(colour, mix.inputs[6])
            mix.inputs[7].default_value = tone
            colour = mix.outputs[2]
            gloss = nodes.new("ShaderNodeMix")
            gloss.data_type = "FLOAT"
            links.new(mask, gloss.inputs[0])
            if isinstance(rough, float):
                gloss.inputs[2].default_value = rough
            else:
                links.new(rough, gloss.inputs[2])
            gloss.inputs[3].default_value = value
            rough = gloss.outputs[0]
        links.new(colour, bsdf.inputs["Base Color"])
        links.new(rough, bsdf.inputs["Roughness"])
        # Reveals: each pane sits back, so its edges catch the light and the shade.
        reveal = nodes.new("ShaderNodeBump")
        reveal.inputs["Distance"].default_value = 0.05
        links.new(op("SUBTRACT", 1.0, glass), reveal.inputs["Height"])
        if bsdf.inputs["Normal"].is_linked:
            links.new(bsdf.inputs["Normal"].links[0].from_socket, reveal.inputs["Normal"])
        links.new(reveal.outputs["Normal"], bsdf.inputs["Normal"])
    return wall, gable, roof


class _Graph:
    """Shader-node arithmetic for a neighbour's finish: numbers set inputs, sockets link them."""

    def __init__(self, mat):
        self.nodes, self.links = mat.node_tree.nodes, mat.node_tree.links
        self.bsdf = self.nodes.get("Principled BSDF")

    def feed(self, socket, value):
        if isinstance(value, bpy.types.NodeSocket):
            self.links.new(value, socket)
        elif value is not None:
            socket.default_value = value

    def add(self, kind, inputs=(), **settings):
        node = self.nodes.new(kind)
        node.name = "Tetragon neighbour " + kind.removeprefix("ShaderNode")
        for key, value in settings.items():
            setattr(node, key, value)
        for key, value in inputs.items() if isinstance(inputs, dict) else enumerate(inputs):
            self.feed(node.inputs[key], value)
        return node

    def math(self, operation, a, b=0.0, c=None):
        node = self.add("ShaderNodeMath", (a, b) if c is None else (a, b, c), operation=operation)
        return node.outputs[0]

    def vector(self, operation, a, b):
        node = self.add("ShaderNodeVectorMath", operation=operation)
        self.feed(node.inputs[0], a)
        self.feed(node.inputs[3] if operation == "SCALE" else node.inputs[1], b)
        return node.outputs["Vector"]

    def ramp(self, value, low, high, to_low=0.0, to_high=1.0):
        node = self.add("ShaderNodeMapRange", (value, low, high, to_low, to_high))
        node.interpolation_type = "SMOOTHSTEP"
        return node.outputs["Result"]

    def noise(self, vector, scale, detail=2.0, roughness=0.5):
        node = self.add("ShaderNodeTexNoise", {"Vector": vector, "Scale": scale})
        node.inputs["Detail"].default_value = detail
        node.inputs["Roughness"].default_value = roughness
        return node.outputs["Fac"]

    def mix(self, factor, a, b):
        node = self.add("ShaderNodeMix", data_type="RGBA", clamp_factor=True)
        for index, value in ((0, factor), (6, a), (7, b)):
            self.feed(node.inputs[index], value)
        return node.outputs[2]

    def blend(self, factor, a, b):
        node = self.add("ShaderNodeMix", data_type="FLOAT", clamp_factor=True)
        for index, value in ((0, factor), (2, a), (3, b)):
            self.feed(node.inputs[index], value)
        return node.outputs[0]

    def bricks(self, vector, colours, mortar, width, row, joint, offset=0.5, frequency=2):
        node = self.add(
            "ShaderNodeTexBrick",
            {
                "Vector": vector,
                "Color1": colours[0],
                "Color2": colours[1],
                "Mortar": mortar,
                "Scale": 1.0,
                "Mortar Size": joint,
                "Mortar Smooth": 0.15,
                "Bias": 0.0,
                "Brick Width": width,
                "Row Height": row,
            },
            offset=offset,
            offset_frequency=frequency,
        )
        return node.outputs["Color"], node.outputs["Fac"]

    def bump(self, height, distance, strength=1.0):
        node = self.add("ShaderNodeBump", {"Height": height})
        node.inputs["Distance"].default_value = distance
        node.inputs["Strength"].default_value = strength
        self.links.new(node.outputs["Normal"], self.bsdf.inputs["Normal"])


def neighbour_facade(kind, rgb, ground, cache):
    """A real neighbour's wall finish (scene-linear `rgb`), one per kind and colour: brick in
    an English (block) bond, 240 x 54 mm bricks in 12 mm lime joints sunk 4 mm, each brick its
    own shade, or lime render with a fine grain; every building a shade lighter or darker by
    its object's random number. Weathered in the shader whatever RenderOptions.weathering is:
    soot patches, rain streaks down the wall and a darker, mottled splash zone up to a metre."""
    key = ("facade", kind, tuple(round(v, 4) for v in rgb))
    if key in cache:
        return cache[key]
    mat = material(f"Context neighbour {kind.replace('_', ' ')} - illustrative", rgb, 0.88)
    mat["TetragonRole"] = "plaster"
    g = _Graph(mat)
    uv = g.add("ShaderNodeTexCoord").outputs["UV"]
    position = g.add("ShaderNodeNewGeometry").outputs["Position"]
    z = g.add("ShaderNodeSeparateXYZ", (position,)).outputs["Z"]
    # Each building a shade lighter or darker, and a little warmer or cooler, than its kind.
    random_ = g.add("ShaderNodeObjectInfo").outputs["Random"]
    tone = g.math("MULTIPLY_ADD", random_, 0.26, 0.87)
    hue = g.mix(
        g.math("FRACT", g.math("MULTIPLY", random_, 7.3)),
        (1.07, 0.96, 0.9, 1),
        (0.93, 1.03, 1.08, 1),
    )
    base = g.vector("MULTIPLY", g.vector("SCALE", rgb, tone), hue)
    grain = g.ramp(g.noise(position, 38.0, 4.0), 0.3, 0.7, 0.94, 1.06)
    if kind.endswith("brick"):
        row, joint = 0.066, 0.012
        light, dark = g.vector("SCALE", base, 1.14), g.vector("SCALE", base, 0.8)
        mortar = (0.17, 0.16, 0.14, 1.0)
        # Stretcher courses (240 mm) under header courses (120 mm, set a quarter brick over).
        s_colour, s_joint = g.bricks(uv, (light, dark), mortar, 0.24, row, joint, 0.0, 2)
        h_colour, h_joint = g.bricks(uv, (dark, light), mortar, 0.12, row, joint, 0.5, 1)
        v = g.add("ShaderNodeSeparateXYZ", (uv,)).outputs["Y"]
        course = g.math("FLOORED_MODULO", g.math("FLOOR", g.math("DIVIDE", v, row)), 2.0)
        colour = g.mix(course, s_colour, h_colour)
        joints = g.blend(course, s_joint, h_joint)
        colour = g.vector("SCALE", colour, grain)
        g.feed(g.bsdf.inputs["Roughness"], g.blend(joints, 0.86, 0.95))
        g.bump(g.math("MULTIPLY_ADD", joints, -1.0, g.math("MULTIPLY", grain, 0.4)), 0.004, 0.7)
    else:
        colour = g.vector("SCALE", base, grain)
        g.bump(g.noise(position, 22.0, 5.0), 0.0025, 0.45)
    # Weathering: broad soot patches, streaks run down from every ledge, and a damp, splashed
    # foot of the wall.
    patches = g.ramp(g.noise(position, 0.14, 3.0), 0.3, 0.75, 0.84, 1.06)
    colour = g.vector("SCALE", colour, patches)
    stretched = g.vector("MULTIPLY", position, (4.5, 4.5, 0.28))
    streaks = g.ramp(g.noise(stretched, 1.0, 3.0, 0.6), 0.5, 0.78)
    colour = g.mix(
        g.math("MULTIPLY", streaks, 0.32), colour, g.vector("MULTIPLY", colour, (0.6, 0.58, 0.55))
    )
    splash = g.math(
        "MULTIPLY",
        g.ramp(z, ground + 0.1, ground + 1.0, 1.0, 0.0),
        g.ramp(g.noise(position, 3.5, 4.0), 0.3, 0.7, 0.45, 1.0),
    )
    colour = g.mix(
        g.math("MULTIPLY", splash, 0.5), colour, g.vector("MULTIPLY", colour, (0.55, 0.53, 0.5))
    )
    g.feed(g.bsdf.inputs["Base Color"], colour)
    cache[key] = mat
    return mat


def neighbour_roof(kind, rgb, cache):
    """A real neighbour's roof (scene-linear `rgb`): clay tiles 215 mm wide in 320 mm courses or
    slates 260 x 170 mm, each its own shade, half-bond, in metre UVs up the slope; each course
    lies over the one below (its lip a step in bump, a shadow beneath it), and soot and moss
    patch the roof. Every building a shade lighter or darker by its object's random number."""
    key = ("roof", kind, tuple(round(v, 4) for v in rgb))
    if key in cache:
        return cache[key]
    mat = material(f"Context neighbour {kind} roof - illustrative", rgb, 0.75)
    mat["TetragonRole"] = "tile"
    g = _Graph(mat)
    uv = g.add("ShaderNodeTexCoord").outputs["UV"]
    position = g.add("ShaderNodeNewGeometry").outputs["Position"]
    tone = g.math("MULTIPLY_ADD", g.add("ShaderNodeObjectInfo").outputs["Random"], 0.26, 0.87)
    base = g.vector("SCALE", rgb, tone)
    width, row = (0.215, 0.32) if kind == "tile" else (0.26, 0.17)
    light, dark = g.vector("SCALE", base, 1.08), g.vector("SCALE", base, 0.72)
    colour, gaps = g.bricks(uv, (light, dark), (0.01, 0.009, 0.008, 1.0), width, row, 0.008)
    v = g.add("ShaderNodeSeparateXYZ", (uv,)).outputs
    course = g.math("FRACT", g.math("DIVIDE", v["Y"], row))
    # The next course's lip shades the top of each course; each course thickens to its lip.
    lip = g.ramp(course, 0.78, 1.0, 1.0, 0.5)
    colour = g.vector("SCALE", colour, lip)
    height = g.math("SUBTRACT", 1.0, course)
    if kind == "tile":  # the pantile's wave across each tile
        wave = g.math("SINE", g.math("MULTIPLY", v["X"], 2 * math.pi / width))
        height = g.math("MULTIPLY_ADD", wave, 0.25, height)
    height = g.math("MULTIPLY_ADD", gaps, -0.6, height)
    patches = g.ramp(g.noise(position, 0.2, 4.0), 0.3, 0.75, 0.78, 1.12)
    colour = g.vector("SCALE", colour, g.ramp(g.noise(position, 0.045, 3.0), 0.3, 0.7, 0.8, 1.08))
    colour = g.vector("SCALE", colour, patches)
    moss = g.ramp(g.noise(position, 1.6, 5.0, 0.6), 0.62, 0.78, 0.0, 0.35)
    colour = g.mix(moss, colour, g.vector("MULTIPLY", colour, (0.55, 0.75, 0.45)))
    g.feed(g.bsdf.inputs["Base Color"], colour)
    g.bsdf.inputs["Roughness"].default_value = 0.78 if kind == "tile" else 0.6
    g.bsdf.inputs["Specular IOR Level"].default_value = 0.35
    g.bump(height, 0.025, 0.8)
    cache[key] = mat
    return mat


class NeighbourMesh:
    """A real neighbour's polygons in one mesh: quads, boxes and pipes in a wall's frame (its
    origin, `tang` along it, `out` away from it; u along, z up, d out), each with its material
    slot (CONTEXT_SLOTS)."""

    def __init__(self, vertices, faces, indices):
        self.vertices, self.faces, self.indices = vertices, faces, indices

    def poly(self, points, normal, slot):
        a, b, c = (Vector(q) for q in points[:3])
        if (b - a).cross(c - a).dot(normal) < 0:
            points = points[::-1]
        start = len(self.vertices)
        self.vertices.extend(tuple(q) for q in points)
        self.faces.append(tuple(range(start, start + len(points))))
        self.indices.append(slot)

    def box(self, frame, u0, u1, z0, z1, d0, d1, slot):
        orig, tang, out = frame
        start = len(self.vertices)
        for z in (z0, z1):
            for d in (d0, d1):
                for u in (u0, u1):
                    p = orig + tang * u + out * d
                    self.vertices.append((p.x, p.y, z))
        for q in (
            (0, 2, 3, 1),
            (4, 5, 7, 6),
            (0, 1, 5, 4),
            (2, 6, 7, 3),
            (0, 4, 6, 2),
            (1, 3, 7, 5),
        ):
            self.faces.append(tuple(start + k for k in q))
            self.indices.append(slot)

    def pipe(self, frame, u, d, z0, z1, radius, slot):
        """An eight-sided pipe, its axis plumb at (u, d)."""
        orig, tang, out = frame
        centre = orig + tang * u + out * d
        start = len(self.vertices)
        for z in (z0, z1):
            for k in range(8):
                a = 2 * math.pi * (k + 0.5) / 8
                self.vertices.append(
                    (centre.x + radius * math.cos(a), centre.y + radius * math.sin(a), z)
                )
        for k in range(8):
            j = (k + 1) % 8
            self.faces.append((start + k, start + j, start + 8 + j, start + 8 + k))
            self.indices.append(slot)

    def at(self, frame, u, z, d):
        orig, tang, out = frame
        p = orig + tang * u + out * d
        return (p.x, p.y, z)

    def beam(self, p0, p1, width, height, slot):
        """A box `width` wide and `height` deep lying along p0-p1 (a ridge or hip), its top
        `height` above the line."""
        p0, p1 = Vector(p0), Vector(p1)
        axis = (p1 - p0).normalized()
        side = axis.cross(Vector((0, 0, 1)))
        if side.length < 1e-6:
            return
        side.normalize()
        lift = side.cross(axis).normalized()
        start = len(self.vertices)
        for p in (p0, p1):
            for h in (-0.3 * height, 0.7 * height):
                for w in (-width / 2, width / 2):
                    q = p + side * w + lift * h
                    self.vertices.append((q.x, q.y, q.z))
        for q in (
            (0, 2, 3, 1),
            (4, 5, 7, 6),
            (0, 1, 5, 4),
            (2, 6, 7, 3),
            (0, 4, 6, 2),
            (1, 3, 7, 5),
        ):
            self.faces.append(tuple(start + k for k in q))
            self.indices.append(slot)


# Material slots of a real neighbour's mesh.
CONTEXT_SLOTS = (
    "facade", "gable", "roof", "trim", "frame", "glass", "dark", "plinth", "door", "zinc",
    "rail", "accent", "chimney",
)  # fmt: skip
SLOT = {name: i for i, name in enumerate(CONTEXT_SLOTS)}


def dress_opening(mesh, frame, kind, u0, u1, z0, z1, style):
    """An opening's reveals, glass, frames and sill or door, set back in a holed wall, and its
    lintel: a light stone sill and a brick-on-end (or moulded render) lintel over a window."""
    orig, tang, out = frame
    up = Vector((0, 0, 1))
    at = mesh.at
    shop = kind in ("shop", "shop_door")
    door = kind in ("entrance", "shop_door", "back_door")
    r = 0.13 if shop else 0.24 if door else style["reveal"]
    reveal = SLOT["facade"]
    mesh.poly(
        [at(frame, u0, z0, 0), at(frame, u0, z0, -r), at(frame, u0, z1, -r), at(frame, u0, z1, 0)],
        tang,
        reveal,
    )
    mesh.poly(
        [at(frame, u1, z0, 0), at(frame, u1, z1, 0), at(frame, u1, z1, -r), at(frame, u1, z0, -r)],
        -tang,
        reveal,
    )
    mesh.poly(
        [at(frame, u0, z1, 0), at(frame, u0, z1, -r), at(frame, u1, z1, -r), at(frame, u1, z1, 0)],
        -up,
        reveal,
    )
    mesh.poly(
        [at(frame, u0, z0, 0), at(frame, u1, z0, 0), at(frame, u1, z0, -r), at(frame, u0, z0, -r)],
        up,
        SLOT["plinth"] if door or shop else SLOT["trim"],
    )
    frame_slot = SLOT["dark"] if shop or style["dark_frames"] else SLOT["frame"]
    dg = -r * 0.7
    bar = 0.085 if shop else 0.06
    leaf_top = z1
    if door:
        # A panelled leaf (glazed in a shop) under a fanlight.
        leaf_top = z0 + min(2.25, z1 - z0 - 0.45) if z1 - z0 > 2.7 else z1
        leaf = SLOT["dark"] if kind == "shop_door" else SLOT["door"]
        dl = -r * 0.85
        mesh.poly(
            [
                at(frame, u0, z0, dl),
                at(frame, u1, z0, dl),
                at(frame, u1, leaf_top, dl),
                at(frame, u0, leaf_top, dl),
            ],
            out,
            leaf,
        )
        if kind == "shop_door":
            mesh.box(
                frame,
                u0 + 0.1,
                u1 - 0.1,
                z0 + 0.9,
                leaf_top - 0.12,
                dl + 0.005,
                dl + 0.012,
                SLOT["glass"],
            )
        else:
            half = (u1 - u0) / 2
            for a, b in ((u0, u0 + half), (u0 + half, u1)):
                for c, e in ((z0 + 0.2, z0 + 0.95), (z0 + 1.1, leaf_top - 0.15)):
                    if e - c > 0.2:
                        mesh.box(frame, a + 0.1, b - 0.1, c, e, dl, dl + 0.025, leaf)
            mesh.box(frame, u0 + half - 0.02, u0 + half + 0.02, z0, leaf_top, dl, dl + 0.03, leaf)
        if z1 - leaf_top > 0.2:
            mesh.box(frame, u0, u1, leaf_top, leaf_top + 0.08, dl - 0.01, dl + 0.04, frame_slot)
            mesh.poly(
                [
                    at(frame, u0, leaf_top, dg),
                    at(frame, u1, leaf_top, dg),
                    at(frame, u1, z1, dg),
                    at(frame, u0, z1, dg),
                ],
                out,
                SLOT["glass"],
            )
            for k in (1, 2):
                uc = u0 + (u1 - u0) * k / 3
                mesh.box(frame, uc - 0.02, uc + 0.02, leaf_top, z1, dg, dg + 0.035, frame_slot)
        mesh.box(frame, u0, u0 + 0.07, z0, z1, dl - 0.01, dl + 0.04, frame_slot)
        mesh.box(frame, u1 - 0.07, u1, z0, z1, dl - 0.01, dl + 0.04, frame_slot)
    else:
        mesh.poly(
            [
                at(frame, u0, z0, dg),
                at(frame, u1, z0, dg),
                at(frame, u1, z1, dg),
                at(frame, u0, z1, dg),
            ],
            out,
            SLOT["glass"],
        )
        fd0, fd1 = dg, dg + 0.045
        for a, b, c, e in (
            (u0, u0 + bar, z0, z1),
            (u1 - bar, u1, z0, z1),
            (u0, u1, z1 - bar, z1),
            (u0, u1, z0, z0 + bar),
        ):
            mesh.box(frame, a, b, c, e, fd0, fd1, frame_slot)
        if shop:
            panes = max(1, round((u1 - u0) / 1.4))
            for k in range(1, panes):
                uc = u0 + (u1 - u0) * k / panes
                mesh.box(frame, uc - 0.035, uc + 0.035, z0, z1, fd0, fd1, frame_slot)
            if z1 - z0 > 1.6:
                zt = z1 - 0.42
                mesh.box(frame, u0, u1, zt - 0.035, zt + 0.035, fd0, fd1, frame_slot)
        else:
            if style["mullion"] or kind == "balcony_door":
                uc = (u0 + u1) / 2
                mesh.box(frame, uc - 0.03, uc + 0.03, z0, z1, fd0, fd1 - 0.005, frame_slot)
            if style["transom"] or kind == "balcony_door":
                zt = z1 - min(0.5, (z1 - z0) * 0.3)
                mesh.box(frame, u0, u1, zt - 0.03, zt + 0.03, fd0, fd1 - 0.005, frame_slot)
        if kind == "window":
            mesh.box(frame, u0 - 0.06, u1 + 0.06, z0 - 0.07, z0, -0.02, 0.07, SLOT["trim"])
    if not shop:
        brick = style["kind"].endswith("brick")
        mesh.box(
            frame, u0 - 0.1, u1 + 0.1, z1, z1 + (0.14 if brick else 0.12),
            -0.01, 0.02 if brick else 0.05, SLOT["accent"] if brick else SLOT["trim"],
        )  # fmt: skip


def dress_wall(mesh, frame, length, base, top, plan, style, ends, pitched, cornice=True):
    """A real neighbour's wall from `base` to `top` (its eave) as its plan has it: the wall
    holed for its openings, each dressed; a dark plinth (broken by doors); belt courses; shop
    fascias; a corbelled brick or moulded render eave cornice, run past a free corner; under a
    pitched roof a zinc gutter on the cornice, and zinc downpipes to the ground; its
    karnapper and balconies."""
    openings = [(o[1], o[2], o[3], o[4]) for o in plan["openings"]]
    for u0, u1, za, zb in wall_pieces(length, base, top, openings):
        mesh.poly(
            [
                mesh.at(frame, u0, za, 0),
                mesh.at(frame, u1, za, 0),
                mesh.at(frame, u1, zb, 0),
                mesh.at(frame, u0, zb, 0),
            ],
            frame[2],
            SLOT["facade"],
        )
    for kind, u0, u1, z0, z1 in plan["openings"]:
        dress_opening(mesh, frame, kind, u0, u1, z0, z1, style)
    if plan["plinth"] is not None:
        u = 0.0
        low = sorted((o[1], o[2]) for o in plan["openings"] if o[3] < plan["plinth"])
        for a, b in [*low, (length, length)]:
            if a - u > 0.05:
                mesh.box(frame, u, a, base + 0.2, plan["plinth"], -0.01, 0.04, SLOT["plinth"])
            u = max(u, b)
    e0 = 0.06 if ends[0] else 0.0
    e1 = 0.06 if ends[1] else 0.0
    for z in plan["bands"]:
        mesh.box(frame, -e0, length + e1, z - 0.06, z + 0.08, -0.01, 0.06, SLOT["trim"])
    for u0, u1, z0, z1 in plan["fascias"]:
        mesh.box(frame, u0, u1, z0, z1, -0.01, 0.07, SLOT["dark"])
        mesh.box(frame, u0 - 0.03, u1 + 0.03, z1, z1 + 0.04, -0.01, 0.1, SLOT["trim"])
    if cornice:
        if style["cornice"] == "corbel":
            steps = ((0.6, 0.48, 0.04), (0.48, 0.36, 0.09), (0.24, 0.12, 0.17), (0.12, -0.02, 0.24))
            slot = SLOT["facade"]
            u = 0.14
            while u < length - 0.25:  # dentils between the corbel courses
                mesh.box(frame, u, u + 0.12, top - 0.36, top - 0.24, -0.01, 0.13, slot)
                u += 0.28
        else:
            steps = ((0.72, 0.58, 0.05), (0.58, 0.42, 0.12), (0.42, 0.2, 0.22), (0.2, -0.02, 0.34))
            slot = SLOT["trim"]
        for below, above, proj in steps:
            a, b = (proj if ends[0] else 0.0), (proj if ends[1] else 0.0)
            mesh.box(frame, -a, length + b, top - below, top - above, -0.01, proj, slot)
        reach = steps[-1][2]
        if pitched:
            a, b = (reach + 0.13 if ends[0] else 0.0), (reach + 0.13 if ends[1] else 0.0)
            mesh.box(
                frame, -a, length + b, top - 0.05, top + 0.09, reach, reach + 0.13, SLOT["zinc"]
            )
        for u in plan["pipes"]:
            mesh.pipe(frame, u, 0.09, base + 0.3, top - 0.24, 0.045, SLOT["zinc"])
            mesh.box(
                frame, u - 0.04, u + 0.04, top - 0.3, top - 0.2, 0.05, reach + 0.1, SLOT["zinc"]
            )
            mesh.box(frame, u - 0.06, u + 0.06, base + 0.3, base + 0.45, 0.03, 0.2, SLOT["zinc"])
    for bay in plan["bays"]:
        karnap(mesh, frame, bay, plan, style)
    for u0, u1, z, depth in plan["balconies"]:
        mesh.box(frame, u0, u1, z - 0.14, z + 0.02, 0.0, depth, SLOT["trim"])
        rail, top_z = SLOT["rail"], z + 1.02
        mesh.box(frame, u0, u1, top_z - 0.04, top_z, depth - 0.05, depth - 0.01, rail)
        mesh.box(frame, u0, u0 + 0.04, top_z - 0.04, top_z, 0.0, depth, rail)
        mesh.box(frame, u1 - 0.04, u1, top_z - 0.04, top_z, 0.0, depth, rail)
        mesh.box(frame, u0, u1, z + 0.1, z + 0.13, depth - 0.045, depth - 0.02, rail)
        u = u0 + 0.06
        while u < u1 - 0.05:
            mesh.box(frame, u, u + 0.016, z + 0.02, top_z - 0.04, depth - 0.04, depth - 0.024, rail)
            u += 0.12
        d = 0.08
        while d < depth - 0.06:
            mesh.box(frame, u0 + 0.012, u0 + 0.028, z + 0.02, top_z - 0.04, d, d + 0.016, rail)
            mesh.box(frame, u1 - 0.028, u1 - 0.012, z + 0.02, top_z - 0.04, d, d + 0.016, rail)
            d += 0.12


def karnap(mesh, frame, bay, plan, style):
    """A canted bay (karnap) from its corbel at z0 to the eave: three faces at 45 degrees,
    each holed for a window per storey as its wall's, banded at its foot and capped in zinc."""
    u0, u1, depth, z0, z1 = bay
    orig, tang, out = frame
    plan_points = [(u0, 0.0), (u0 + depth, depth), (u1 - depth, depth), (u1, 0.0)]
    world = [orig + tang * u + out * d for u, d in plan_points]
    inner = orig + tang * ((u0 + u1) / 2) - out
    levels = plan["levels"]
    for a, b in zip(world, world[1:], strict=False):
        length = (b - a).length
        t = (b - a) / length
        n = Vector((t.y, -t.x, 0.0))
        if n.dot((a + b) / 2 - inner) < 0:
            n = -n
        face = (a, t, n)
        openings = []
        width = min(plan["width"], length - 0.4)
        for k in range(1, len(levels) - 1):
            sill = levels[k] + (0.8 if k == 1 else 0.85)
            head = min(sill + style["window_h"], levels[k + 1] - 0.35)
            if width >= 0.4 and head - sill >= 0.9 and sill > z0 + 0.2:
                openings.append(
                    ("window", length / 2 - width / 2, length / 2 + width / 2, sill, head)
                )
        for p0, p1, za, zb in wall_pieces(length, z0, z1, [o[1:] for o in openings]):
            mesh.poly(
                [
                    mesh.at(face, p0, za, 0),
                    mesh.at(face, p1, za, 0),
                    mesh.at(face, p1, zb, 0),
                    mesh.at(face, p0, zb, 0),
                ],
                n,
                SLOT["facade"],
            )
        for kind, p0, p1, za, zb in openings:
            dress_opening(mesh, face, kind, p0, p1, za, zb, style)
        mesh.box(face, -0.02, length + 0.02, z0, z0 + 0.16, -0.01, 0.05, SLOT["trim"])
        mesh.box(face, -0.06, length + 0.06, z1 - 0.06, z1 + 0.05, -0.01, 0.12, SLOT["zinc"])
    bottom = [(p.x, p.y, z0) for p in world]
    mesh.poly(bottom, Vector((0, 0, -1)), SLOT["trim"])
    mesh.poly([(p.x, p.y, z1) for p in world], Vector((0, 0, 1)), SLOT["zinc"])


def dress_roof(mesh, frame, length, top, ridge, run, roof):
    """A real neighbour's dormers and skylights on the slope over one dressed wall (`run` m in
    plan from its eave line to the ridge): zinc-clad dormers, each a window in a light frame
    under a zinc roof, their backs buried in the slope; skylights lying on it."""
    slope = (ridge - top) / run
    up = Vector((0, 0, 1))
    orig, tang, out = frame
    for u0, u1, inset, height in roof["dormers"]:
        z_top = top + inset * slope + height
        back = min((z_top - top) / slope + 0.25, run)
        mesh.box(frame, u0, u1, top, z_top, -back, -inset, SLOT["zinc"])
        zb = top + inset * slope + 0.12
        d = -inset + 0.012
        mesh.poly(
            [
                mesh.at(frame, u0 + 0.14, zb, d),
                mesh.at(frame, u1 - 0.14, zb, d),
                mesh.at(frame, u1 - 0.14, z_top - 0.14, d),
                mesh.at(frame, u0 + 0.14, z_top - 0.14, d),
            ],
            out,
            SLOT["glass"],
        )
        for a, b, c, e in (
            (u0 + 0.1, u0 + 0.16, zb, z_top - 0.1),
            (u1 - 0.16, u1 - 0.1, zb, z_top - 0.1),
            ((u0 + u1) / 2 - 0.03, (u0 + u1) / 2 + 0.03, zb, z_top - 0.1),
            (u0 + 0.1, u1 - 0.1, z_top - 0.16, z_top - 0.1),
            (u0 + 0.1, u1 - 0.1, zb - 0.04, zb + 0.02),
        ):
            mesh.box(frame, a, b, c, e, d - 0.01, d + 0.04, SLOT["frame"])
        mesh.box(frame, u0 - 0.1, u1 + 0.1, z_top, z_top + 0.08, -back, -inset + 0.14, SLOT["zinc"])
    for u0, u1, s0, s1 in roof["skylights"]:
        normal = (out * slope + up).normalized()
        for lift, grow, slot in ((0.05, 0.05, SLOT["dark"]), (0.075, 0.0, SLOT["glass"])):
            corners = [
                (u0 - grow, s0 - grow),
                (u1 + grow, s0 - grow),
                (u1 + grow, s1 + grow),
                (u0 - grow, s1 + grow),
            ]
            mesh.poly(
                [mesh.at(frame, u, top + s * slope + lift, -s) for u, s in corners], normal, slot
            )


def slope_run(frame, length, cap, roof_ring, top):
    """How far in plan the slope over a wall runs to its ridge (the cap's nearest corner
    standing over the wall, inward), or None when no roof edge lies along the wall."""
    orig, tang, out = frame
    mid = orig + tang * (length / 2)
    if not any(
        _segment_gap((mid.x, mid.y), roof_ring[i - 1], roof_ring[i]) < 0.35
        for i in range(len(roof_ring))
    ):
        return None
    best = None
    for x, y in cap:
        rel = Vector((x, y, 0.0)) - orig
        u, s = rel.dot(tang), -rel.dot(out)
        if -0.5 <= u <= length + 0.5 and s > 0.3:
            best = s if best is None else min(best, s)
    return best


def linear_hex(rgb):
    """Scene-linear RGB as an sRGB hex swatch (the inverse of hex_linear)."""
    out = []
    for v in rgb:
        v = max(0.0, min(1.0, v))
        s = v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055
        out.append(round(s * 255))
    return "#{:02x}{:02x}{:02x}".format(*out)


def context_massing(
    buildings,
    ground,
    collection,
    windows,
    photoreal=False,
    subject_bounds=None,
    roof_albedo=1.0,
    style="real",
    detail_m=90.0,
):
    """Neighbouring buildings (see tetragon.rendering.ContextBuilding): walls from just below
    the ground to the eave, a flat top there, and the roof from its outline up to the inset
    cap. In a photoreal render with `style` "real", those within `detail_m` of the subject's
    plan bounds are built as real buildings (neighbour_style, facade_plan, roof_plan: holed and
    dressed street and yard walls, karnapper, balconies, rainwater, dormers, skylights and
    chimneys, in per-building brick or render and tile or slate), a bay GeoDanmark registers
    apart as its parent's karnap; the rest stay massing with painted windows and the real
    roofs. Otherwise plain massing, with painted windows when `windows`. Illustrative context,
    not surveyed."""
    wall, gable, roof = massing_materials(
        ground, windows or (photoreal and style == "real"), photoreal=photoreal
    )
    real = photoreal and style == "real"
    cache = {}
    recolour_cache = {}
    slots = None
    if real:
        trim = material("Context neighbour stone - illustrative", (0.34, 0.32, 0.29), 0.8)
        trim["TetragonRole"] = "stone"
        white = material("Context neighbour window frame - illustrative", (0.6, 0.6, 0.58), 0.4)
        dark = material("Context neighbour dark frame - illustrative", (0.03, 0.032, 0.033), 0.4)
        plinth = material("Context neighbour plinth - illustrative", (0.075, 0.074, 0.07), 0.85)
        plinth["TetragonRole"] = "concrete"
        zinc = material("Context neighbour zinc - illustrative", (0.1, 0.106, 0.11), 0.5, 0.3)
        zinc["TetragonRole"] = "zinc"
        rail = material("Context neighbour railing - illustrative", (0.018, 0.02, 0.022), 0.45, 0.6)
        doors = [
            material(f"Context neighbour door {name} - illustrative", rgb, 0.5)
            for name, rgb in (
                ("oak", (0.05, 0.028, 0.016)),
                ("green", (0.02, 0.045, 0.03)),
                ("oxblood", (0.07, 0.018, 0.016)),
                ("blue", (0.015, 0.02, 0.032)),
            )
        ]
        glass = material("Context neighbour glass - illustrative", (0.028, 0.036, 0.042), 0.025)
        g_nodes, g_links = glass.node_tree.nodes, glass.node_tree.links
        g_bsdf = g_nodes.get("Principled BSDF")
        g_bsdf.inputs["Specular IOR Level"].default_value = 1.0
        g_bsdf.inputs["Coat Weight"].default_value = 1.0
        g_bsdf.inputs["Coat IOR"].default_value = 1.56
        g_bsdf.inputs["Coat Roughness"].default_value = 0.012
        # Rooms behind the glass, dark and lighter by window, and the float glass's waviness.
        g_cell = g_nodes.new("ShaderNodeTexVoronoi")
        g_cell.inputs["Scale"].default_value = 0.52
        g_cell.inputs["Randomness"].default_value = 0.08
        g_links.new(
            g_nodes.new("ShaderNodeNewGeometry").outputs["Position"], g_cell.inputs["Vector"]
        )
        g_ramp = g_nodes.new("ShaderNodeValToRGB")
        g_ramp.color_ramp.elements[0].position = 0.25
        g_ramp.color_ramp.elements[0].color = (0.012, 0.016, 0.02, 1.0)
        g_ramp.color_ramp.elements.new(0.72).color = (0.048, 0.056, 0.062, 1.0)
        g_ramp.color_ramp.elements[2].position = 0.9
        g_ramp.color_ramp.elements[2].color = (0.14, 0.135, 0.125, 1.0)
        g_links.new(g_cell.outputs["Color"], g_ramp.inputs[0])
        g_links.new(g_ramp.outputs["Color"], g_bsdf.inputs["Base Color"])
        chimney = neighbour_facade("red_brick", NEIGHBOUR_COLOURS["red_brick"], ground, cache)
        slots = dict(trim=trim, white=white, dark=dark, plinth=plinth, zinc=zinc, rail=rail)
        slots.update(doors=doors, glass=glass, chimney=chimney)

    def chimneys(mesh, building, top, ridge, cap):
        """One to three chimney stacks with a cap slab along the ridge line, seeded per building."""
        if ridge - top < 1.2 or len(cap) < 2:
            return
        rng_c = random.Random(f"{building['id']}:chimneys")
        a, b = max(
            ((cap[i], cap[(i + 1) % len(cap)]) for i in range(len(cap))),
            key=lambda e: math.hypot(e[1][0] - e[0][0], e[1][1] - e[0][1]),
        )
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        if length < 3.0:
            return
        tang = Vector(((b[0] - a[0]) / length, (b[1] - a[1]) / length, 0.0))
        side = Vector((-tang.y, tang.x, 0.0))
        frame = (Vector((a[0], a[1], 0.0)) - side * 0.3, tang, side)
        for _ in range(rng_c.randint(1, 3)):
            u = length * rng_c.uniform(0.15, 0.85)
            h = rng_c.uniform(0.8, 1.3)
            mesh.box(frame, u - 0.45, u + 0.45, ridge - 0.8, ridge + h, 0.0, 0.6, SLOT["chimney"])
            mesh.box(
                frame, u - 0.52, u + 0.52, ridge + h, ridge + h + 0.08, -0.07, 0.67, SLOT["trim"]
            )

    parts = bay_parts(buildings) if real else {}
    if parts:
        buildings = open_behind_bays(buildings, parts)
    by_id = {b["id"]: b for b in buildings}
    near = {}
    for building in buildings:
        ring = building["ring"]
        cx = sum(p[0] for p in ring) / len(ring)
        cy = sum(p[1] for p in ring) / len(ring)
        if subject_bounds is None:
            distance = 0.0
        else:
            distance = math.hypot(
                max(subject_bounds[0] - cx, 0.0, cx - subject_bounds[3]),
                max(subject_bounds[1] - cy, 0.0, cy - subject_bounds[4]),
            )
        near[building["id"]] = real and distance <= detail_m
    dressed = {k for k, v in near.items() if v}
    box = None if subject_bounds is None else (
        subject_bounds[0], subject_bounds[1], subject_bounds[3], subject_bounds[4]
    )  # fmt: skip
    streets = street_faces(buildings, box, only=dressed) if dressed else {}

    objects = []
    for building in buildings:
        ring, top = building["ring"], building["eave_m"]
        roof_ring, cap, ridge = building["roof"], building["cap"], building["ridge_m"]
        n, m = len(ring), len(roof_ring)
        parent = by_id.get(parts.get(building["id"]))
        is_near = near[building["id"]]
        look = neighbour_style(parent or building) if real else None
        base = ground - 0.3
        if is_near and parent is not None:
            # A karnap registered apart: from its parent's first floor, a corbel under it.
            levels = storey_levels(look, ground, parent["eave_m"])
            base = (levels[1] - 0.35) if len(levels) > 2 else ground + 3.0
            base = min(base, top - 1.0)
        vertices = [(x, y, base) for x, y in ring] + [(x, y, top) for x, y in ring]
        vertices += [(x, y, top) for x, y in roof_ring] + [(x, y, ridge) for x, y in cap]
        ccw = _ring_area(ring) > 0

        def edge_frame(i, ring=ring, ccw=ccw, n=n):
            (ax, ay), (bx, by) = ring[i], ring[(i + 1) % n]
            elen = math.hypot(bx - ax, by - ay)
            if elen < 1e-6:
                return None
            tang = Vector(((bx - ax) / elen, (by - ay) / elen, 0.0))
            out_n = Vector((tang.y, -tang.x, 0.0)) if ccw else Vector((-tang.y, tang.x, 0.0))
            return (Vector((ax, ay, 0.0)), tang, out_n), elen

        plans = {}
        if is_near:
            facing = streets.get(building["id"], [False] * n)
            for i in range(n):
                f = edge_frame(i)
                if building["party"][i] or f is None:
                    continue
                frame, elen = f
                ends = (not building["party"][i - 1], not building["party"][(i + 1) % n])
                plan = facade_plan(
                    look, elen, ground, top, facing[i] and parent is None,
                    f"{building['id']}:{i}", ends, upper_only=parent is not None,
                    levels_top=parent["eave_m"] if parent else None,
                )  # fmt: skip
                if plan is not None:
                    plans[i] = (frame, elen, ends, plan)
        faces = [(i, (i + 1) % n, n + (i + 1) % n, n + i) for i in range(n) if i not in plans]
        if is_near:
            indices = [SLOT["gable"]] * len(faces)
        else:
            indices = [1 if building["party"][i] else 0 for i in range(n) if i not in plans]
        faces.append(tuple(range(n, 2 * n)))  # flat at the eave (bays; under the roof)
        indices.append(SLOT["zinc"] if is_near and parent is not None else 2)
        r, c = 2 * n, 2 * n + m
        if ridge > top:
            faces += [(r + i, r + (i + 1) % m, c + (i + 1) % m, c + i) for i in range(m)]
            faces.append(tuple(range(c, c + m)))
            indices += [2] * m
            # A real Copenhagen roof's flat top is zinc or roofing felt, not tile.
            indices.append(SLOT["zinc"] if is_near else 2)
        if is_near and parent is not None:
            faces.append(tuple(range(n)))  # the karnap's soffit
            indices.append(SLOT["trim"])

        if is_near:
            mesh = NeighbourMesh(vertices, faces, indices)
            pitched = ridge - top > 0.5
            for i, (frame, elen, ends, plan) in sorted(plans.items()):
                dress_wall(mesh, frame, elen, base, top, plan, look, ends, pitched)
                run = slope_run(frame, elen, cap, roof_ring, top) if pitched else None
                if run:
                    features = roof_plan(
                        look, elen, top, ridge, run, streets[building["id"]][i],
                        f"{building['id']}:{i}:roof", plan["centres"], ends,
                    )  # fmt: skip
                    dress_roof(mesh, frame, elen, top, ridge, run, features)
            if parent is None:
                chimneys(mesh, building, top, ridge, cap)
                if pitched and m == len(cap):
                    # Ridge and hip tiles: along the cap's edges and up each hip.
                    for k in range(m):
                        a, b = cap[k], cap[(k + 1) % m]
                        if math.dist(a, b) > 0.3:
                            mesh.beam((*a, ridge), (*b, ridge), 0.26, 0.14, SLOT["roof"])
                        run_k = math.dist(roof_ring[k], cap[k])
                        if run_k > 0.3:
                            # From 0.25 m in, so its end stays over the walls at the corner.
                            t = min(0.25 / run_k, 0.3)
                            (x0, y0), (x1, y1) = roof_ring[k], cap[k]
                            start = (
                                x0 + (x1 - x0) * t,
                                y0 + (y1 - y0) * t,
                                top + (ridge - top) * t,
                            )
                            mesh.beam(start, (*cap[k], ridge), 0.24, 0.12, SLOT["roof"])

        if real:
            rgb = facade_rgb(look)
            roof_rgb = (
                tuple(v * roof_albedo for v in hex_linear(building["roof_color"]))
                if building.get("roof_color")
                else NEIGHBOUR_ROOFS[look["roof"]][look["roof_index"]]
            )
            own_roof = neighbour_roof(look["roof"], roof_rgb, cache)
            if is_near:
                facade = neighbour_facade(look["kind"], rgb, ground, cache)
                accent = (
                    neighbour_facade(look["kind"], tuple(v * 0.7 for v in rgb), ground, cache)
                    if look["kind"] == "red_brick"
                    else neighbour_facade(
                        "red_brick", NEIGHBOUR_COLOURS["red_brick"], ground, cache
                    )
                    if look["kind"] == "yellow_brick"
                    else slots["trim"]
                )
                frames = slots["dark"] if look["dark_frames"] else slots["white"]
                materials = [
                    facade, facade, own_roof, slots["trim"], frames, slots["glass"],
                    slots["dark"], slots["plinth"], slots["doors"][look["door"]], slots["zinc"],
                    slots["rail"], accent, slots["chimney"],
                ]  # fmt: skip
            else:
                swatch = linear_hex(rgb)
                materials = [
                    recoloured(wall, swatch, recolour_cache),
                    recoloured(gable, swatch, recolour_cache),
                    own_roof,
                ]
        else:
            own_wall, own_gable, own_roof = wall, gable, roof
            if building.get("wall_color"):
                own_wall = recoloured(wall, building["wall_color"], recolour_cache)
                own_gable = recoloured(gable, building["wall_color"], recolour_cache)
            if building.get("roof_color"):
                own_roof = recoloured(roof, building["roof_color"], recolour_cache, roof_albedo)
            materials = [own_wall, own_gable, own_roof]
        obj = mesh_object(
            "Context massing " + building["id"], vertices, faces, materials[0], collection
        )
        for mat in materials[1:]:
            obj.data.materials.append(mat)
        obj.data.polygons.foreach_set("material_index", indices)
        obj["GeoDanmarkId"] = building["id"]
        obj["ContextStatus"] = (
            "Illustrative real building on GeoDanmark roof-edge outlines (not surveyed)"
            if is_near
            else "Illustrative massing from GeoDanmark roof-edge outlines"
        )
        if parent is not None and is_near:
            obj["ContextBayOf"] = parent["id"]
        objects.append((obj, building))
    return objects


def inside_ring(x, y, ring):
    inside = False
    for (ax, ay), (bx, by) in zip(ring, ring[1:] + ring[:1], strict=True):
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            inside = not inside
    return inside


def first_hit(scene, depsgraph, start, target, skip=()):
    """The first object a ray from start meets on its way to target (passing through `skip`),
    or None if it reaches target clear."""
    start, target = Vector(start), Vector(target)
    for _ in range(16):
        direction = target - start
        distance = direction.length
        if distance < 0.02:
            return None
        hit, location, _, _, obj, _ = scene.ray_cast(
            depsgraph, start, direction.normalized(), distance=distance - 0.02
        )
        if not hit:
            return None
        if obj not in skip:
            return obj
        start = location + direction.normalized() * 1e-3
    return None


def in_frame(scene, camera, points):
    """The points the camera frames (in front of it, inside the image)."""
    from bpy_extras.object_utils import world_to_camera_view

    kept = []
    for point in points:
        u, v, depth = world_to_camera_view(scene, camera, Vector(point))
        if depth > 0 and 0 <= u <= 1 and 0 <= v <= 1:
            kept.append(point)
    return kept


def interior_portals(cad, open_ids, eye):
    """Cycles light portals over an interior view's windows (`open_ids`), as an archviz artist
    places them: an area light the size of each pane, 0.15 m outside it (the side away from the
    camera at `eye`), facing in, so the sky's light through the openings is sampled instead of
    found by chance. Returns how many were placed."""
    placed = 0
    for obj in list(cad.objects):
        if obj.get("TetragonElementId") not in open_ids or obj.active_material is None:
            continue
        if obj.active_material.get("TetragonRole") != "glass" or not obj.data.polygons:
            continue
        mw = obj.matrix_world
        best = max(obj.data.polygons, key=lambda p: p.area)
        n = (mw.to_3x3() @ best.normal).normalized()
        if abs(n.z) > 0.45:
            continue
        pts = [mw @ v.co for v in obj.data.vertices]
        c = sum(pts, Vector((0, 0, 0))) / len(pts)
        up = Vector((0, 0, 1))
        right = n.cross(up).normalized()
        width = max((p - c).dot(right) for p in pts) - min((p - c).dot(right) for p in pts)
        height = max((p - c).dot(up) for p in pts) - min((p - c).dot(up) for p in pts)
        out = n if (Vector(eye) - c).dot(n) < 0 else -n  # away from the camera's side
        light = bpy.data.lights.new(f"Portal {obj.name}", "AREA")
        light.shape = "RECTANGLE"
        light.size, light.size_y = max(width, 0.05), max(height, 0.05)
        if hasattr(light, "cycles") and hasattr(light.cycles, "is_portal"):
            light.cycles.is_portal = True
        else:  # Blender versions that moved it onto the light
            light.is_portal = True
        portal = bpy.data.objects.new(f"Portal {obj.name}", light)
        portal.location = c + out * 0.15
        # An area light emits along its local -Z: local +Z points out, so it faces in.
        portal.rotation_euler = out.to_track_quat("Z", "Y").to_euler()
        bpy.context.scene.collection.objects.link(portal)
        placed += 1
    return placed


def cut_away(scene, camera, massing, samples):
    """Leave out of the render the massing that holds the camera or hides more than half of a
    framed balcony or target (`samples`: points per group, those in frame counted): a neighbour
    clipping a corner stays, as in a photograph, and one the camera sees over stays. A building
    only hidden from the camera would still darken a party wall it touches, so these go
    entirely, shadows too. Returns the cut buildings' GeoDanmark ids and objects."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    origin = camera.matrix_world.translation
    objects = {obj: building for obj, building in massing}
    cut = {
        obj
        for obj, building in massing
        if origin.z < building["ridge_m"] and inside_ring(origin.x, origin.y, building["ring"])
    }
    framed = {
        name: p for name, p in ((n, in_frame(scene, camera, ps)) for n, ps in samples.items()) if p
    }
    everything = set(objects)
    # The points the camera would see were no massing there: a neighbour in front of a balcony
    # the building itself hides (one on the courtyard, seen from the street) hides nothing.
    seen = {
        name: [p for p in points
               if (hit := first_hit(scene, depsgraph, origin, p, everything)) is None
               or hit.get("TetragonElementId") == name or name == "targets"]
        for name, points in framed.items()
    }  # fmt: skip
    for _ in range(8):
        blocking = set()
        for name, points in framed.items():
            hits = [first_hit(scene, depsgraph, origin, p, cut) for p in seen[name]]
            for obj in {h for h in hits if h in objects}:
                if hits.count(obj) * 2 > len(points):
                    blocking.add(obj)
        if not blocking:
            break
        cut |= blocking
    for obj in cut:
        obj.hide_render = True
    return sorted(objects[obj]["id"] for obj in cut), cut


def balcony_visibility(scene, camera, boxes, skip):
    """Per framed balcony, the share of its framed sample points (box centre and corners
    drawn in 5 %) the camera sees: the line to it clear, or meeting the balcony itself first."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    origin = camera.matrix_world.translation
    shares = {}
    for name, points in boxes.items():
        points = in_frame(scene, camera, points)
        if not points:
            continue
        seen = 0
        for point in points:
            obj = first_hit(scene, depsgraph, origin, point, skip)
            seen += obj is None or obj.get("TetragonElementId") == name
        shares[name] = round(seen / len(points), 3)
    return shares


def smooth_ground(obj):
    """A toposurface's top shaded smooth, as ground reads, not as its survey's triangles: its
    triangles (each tessellated apart) joined at their shared corners, the faces facing up
    smooth and its plumb sides and bottom flat, so its edges stay crisp."""
    import bmesh

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.0005)
    bm.normal_update()
    for face in bm.faces:
        face.smooth = face.normal.z > 0.3
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()


def lawn_material(materials, photoreal=False, lib=None):
    """The asset pack's grass, scanned photoreal grass, or a mottled illustrative lawn."""
    if "grass" in materials:
        return materials["grass"]
    if photoreal and lib is not None:
        scanned = lib.load_pbr_material(
            "Scanned leafy grass / illustrative", "grass", photoreal=True
        )
        if scanned is not None:
            # Grade scanned leafy_grass into deeper lush Danish emerald-olive summer turf
            # with organic moisture/clover patches + subtle 1.15 m mowing stripes.
            nodes, links = scanned.node_tree.nodes, scanned.node_tree.links
            bsdf = nodes.get("Principled BSDF")
            base_s = bsdf.inputs["Base Color"].links[0].from_socket
            green_grade = nodes.new("ShaderNodeVectorMath")
            green_grade.operation = "MULTIPLY"
            links.new(base_s, green_grade.inputs[0])
            green_grade.inputs[1].default_value = (0.14, 0.28, 0.075)
            geom = nodes.new("ShaderNodeNewGeometry")
            patch_n = nodes.new("ShaderNodeTexNoise")
            patch_n.inputs["Scale"].default_value = 0.22
            patch_n.inputs["Detail"].default_value = 4.0
            patch_n.inputs["Roughness"].default_value = 0.65
            links.new(geom.outputs["Position"], patch_n.inputs["Vector"])
            patch_m = nodes.new("ShaderNodeMapRange")
            patch_m.inputs["From Min"].default_value = 0.25
            patch_m.inputs["From Max"].default_value = 0.75
            patch_m.inputs["To Min"].default_value = 0.70
            patch_m.inputs["To Max"].default_value = 1.22
            links.new(patch_n.outputs["Fac"], patch_m.inputs["Value"])
            sep_y = nodes.new("ShaderNodeSeparateXYZ")
            links.new(geom.outputs["Position"], sep_y.inputs[0])
            sf = nodes.new("ShaderNodeMath")
            sf.operation = "MULTIPLY"
            sf.inputs[1].default_value = math.pi / 1.15
            links.new(sep_y.outputs["Y"], sf.inputs[0])
            ss = nodes.new("ShaderNodeMath")
            ss.operation = "SINE"
            links.new(sf.outputs[0], ss.inputs[0])
            sm = nodes.new("ShaderNodeMapRange")
            sm.inputs["From Min"].default_value = -1.0
            sm.inputs["From Max"].default_value = 1.0
            sm.inputs["To Min"].default_value = 0.94
            sm.inputs["To Max"].default_value = 1.06
            links.new(ss.outputs[0], sm.inputs["Value"])
            comb = nodes.new("ShaderNodeMath")
            comb.operation = "MULTIPLY"
            links.new(patch_m.outputs["Result"], comb.inputs[0])
            links.new(sm.outputs["Result"], comb.inputs[1])
            sc = nodes.new("ShaderNodeVectorMath")
            sc.operation = "SCALE"
            links.new(green_grade.outputs["Vector"], sc.inputs[0])
            links.new(comb.outputs[0], sc.inputs["Scale"])
            links.new(sc.outputs["Vector"], bsdf.inputs["Base Color"])
            bsdf.inputs["Roughness"].default_value = 0.86
            return scanned
    lawn = material("Illustrative lawn", (0.14, 0.19, 0.065), 0.84 if photoreal else 0.95)
    nodes, links = lawn.node_tree.nodes, lawn.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    if not photoreal:
        noise = nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 4
        ramp = nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].color = (0.045, 0.075, 0.022, 1)
        ramp.color_ramp.elements[1].color = (0.24, 0.29, 0.095, 1)
        links.new(noise.outputs["Fac"], ramp.inputs[0])
        links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
        return lawn
    geom = nodes.new("ShaderNodeNewGeometry")
    macro = nodes.new("ShaderNodeTexNoise")
    macro.inputs["Scale"].default_value = 0.45
    macro.inputs["Detail"].default_value = 4.0
    macro.inputs["Roughness"].default_value = 0.65
    links.new(geom.outputs["Position"], macro.inputs["Vector"])
    fine = nodes.new("ShaderNodeTexNoise")
    fine.inputs["Scale"].default_value = 18.0
    fine.inputs["Detail"].default_value = 6.0
    fine.inputs["Roughness"].default_value = 0.7
    links.new(geom.outputs["Position"], fine.inputs["Vector"])
    blend = nodes.new("ShaderNodeMath")
    blend.operation = "MULTIPLY_ADD"
    blend.inputs[1].default_value = 0.55
    links.new(macro.outputs["Fac"], blend.inputs[0])
    w_fine = nodes.new("ShaderNodeMath")
    w_fine.operation = "MULTIPLY"
    w_fine.inputs[1].default_value = 0.45
    links.new(fine.outputs["Fac"], w_fine.inputs[0])
    links.new(w_fine.outputs[0], blend.inputs[2])
    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.26
    ramp.color_ramp.elements[0].color = (0.011, 0.032, 0.005, 1)
    e_mid = ramp.color_ramp.elements.new(0.54)
    e_mid.color = (0.030, 0.070, 0.010, 1)
    ramp.color_ramp.elements[2].position = 0.82
    ramp.color_ramp.elements[2].color = (0.060, 0.100, 0.016, 1)
    links.new(blend.outputs[0], ramp.inputs[0])
    # Subtle 1.15 m lawnmower striping adds quiet photographic authenticity to courtyard grass.
    sep_y = nodes.new("ShaderNodeSeparateXYZ")
    links.new(geom.outputs["Position"], sep_y.inputs[0])
    stripe_f = nodes.new("ShaderNodeMath")
    stripe_f.operation = "MULTIPLY"
    stripe_f.inputs[1].default_value = math.pi / 1.15
    links.new(sep_y.outputs["Y"], stripe_f.inputs[0])
    stripe_s = nodes.new("ShaderNodeMath")
    stripe_s.operation = "SINE"
    links.new(stripe_f.outputs[0], stripe_s.inputs[0])
    stripe_m = nodes.new("ShaderNodeMapRange")
    stripe_m.inputs["From Min"].default_value = -1.0
    stripe_m.inputs["From Max"].default_value = 1.0
    stripe_m.inputs["To Min"].default_value = 0.93
    stripe_m.inputs["To Max"].default_value = 1.07
    links.new(stripe_s.outputs[0], stripe_m.inputs["Value"])
    stripe_c = nodes.new("ShaderNodeVectorMath")
    stripe_c.operation = "SCALE"
    links.new(ramp.outputs["Color"], stripe_c.inputs[0])
    links.new(stripe_m.outputs["Result"], stripe_c.inputs["Scale"])
    links.new(stripe_c.outputs["Vector"], bsdf.inputs["Base Color"])
    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Distance"].default_value = 0.008
    bump.inputs["Strength"].default_value = 0.45
    links.new(fine.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    # Turf seen at a grazing angle shows the blades' dark sides, not a sheen.
    bsdf.inputs["Specular IOR Level"].default_value = 0.2
    return lawn


def grass_blades(name, count, sample, ground, rng, collection, photoreal=False):
    """`count` tufts of three short, randomly leaning blades at the plan points `sample()` gives."""
    palette = (
        [(0.032, 0.088, 0.015), (0.058, 0.135, 0.024), (0.095, 0.180, 0.035)]
        if photoreal
        else [(0.055, 0.11, 0.018), (0.12, 0.19, 0.038), (0.20, 0.25, 0.07)]
    )
    grass_mats = [
        material("Grass blade " + str(i), color, 0.56 if photoreal else 0.85)
        for i, color in enumerate(palette)
    ]
    if photoreal:
        for mat in grass_mats:
            bsdf = mat.node_tree.nodes.get("Principled BSDF")
            bsdf.inputs["Subsurface Weight"].default_value = 0.20
            bsdf.inputs["Subsurface Scale"].default_value = 0.01
    import numpy

    lean_k = 0.62 if photoreal else 0.4
    pts = [point for _ in range(count) if (point := sample()) is not None]
    if not pts:
        blades = mesh_object(name, [], [], grass_mats[0], collection)
        for mat in grass_mats[1:]:
            blades.data.materials.append(mat)
        return blades
    xy = numpy.repeat(numpy.asarray(pts, dtype=numpy.float32), 3, axis=0)
    n = len(xy)
    gen = numpy.random.default_rng(rng.randrange(2**32))
    a = gen.uniform(0.0, 2.0 * math.pi, n).astype(numpy.float32)
    h = gen.uniform(0.022, 0.068 if photoreal else 0.08, n).astype(numpy.float32)
    w = gen.uniform(0.002, 0.004, n).astype(numpy.float32)
    dx, dy = numpy.cos(a), numpy.sin(a)
    verts = numpy.empty((n, 3, 3), dtype=numpy.float32)
    g0 = numpy.float32(ground)
    verts[:, 0, 0] = xy[:, 0] - dy * w
    verts[:, 0, 1] = xy[:, 1] + dx * w
    verts[:, 0, 2] = g0
    verts[:, 1, 0] = xy[:, 0] + dy * w
    verts[:, 1, 1] = xy[:, 1] - dx * w
    verts[:, 1, 2] = g0
    verts[:, 2, 0] = xy[:, 0] + dx * h * lean_k
    verts[:, 2, 1] = xy[:, 1] + dy * h * lean_k
    verts[:, 2, 2] = g0 + h
    faces = numpy.arange(n * 3, dtype=numpy.int32).reshape(n, 3)
    mesh = _numpy_mesh(name, verts.reshape(-1, 3), faces)
    mesh.materials.append(grass_mats[0])
    for mat in grass_mats[1:]:
        mesh.materials.append(mat)
    mesh.polygons.foreach_set(
        "material_index", gen.integers(0, len(grass_mats), n, dtype=numpy.int32)
    )
    blades = bpy.data.objects.new(name, mesh)
    collection.objects.link(blades)
    return blades


LAWN_COLOURS = dict(
    grass=((0.020, 0.052, 0.008), (0.040, 0.092, 0.014), (0.078, 0.135, 0.022)),
    straw=(0.20, 0.18, 0.08),
    dry=(0.13, 0.12, 0.045),
    herb=(0.020, 0.056, 0.011),
    yellow=(0.80, 0.52, 0.015),
    white=(0.80, 0.80, 0.76),
)


def grass_material():
    """Grass blades: their green from each blade's blade_rand and the tuft's `tint` (instance
    attributes), dark at the foot (tip 0), the mown tips straw-pale, a mowing stripe (`stripe`)
    a shade lighter, a few dry patches; glossy, and lit through against the sun."""
    name = "Tetragon grass"
    if (mat := bpy.data.materials.get(name)) is not None:
        return mat
    dark, mid, light = LAWN_COLOURS["grass"]
    mat = material(name, mid, 0.45)
    b = Botany(mat)
    bsdf = b.nodes.get("Principled BSDF")
    tint, stripe = b.attribute("tint", "INSTANCER"), b.attribute("stripe", "INSTANCER")
    rand, tip = b.attribute("blade_rand"), b.attribute("tip")
    key = b.math("ADD", b.math("MULTIPLY", rand, 0.5), b.math("MULTIPLY", tint, 0.5))
    colour = b.gradient(key, [(0.0, dark), (0.5, mid), (1.0, light)])
    colour = b.vector("SCALE", colour, b.ramp(tip, 0.0, 0.45, 0.45, 1.0))
    colour = b.mix(b.math("MULTIPLY", b.ramp(tip, 0.88, 1.0), 0.25), colour, LAWN_COLOURS["straw"])
    colour = b.vector("SCALE", colour, b.lerp(stripe, 0.93, 1.07))
    colour = b.mix(b.math("MULTIPLY", b.ramp(tint, 0.88, 1.0), 0.5), colour, LAWN_COLOURS["dry"])
    b.links.new(colour, bsdf.inputs["Base Color"])
    bsdf.inputs["Specular IOR Level"].default_value = 0.3
    bsdf.inputs["Roughness"].default_value = 0.55
    glow = b.add(
        "ShaderNodeBsdfTranslucent", {"Color": b.vector("MULTIPLY", colour, (1.3, 1.5, 0.5))}
    )
    mix = b.add("ShaderNodeMixShader", (0.3, bsdf.outputs["BSDF"], glow.outputs["BSDF"]))
    b.finish(mix.outputs["Shader"])
    return mat


def build_tuft(shape, rng, blades=(18, 28), height=0.055):
    """A tuft of grass in `shape`: blades from a clump a few cm across, 3-11 cm long, narrow
    strips tapering to their tips, leaning out and curling over, mostly towards +x (the way the
    mower laid them, see lawn_tufts), `tip` 0 at their foot to 1 at their tips."""
    for _ in range(rng.randint(*blades)):
        foot = Vector((rng.gauss(0, 0.012), rng.gauss(0, 0.012), 0.0))
        length = min(0.11, max(0.03, rng.lognormvariate(math.log(height), 0.25)))
        heading = rng.gauss(0, 1.1)
        lean, curl = rng.uniform(0.10, 0.45), rng.uniform(0.15, 0.75)
        width, twist = rng.uniform(0.0026, 0.0040), rng.uniform(-0.6, 0.6)
        out = Vector((math.cos(heading), math.sin(heading), 0.0))
        rand = rng.random()
        rings, at = [], foot
        for s in range(5):
            t = s / 4
            if s:
                tilt = lean + curl * t * t
                at = at + (out * math.sin(tilt) + Vector((0, 0, math.cos(tilt)))) * length / 4
            across = Vector((-out.y, out.x, 0.0))
            across = (across + out * twist * t).normalized() * width * (1 - 0.88 * t**1.4) / 2
            rings.append((shape.vertex(at - across, tip=t), shape.vertex(at + across, tip=t)))
        for (l0, r0), (l1, r1) in zip(rings, rings[1:], strict=False):
            shape.tri(l0, r0, r1, 0, blade_rand=rand)
            shape.tri(l0, r1, l1, 0, blade_rand=rand)


def _fan(shape, centre, outline, slot, **floats):
    """A flat fan of triangles from `centre` round `outline` (Vectors)."""
    hub = shape.vertex(centre)
    ring = [shape.vertex(p) for p in outline]
    for k in range(len(ring)):
        shape.tri(hub, ring[k], ring[(k + 1) % len(ring)], slot, **floats)


def build_herb(shape, rng, kind):
    """A lawn's weed in `shape`: white clover (trifoliate leaves on stalks), a dandelion
    (a flat rosette of toothed leaves, often a flower) or daisies (a little rosette and white
    flowers with yellow eyes on short stalks)."""
    if kind == "clover":
        for _ in range(rng.randint(4, 7)):
            a, lean = rng.uniform(0, 2 * math.pi), rng.uniform(0.1, 0.5)
            foot = Vector((rng.gauss(0, 0.015), rng.gauss(0, 0.015), 0.0))
            top = foot + Vector(
                (math.cos(a) * math.sin(lean), math.sin(a) * math.sin(lean), math.cos(lean))
            ) * rng.uniform(0.025, 0.05)
            shape.tube([foot, top], [0.0008, 0.0006], 1)
            size = rng.uniform(0.009, 0.013)
            for f in range(3):
                b = a + f * 2 * math.pi / 3 + rng.uniform(-0.2, 0.2)
                out = Vector((math.cos(b), math.sin(b), rng.uniform(0.05, 0.3))).normalized()
                side = Vector((-out.y, out.x, 0.0)).normalized()
                outline = [top + out * (size * r * math.cos(t)) + side * (size * 0.55 * math.sin(t) * (0.6 + 0.4 * math.cos(t)))
                           for t, r in ((-1.4, 0.2), (-1.0, 0.6), (-0.6, 0.95), (-0.25, 1.05), (0.0, 0.9), (0.25, 1.05), (0.6, 0.95), (1.0, 0.6), (1.4, 0.2))]  # fmt: skip
                _fan(shape, top + out * size * 0.45, [top] + outline, 1, blade_rand=rng.random())
    elif kind == "dandelion":
        for _ in range(rng.randint(7, 11)):
            a, length = rng.uniform(0, 2 * math.pi), rng.uniform(0.09, 0.17)
            out = Vector((math.cos(a), math.sin(a), rng.uniform(0.12, 0.35))).normalized()
            side = Vector((-out.y, out.x, 0.0)).normalized()
            spine = [Vector((0, 0, 0.004)) + out * length * t for t in (i / 10 for i in range(11))]
            for i in range(10):
                t = i / 10
                w = (
                    length
                    * 0.12
                    * math.sin(math.pi * min(1, t**0.7 + 0.05))
                    * (0.45 + 0.55 * ((t * 5) % 1) ** 0.5)
                )
                w2 = (
                    length
                    * 0.12
                    * math.sin(math.pi * min(1, (t + 0.1) ** 0.7 + 0.05))
                    * (0.45 + 0.55 * (((t + 0.1) * 5) % 1) ** 0.5)
                )
                for sgn in (-1, 1):
                    a0, a1 = spine[i] + side * sgn * w, spine[i + 1] + side * sgn * w2
                    v = [shape.vertex(p) for p in (spine[i], a0, a1, spine[i + 1])]
                    shape.tri(v[0], v[1], v[2], 1, blade_rand=0.3)
                    shape.tri(v[0], v[2], v[3], 1, blade_rand=0.3)
        if rng.random() < 0.6:
            top = Vector((rng.gauss(0, 0.02), rng.gauss(0, 0.02), rng.uniform(0.06, 0.12)))
            shape.tube([Vector((0, 0, 0)), top], [0.0016, 0.0013], 1, sides=4)
            outline = [
                top + Vector((math.cos(t), math.sin(t), 0.0)) * rng.uniform(0.011, 0.016)
                for t in (i * math.pi / 12 for i in range(24))
            ]
            _fan(shape, top + Vector((0, 0, 0.004)), outline, 2)
    else:  # daisies
        for _ in range(rng.randint(4, 6)):
            a = rng.uniform(0, 2 * math.pi)
            out = Vector((math.cos(a), math.sin(a), 0.15)).normalized()
            side = Vector((-out.y, out.x, 0.0))
            outline = [
                out * (0.025 * s) + side * (0.006 * w)
                for s, w in (
                    (0.2, -0.3),
                    (0.6, -0.8),
                    (0.95, -0.6),
                    (1.0, 0.0),
                    (0.95, 0.6),
                    (0.6, 0.8),
                    (0.2, 0.3),
                )
            ]
            _fan(shape, Vector((0, 0, 0.003)), outline, 1, blade_rand=0.6)
        for _ in range(rng.randint(2, 4)):
            top = Vector((rng.gauss(0, 0.02), rng.gauss(0, 0.02), rng.uniform(0.03, 0.07)))
            shape.tube([Vector((0, 0, 0)), top], [0.0009, 0.0008], 1)
            outline = [
                top + Vector((math.cos(t), math.sin(t), 0.0)) * (0.009 if i % 2 else 0.0035)
                for i, t in enumerate(i * math.pi / 22 for i in range(44))
            ]
            _fan(shape, top, outline, 3)
            eye = [top + Vector((0.003 * math.cos(t), 0.003 * math.sin(t), 0.001)) for t in (i * math.pi / 6 for i in range(12))]  # fmt: skip
            _fan(shape, top + Vector((0, 0, 0.0015)), eye, 2)


def lawn_shapes():
    """The lawn's instanced shapes: eight grass tufts, two clovers, a dandelion and two daisy
    clumps (indices 0-7, 8-9, 10, 11-12), sharing the grass, herb, yellow and white materials."""
    mats = (
        grass_material(),
        material("Tetragon lawn herb", LAWN_COLOURS["herb"], 0.8),
        petal_material("Tetragon lawn yellow", LAWN_COLOURS["yellow"], 0.2),
        petal_material("Tetragon lawn white", LAWN_COLOURS["white"], 0.3),
    )
    builds = [("tuft", v) for v in range(8)] + [("clover", 0), ("clover", 1), ("dandelion", 0)]
    builds += [("daisy", 0), ("daisy", 1)]
    shapes = []
    for kind, v in builds:
        name = f"Tetragon lawn {kind} {v}"

        def build(shape, name=name, kind=kind, v=v):
            rng = random.Random(zlib.crc32(name.encode()))
            if kind == "tuft":
                build_tuft(shape, rng, height=0.038 + 0.004 * v)
            else:
                build_herb(shape, rng, kind)

        shapes.append(plant_object(name, build, mats))
    return shapes


LAWN_TUFTS_PER_M2 = 900  # within LAWN_NEAR_M of the camera; a lawn without one, at most
LAWN_NEAR_M = 8.0
LAWN_TUFTS_MAX = 400_000


def _field(points, wavelength, rng):
    """A smooth random field over plan points (n, 2), 0..1, varying over `wavelength` metres."""
    import numpy

    total = numpy.zeros(len(points))
    for _ in range(4):
        a = rng.uniform(0, 2 * math.pi)
        k = 2 * math.pi / (wavelength * rng.uniform(0.7, 1.4))
        total += numpy.cos(
            k * (points[:, 0] * math.cos(a) + points[:, 1] * math.sin(a))
            + rng.uniform(0, 2 * math.pi)
        )
    return numpy.clip(0.5 + total / 5, 0, 1)


def lawn_tufts(item, ground, rng, camera):
    """Where a lawn's tufts grow (lawn_shapes): LAWN_TUFTS_PER_M2 within LAWN_NEAR_M of
    `camera` (x, y, z), thinning with the square of the distance beyond (none past 60 m, where
    the lawn's texture carries it), or evenly, at most LAWN_TUFTS_MAX, without a camera; clumped,
    taller in clumps, with patches of clover, daisies in a few places and the odd dandelion;
    each tuft leaning along its mowing stripe (1.15 m bands across y, alternately towards +x and
    -x, as the lawn's material stripes them). Returns positions, rotations, scales, shapes and
    the floats `tint` and `stripe`."""
    import numpy

    gen = numpy.random.default_rng(rng.randrange(2**32))
    tris = numpy.asarray(item["triangles"], dtype=float)
    # Split large triangles so each takes candidates by its own distance from the camera.
    while True:
        a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
        area = 0.5 * numpy.abs((b - a)[:, 0] * (c - a)[:, 1] - (b - a)[:, 1] * (c - a)[:, 0])
        big = area > 2.0
        if not big.any() or len(tris) > 200_000:
            break
        ab, bc, ca = (a + b) / 2, (b + c) / 2, (c + a) / 2
        split = numpy.concatenate(
            [
                numpy.stack(t, axis=1)[big]
                for t in ((a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca))
            ]
        )
        tris = numpy.concatenate([tris[~big], split])
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    area = 0.5 * numpy.abs((b - a)[:, 0] * (c - a)[:, 1] - (b - a)[:, 1] * (c - a)[:, 0])
    density = numpy.full(len(tris), float(LAWN_TUFTS_PER_M2))
    if camera is not None:
        cx, cy, cz = camera
        centroid = (a + b + c) / 3
        span = numpy.max(numpy.linalg.norm(tris - centroid[:, None, :], axis=2), axis=1)
        nearest = numpy.maximum(numpy.hypot(centroid[:, 0] - cx, centroid[:, 1] - cy) - span, 0)
        nearest = numpy.hypot(nearest, cz - ground)
        density *= numpy.clip((LAWN_NEAR_M / numpy.maximum(nearest, 0.1)) ** 1.6, 0, 1)
        density[nearest > 60] = 0
    else:
        density *= min(1.0, LAWN_TUFTS_MAX / max(1.0, area.sum() * LAWN_TUFTS_PER_M2))
    counts = gen.poisson(area * density)
    on = numpy.repeat(numpy.arange(len(tris)), counts)
    u, v = gen.random(len(on)), gen.random(len(on))
    flip = u + v > 1
    u[flip], v[flip] = 1 - u[flip], 1 - v[flip]
    plan = a[on] + (b - a)[on] * u[:, None] + (c - a)[on] * v[:, None]
    keep = numpy.ones(len(on))
    if camera is not None:
        d = numpy.hypot(numpy.hypot(plan[:, 0] - cx, plan[:, 1] - cy), cz - ground)
        keep = numpy.clip((LAWN_NEAR_M / d) ** 1.6, 0, 1) / numpy.maximum(
            density[on] / LAWN_TUFTS_PER_M2, 1e-9
        )
    clump = _field(plan, 0.45, gen)
    keep = keep * (0.55 + 0.45 * clump)
    chosen = gen.random(len(on)) < keep
    plan, clump = plan[chosen], clump[chosen]
    if len(plan) > LAWN_TUFTS_MAX:
        pick = gen.choice(len(plan), LAWN_TUFTS_MAX, replace=False)
        plan, clump = plan[pick], clump[pick]
    count = len(plan)
    variants = gen.integers(0, 8, count)
    clover = (_field(plan, 2.2, gen) > 0.7) & (gen.random(count) < 0.45)
    variants[clover] = 8 + gen.integers(0, 2, int(clover.sum()))
    daisy = (_field(plan, 3.0, gen) > 0.8) & (gen.random(count) < 0.04)
    variants[daisy] = 11 + gen.integers(0, 2, int(daisy.sum()))
    variants[gen.random(count) < 0.0012] = 10
    stripe = (numpy.floor(plan[:, 1] / 1.15) % 2).astype(float)
    heading = stripe * math.pi + gen.normal(0, 0.6, count)
    rotations = numpy.stack(
        [numpy.cos(heading / 2), 0 * heading, 0 * heading, numpy.sin(heading / 2)], axis=1
    )
    size = gen.uniform(0.8, 1.2, count)
    tall = size * (0.85 + 0.35 * clump)
    scales = numpy.stack([size, size, numpy.where(variants < 8, tall, size)], axis=1)
    points = numpy.column_stack([plan, numpy.full(count, ground + 0.008)])
    tint = numpy.clip(0.6 * clump + 0.4 * gen.random(count), 0, 1)
    return points, rotations, scales, variants, dict(tint=tint, stripe=stripe)


HEDGE_SPRAYS_PER_M2 = 650


def plantings(layout, ground, collection, rng, materials, photoreal=False, lib=None, camera=None):
    """Front gardens from rendering.planting_layout: lawns as grass over their triangles, just
    above the ground, mown tufts of real blades, clover and the odd daisy and dandelion
    instanced over them (lawn_tufts; densest near `camera`), and clipped hedges (see hedge).
    With `lib`, the lawn under the tufts is scanned turf and a few of the pack's meadow herbs
    stand at its edges."""
    lawn = lawn_material(materials, photoreal=photoreal, lib=lib)
    core = material("Hedge core", (0.012, 0.03, 0.008), 1)
    for k, item in enumerate(layout):
        if item["kind"] != "lawn":
            hedge(item, k, ground, collection, rng, core)
            continue
        vertices, faces = [], []
        for triangle in item["triangles"]:
            faces.append(tuple(range(len(vertices), len(vertices) + 3)))
            vertices.extend((x, y, ground + 0.012) for x, y in triangle)
        mesh_object(f"Illustrative lawn {k}", vertices, faces, lawn, collection)
        shapes = lawn_shapes()
        points, rotations, scales, variants, floats = lawn_tufts(item, ground, rng, camera)
        instancer(
            f"Illustrative lawn blades {k}",
            point_mesh(
                f"Illustrative lawn blades {k}", points, rotations, scales, variants, floats
            ),
            collection,
            instancing_group("Tetragon lawn", shapes),
            materials=shapes[0].data.materials,
        )
        if not (photoreal and lib is not None and "celandine_01" in lib.manifest.get("models", {})):
            continue
        # A few of the pack's botanical meadow herbs near the lawn's borders.
        weights = [
            abs((bx - ax) * (cy - ay) - (by - ay) * (cx - ax)) / 2
            for (ax, ay), (bx, by), (cx, cy) in item["triangles"]
        ]

        def sample(triangles=item["triangles"], weights=weights):
            (ax, ay), (bx, by), (cx, cy) = rng.choices(triangles, weights)[0]
            u, v = rng.random(), rng.random()
            if u + v > 1:
                u, v = 1 - u, 1 - v
            return ax + u * (bx - ax) + v * (cx - ax), ay + u * (by - ay) + v * (cy - ay)

        pts_ring = [p for t in item["triangles"] for p in t]
        xs, ys = [p[0] for p in pts_ring], [p[1] for p in pts_ring]
        lx0, lx1, ly0, ly1 = min(xs), max(xs), min(ys), max(ys)
        cel = ("celandine_01_a_LOD0", "celandine_01_b_LOD0", "celandine_01_c_LOD0")
        placed = 0
        for _ in range(max(40, int(item["area_m2"] * 4))):
            if placed >= max(12, min(48, int(item["area_m2"] * 0.45))):
                break
            gx, gy = sample()
            if min(gx - lx0, lx1 - gx, gy - ly0, ly1 - gy) < 0.45:
                lib.instance(
                    "celandine_01",
                    f"Illustrative lawn edge herb {k}.{placed}",
                    (gx, gy, ground + 0.008),
                    rotation_z=rng.uniform(0, 2 * math.pi),
                    scale=rng.uniform(0.28, 0.44),
                    collection=collection,
                    keep_meshes=(cel[rng.randrange(len(cel))],),
                )
                placed += 1


def hex_linear(swatch):
    """An sRGB hex swatch in scene-linear RGB."""
    rgb = [int(swatch[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    return tuple(v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb)


def hedge_profile(w, h):
    """A clipped hedge's cross-section (y across from 0 to w, z up from 0 to h): straight sides,
    a top rounded at both edges with radius r and flat between. Returns its perimeter, a function
    from arc length to the point and outward normal there, and whether a (y, z) lies inside."""
    r = min(w / 2, 0.35 * h, 0.5)
    side, arc, flat = h - r, math.pi / 2 * r, w - 2 * r
    pieces = [side, arc, flat, arc, side]

    def at(s):
        if s < side:  # up the near side
            return (0, s), (-1, 0)
        s -= side
        if s < arc:  # over the near rounded edge
            a = math.pi - s / r
            return (r + r * math.cos(a), side + r * math.sin(a)), (math.cos(a), math.sin(a))
        s -= arc
        if s < flat:
            return (r + s, h), (0, 1)
        s -= flat
        if s < arc:
            a = math.pi / 2 - s / r
            return (w - r + r * math.cos(a), side + r * math.sin(a)), (math.cos(a), math.sin(a))
        s -= arc
        return (w, h - r - s), (1, 0)

    def inside(y, z):
        if not (0 <= y <= w and 0 <= z <= h):
            return False
        cy = min(max(y, r), w - r)
        return z <= side or math.hypot(y - cy, z - side) <= r

    return sum(pieces), at, inside


def hedge(item, k, ground, collection, rng, core):
    """One hedge from planting_layout, leg by leg: a dark core, inset 0.1 m, of the hedge's
    rounded profile, and sprays of small leaves (spray_shapes "hedge") rooted 5-15 cm inside its
    clipped surface, which billows in and out by up to billow_m in slow waves, their twigs
    reaching out and up through it, sparser at its foot where a hedge goes bare; in bloom,
    `flower_share` of the sprays flowering ones in its colour, nearer the surface."""
    import numpy

    w, h, billow = item["width_m"], item["height_m"], item.get("billow_m", 0)
    share = item.get("flower_share", 0) if item.get("flower_color") else 0
    kinds = {"leaves": spray_shapes("hedge", 6)}
    groups = {"leaves": instancing_group("Tetragon sprays hedge", kinds["leaves"])}
    slots = {"leaves": list(kinds["leaves"][0].data.materials)}
    if share:
        colour = item["flower_color"]
        kinds["flowers"] = spray_shapes("hedge", 4, flower_colour=colour)
        groups["flowers"] = instancing_group(f"Tetragon blossom sprays {colour}", kinds["flowers"])
        leaf, twig, petals = kinds["flowers"][0].data.materials
        slots["flowers"] = [petals, leaf, twig]
    perimeter, at, inside = hedge_profile(w, h)
    inset_w = min(0.1, w * 0.25)
    inset_h = min(0.1, h * 0.25)
    inner_perimeter, inner_at, _ = hedge_profile(w - 2 * inset_w, h - inset_h)
    r_prof = min(w / 2, 0.35 * h, 0.5)
    side_prof, arc_prof, flat_prof = h - r_prof, math.pi / 2 * r_prof, w - 2 * r_prof
    end_area = sum(
        inside((i + 0.5) * w / 40, (j + 0.5) * h / 40) for i in range(40) for j in range(40)
    )
    end_area *= w * h / 1600
    for j, seg in enumerate(item["segments"]):
        length, angle = seg["length_m"], math.radians(seg["angle_deg"])
        (cx, cy), ca, sa = seg["centre_m"], math.cos(angle), math.sin(angle)

        def world(lx, ly, lz, length=length, cx=cx, cy=cy, ca=ca, sa=sa):
            lx, ly = lx - length / 2, ly - w / 2
            return Vector((cx + lx * ca - ly * sa, cy + lx * sa + ly * ca, ground + lz))

        # The core: the inner profile swept along the leg, inset short of each end, capped.
        if length > 0.02:
            inset_l = min(0.1, length * 0.25)
            ring = [inner_at(inner_perimeter * i / 24) for i in range(25)]
            ring = [(y + inset_w, z) for (y, z), _ in ring]
            verts = [tuple(world(x, y, z)) for x in (inset_l, length - inset_l) for y, z in ring]
            n = len(ring)
            quads = [(i, i + 1, n + i + 1, n + i) for i in range(n - 1)] + [
                (n - 1, 0, n, 2 * n - 1)
            ]
            caps = [tuple(range(n))[::-1], tuple(range(n, 2 * n))]
            mesh_object(f"Illustrative hedge core {k}.{j}", verts, quads + caps, core, collection)
        waves = [
            (rng.uniform(0.7, 1.6), rng.uniform(0.5, 1.1), rng.uniform(0, 6.3), rng.uniform(0, 6.3))
            for _ in range(3)
        ]

        def bulge_vec(t_arr, s_arr, waves=waves):
            if not billow:
                return numpy.zeros_like(t_arr)
            acc = numpy.zeros_like(t_arr)
            for a_w, b_w, p_w, q_w in waves:
                acc += numpy.sin(2 * math.pi * t_arr / a_w + p_w) * numpy.sin(
                    2 * math.pi * s_arr / b_w + q_w
                )
            return billow * (acc / len(waves)) * 1.6

        mantle, ends = perimeter * length, 2 * end_area
        total = int((mantle + ends) * HEDGE_SPRAYS_PER_M2)
        if total <= 0:
            continue
        gen_place = numpy.random.default_rng(rng.randrange(2**32))
        is_flower = gen_place.random(total) < share
        depth = numpy.where(
            is_flower,
            gen_place.uniform(-0.09, -0.04, total),
            gen_place.uniform(-0.17, -0.07, total),
        )
        is_mantle = gen_place.random(total) * (mantle + ends) < mantle
        lx = numpy.empty(total, dtype=numpy.float64)
        ly = numpy.empty(total, dtype=numpy.float64)
        lz = numpy.empty(total, dtype=numpy.float64)
        normals = numpy.empty((total, 3), dtype=numpy.float64)

        n_mantle = int(is_mantle.sum())
        if n_mantle:
            t_m = gen_place.random(n_mantle) * length
            s_m = gen_place.random(n_mantle) * perimeter
            py = numpy.empty(n_mantle, dtype=numpy.float64)
            pz = numpy.empty(n_mantle, dtype=numpy.float64)
            ny_m = numpy.empty(n_mantle, dtype=numpy.float64)
            nz_m = numpy.empty(n_mantle, dtype=numpy.float64)
            c0 = s_m < side_prof
            c1 = (~c0) & (s_m < side_prof + arc_prof)
            c2 = (~c0) & (~c1) & (s_m < side_prof + arc_prof + flat_prof)
            c3 = (~c0) & (~c1) & (~c2) & (s_m < side_prof + 2 * arc_prof + flat_prof)
            c4 = ~(c0 | c1 | c2 | c3)
            py[c0], pz[c0], ny_m[c0], nz_m[c0] = 0.0, s_m[c0], -1.0, 0.0
            if c1.any() and r_prof > 1e-9:
                ang = math.pi - (s_m[c1] - side_prof) / r_prof
                ca_m, sa_m = numpy.cos(ang), numpy.sin(ang)
                py[c1], pz[c1] = r_prof + r_prof * ca_m, side_prof + r_prof * sa_m
                ny_m[c1], nz_m[c1] = ca_m, sa_m
            py[c2] = r_prof + (s_m[c2] - side_prof - arc_prof)
            pz[c2], ny_m[c2], nz_m[c2] = h, 0.0, 1.0
            if c3.any() and r_prof > 1e-9:
                ang = math.pi / 2 - (s_m[c3] - side_prof - arc_prof - flat_prof) / r_prof
                ca_m, sa_m = numpy.cos(ang), numpy.sin(ang)
                py[c3], pz[c3] = w - r_prof + r_prof * ca_m, side_prof + r_prof * sa_m
                ny_m[c3], nz_m[c3] = ca_m, sa_m
            py[c4] = w
            pz[c4] = h - r_prof - (s_m[c4] - side_prof - 2 * arc_prof - flat_prof)
            ny_m[c4], nz_m[c4] = 1.0, 0.0
            out_m = bulge_vec(t_m, s_m) + depth[is_mantle]
            lx[is_mantle] = t_m
            ly[is_mantle] = py + ny_m * out_m
            lz[is_mantle] = pz + nz_m * out_m
            normals[is_mantle, 0] = -ny_m * sa
            normals[is_mantle, 1] = ny_m * ca
            normals[is_mantle, 2] = nz_m

        end_mask = ~is_mantle
        n_ends = int(end_mask.sum())
        if n_ends:
            ey_parts, ez_parts = [], []
            collected = 0
            while collected < n_ends:
                batch = max(n_ends * 2, 64)
                ty = gen_place.random(batch) * w
                tz = gen_place.random(batch) * h
                cy_c = numpy.clip(ty, r_prof, w - r_prof)
                ok = (tz <= side_prof) | (numpy.hypot(ty - cy_c, tz - side_prof) <= r_prof)
                ey_parts.append(ty[ok])
                ez_parts.append(tz[ok])
                collected += int(ok.sum())
            ey = numpy.concatenate(ey_parts)[:n_ends]
            ez = numpy.concatenate(ez_parts)[:n_ends]
            out_e = bulge_vec(numpy.zeros(n_ends), ey + ez) + depth[end_mask]
            start_end = gen_place.random(n_ends) < 0.5
            lx[end_mask] = numpy.where(start_end, -out_e, length + out_e)
            ly[end_mask] = ey
            lz[end_mask] = ez
            normals[end_mask, 0] = numpy.where(start_end, -ca, ca)
            normals[end_mask, 1] = numpy.where(start_end, -sa, sa)
            normals[end_mask, 2] = 0.0

        keep = (lz >= 0.3) | (gen_place.random(total) <= 0.35 + 2.2 * numpy.maximum(lz, 0.0))
        dx_w = lx[keep] - length / 2
        dy_w = ly[keep] - w / 2
        world_pts = numpy.column_stack(
            [cx + dx_w * ca - dy_w * sa, cy + dx_w * sa + dy_w * ca, ground + lz[keep]]
        )
        world_normals = normals[keep]
        kept_flower = is_flower[keep]
        for name, mask in (("leaves", ~kept_flower), ("flowers", kept_flower)):
            if not mask.any():
                continue
            points, normal = world_pts[mask], world_normals[mask]
            count = len(points)
            gen = numpy.random.default_rng(rng.randrange(2**32))
            heading = normal * 0.6 + gen.normal(0, 0.55, (count, 3)) + [0, 0, 0.2]
            up = _unit(normal * 0.6 + [0, 0, 1.0])
            size = gen.uniform(0.85, 1.2, count)
            floats = dict(
                sun=numpy.clip(0.55 + 0.45 * normal[:, 2], 0, 1),
                tint=gen.random(count),
                age=gen.beta(1.3, 9.0, count),
            )
            mesh = point_mesh(
                f"Illustrative hedge {name} {k}.{j}",
                points,
                quaternions(heading, up),
                numpy.repeat(size[:, None], 3, axis=1),
                gen.integers(0, len(kinds[name]), count),
                floats,
            )
            instancer(
                f"Illustrative hedge {name} {k}.{j}",
                mesh,
                collection,
                groups[name],
                materials=slots[name],
            )


def _append_tube(verts, faces, a, b, r0, r1, segs=8):
    """Append a tapered cylinder between points a and b into a shared mesh vertex/face list."""
    va, vb = Vector(a), Vector(b)
    axis = vb - va
    if axis.length < 1e-5:
        return
    z_dir = axis.normalized()
    ref = Vector((1, 0, 0)) if abs(z_dir.z) > 0.92 else Vector((0, 0, 1))
    u = z_dir.cross(ref).normalized()
    v = z_dir.cross(u).normalized()
    base = len(verts)
    for pt, r in ((va, r0), (vb, r1)):
        for i in range(segs):
            ang = 2 * math.pi * i / segs
            verts.append(tuple(pt + (u * math.cos(ang) + v * math.sin(ang)) * r))
    for i in range(segs):
        j = (i + 1) % segs
        faces.append((base + i, base + j, base + segs + j, base + segs + i))


def _append_torus(verts, faces, center, major_r, minor_r, normal_vec, major_segs=22, minor_segs=7):
    """Append a smooth torus (bicycle tire or rim) oriented with plane normal `normal_vec`."""
    c = Vector(center)
    n = Vector(normal_vec).normalized()
    ref = Vector((1, 0, 0)) if abs(n.z) > 0.92 else Vector((0, 0, 1))
    u = n.cross(ref).normalized()
    v = n.cross(u).normalized()
    base = len(verts)
    for i in range(major_segs):
        theta = 2 * math.pi * i / major_segs
        radial = u * math.cos(theta) + v * math.sin(theta)
        ring_c = c + radial * major_r
        for j in range(minor_segs):
            phi = 2 * math.pi * j / minor_segs
            verts.append(tuple(ring_c + (radial * math.cos(phi) + n * math.sin(phi)) * minor_r))
    for i in range(major_segs):
        ni = (i + 1) % major_segs
        for j in range(minor_segs):
            nj = (j + 1) % minor_segs
            a0 = base + i * minor_segs + j
            a1 = base + i * minor_segs + nj
            b1 = base + ni * minor_segs + nj
            b0 = base + ni * minor_segs + j
            faces.append((a0, b0, b1, a1))


def _append_botanical_leaf(verts, faces, mids, pt, fwd, side, size, width_k, m_idx):
    """Append a sculpted 3D V-folded ovate/heart botanical leaf (6 verts, 4 tris) with midrib
    crease and pointed tip so sunlit crowns catch natural micro-specular highlights."""
    up = fwd.cross(side).normalized()
    w = size * width_k
    p_base = pt - fwd * (size * 0.46)
    p_mid_c = pt + up * (size * 0.08)
    p_mid_l = pt - side * w + up * (size * 0.16) - fwd * (size * 0.06)
    p_mid_r = pt + side * w + up * (size * 0.16) - fwd * (size * 0.06)
    p_tip = pt + fwd * (size * 0.56) - up * (size * 0.06)
    off = len(verts)
    verts.extend((tuple(p_base), tuple(p_mid_c), tuple(p_mid_l), tuple(p_mid_r), tuple(p_tip)))
    faces.extend(
        (
            (off, off + 1, off + 2),
            (off, off + 3, off + 1),
            (off + 1, off + 4, off + 2),
            (off + 1, off + 3, off + 4),
        )
    )
    mids.extend((m_idx, m_idx, m_idx, m_idx))


# Vegetation: trees, hedges and lawns, every part of them Tetragon's own procedural code, nothing
# bought or downloaded. Leaf silhouettes are drawn in numpy into small images packed into the
# .blend; leaves sit on sprays (a twig and its leaves) and grass blades in tufts, each a small
# mesh shared by every plant of its kind and instanced by the thousand with Geometry Nodes; trees
# are grown by space colonisation. The instancing modifiers are off in the viewport (see
# instancer), so the worker's ray casts (crowds, cut-aways) and a .blend opened in Blender stay
# fast; renders show everything.

LEAF_SHAPES = {
    # A leaf's outline in polar form about `centre` on its midrib, in leaf lengths: `radii` as
    # (degrees from the tip, radius) for the right half, the left mirroring it with its base
    # `skew` times as deep (elm and linden leaves are lopsided there), all `stretch`ed across;
    # its teeth as (count per side, depth); its veins: `pairs` along the midrib at `angle` to
    # it and, for palmate leaves, main veins from the base to the `lobes` (degrees).
    "linden": dict(
        centre=0.45,
        radii=(
            (0, 0.56),
            (8, 0.47),
            (20, 0.42),
            (40, 0.42),
            (65, 0.45),
            (90, 0.46),
            (115, 0.47),
            (138, 0.50),
            (158, 0.48),
            (172, 0.42),
            (180, 0.38),
        ),
        stretch=0.98,
        skew=1.08,
        smooth=11,
        teeth=((28, 0.020),),
        pairs=5,
        angle=50,
        lobes=(104, 142),
    ),  # fmt: skip
    "elm": dict(
        centre=0.50,
        radii=(
            (0, 0.50),
            (10, 0.40),
            (25, 0.33),
            (45, 0.30),
            (70, 0.29),
            (90, 0.29),
            (115, 0.31),
            (140, 0.36),
            (160, 0.44),
            (172, 0.48),
            (180, 0.50),
        ),
        stretch=1.0,
        skew=1.12,
        smooth=9,
        teeth=((16, 0.045), (48, 0.012)),
        pairs=13,
        angle=38,
        lobes=(),
    ),  # fmt: skip
    "plane": dict(
        centre=0.42,
        radii=(
            (0, 0.60),
            (8, 0.46),
            (18, 0.34),
            (27, 0.31),
            (38, 0.45),
            (50, 0.58),
            (60, 0.44),
            (72, 0.33),
            (84, 0.38),
            (100, 0.47),
            (115, 0.40),
            (135, 0.34),
            (160, 0.33),
            (180, 0.31),
        ),
        stretch=1.18,
        skew=1.0,
        smooth=5,
        teeth=((10, 0.025),),
        pairs=2,
        angle=55,
        lobes=(50, 100),
    ),  # fmt: skip
    "birch": dict(
        centre=0.36,
        radii=(
            (0, 0.64),
            (10, 0.46),
            (25, 0.36),
            (45, 0.33),
            (70, 0.37),
            (90, 0.40),
            (108, 0.40),
            (125, 0.34),
            (150, 0.33),
            (180, 0.35),
        ),
        stretch=1.0,
        skew=1.0,
        smooth=9,
        teeth=((12, 0.050), (36, 0.016)),
        pairs=7,
        angle=42,
        lobes=(),
    ),  # fmt: skip
    "cherry": dict(
        centre=0.50,
        radii=(
            (0, 0.50),
            (10, 0.36),
            (25, 0.29),
            (50, 0.27),
            (90, 0.25),
            (130, 0.27),
            (160, 0.38),
            (180, 0.48),
        ),
        stretch=1.0,
        skew=1.0,
        smooth=9,
        teeth=((40, 0.013),),
        pairs=9,
        angle=55,
        lobes=(),
    ),  # fmt: skip
    "hedge": dict(
        centre=0.48,
        radii=(
            (0, 0.52),
            (12, 0.40),
            (30, 0.35),
            (60, 0.34),
            (90, 0.34),
            (125, 0.36),
            (160, 0.42),
            (180, 0.45),
        ),
        stretch=1.0,
        skew=1.04,
        smooth=9,
        teeth=((14, 0.022), (42, 0.008)),
        pairs=9,
        angle=40,
        lobes=(),
    ),  # fmt: skip
}

# A leaf tile spans leaf coordinates x -0.6..0.6 and y -0.12..1.08 (the petiole's end at the
# origin, the tip near y 1); a species' atlas holds 2 x 2 tiles, four of its leaves.
LEAF_SPAN, LEAF_Y0, LEAF_TILE = 1.2, -0.12, 256


def leaf_outline(shape, rng, samples=720):
    """A leaf's outline: its radius about its centre (leaf lengths) at `samples` angles from the
    tip (radians, -pi to pi, negative on the left), teeth included, jittered by rng."""
    import numpy

    phi = numpy.linspace(-math.pi, math.pi, samples, endpoint=False)
    turn = numpy.abs(phi)
    angles = numpy.radians([a for a, _ in shape["radii"]])
    radii = numpy.array([r for _, r in shape["radii"]]) * rng.uniform(0.97, 1.03, len(angles))
    radius = numpy.interp(turn, angles, radii)
    skew = 1 + (shape["skew"] - 1) * numpy.clip((turn - 1.6) / 1.5, 0, 1)
    radius = numpy.where(phi < 0, radius * skew, radius)
    k = shape["smooth"]
    padded = numpy.concatenate([radius[-k:], radius, radius[:k]])
    radius = numpy.convolve(padded, numpy.ones(k) / k, mode="same")[k:-k]
    # Teeth point to the tip: each rises slowly from its sinus towards the tip, then drops.
    fade = numpy.clip((math.pi - turn) / 0.45, 0, 1) * numpy.clip(turn / 0.12, 0, 1)
    for count, depth in shape["teeth"]:
        phase = numpy.where(phi < 0, rng.uniform(0, 1), rng.uniform(0, 1))
        saw = (count * (math.pi - turn) / math.pi + phase) % 1.0
        radius = radius - depth * (1 - saw**1.6) * fade
    return phi, radius


def leaf_margin(shape, outline, x, y):
    """How far inside the leaf (leaf lengths) the points (x, y) lie: negative outside."""
    import numpy

    phi_t, r_t = outline
    across, along = x / shape["stretch"], y - shape["centre"]
    rho, phi = numpy.hypot(across, along), numpy.arctan2(across, along)
    return numpy.interp(phi, phi_t, r_t, period=2 * math.pi) - rho


def leaf_veins(shape, outline, x, y, rng):
    """The leaf's veins as a height over the tile's grid (x, y): the midrib, `pairs` of veins
    either side curving out to the margin and, in a palmate leaf, main veins to its lobes."""
    import numpy

    def inside(px, py):
        return float(leaf_margin(shape, outline, numpy.array(px), numpy.array(py)))

    tip = shape["centre"] + float(numpy.interp(0.0, *outline, period=2 * math.pi))
    segments = [(0.0, 0.0, 0.0, tip - 0.03, 0.016, 1.0)]

    def march(px, py, angle, width, strength, bend=0.05, step=0.055):
        for _ in range(24):
            nx, ny = px + step * math.sin(angle), py + step * math.cos(angle)
            if inside(nx, ny) < 0.025:
                break
            segments.append((px, py, nx, ny, width, strength))
            px, py, width = nx, ny, width * 0.9
            angle -= bend * math.copysign(1, angle)

    for lobe in (math.radians(a) for a in shape["lobes"]):  # palmate: base to each lobe
        r = float(numpy.interp(lobe, *outline, period=2 * math.pi))
        lx, ly = shape["stretch"] * r * math.sin(lobe), shape["centre"] + r * math.cos(lobe)
        for side in (-1, 1):
            march(0.0, 0.03, side * math.atan2(abs(lx), ly - 0.03), 0.011, 0.85, bend=0.0)
    first = 0.35 if shape["lobes"] else 0.08
    for k in range(shape["pairs"]):
        yk = first + (tip * 0.8 - first) * (k + 0.5) / shape["pairs"] + rng.normal(0, 0.01)
        for side in (-1, 1):
            angle = math.radians(shape["angle"] + rng.normal(0, 3))
            march(0.0, yk + (0.012 if side > 0 else 0.0), side * angle, 0.008, 0.7)
    size = x.shape[0]
    height = numpy.zeros_like(x)
    for ax, ay, bx, by, w, strength in segments:
        i0 = max(0, int((min(ax, bx) - w + LEAF_SPAN / 2) / LEAF_SPAN * size))
        i1 = min(size, int((max(ax, bx) + w + LEAF_SPAN / 2) / LEAF_SPAN * size) + 2)
        j0 = max(0, int((min(ay, by) - w - LEAF_Y0) / LEAF_SPAN * size))
        j1 = min(size, int((max(ay, by) + w - LEAF_Y0) / LEAF_SPAN * size) + 2)
        if i0 >= i1 or j0 >= j1:
            continue
        sx, sy = x[j0:j1, i0:i1], y[j0:j1, i0:i1]
        dx, dy = bx - ax, by - ay
        t = numpy.clip(((sx - ax) * dx + (sy - ay) * dy) / (dx * dx + dy * dy + 1e-12), 0, 1)
        d = numpy.hypot(sx - ax - t * dx, sy - ay - t * dy)
        ridge = strength * numpy.clip(1 - d / w, 0, 1) ** 1.3
        numpy.maximum(height[j0:j1, i0:i1], ridge, out=height[j0:j1, i0:i1])
    return height


def leaf_tile(shape, rng, size=LEAF_TILE):
    """One leaf drawn on a size x size tile, RGBA: R its veins (a height), G a mottle, B its
    margin and a few spots (where it browns as it ages), A its silhouette, anti-aliased. Returns
    the tile (rows bottom up, as Blender's pixels) and the outline its card follows."""
    import numpy

    outline = leaf_outline(shape, rng)
    centres = (numpy.arange(size) + 0.5) / size * LEAF_SPAN
    x, y = numpy.meshgrid(centres - LEAF_SPAN / 2, centres + LEAF_Y0)
    inside = leaf_margin(shape, outline, x, y)
    alpha = numpy.clip(inside / (LEAF_SPAN / size) + 0.5, 0, 1)
    veins = leaf_veins(shape, outline, x, y, rng)
    mottle = numpy.zeros_like(x)
    for _ in range(4):
        kx, ky = rng.normal(0, 8, 2)
        mottle += numpy.cos(kx * x + ky * y + rng.uniform(0, 2 * math.pi))
    mottle = 0.5 + 0.12 * mottle
    edge = numpy.clip(1 - inside / 0.07, 0, 1) ** 2
    for _ in range(int(rng.integers(1, 4))):
        cx, cy = rng.uniform(-0.25, 0.25), rng.uniform(0.15, 0.9)
        spot = numpy.exp(-((x - cx) ** 2 + (y - cy) ** 2) / (2 * rng.uniform(0.012, 0.03) ** 2))
        edge = numpy.maximum(edge, spot * rng.uniform(0.5, 1.0))
        mottle -= 0.1 * spot
    tile = numpy.stack([veins, numpy.clip(mottle, 0, 1), edge, alpha], axis=-1)
    return tile.astype(numpy.float32), outline


_LEAF_OUTLINES = {}


def leaf_atlas(kind):
    """A species' four leaves (leaf_tile) drawn into one image, packed into the .blend, and
    their outlines; computed and packed once per Blender session."""
    import numpy

    name = f"Tetragon leaf mask {kind}"
    image = bpy.data.images.get(name)
    if image is not None and kind in _LEAF_OUTLINES:
        return image, _LEAF_OUTLINES[kind]
    rng = numpy.random.default_rng(zlib.crc32(name.encode()))
    tiles = [leaf_tile(LEAF_SHAPES[kind], rng) for _ in range(4)]
    outlines = [outline for _, outline in tiles]
    if image is None:
        size = LEAF_TILE
        pixels = numpy.zeros((2 * size, 2 * size, 4), dtype=numpy.float32)
        for index, (tile, _) in enumerate(tiles):
            row, col = divmod(index, 2)
            pixels[row * size : (row + 1) * size, col * size : (col + 1) * size] = tile
        image = bpy.data.images.new(name, 2 * size, 2 * size, alpha=True)
        image.pixels.foreach_set(pixels.ravel())
        image.pack()
        image.colorspace_settings.name = "Non-Color"
        image.alpha_mode = "CHANNEL_PACKED"
    _LEAF_OUTLINES[kind] = outlines
    return image, outlines


def card_polygon(shape, outline, corners):
    """A leaf card's polygon (leaf coordinates): `corners` points round the outline, just out
    past its teeth, so the mask cuts the silhouette and little of the card is transparent."""
    import numpy

    phi_t, r_t = outline
    points = []
    for b in numpy.array_split(numpy.arange(len(phi_t)), corners):
        phi, r = float(phi_t[b].mean()), float(r_t[b].max()) * 1.02 + 0.012
        points.append((shape["stretch"] * r * math.sin(phi), shape["centre"] + r * math.cos(phi)))
    return points


def tile_uv(index, x, y):
    """The atlas UV of leaf coordinates (x, y) on tile `index` (0-3)."""
    row, col = divmod(index, 2)
    u, v = (x + LEAF_SPAN / 2) / LEAF_SPAN, (y - LEAF_Y0) / LEAF_SPAN
    return ((u + col) / 2, (v + row) / 2)


def _numpy_mesh(name, vertices, faces):
    """A mesh from numpy-able vertices (n, 3) and faces (m, k), all of k corners."""
    import numpy

    vertices = numpy.asarray(vertices, dtype=numpy.float32).reshape(-1, 3)
    faces = numpy.asarray(faces, dtype=numpy.int32)
    mesh = bpy.data.meshes.new(name)
    mesh.vertices.add(len(vertices))
    mesh.vertices.foreach_set("co", vertices.ravel())
    mesh.loops.add(faces.size)
    mesh.loops.foreach_set("vertex_index", faces.ravel())
    mesh.polygons.add(len(faces))
    mesh.polygons.foreach_set(
        "loop_start", numpy.arange(0, faces.size, faces.shape[1], dtype=numpy.int32)
    )
    mesh.update(calc_edges=True)
    return mesh


class PlantShape:
    """A small plant part built triangle by triangle (a spray, a tuft, a flower): per-corner
    UVs, a material slot per triangle, and attributes: `leaf` (which leaf of the shape a
    triangle belongs to, -1 for twigs and flowers), per-triangle floats (leaf_rand, leaf_pos,
    blade_rand) and per-vertex floats (tip)."""

    def __init__(self):
        self.verts, self.tris, self.uvs, self.slots, self.leaf = [], [], [], [], []
        self.face_floats, self.point_floats = {}, {}
        self.leaves = 0

    def vertex(self, co, **floats):
        for key in set(self.point_floats) | set(floats):
            column = self.point_floats.setdefault(key, [0.0] * len(self.verts))
            column.append(floats.get(key, 0.0))
        self.verts.append(tuple(co))
        return len(self.verts) - 1

    def tri(self, a, b, c, slot, uvs=((0, 0),) * 3, leaf=-1, **floats):
        for key in set(self.face_floats) | set(floats):
            column = self.face_floats.setdefault(key, [0.0] * len(self.tris))
            column.append(floats.get(key, 0.0))
        self.tris.append((a, b, c))
        self.uvs.extend(uvs)
        self.slots.append(slot)
        self.leaf.append(leaf)

    def tube(self, points, radii, slot, sides=3, **floats):
        """A thin tube through `points` (Vectors) with `radii`."""
        rings = []
        for i, (p, r) in enumerate(zip(points, radii, strict=True)):
            axis = (points[min(i + 1, len(points) - 1)] - points[max(i - 1, 0)]).normalized()
            ref = Vector((0, 0, 1)) if abs(axis.z) < 0.9 else Vector((1, 0, 0))
            u = axis.cross(ref).normalized()
            v = axis.cross(u)
            angles = [2 * math.pi * k / sides for k in range(sides)]
            rings.append([self.vertex(p + (u * math.cos(a) + v * math.sin(a)) * r) for a in angles])
        for ring, nxt in zip(rings, rings[1:], strict=False):
            for k in range(sides):
                a, b, c, d = ring[k], ring[(k + 1) % sides], nxt[(k + 1) % sides], nxt[k]
                self.tri(a, b, c, slot, **floats)
                self.tri(a, c, d, slot, **floats)

    def leaf_card(self, polygon, centre, tile, base, fwd, side, size, fold, arch, **floats):
        """A leaf card on `polygon` (leaf coordinates), its petiole's end at `base`, its midrib
        along `fwd` and `side` to its right, V-folded along the midrib by `fold` and arched by
        `arch`; its upper face looks along side x fwd."""
        up = side.cross(fwd)

        def place(x, y):
            return (
                base + (side * x + fwd * y + up * (fold * abs(x) - arch * (y - centre) ** 2)) * size
            )

        hub = self.vertex(place(0.0, centre))
        ring = [self.vertex(place(x, y)) for x, y in polygon]
        uv_hub, uv_ring = tile_uv(tile, 0.0, centre), [tile_uv(tile, x, y) for x, y in polygon]
        for k in range(len(ring)):
            j = (k + 1) % len(ring)
            corners = (uv_hub, uv_ring[j], uv_ring[k])
            self.tri(hub, ring[j], ring[k], 0, corners, self.leaves, **floats)
        self.leaves += 1

    def flower(self, centre, axis, petals, length, width, slot, cup=0.35, roll=0.0, **floats):
        """A flower at `centre` opening along `axis`: `petals` rounded, notched petals `length`
        long and `width` wide, cupped by `cup`."""
        ref = Vector((0, 0, 1)) if abs(axis.z) < 0.9 else Vector((1, 0, 0))
        u = axis.cross(ref).normalized()
        v = axis.cross(u)
        hub = self.vertex(centre + axis * length * 0.06)
        outline = ((0.16, -0.18), (0.45, -0.45), (0.8, -0.38), (1.0, -0.14), (0.94, 0.0),
                   (1.0, 0.14), (0.8, 0.38), (0.45, 0.45), (0.16, 0.18))  # fmt: skip
        for p in range(petals):
            a = roll + 2 * math.pi * p / petals
            out = u * math.cos(a) + v * math.sin(a)
            across = axis.cross(out)
            ring = [
                self.vertex(centre + out * (s * length) + across * (t * width) + axis * cup * s * s * length)
                for s, t in outline
            ]  # fmt: skip
            for k in range(len(ring) - 1):
                self.tri(hub, ring[k], ring[k + 1], slot, **floats)

    def mesh(self, name, materials):
        import numpy

        mesh = _numpy_mesh(name, self.verts, self.tris)
        mesh.uv_layers.new(name="UVMap").data.foreach_set(
            "uv", numpy.asarray(self.uvs, dtype=numpy.float32).ravel()
        )
        for mat in materials:
            mesh.materials.append(mat)
        mesh.polygons.foreach_set("material_index", numpy.asarray(self.slots, numpy.int32))
        mesh.attributes.new("leaf", "INT", "FACE").data.foreach_set(
            "value", numpy.asarray(self.leaf, numpy.int32)
        )
        for domain, columns in (("FACE", self.face_floats), ("POINT", self.point_floats)):
            for key, values in sorted(columns.items()):
                mesh.attributes.new(key, "FLOAT", domain).data.foreach_set(
                    "value", numpy.asarray(values, numpy.float32)
                )
        mesh.shade_smooth()
        mesh["TetragonLeaves"] = self.leaves
        return mesh


def plant_object(name, build, materials):
    """An object of a shape `build`(PlantShape) makes, outside every scene (Geometry Nodes
    instances it), once per Blender session."""
    obj = bpy.data.objects.get(name)
    if obj is None:
        shape = PlantShape()
        build(shape)
        obj = bpy.data.objects.new(name, shape.mesh(name, materials))
    return obj


def instancing_group(name, shapes):
    """A Geometry Nodes group putting one of `shapes` (objects) on every point: the point's
    tg_variant picks it, tg_rot (a quaternion) turns it and tg_scale scales it. The points'
    other attributes pass to the instances, where materials read them (Attribute node,
    Instancer)."""
    group = bpy.data.node_groups.get(name)
    if group is not None:
        return group
    group = bpy.data.node_groups.new(name, "GeometryNodeTree")
    group.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    group.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    nodes, links = group.nodes, group.links
    source, result = nodes.new("NodeGroupInput"), nodes.new("NodeGroupOutput")
    pack = nodes.new("GeometryNodeGeometryToInstance")
    for shape in reversed(shapes):  # a multi-input socket lists its newest link first
        info = nodes.new("GeometryNodeObjectInfo")
        info.inputs["Object"].default_value = shape
        links.new(info.outputs["Geometry"], pack.inputs["Geometry"])
    place = nodes.new("GeometryNodeInstanceOnPoints")
    place.inputs["Pick Instance"].default_value = True
    links.new(source.outputs[0], place.inputs["Points"])
    links.new(pack.outputs[0], place.inputs["Instance"])
    for socket, attribute, kind in (
        ("Instance Index", "tg_variant", "INT"),
        ("Rotation", "tg_rot", "QUATERNION"),
        ("Scale", "tg_scale", "FLOAT_VECTOR"),
    ):
        read = nodes.new("GeometryNodeInputNamedAttribute")
        read.data_type = kind
        read.inputs["Name"].default_value = attribute
        links.new(read.outputs["Attribute"], place.inputs[socket])
    links.new(place.outputs["Instances"], result.inputs[0])
    return group


def point_mesh(name, points, rotations, scales, variants, floats=None):
    """Points for instancing_group: positions (n, 3), quaternions (n, 4), scales (n, 3) and
    shape indices (n), with float attributes (name: (n,)) for the materials."""
    import numpy

    mesh = bpy.data.meshes.new(name)
    mesh.vertices.add(len(points))
    mesh.vertices.foreach_set("co", numpy.asarray(points, numpy.float32).ravel())
    for attribute, kind, key, values in (
        ("tg_rot", "QUATERNION", "value", rotations),
        ("tg_scale", "FLOAT_VECTOR", "vector", scales),
        ("tg_variant", "INT", "value", variants),
    ):
        dtype = numpy.int32 if kind == "INT" else numpy.float32
        mesh.attributes.new(attribute, kind, "POINT").data.foreach_set(
            key, numpy.asarray(values, dtype).ravel()
        )
    for attribute, values in sorted((floats or {}).items()):
        mesh.attributes.new(attribute, "FLOAT", "POINT").data.foreach_set(
            "value", numpy.asarray(values, numpy.float32)
        )
    return mesh


def instancer(name, mesh, collection, group, materials=()):
    """An object instancing `group`'s shapes on `mesh`'s points. Its modifier is off in the
    viewport: Blender's scene.ray_cast walks every instance for every ray (some 20 ms a ray
    over 300,000 sprays), which the crowds' and cut-aways' thousands of rays cannot afford, and
    so foliage and grass do not block them; renders use the modifier. `materials` (the shapes')
    sit in its slots so scene-wide passes over materials (contact_shading) reach them."""
    for mat in materials:
        if mat.name not in mesh.materials:
            mesh.materials.append(mat)
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    modifier = obj.modifiers.new("Tetragon instances", "NODES")
    modifier.node_group = group
    modifier.show_viewport = False
    return obj


def _unit(v):
    import numpy

    return v / numpy.maximum(numpy.linalg.norm(v, axis=-1, keepdims=True), 1e-12)


def quaternions(x_axis, z_hint):
    """Rotations (rows w, x, y, z) turning local +x onto each x_axis row and local +z as near
    its z_hint row as stays square to it."""
    import numpy

    x = _unit(numpy.asarray(x_axis, dtype=numpy.float64))
    hint = numpy.asarray(z_hint, dtype=numpy.float64) * numpy.ones_like(x)
    z = hint - x * numpy.sum(hint * x, axis=1, keepdims=True)
    flat = numpy.linalg.norm(z, axis=1) < 1e-6
    z[flat] = numpy.cross(x[flat], [0.0, 1.0, 0.3])
    z = _unit(z)
    m = numpy.stack([x, numpy.cross(z, x), z], axis=2)  # columns: the local axes
    # Vectorized Shepperd's method: exact for all rotations including 180-degree axes.
    m00, m01, m02 = m[:, 0, 0], m[:, 0, 1], m[:, 0, 2]
    m10, m11, m12 = m[:, 1, 0], m[:, 1, 1], m[:, 1, 2]
    m20, m21, m22 = m[:, 2, 0], m[:, 2, 1], m[:, 2, 2]
    trace = m00 + m11 + m22
    n = len(m)
    w = numpy.empty(n, dtype=numpy.float64)
    qx = numpy.empty(n, dtype=numpy.float64)
    qy = numpy.empty(n, dtype=numpy.float64)
    qz = numpy.empty(n, dtype=numpy.float64)
    b0 = trace > 0.0
    b1 = (~b0) & (m00 >= m11) & (m00 >= m22)
    b2 = (~b0) & (~b1) & (m11 >= m22)
    b3 = ~(b0 | b1 | b2)
    if b0.any():
        s = 2.0 * numpy.sqrt(numpy.maximum(1e-12, 1.0 + trace[b0]))
        w[b0] = 0.25 * s
        qx[b0] = (m21[b0] - m12[b0]) / s
        qy[b0] = (m02[b0] - m20[b0]) / s
        qz[b0] = (m10[b0] - m01[b0]) / s
    if b1.any():
        s = 2.0 * numpy.sqrt(numpy.maximum(1e-12, 1.0 + m00[b1] - m11[b1] - m22[b1]))
        w[b1] = (m21[b1] - m12[b1]) / s
        qx[b1] = 0.25 * s
        qy[b1] = (m01[b1] + m10[b1]) / s
        qz[b1] = (m02[b1] + m20[b1]) / s
    if b2.any():
        s = 2.0 * numpy.sqrt(numpy.maximum(1e-12, 1.0 + m11[b2] - m00[b2] - m22[b2]))
        w[b2] = (m02[b2] - m20[b2]) / s
        qx[b2] = (m01[b2] + m10[b2]) / s
        qy[b2] = 0.25 * s
        qz[b2] = (m12[b2] + m21[b2]) / s
    if b3.any():
        s = 2.0 * numpy.sqrt(numpy.maximum(1e-12, 1.0 + m22[b3] - m00[b3] - m11[b3]))
        w[b3] = (m10[b3] - m01[b3]) / s
        qx[b3] = (m02[b3] + m20[b3]) / s
        qy[b3] = (m12[b3] + m21[b3]) / s
        qz[b3] = 0.25 * s
    return numpy.stack([w, qx, qy, qz], axis=1)


class Botany(Weathering):
    """Weathering's node arithmetic for the vegetation's materials, its nodes named "Tetragon
    vegetation ..."."""

    def add(self, kind, inputs=(), **settings):
        node = super().add(kind, inputs, **settings)
        node.name = "Tetragon vegetation " + kind.removeprefix("ShaderNode")
        return node

    def attribute(self, name, kind="GEOMETRY"):
        node = self.add("ShaderNodeAttribute", attribute_type=kind, attribute_name=name)
        return node.outputs["Fac"]

    def gradient(self, value, stops, interpolation="LINEAR"):
        """A colour ramp over value through (position, rgb) stops."""
        node = self.add("ShaderNodeValToRGB", (value,))
        ramp = node.color_ramp
        ramp.interpolation = interpolation
        ramp.elements[0].position, ramp.elements[0].color = stops[0][0], (*stops[0][1], 1)
        ramp.elements[1].position, ramp.elements[1].color = stops[-1][0], (*stops[-1][1], 1)
        for position, colour in stops[1:-1]:
            ramp.elements.new(position).color = (*colour, 1)
        return node.outputs["Color"]

    def mix(self, factor, a, b, blend="MIX"):
        a, b = ((*c, 1.0) if isinstance(c, tuple) and len(c) == 3 else c for c in (a, b))
        return super().mix(factor, a, b, blend)

    def lerp(self, value, low, high):
        """low + value * (high - low), for a value 0..1."""
        return self.math("ADD", self.math("MULTIPLY", value, high - low), low)

    def finish(self, surface):
        out = self.nodes.get("Material Output")
        self.links.new(surface, out.inputs["Surface"])


LEAF_COLOURS = {
    # Scene-linear: shaded, mid and sunlit greens, young growth at the twig tips, the paler
    # underside, and the colour a leaf turns as it ages (late summer: a few, see the `age`).
    "linden": ((0.026, 0.056, 0.011), (0.052, 0.106, 0.019), (0.105, 0.168, 0.030),
               (0.17, 0.25, 0.045), (0.085, 0.115, 0.045), (0.42, 0.30, 0.035)),
    "elm": ((0.022, 0.048, 0.011), (0.046, 0.090, 0.018), (0.085, 0.140, 0.026),
            (0.14, 0.21, 0.04), (0.07, 0.095, 0.04), (0.34, 0.24, 0.04)),
    "plane": ((0.034, 0.068, 0.014), (0.068, 0.125, 0.024), (0.125, 0.190, 0.036),
              (0.19, 0.26, 0.05), (0.10, 0.13, 0.06), (0.30, 0.17, 0.045)),
    "birch": ((0.026, 0.062, 0.011), (0.055, 0.115, 0.019), (0.100, 0.172, 0.030),
              (0.16, 0.24, 0.045), (0.10, 0.135, 0.055), (0.55, 0.40, 0.05)),
    "cherry": ((0.040, 0.052, 0.014), (0.075, 0.098, 0.025), (0.12, 0.145, 0.04),
               (0.20, 0.10, 0.05), (0.09, 0.10, 0.05), (0.45, 0.13, 0.05)),
    "hedge": ((0.020, 0.048, 0.010), (0.042, 0.090, 0.017), (0.080, 0.140, 0.028),
              (0.13, 0.21, 0.04), (0.065, 0.09, 0.04), (0.30, 0.18, 0.05)),
}  # fmt: skip


def leaf_card_material(kind):
    """A species' leaf: its atlas (leaf_atlas) cuts the card to the leaf (alpha) and gives it
    veins in relief (bump) and a mottle; its green steps from shaded to sunlit with the spray's
    `tint` and `sun` (instance attributes) and the leaf's own leaf_rand, young leaves at the
    twig's tip (leaf_pos) lighter, aged ones (`age`) turning at the margin and spots first; the
    underside paler and rougher; and a third of its light passes through, so it glows against
    the sun."""
    name = f"Tetragon leaves {kind}"
    if (mat := bpy.data.materials.get(name)) is not None:
        return mat
    dark, mid, light, young, under, autumn = LEAF_COLOURS[kind]
    mat = material(name, mid, 0.42)
    b = Botany(mat)
    bsdf = b.nodes.get("Principled BSDF")
    image, _ = leaf_atlas(kind)
    uv = b.add("ShaderNodeUVMap", uv_map="UVMap").outputs["UV"]
    tex = b.add("ShaderNodeTexImage", {"Vector": uv}, image=image, interpolation="Linear")
    channels = b.add("ShaderNodeSeparateColor", (tex.outputs["Color"],)).outputs
    veins, mottle, edge = channels["Red"], channels["Green"], channels["Blue"]
    tint, sun, age = (b.attribute(n, "INSTANCER") for n in ("tint", "sun", "age"))
    rand, pos = b.attribute("leaf_rand"), b.attribute("leaf_pos")
    key = b.math("ADD", b.math("MULTIPLY", tint, 0.55), b.math("MULTIPLY", rand, 0.45))
    colour = b.gradient(key, [(0.0, dark), (0.5, mid), (1.0, light)])
    colour = b.vector("SCALE", colour, b.lerp(sun, 0.72, 1.12))
    colour = b.mix(b.math("MULTIPLY", b.math("POWER", pos, 2.0), 0.45), colour, young)
    colour = b.vector("SCALE", colour, b.lerp(mottle, 0.82, 1.18))
    colour = b.mix(b.math("MULTIPLY", veins, 0.22), colour, tuple(c * 1.25 for c in light))
    turned = b.math("MULTIPLY", b.ramp(age, 0.80, 0.97), b.lerp(edge, 0.5, 1.0))
    colour = b.mix(turned, colour, autumn)
    browned = b.math("MULTIPLY", b.math("POWER", edge, 2.0), b.lerp(age, 0.06, 0.76))
    colour = b.mix(browned, colour, (0.10, 0.065, 0.025))
    back = b.add("ShaderNodeNewGeometry").outputs["Backfacing"]
    colour = b.mix(b.math("MULTIPLY", back, 0.45), colour, under)
    b.links.new(colour, bsdf.inputs["Base Color"])
    b.links.new(b.lerp(back, 0.40, 0.62), bsdf.inputs["Roughness"])
    bsdf.inputs["Specular IOR Level"].default_value = 0.5
    bump = b.add("ShaderNodeBump", {"Height": veins, "Strength": 0.35, "Distance": 0.0004})
    bump.invert = True  # the veins sunk into the upper face
    b.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    glow = b.add(
        "ShaderNodeBsdfTranslucent", {"Color": b.vector("MULTIPLY", colour, (1.6, 1.75, 0.55))}
    )
    leaf = b.add(
        "ShaderNodeMixShader",
        (b.lerp(veins, 0.34, 0.18), bsdf.outputs["BSDF"], glow.outputs["BSDF"]),
    )
    clear = b.add("ShaderNodeBsdfTransparent")
    cut = b.add(
        "ShaderNodeMixShader",
        (b.ramp(tex.outputs["Alpha"], 0.42, 0.58), clear.outputs["BSDF"], leaf.outputs["Shader"]),
    )
    b.finish(cut.outputs["Shader"])
    return mat


def petal_material(name, colour, translucency=0.35):
    """Petals of `colour` (scene-linear), each a little lighter or darker (leaf_rand), lit
    through from behind."""
    if (mat := bpy.data.materials.get(name)) is not None:
        return mat
    mat = material(name, colour, 0.5)
    b = Botany(mat)
    bsdf = b.nodes.get("Principled BSDF")
    swatch = b.add("ShaderNodeRGB")
    swatch.outputs[0].default_value = (*colour, 1)
    tone = b.vector("SCALE", swatch.outputs[0], b.lerp(b.attribute("leaf_rand"), 0.8, 1.12))
    b.links.new(tone, bsdf.inputs["Base Color"])
    glow = b.add("ShaderNodeBsdfTranslucent", {"Color": tone})
    mix = b.add("ShaderNodeMixShader", (translucency, bsdf.outputs["BSDF"], glow.outputs["BSDF"]))
    b.finish(mix.outputs["Shader"])
    return mat


SPRAYS = {
    # A spray of each kind: leaves on its twig (fewest, most), their length (m), the twig's
    # length (m) and radius at its base, the petiole's length, the leaves' angle off the twig
    # (degrees), how far the twig droops, the leaves' V-fold and arch, flowers on it.
    "linden": dict(leaves=(6, 9), size=(0.062, 0.088), twig=(0.26, 0.38), girth=0.0032,
                   petiole=0.032, angle=62, droop=0.10, fold=0.16, arch=0.22, flowers=(0, 0)),
    "elm": dict(leaves=(9, 13), size=(0.07, 0.105), twig=(0.30, 0.44), girth=0.0030,
                petiole=0.008, angle=50, droop=0.06, fold=0.20, arch=0.14, flowers=(0, 0)),
    "plane": dict(leaves=(3, 5), size=(0.12, 0.165), twig=(0.22, 0.34), girth=0.0045,
                  petiole=0.06, angle=56, droop=0.14, fold=0.10, arch=0.24, flowers=(0, 0)),
    "birch": dict(leaves=(6, 9), size=(0.042, 0.060), twig=(0.30, 0.48), girth=0.0022,
                  petiole=0.022, angle=46, droop=0.04, fold=0.12, arch=0.14, flowers=(0, 0)),
    "cherry": dict(leaves=(1, 3), size=(0.055, 0.08), twig=(0.18, 0.28), girth=0.0035,
                   petiole=0.016, angle=45, droop=0.08, fold=0.22, arch=0.16, flowers=(12, 18)),
    "hedge": dict(leaves=(7, 11), size=(0.034, 0.050), twig=(0.10, 0.16), girth=0.0022,
                  petiole=0.005, angle=55, droop=0.03, fold=0.18, arch=0.14, flowers=(0, 0)),
}  # fmt: skip

TWIG_COLOURS = {
    "linden": (0.10, 0.055, 0.035), "elm": (0.075, 0.055, 0.04), "plane": (0.11, 0.09, 0.06),
    "birch": (0.065, 0.035, 0.026), "cherry": (0.09, 0.04, 0.03), "hedge": (0.08, 0.065, 0.045),
}  # fmt: skip


def build_spray(shape, kind, rng, flower_colour=None):
    """One spray of `kind` into `shape`, in its own frame: the twig along +x from the origin,
    drooping, zig-zagging a little at each leaf as a linden's or an elm's does, the leaves
    alternating either side on petioles, the largest mid-twig, their upper faces up (+z) with a
    random roll; a last leaf at the tip. A cherry's carries blossom in clusters of
    five-petalled flowers; with `flower_colour` (a hedge in bloom) the leaves give way to
    four-petalled flowers in pairs along the twig, as a forsythia's do."""
    spec = SPRAYS[kind]
    leaf_shape = LEAF_SHAPES[kind]
    _, outlines = leaf_atlas(kind)
    polygons = [card_polygon(leaf_shape, o, 34 if kind == "plane" else 22) for o in outlines]
    length = rng.uniform(*spec["twig"])
    count = rng.randint(*spec["leaves"])
    if flower_colour is not None:
        count = rng.randint(0, 2)
    knots = 6
    twig = [
        Vector((length * t, 0.004 * (-1) ** i * (0 < i < knots), -spec["droop"] * length * t * t))
        for i, t in enumerate(i / knots for i in range(knots + 1))
    ]
    girth = spec["girth"]
    shape.tube(twig, [girth * (1 - 0.6 * i / knots) for i in range(knots + 1)], 1)

    def along(t):
        index = min(knots - 1, int(t * knots))
        return twig[index].lerp(twig[index + 1], t * knots - index)

    for i in range(count + 1):
        terminal = i == count
        t = 1.0 if terminal else 0.14 + 0.8 * (i + rng.uniform(0.1, 0.9)) / max(count, 1)
        node = along(t)
        sway = 1 if i % 2 else -1
        if terminal:
            out = Vector((1.0, rng.uniform(-0.15, 0.15), rng.uniform(-0.05, 0.15))).normalized()
        else:
            angle = math.radians(spec["angle"] + rng.uniform(-12, 12))
            out = Vector((math.cos(angle), sway * math.sin(angle), rng.uniform(-0.1, 0.12)))
            out.normalize()
        base = node + out * spec["petiole"]
        if spec["petiole"] > 0.01:
            shape.tube([node, base], [girth * 0.45, girth * 0.3], 1)
        fwd = (out + Vector((0, 0, rng.uniform(-0.25, 0.08)))).normalized()
        up = Vector((0, 0, 1)) - fwd * fwd.z  # square to fwd; rolled about it (Rodrigues)
        roll = rng.uniform(-0.8, 0.8)
        up = up * math.cos(roll) + fwd.cross(up) * math.sin(roll)
        side = fwd.cross(up.normalized())
        size = rng.uniform(*spec["size"]) * (0.78 + 0.3 * math.sin(math.pi * min(t, 0.95)))
        tile = rng.randrange(4)
        shape.leaf_card(
            polygons[tile],
            leaf_shape["centre"],
            tile,
            base,
            fwd,
            side,
            size,
            spec["fold"] * rng.uniform(0.6, 1.4),
            spec["arch"] * rng.uniform(0.6, 1.4),
            leaf_rand=rng.random(),
            leaf_pos=t,
        )
    blossoms = (
        (rng.randint(6, 10), 4) if flower_colour is not None else (rng.randint(*spec["flowers"]), 5)
    )
    for f in range(blossoms[0]):
        t = 0.1 + 0.88 * (f + rng.uniform(0.2, 0.8)) / blossoms[0]
        node = along(t)
        sway = 1 if f % 2 else -1
        axis = Vector((rng.uniform(-0.2, 0.6), sway * rng.uniform(0.3, 0.9), rng.uniform(0.1, 0.9)))
        axis.normalize()
        stalk = rng.uniform(0.008, 0.03)
        centre = node + axis * stalk
        shape.tube([node, centre], [girth * 0.3, girth * 0.25], 1)
        if blossoms[1] == 4:  # forsythia: narrow petals, bells nodding
            shape.flower(centre, (axis - Vector((0, 0, 0.6))).normalized(), 4,
                         rng.uniform(0.011, 0.016), rng.uniform(0.0035, 0.005), 2,
                         cup=0.5, roll=rng.uniform(0, 6.3), leaf_rand=rng.random())  # fmt: skip
        else:
            shape.flower(centre, axis, 5, rng.uniform(0.016, 0.022), rng.uniform(0.012, 0.016), 2,
                         cup=0.3, roll=rng.uniform(0, 6.3), leaf_rand=rng.random())  # fmt: skip


def spray_shapes(kind, variants=4, flower_colour=None):
    """`variants` sprays of `kind` (build_spray), shared by every plant of the kind; for a hedge
    in bloom, its flowering sprays in `flower_colour` (sRGB hex)."""
    leaf = leaf_card_material(kind)
    twig = material(f"Tetragon twig {kind}", TWIG_COLOURS[kind], 0.72)
    if flower_colour is not None:
        petals = petal_material(f"Tetragon flowers {flower_colour}", hex_linear(flower_colour))
        prefix = f"Tetragon blossom spray {kind} {flower_colour}"
    else:
        petals = petal_material("Tetragon cherry blossom", (0.82, 0.52, 0.60), 0.42)
        prefix = f"Tetragon spray {kind}"
    shapes = []
    for v in range(variants):
        rng = random.Random(zlib.crc32(f"{prefix} {v}".encode()))
        shapes.append(
            plant_object(
                f"{prefix} {v}",
                lambda shape, rng=rng: build_spray(shape, kind, rng, flower_colour),
                (leaf, twig, petals),
            )
        )
    return shapes


BARKS = {
    # A species' bark: its pattern, colours (fissure to plate, or a plane's patches), the
    # pattern's scale across and along the stem (per metre), its relief (m), its twigs'
    # colour, and how much moss it takes on its north side and the tops of its limbs.
    "linden": dict(pattern="ridged", scale=(14.0, 1.6), relief=0.008, moss=0.8,
                   colours=((0.016, 0.012, 0.010), (0.056, 0.045, 0.035), (0.108, 0.090, 0.070))),
    "elm": dict(pattern="ridged", scale=(10.0, 1.9), relief=0.014, moss=1.0,
                colours=((0.010, 0.008, 0.006), (0.042, 0.033, 0.025), (0.085, 0.070, 0.052))),
    "plane": dict(pattern="patches", scale=(1.7, 0.9), relief=0.003, moss=0.35,
                  colours=((0.16, 0.15, 0.11), (0.24, 0.22, 0.16), (0.40, 0.38, 0.27),
                           (0.29, 0.30, 0.21))),
    "birch": dict(pattern="lenticels", scale=(7.0, 40.0), relief=0.003, moss=0.45,
                  colours=((0.045, 0.040, 0.036), (0.40, 0.39, 0.36), (0.62, 0.60, 0.55))),
    "blossom": dict(pattern="cherry", scale=(4.0, 26.0), relief=0.002, moss=0.5,
                    colours=((0.055, 0.026, 0.020), (0.105, 0.048, 0.034), (0.20, 0.15, 0.12))),
}  # fmt: skip
BARKS["deciduous"] = BARKS["linden"]


def bark_material(kind, north=(0.0, 1.0)):
    """A species' bark over the stems' metre UVs (u round, v along): a linden's or an elm's
    interlacing ridges and fissures, a plane's camouflage of flaking patches, a birch's white
    with dark lenticels over a black, fissured foot, a cherry's glossy mahogany banded with
    lenticels; in relief (bump), the twigs (bark_r, the stem's radius) smooth and their own
    colour; moss low on the side facing `north` (model x, y) and on the tops of big limbs."""
    name = f"Tetragon bark {kind}"
    if (mat := bpy.data.materials.get(name)) is not None:
        return mat
    spec = BARKS[kind]
    colours = spec["colours"]
    mat = material(name, colours[1], 0.86)
    b = Botany(mat)
    bsdf = b.nodes.get("Principled BSDF")
    uv = b.add("ShaderNodeUVMap", uv_map="UVMap").outputs["UV"]
    z = b.add("ShaderNodeSeparateXYZ", (b.add("ShaderNodeTexCoord").outputs["Object"],))
    z = z.outputs["Z"]
    normal = b.add("ShaderNodeNewGeometry").outputs["Normal"]
    girth = b.attribute("bark_r")
    coords = b.vector("MULTIPLY", uv, (*spec["scale"], 1.0))
    wobble = b.add("ShaderNodeTexNoise", {"Vector": coords, "Scale": 0.8})
    shift = b.vector("SUBTRACT", wobble.outputs["Color"], (0.5, 0.5, 0.5))
    warped = b.vector("ADD", coords, b.vector("MULTIPLY", shift, (0.35, 0.15, 0.0)))
    fine = b.noise(b.vector("SCALE", coords, 6.0), 1.0, detail=5.0, roughness=0.6)

    def ridges(at, dark, mid, light):
        # Long plates up the stem between narrow fissures that part and join in a net: the
        # edges of Voronoi cells many times taller than wide (the scale stretches them);
        # 0 in the fissures, 1 on the plates, streaked along them.
        cells = b.add("ShaderNodeTexVoronoi", {"Vector": at}, feature="DISTANCE_TO_EDGE")
        plates = b.ramp(cells.outputs["Distance"], 0.0, 0.12)
        height = b.math("MULTIPLY", plates, b.lerp(fine, 0.6, 1.0))
        return b.gradient(height, [(0.0, dark), (0.4, mid), (1.0, light)]), height

    pattern = spec["pattern"]
    if pattern == "ridged":
        colour, height = ridges(warped, *colours)
        blotches = b.noise(b.vector("MULTIPLY", uv, (1.2, 0.5, 1.0)), 1.0, detail=3.0)
        colour = b.vector("SCALE", colour, b.lerp(blotches, 0.72, 1.25))
        lichen = b.ramp(b.noise(b.vector("SCALE", uv, 1.3), 1.0, detail=4.0), 0.58, 0.7)
        colour = b.mix(b.math("MULTIPLY", lichen, 0.45), colour, (0.15, 0.16, 0.12))
    elif pattern == "patches":
        cells = b.add("ShaderNodeTexVoronoi", {"Vector": warped}, feature="F1")
        tone = b.add("ShaderNodeSeparateColor", (cells.outputs["Color"],)).outputs["Red"]
        stops = [(0.0, colours[0]), (0.3, colours[1]), (0.6, colours[2]), (0.85, colours[3])]
        colour = b.gradient(tone, stops, "CONSTANT")
        rims = b.add("ShaderNodeTexVoronoi", {"Vector": warped}, feature="DISTANCE_TO_EDGE")
        rim = b.ramp(rims.outputs["Distance"], 0.0, 0.05)
        colour = b.vector("SCALE", colour, b.lerp(rim, 0.7, 1.0))
        height = b.math("ADD", b.math("MULTIPLY", rim, 0.6), b.math("MULTIPLY", fine, 0.4))
        old = b.ramp(b.math("ADD", z, b.math("MULTIPLY", fine, 0.8)), 0.7, 1.5, 1.0, 0.0)
        base, base_height = ridges(b.vector("MULTIPLY", uv, (10.0, 1.4, 1.0)),
                                   (0.02, 0.017, 0.014), (0.05, 0.044, 0.036), (0.10, 0.09, 0.075))  # fmt: skip
        colour = b.mix(old, colour, base)
        height = b.math("ADD", height, b.math("MULTIPLY", old, base_height))
    else:  # birch and cherry: lenticels, horizontal dashes
        tone = b.noise(b.vector("MULTIPLY", uv, (0.8, 3.0, 1.0)), 1.0, detail=3.0)
        colour = b.vector("SCALE", colours[2], b.lerp(tone, 0.85, 1.1))
        dashes = b.add("ShaderNodeTexVoronoi", {"Vector": coords}, feature="F1")
        dash = b.ramp(dashes.outputs["Distance"], 0.10, 0.22, 1.0, 0.0)
        dash = b.math("MULTIPLY", dash, b.ramp(b.noise(coords, 0.4, detail=2.0), 0.35, 0.6))
        if pattern == "lenticels":
            colour = b.mix(b.math("MULTIPLY", dash, 0.88), colour, colours[0])
            foot = b.ramp(b.math("ADD", z, b.math("MULTIPLY", fine, 1.0)), 0.55, 1.6, 1.0, 0.0)
            base, base_height = ridges(b.vector("MULTIPLY", uv, (9.0, 1.6, 1.0)),
                                       (0.13, 0.125, 0.11), (0.045, 0.04, 0.036), (0.026, 0.023, 0.02))  # fmt: skip
            colour = b.mix(foot, colour, base)
            height = b.math(
                "ADD", b.math("MULTIPLY", dash, 0.3), b.math("MULTIPLY", foot, base_height)
            )
        else:
            colour = b.mix(b.math("MULTIPLY", dash, 0.8), colours[1], colours[2])
            height = b.math("MULTIPLY", dash, 0.4)
            bsdf.inputs["Coat Weight"].default_value = 0.25
    twig = b.ramp(girth, 0.010, 0.045, 1.0, 0.0)
    colour = b.mix(twig, colour, TWIG_COLOURS.get(
        {"blossom": "cherry", "deciduous": "linden"}.get(kind, kind), TWIG_COLOURS["linden"]))  # fmt: skip
    height = b.math("MULTIPLY", height, b.math("SUBTRACT", 1.0, twig))
    facing = b.vector("DOT_PRODUCT", normal, (north[0], north[1], 0.0))
    upward = b.add("ShaderNodeSeparateXYZ", (normal,)).outputs["Z"]
    low = b.math("MULTIPLY", b.ramp(facing, -0.2, 0.8), b.ramp(z, 0.3, 2.4, 1.0, 0.0))
    limbs = b.math("MULTIPLY", b.ramp(upward, 0.35, 0.9), b.ramp(girth, 0.05, 0.14))
    patches = b.ramp(b.noise(b.vector("SCALE", uv, 2.2), 1.0, detail=5.0), 0.42, 0.62)
    moss = b.math("MULTIPLY", b.math("ADD", low, b.math("MULTIPLY", limbs, 0.6)), patches)
    moss = b.math("MINIMUM", b.math("MULTIPLY", moss, spec["moss"]), 1.0)
    colour = b.mix(moss, colour, b.vector("SCALE", (0.040, 0.068, 0.012), b.lerp(fine, 0.8, 1.2)))
    b.links.new(colour, bsdf.inputs["Base Color"])
    b.links.new(b.lerp(moss, 0.36 if pattern == "cherry" else 0.86, 0.95), bsdf.inputs["Roughness"])
    height = b.math("ADD", height, b.math("MULTIPLY", moss, b.math("MULTIPLY", fine, 0.4)))
    bump = b.add("ShaderNodeBump", {"Height": height, "Strength": 0.9, "Distance": spec["relief"]})
    b.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


TREE_HABITS = {
    # How a species grows: where its crown starts (a fraction of its height) and its shape
    # (_crown_profile), its scaffold limbs (count, degrees from upright) or the share of the
    # crown its leader climbs, how strongly its shoots turn up (gravitropism) and out to the
    # light (phototropism), how far its outer branches sag, how clumped its foliage is (lobes)
    # and how hollow its crown, its trunk's radius per metre of height, its leaf, the gap
    # between its sprays (m) along twigs thinner than `leafy` (m) and the fan of sprays at
    # each twig's tip, and whether its twigs weep.
    "linden": dict(base=0.30, crown="ovoid", scaffolds=0, spread=0, up=0.16, out=0.05, leader=0.45,
                   sag=0.030, lobes=15, hollow=0.42, trunk=0.019, leaf="linden", gap=0.08, fan=5,
                   leafy=0.022, weep=False),
    "elm": dict(base=0.34, crown="vase", scaffolds=4, spread=30, up=0.30, out=0.04, leader=0.0,
                sag=0.022, lobes=14, hollow=0.50, trunk=0.020, leaf="elm", gap=0.065, fan=6,
                leafy=0.022, weep=False),
    "plane": dict(base=0.27, crown="dome", scaffolds=3, spread=48, up=0.10, out=0.08, leader=0.0,
                  sag=0.034, lobes=11, hollow=0.45, trunk=0.022, leaf="plane", gap=0.12, fan=4,
                  leafy=0.026, weep=False),
    "birch": dict(base=0.22, crown="narrow", scaffolds=0, spread=0, up=0.30, out=0.02, leader=0.75,
                  sag=0.060, lobes=18, hollow=0.35, trunk=0.014, leaf="birch", gap=0.08, fan=3,
                  leafy=0.018, weep=True),
    "blossom": dict(base=0.26, crown="spread", scaffolds=4, spread=50, up=0.14, out=0.06, leader=0.0,
                    sag=0.030, lobes=12, hollow=0.40, trunk=0.021, leaf="cherry", gap=0.07, fan=5,
                    leafy=0.022, weep=False),
}  # fmt: skip
TREE_HABITS["deciduous"] = TREE_HABITS["linden"]


def _crown_profile(crown, t):
    """The crown's radius as a fraction of its widest at height fraction t (0 at its base, 1 at
    its top): an ovoid (a linden), a vase (an elm), a dome (a plane), narrow (a birch) or
    spreading (a cherry)."""
    import numpy

    peak, below, above = {
        "ovoid": (0.42, 0.62, 0.58),
        "vase": (0.70, 0.62, 0.30),
        "dome": (0.36, 0.52, 0.64),
        "narrow": (0.36, 0.45, 0.64),
        "spread": (0.40, 0.50, 0.60),
    }[crown]
    t = numpy.clip(t, 0.0, 1.0)
    d = numpy.where(t < peak, (t - peak) / below, (t - peak) / above)
    return numpy.sqrt(numpy.clip(1 - d * d, 0.0, 1.0))


def grow_tree(habit, h, cr, seed):
    """A tree's skeleton grown by space colonisation (Runions, Lane and Prusinkiewicz 2007):
    attraction points fill its crown's shell, clumped into lobes so the foliage gathers in
    masses with sky between them; from the trunk (leaning a little) and any scaffold limbs,
    each step every node that is the nearest to some points grows a node towards their mean,
    turned up and out by the habit's tropisms, and points a node reaches are spent. Branches
    thicken down the tree by the pipe model (r^2.3 of a branch the sum of its children's), the
    trunk to the habit's girth, and sag with their reach; a birch's twigs weep. Returns a dict:
    positions (n, 3; the trunk's foot at the origin), parent (n; -1 at the root), radius (n),
    trunk (the trunk's node count), pendulous (n, bool), and the crown for placing leaves."""
    import numpy

    rng = numpy.random.default_rng(seed)
    z0 = h * habit["base"] * rng.uniform(0.88, 1.12)
    tall = h - z0
    step = float(numpy.clip(h / 46.0, 0.12, 0.32))
    lean_a = rng.uniform(0, 2 * math.pi)
    lean = numpy.array([math.cos(lean_a), math.sin(lean_a), 0.0]) * rng.uniform(0.0, 0.05) * h
    harmonics = [
        (k, rng.uniform(0.05, 0.16) / k**0.5, rng.uniform(0, 2 * math.pi)) for k in (1, 2, 3, 5)
    ]

    def axis(z):
        return lean * (numpy.clip(numpy.asarray(z, float) / h, 0, 1)[..., None] ** 1.5)

    def reach(t, theta):
        wobble = 1 + sum(a * numpy.cos(k * theta - p) for k, a, p in harmonics)
        return cr * _crown_profile(habit["crown"], t) * wobble

    # Attraction points in the crown's shell, clumped round lobes near its surface which bulge
    # out of it, so the crown's outline is lumpy, masses of foliage with sky between them.
    want = int(numpy.clip(160 * cr * tall, 1500, 9000))
    m = want * 8
    t, theta = rng.random(m), rng.uniform(0, 2 * math.pi, m)
    f = numpy.sqrt(rng.random(m)) * 1.25
    z = z0 + t * tall
    r = f * reach(t, theta)
    points = axis(z) + numpy.stack([r * numpy.cos(theta), r * numpy.sin(theta), z], axis=1)
    k = habit["lobes"]
    lt, lth, lf = (
        rng.uniform(0.08, 0.95, k),
        rng.uniform(0, 2 * math.pi, k),
        rng.uniform(0.75, 1.05, k),
    )
    lz, lr = z0 + lt * tall, reach(lt, lth) * lf
    lobes = axis(lz) + numpy.stack([lr * numpy.cos(lth), lr * numpy.sin(lth), lz], axis=1)
    sigma = rng.uniform(0.18, 0.32, k) * cr
    d2 = ((points[:, None, :] - lobes[None]) ** 2).sum(-1)
    clump = numpy.exp(-d2 / (2 * sigma**2)).max(axis=1)
    shell = numpy.where(f >= habit["hollow"], 1.0, 0.22)  # a few inside, for inner limbs
    odds = numpy.where(f <= 1.0, shell * (0.05 + 0.95 * clump), 0.9 * clump**2)
    attractors = points[rng.random(m) < odds][:want]

    # The trunk, rings close together at its foot for the flare, then the scaffold limbs.
    cap = 60000
    pos, parent = numpy.zeros((cap, 3)), numpy.full(cap, -1, dtype=numpy.int64)
    heights = [-0.12, 0.0, 0.07, 0.16, 0.28, 0.44, 0.65, 0.9]
    heights = [v for v in heights if v < z0 - 0.3]
    heights += list(numpy.arange(heights[-1] + step * 1.3, z0, step * 1.3)) + [z0]
    wob = rng.uniform(0.02, 0.06, 2), rng.uniform(0, 2 * math.pi, 2)
    n = 0
    for i, height in enumerate(heights):
        sway = numpy.array([wob[0][0] * math.sin(height * 0.9 + wob[1][0]),
                            wob[0][1] * math.sin(height * 0.7 + wob[1][1]), 0.0])  # fmt: skip
        pos[n] = axis(height) + sway * min(1.0, height / 2) + [0, 0, height]
        parent[n] = i - 1
        n += 1
    trunk = n
    top = n - 1
    # A leader up through the crown (a linden's, a birch's), from which limbs leave at every
    # height, or scaffold limbs from the trunk's top (an elm's vase, a plane's spread).
    d, prev = numpy.array([0.0, 0.0, 1.0]), top
    for _ in range(int(tall * habit["leader"] / step)):
        d = _unit(d + rng.normal(0, 0.05, 3) + [0, 0, 0.08])
        pos[n], parent[n] = pos[prev] + d * step, prev
        prev, n = n, n + 1
    first = rng.uniform(0, 2 * math.pi)
    for s in range(habit["scaffolds"]):
        az = first + s * 2 * math.pi / habit["scaffolds"] + rng.normal(0, 0.25)
        tilt = math.radians(habit["spread"] + rng.normal(0, 7))
        d = numpy.array(
            [math.sin(tilt) * math.cos(az), math.sin(tilt) * math.sin(az), math.cos(tilt)]
        )
        prev, at = top, pos[top].copy()
        for _ in range(int(tall * rng.uniform(0.22, 0.34) / step)):
            d = _unit(d + [0, 0, habit["up"] * 0.15] + rng.normal(0, 0.06, 3))
            at = at + d * step
            pos[n], parent[n] = at, prev
            prev, n = n, n + 1

    # Space colonisation.
    kill, last = 1.3 * step, numpy.zeros((cap, 3))
    alive = numpy.ones(len(attractors), dtype=bool)
    dist = numpy.linalg.norm(attractors[:, None, :] - pos[None, :n], axis=2)
    nearest, near = dist.argmin(axis=1), dist.min(axis=1)
    alive &= near > kill
    lift = numpy.array([0.0, 0.0, habit["up"]])
    influence = 0.65 * cr + 0.6  # limbs leave the leader at every height, not all at its foot
    for _ in range(int(4 * (cr + tall) / step)):
        active = alive & (near < influence)
        if not active.any():
            break
        idx = nearest[active]
        pull = _unit(attractors[active] - pos[idx])
        total = numpy.zeros((n, 3))
        numpy.add.at(total, idx, pull)
        counts = numpy.bincount(idx, minlength=n)
        grow = numpy.flatnonzero(counts)
        mean = total[grow] / counts[grow, None]
        radial = pos[grow] - axis(pos[grow, 2])
        radial[:, 2] = 0
        d = _unit(
            _unit(mean) + lift + habit["out"] * _unit(radial) + rng.normal(0, 0.18, (len(grow), 3))
        )
        keep = (numpy.linalg.norm(mean, axis=1) > 0.12) & (
            numpy.sum(d * last[grow], axis=1) < 0.985
        )
        grow, d = grow[keep], d[keep]
        if not len(grow) or n + len(grow) > cap:
            break
        new = pos[grow] + d * step
        pos[n : n + len(grow)], parent[n : n + len(grow)], last[grow] = new, grow, d
        n += len(grow)
        live = numpy.flatnonzero(alive)
        a = attractors[live]
        dd = (a * a).sum(1)[:, None] + (new * new).sum(1)[None, :] - 2 * a @ new.T
        j = dd.argmin(axis=1)
        gap = numpy.sqrt(numpy.maximum(dd[numpy.arange(len(live)), j], 0))
        closer = gap < near[live]
        nearest[live[closer]], near[live[closer]] = n - len(grow) + j[closer], gap[closer]
        alive[live[gap < kill]] = False

    # A birch's twigs weep: strands hanging from the tips of its upper crown.
    pendulous = numpy.zeros(cap, dtype=bool)
    if habit["weep"]:
        tips = numpy.setdiff1d(numpy.arange(trunk, n), parent[:n])
        for tip in tips[pos[tips, 2] > z0 + 0.15 * tall]:
            d = _unit(pos[tip] - pos[parent[tip]])
            prev = tip
            for _ in range(int(rng.uniform(0.4, 1.3) / 0.16)):
                if n >= cap:
                    break
                d = _unit(d * 0.5 + [0, 0, -0.5] + rng.normal(0, 0.08, 3))
                pos[n], parent[n], pendulous[n] = pos[prev] + d * 0.16, prev, True
                prev, n = n, n + 1
    pos, parent, pendulous = pos[:n], parent[:n], pendulous[:n]

    # Pipe model radii, remapped so the twigs stay twigs and the trunk takes the habit's girth.
    tip_r, power = 0.0055, 2.3
    flow = numpy.zeros(n)
    childless = numpy.ones(n, dtype=bool)
    childless[parent[parent >= 0]] = False
    flow[childless] = tip_r**power
    for i, p in zip(range(n - 1, 0, -1), parent[:0:-1].tolist(), strict=True):
        flow[p] += flow[i]
    radius = flow ** (1 / power)
    target = float(numpy.clip(habit["trunk"] * h, 0.05, 0.42))
    if radius[0] > tip_r * 1.5:
        radius = tip_r * (radius / tip_r) ** (
            math.log(target / tip_r) / math.log(radius[0] / tip_r)
        )
    radius[:trunk] *= 1 + 0.22 * (1 - numpy.clip(pos[:trunk, 2] / max(z0, 0.1), 0, 1))
    # Smooth the limbs' kinks (the twigs keep a few: they zig-zag), then sag them by their
    # reach, children with their parents.
    main = numpy.full(n, -1)
    best = numpy.zeros(n)
    for i, p in enumerate(parent.tolist()):
        if p >= 0 and radius[i] > best[p]:
            best[p], main[p] = radius[i], i
    inner = numpy.flatnonzero((numpy.arange(n) >= trunk) & (main >= 0))
    for _ in range(3):
        pos[inner] = 0.5 * pos[inner] + 0.25 * (pos[parent[inner]] + pos[main[inner]])
    twiggy = numpy.clip(1 - radius[trunk:] / 0.04, 0, 1)[:, None]
    pos[trunk:] += rng.normal(0, 0.12 * step, (n - trunk, 3)) * twiggy
    flat = numpy.linalg.norm((pos - axis(pos[:, 2]))[:, :2], axis=1)
    thin = numpy.clip(1 - radius / (0.35 * radius[0]), 0, 1)
    drop = numpy.zeros(n)
    for i, p in enumerate(parent.tolist()):
        if i >= trunk and p >= 0:
            run = float(numpy.linalg.norm(pos[i, :2] - pos[p, :2]))
            drop[i] = drop[p] + habit["sag"] * run * flat[i] ** 0.6 * thin[i]
    pos[:, 2] -= drop
    return dict(
        positions=pos,
        parent=parent,
        radius=radius,
        trunk=trunk,
        pendulous=pendulous,
        z0=z0,
        tall=tall,
        axis=axis,
        reach=reach,
    )


def bark_mesh(name, tree, rng):
    """The skeleton as one mesh of tubes: each branch from where it leaves its parent along
    its thickest child, sides by girth (3 for twigs to 24 round the trunk), metre UVs (u round,
    v along) and its radius as `bark_r`. The trunk's foot flares into buttresses over roots
    that run out under the soil."""
    import numpy

    pos, parent, radius = tree["positions"], tree["parent"], tree["radius"]
    n = len(pos)
    children = [[] for _ in range(n)]
    for i, p in enumerate(parent.tolist()):
        if p >= 0:
            children[p].append(i)
    chains, stack = [], [(0, None)]
    while stack:
        start, joint = stack.pop()
        chain = [joint] if joint is not None else []
        node = start
        while node is not None:
            chain.append(node)
            kids = children[node]
            if not kids:
                break
            thickest = max(kids, key=lambda c: radius[c])
            stack.extend((c, node) for c in kids if c != thickest)
            node = thickest
        if len(chain) >= 2:
            chains.append(chain)
    roots = int(rng.integers(4, 7))
    lobe_at = rng.uniform(0, 2 * math.pi) + numpy.arange(roots) * 2 * math.pi / roots
    lobe_at += rng.normal(0, 0.25, roots)
    lobe_k = rng.uniform(0.5, 1.0, roots)
    r0 = float(radius[0])
    verts, quads, uvs, girths = [], [], [], []
    count = 0

    def sweep(points, radii, sides, flare=False):
        nonlocal count
        k = len(points)
        tangent = _unit(numpy.gradient(points, axis=0))
        ref = (
            numpy.array([0.0, 0.0, 1.0])
            if abs(tangent[0, 2]) < 0.9
            else numpy.array([1.0, 0.0, 0.0])
        )
        normals = numpy.empty_like(points)
        normals[0] = _unit(numpy.cross(tangent[0], ref))
        for j in range(1, k):
            v = normals[j - 1] - tangent[j] * numpy.dot(tangent[j], normals[j - 1])
            normals[j] = v / max(numpy.linalg.norm(v), 1e-9)
        binormals = numpy.cross(tangent, normals)
        theta = 2 * math.pi * numpy.arange(sides + 1) / sides
        scale = numpy.ones((k, sides + 1))
        if flare:
            height = numpy.clip(points[:, 2], 0, None)[:, None]
            lobes = sum(
                c * numpy.maximum(0, numpy.cos(theta - a)) ** 6
                for a, c in zip(lobe_at, lobe_k, strict=True)
            )
            scale = 1 + 0.9 * numpy.exp(-height / 0.32) * (0.35 + 0.65 * lobes[None, :])
        ring = points[:, None, :] + (radii[:, None] * scale)[..., None] * (
            numpy.cos(theta)[None, :, None] * normals[:, None, :]
            + numpy.sin(theta)[None, :, None] * binormals[:, None, :]
        )
        verts.append(ring.reshape(-1, 3))
        along = numpy.concatenate(
            [[0.0], numpy.cumsum(numpy.linalg.norm(numpy.diff(points, axis=0), axis=1))]
        )
        around = theta / (2 * math.pi) * 2 * math.pi * radii[0]
        uvs.append(
            numpy.stack(numpy.broadcast_arrays(around[None, :], along[:, None]), axis=-1).reshape(
                -1, 2
            )
        )
        girths.append(numpy.repeat(radii, sides + 1))
        j, s = numpy.meshgrid(numpy.arange(k - 1), numpy.arange(sides), indexing="ij")
        a = count + j * (sides + 1) + s
        quads.append(numpy.stack([a, a + 1, a + sides + 2, a + sides + 1], axis=-1).reshape(-1, 4))
        count += k * (sides + 1)

    for c, chain in enumerate(chains):
        points = pos[chain]
        radii = radius[chain].copy()
        if c > 0:
            radii[0] = radii[1]
        radii[-1] *= 0.4
        r = radii[0]
        sides = (
            24
            if c == 0
            else 3
            if r < 0.006
            else 4
            if r < 0.012
            else 6
            if r < 0.03
            else 8
            if r < 0.07
            else 12
            if r < 0.15
            else 16
        )
        sweep(points, radii, sides, flare=c == 0)
    for a, kk in zip(lobe_at, lobe_k, strict=True):  # roots out under the soil
        out = numpy.array([math.cos(a), math.sin(a), 0.0])
        points = numpy.array(
            [
                out * r0 * 0.5 + [0, 0, 0.3],
                out * r0 * 1.4 + [0, 0, 0.04],
                out * r0 * (2.2 + kk) + [0, 0, -0.08],
            ]
        )
        sweep(points, numpy.array([0.45, 0.32, 0.12]) * r0 * (0.7 + 0.3 * kk), 8)
    mesh = _numpy_mesh(name, numpy.concatenate(verts), numpy.concatenate(quads))
    mesh.uv_layers.new(name="UVMap").data.foreach_set(
        "uv", numpy.concatenate(uvs)[numpy.concatenate(quads).ravel()].astype(numpy.float32).ravel()
    )
    mesh.attributes.new("bark_r", "FLOAT", "POINT").data.foreach_set(
        "value", numpy.concatenate(girths).astype(numpy.float32)
    )
    mesh.shade_smooth()
    mesh["TetragonBranches"] = len(chains)
    return mesh


def spray_points(tree, habit, rng, variants):
    """Where a tree's sprays grow: along every twig thinner than the habit's `leafy`, one each
    `gap` metres, either side and mostly sideways, angled out from the twig, and one at each
    tip carrying it on; fewer deeper in the crown, which sheds its shaded twigs, so the crown is
    leafy outside and shows its branches within. Their leaves face up and out (a birch's weeping
    sprays hang). Returns the points' positions, rotations, scales, spray shapes and floats:
    `sun` (how exposed, outside and high), `tint` and `age`."""
    import numpy

    pos, parent, radius = tree["positions"], tree["parent"], tree["radius"]
    n = len(pos)
    z0, tall = tree["z0"], tree["tall"]
    centre = tree["axis"](pos[:, 2])
    radial = pos - centre
    radial[:, 2] = 0
    rho = numpy.linalg.norm(radial, axis=1)
    t = numpy.clip((pos[:, 2] - z0) / tall, 0, 1)
    depth = numpy.maximum(0, tree["reach"](t, numpy.arctan2(radial[:, 1], radial[:, 0])) - rho)
    depth = numpy.minimum(depth, numpy.maximum(0, z0 + tall - pos[:, 2]))
    nodes = numpy.arange(1, n)
    twigs = nodes[
        (radius[nodes] < habit["leafy"]) & (pos[nodes, 2] > z0 - 0.4) | tree["pendulous"][nodes]
    ]
    seg = pos[twigs] - pos[parent[twigs]]
    length = numpy.linalg.norm(seg, axis=1)
    keep = numpy.clip(1.15 - depth[twigs] / 1.6, 0.12, 1.0)
    per = numpy.floor(length / habit["gap"] * keep + rng.random(len(twigs))).astype(int)
    on = numpy.repeat(numpy.arange(len(twigs)), per)
    s = rng.random(len(on))
    base = pos[parent[twigs]][on] + seg[on] * s[:, None]
    along = _unit(seg[on])
    across = _unit(numpy.cross(along, [0.0, 0.0, 1.0]) + 1e-6)
    lift = numpy.cross(across, along)
    roll = rng.choice([0.0, math.pi], len(on)) + rng.normal(0, 0.55, len(on))
    sideways = across * numpy.cos(roll)[:, None] + lift * numpy.sin(roll)[:, None]
    bend = numpy.radians(rng.uniform(35, 70, len(on)))[:, None]
    heading = along * numpy.cos(bend) + sideways * numpy.sin(bend) + [0, 0, 0.12]
    # A fan of sprays at each twig's tip, round the way it grows: the leaves cluster there.
    tips = numpy.repeat(numpy.setdiff1d(twigs, parent), habit["fan"])
    ahead = _unit(pos[tips] - pos[parent[tips]])
    jitter = rng.normal(0, 1, (len(tips), 3))
    aside = _unit(jitter - ahead * numpy.sum(jitter * ahead, axis=1, keepdims=True))
    spread = numpy.radians(rng.uniform(8, 65, len(tips)))[:, None]
    fan = ahead * numpy.cos(spread) + aside * numpy.sin(spread) + [0, 0, 0.1]
    base = numpy.concatenate([base, pos[tips] - ahead * rng.uniform(0, 0.12, (len(tips), 1))])
    heading = numpy.concatenate([heading, fan])
    owner = numpy.concatenate([twigs[on], tips])
    out = _unit(radial[owner] + 1e-6)
    up = _unit(numpy.array([0.0, 0.0, 1.0]) + 0.4 * out + rng.normal(0, 0.45, (len(out), 3)))
    hanging = tree["pendulous"][owner]
    heading[hanging] = heading[hanging] * 0.4 + [0, 0, -0.6]
    up[hanging] = out[hanging]
    sun = numpy.clip(0.25 + 0.75 * (1 - depth[owner] / 1.5), 0, 1) * (0.7 + 0.3 * t[owner])
    count = len(owner)
    scale = rng.uniform(0.86, 1.12, count) * (1.06 - 0.12 * sun)
    return dict(
        points=base,
        rotations=quaternions(heading, up),
        scales=numpy.repeat(scale[:, None], 3, axis=1),
        variants=rng.integers(0, variants, count),
        floats=dict(sun=sun, tint=rng.random(count), age=rng.beta(1.3, 7.0, count)),
    )


def build_trees(
    layout,
    ground,
    collection,
    seed,
    photoreal=True,
    lib=None,
    camera=None,
    north=(0.0, 1.0),
    heroes=8,
):
    """Procedural European street and park trees (rendering.Tree): linden, elm, plane, birch
    and blossoming cherry, each grown by space colonisation (grow_tree) to its species' habit,
    with a flared, buttressed trunk in its species' bark (bark_material) and leaves on sprays
    (spray_shapes) at its twigs, instanced; in a granite-kerbed pit with a cast-iron grate and
    a few fallen leaves. The `heroes` (eight) trees nearest `camera` (x, y, z; the first ones without
    one) grow their own skeletons; the rest share five per species, scaled and turned, each with
    its own tints. Returns the number of leaves."""
    import numpy

    pit_soil_shared = material("Illustrative tree soil", (0.026, 0.020, 0.013), 0.96)
    pit_kerb_shared = material("Illustrative tree kerb", (0.14, 0.14, 0.136), 0.78)
    pit_grate_shared = material("Illustrative tree grate iron", (0.045, 0.048, 0.050), 0.48, 0.72)
    fallen_mats = [
        material(f"Illustrative fallen leaf {i}", c, 0.62)
        for i, c in enumerate(((0.14, 0.09, 0.025), (0.08, 0.11, 0.02), (0.18, 0.13, 0.035)))
    ]

    def add_tree_pit(idx, tx, ty, pit_w, rng_p):
        box(
            f"Illustrative tree soil bed {idx}",
            (tx, ty, ground + 0.014),
            (pit_w - 0.12, pit_w - 0.12, 0.028),
            pit_soil_shared,
            collection,
        )
        for sx, sy, sw, sd in (
            (tx, ty - pit_w / 2, pit_w + 0.08, 0.09),
            (tx, ty + pit_w / 2, pit_w + 0.08, 0.09),
            (tx - pit_w / 2, ty, 0.09, pit_w - 0.08),
            (tx + pit_w / 2, ty, 0.09, pit_w - 0.08),
        ):
            kb = box(
                f"Illustrative tree pit kerb {idx}",
                (sx, sy, ground + 0.032),
                (sw, sd, 0.065),
                pit_kerb_shared,
                collection,
            )
            bev = kb.modifiers.new("Bevel", "BEVEL")
            bev.width, bev.segments = 0.006, 2
        if photoreal:
            # Cast-iron Copenhagen slotted tree grate flush around the trunk base.
            gw = pit_w - 0.18
            g_verts, g_faces = [], []
            n_bars = 7
            for bi in range(n_bars):
                off = -gw * 0.44 + (gw * 0.88) * (bi / max(1, n_bars - 1))
                if abs(off) < 0.24:
                    continue
                _append_tube(
                    g_verts,
                    g_faces,
                    (tx + off, ty - gw * 0.46, ground + 0.044),
                    (tx + off, ty + gw * 0.46, ground + 0.044),
                    0.011,
                    0.011,
                    4,
                )
                _append_tube(
                    g_verts,
                    g_faces,
                    (tx - gw * 0.46, ty + off, ground + 0.044),
                    (tx + gw * 0.46, ty + off, ground + 0.044),
                    0.011,
                    0.011,
                    4,
                )
            if g_verts:
                mesh_object(
                    f"Illustrative tree grate {idx}",
                    g_verts,
                    g_faces,
                    pit_grate_shared,
                    collection,
                )
            # Subtle scattered 3D fallen summer leaves around the granite pit edge.
            fl_v, fl_f, fl_m = [], [], []
            for _ in range(18):
                ang = rng_p.uniform(0, 2 * math.pi)
                dist = rng_p.uniform(pit_w * 0.35, pit_w * 0.95)
                lx, ly = tx + math.cos(ang) * dist, ty + math.sin(ang) * dist
                la = rng_p.uniform(0, 2 * math.pi)
                fwd_l = Vector(
                    (math.cos(la), math.sin(la), rng_p.uniform(-0.08, 0.12))
                ).normalized()
                side_l = Vector((-math.sin(la), math.cos(la), 0.0))
                _append_botanical_leaf(
                    fl_v,
                    fl_f,
                    fl_m,
                    Vector((lx, ly, ground + 0.018)),
                    fwd_l,
                    side_l,
                    rng_p.uniform(0.045, 0.085),
                    0.52,
                    rng_p.randrange(len(fallen_mats)),
                )
            fl_obj = mesh_object(
                f"Illustrative pit fallen leaves {idx}", fl_v, fl_f, fallen_mats[0], collection
            )
            for fm in fallen_mats[1:]:
                fl_obj.data.materials.append(fm)
            for poly, mi in zip(fl_obj.data.polygons, fl_m, strict=True):
                poly.material_index = mi

    # Each species' sprays, shared by all its trees, and the trees' skeletons: the heroes'
    # their own, the others' five per species, built at the median size of the species' trees.
    def kind_of(spec):
        return spec.get("species", "deciduous")

    if camera is not None:
        order = sorted(
            range(len(layout)),
            key=lambda i: math.dist(layout[i]["position_m"], camera[:2]),
        )
    else:
        order = list(range(len(layout)))
    heroes = set(order[:heroes])
    sizes = {}
    for spec in layout:
        sizes.setdefault(kind_of(spec), []).append((spec["height_m"], spec["crown_radius_m"]))
    prototypes, leaves_total = {}, 0
    for idx, spec in enumerate(layout):
        rng = random.Random(seed * 131 + spec.get("seed", 0) * 17 + idx * 97 + 13)
        tx, ty = spec["position_m"]
        h, cr = spec["height_m"], spec["crown_radius_m"]
        species = kind_of(spec)
        habit = TREE_HABITS[species]
        r_base = max(0.09, min(0.28, h * (0.022 if species == "birch" else 0.030)))
        add_tree_pit(idx, tx, ty, max(0.95, r_base * 5.2), rng)
        shapes = spray_shapes(habit["leaf"])
        group = instancing_group(f"Tetragon sprays {habit['leaf']}", shapes)
        if idx in heroes:
            key, bh, bcr = ("hero", idx), h, cr
            grow_seed = rng.randrange(2**32)
        else:
            variant = idx % 5
            key = (species, variant)
            bh, bcr = (float(numpy.median([v[i] for v in sizes[species]])) for i in (0, 1))
            # zlib.crc32, not hash(): str hashes change from run to run.
            grow_seed = seed * 257 + variant * 1013 + zlib.crc32(species.encode()) % 997
        if key not in prototypes:
            label = (
                f"Illustrative tree {idx}"
                if key[0] == "hero"
                else f"Illustrative tree proto {species} {key[1]}"
            )
            tree = grow_tree(habit, bh, bcr, grow_seed)
            nrng = numpy.random.default_rng(grow_seed + 1)
            sprays = spray_points(tree, habit, nrng, len(shapes))
            trunk_mesh = bark_mesh(f"{label} trunk", tree, nrng)
            trunk_mesh.materials.append(bark_material(species, north))
            prototypes[key] = (trunk_mesh, sprays, bh, bcr)
        trunk_mesh, sprays, bh, bcr = prototypes[key]
        if key[0] == "hero":
            sz, sx, rz = 1.0, 1.0, 0.0
        else:
            sz = h / bh
            sx = min(max(cr / bcr, 0.8 * sz), 1.2 * sz)
            rz = rng.uniform(0, 2 * math.pi)
        # Each tree its own tints: a little lighter or darker, a little further into summer.
        floats = dict(sprays["floats"])
        floats["tint"] = numpy.clip(floats["tint"] + rng.uniform(-0.15, 0.15), 0, 1)
        floats["age"] = numpy.clip(floats["age"] + rng.uniform(0.0, 0.06), 0, 1)
        points = point_mesh(
            f"Illustrative tree foliage {idx}",
            sprays["points"],
            sprays["rotations"],
            sprays["scales"],
            sprays["variants"],
            floats,
        )
        leaves = int(sum(shapes[v].data["TetragonLeaves"] for v in sprays["variants"].tolist()))
        leaves_total += leaves
        trunk = bpy.data.objects.new(f"Illustrative tree trunk {idx}", trunk_mesh)
        collection.objects.link(trunk)
        foliage = instancer(
            f"Illustrative tree foliage {idx}",
            points,
            collection,
            group,
            materials=shapes[0].data.materials,
        )
        foliage["TetragonLeaves"] = leaves
        for obj in (trunk, foliage):
            obj.location = (tx, ty, ground)
            obj.rotation_euler = (0.0, 0.0, rz)
            obj.scale = (sx, sx, sz)
    return leaves_total


# Passers-by: linear RGB. Muted Copenhagen streetwear with a few accents, five skin tones and
# five hair colours.
CROWD_SKIN = [
    (0.56, 0.36, 0.26),
    (0.45, 0.28, 0.19),
    (0.40, 0.23, 0.14),
    (0.22, 0.12, 0.07),
    (0.10, 0.055, 0.035),
]
CROWD_HAIR = [
    (0.012, 0.010, 0.009),
    (0.045, 0.026, 0.014),
    (0.12, 0.07, 0.035),
    (0.42, 0.31, 0.16),
    (0.30, 0.29, 0.28),
]
CROWD_CLOTHES = [
    (0.018, 0.018, 0.020),  # black
    (0.045, 0.047, 0.052),  # charcoal
    (0.016, 0.024, 0.060),  # navy
    (0.30, 0.235, 0.16),  # sand
    (0.24, 0.13, 0.055),  # camel
    (0.065, 0.075, 0.035),  # olive
    (0.55, 0.55, 0.52),  # off-white
    (0.05, 0.08, 0.15),  # denim
    (0.16, 0.16, 0.165),  # grey
    (0.32, 0.035, 0.03),  # red
    (0.38, 0.24, 0.03),  # mustard
    (0.025, 0.07, 0.045),  # forest
]
# Material slots of a crowd's mesh: skin, hair, clothes, then black and white shoes.
SLOT_SKIN, SLOT_HAIR, SLOT_CLOTHES, SLOT_SHOES = 0, 5, 10, 22


def _tube(part, a, b, r0, r1, depth=1.0, seg=10):
    """A capped, tapered tube from a to b into `part` (vertices, faces): elliptical, its depth
    `depth` times its width, the width across the figure (local x)."""
    verts, faces = part
    axis = b - a
    if axis.length < 1e-6:
        return
    d = axis.normalized()
    across = Vector((1, 0, 0)) if abs(d.x) < 0.95 else Vector((0, 1, 0))
    u = (across - d * across.dot(d)).normalized()
    v = d.cross(u)
    start = len(verts)
    for centre, r in ((a, r0), (b, r1)):
        for i in range(seg):
            t = 2 * math.pi * i / seg
            verts.append(centre + u * (r * math.cos(t)) + v * (r * depth * math.sin(t)))
    faces.extend(
        (start + i, start + (i + 1) % seg, start + seg + (i + 1) % seg, start + seg + i)
        for i in range(seg)
    )
    faces.append(tuple(start + i for i in reversed(range(seg))))
    faces.append(tuple(start + seg + i for i in range(seg)))


def _blob(part, c, rx, ry, rz, seg=10, rings=7):
    """An ellipsoid centred on c into `part`."""
    verts, faces = part
    top = len(verts)
    verts.append(c + Vector((0, 0, rz)))
    for j in range(1, rings):
        phi = math.pi * j / rings
        for i in range(seg):
            t = 2 * math.pi * i / seg
            verts.append(
                c
                + Vector(
                    (
                        rx * math.sin(phi) * math.cos(t),
                        ry * math.sin(phi) * math.sin(t),
                        rz * math.cos(phi),
                    )
                )
            )
    bottom = len(verts)
    verts.append(c - Vector((0, 0, rz)))
    ring = lambda j, i: top + 1 + (j - 1) * seg + i % seg  # noqa: E731
    faces.extend((top, ring(1, i), ring(1, i + 1)) for i in range(seg))
    for j in range(1, rings - 1):
        faces.extend(
            (ring(j, i), ring(j + 1, i), ring(j + 1, i + 1), ring(j, i + 1)) for i in range(seg)
        )
    faces.extend((bottom, ring(rings - 1, i + 1), ring(rings - 1, i)) for i in range(seg))


def _box(part, c, hx, hy, hz):
    verts, faces = part
    s = len(verts)
    verts.extend(
        c + Vector((x * hx, y * hy, z * hz)) for z in (-1, 1) for y in (-1, 1) for x in (-1, 1)
    )
    faces.extend(
        tuple(s + i for i in f)
        for f in (
            (0, 2, 3, 1),
            (4, 5, 7, 6),
            (0, 1, 5, 4),
            (2, 6, 7, 3),
            (0, 4, 6, 2),
            (1, 3, 7, 5),
        )
    )


# Passers-by in full: each a hand-built low-poly cage posed on a skeleton and smoothed by a
# Subdivision Surface at render. The body is in proportion for its sex, age and build; the head
# has a skull, a jaw, a nose, a brow, eye sockets, ears and a chin; hair comes in several
# styles; clothes are shells over the body (coats and jackets open or closed, T-shirts,
# knitwear and shirts, jeans, trousers, skirts and dresses, shoes and trainers), with a bag, a
# backpack, a scarf, a phone or a coffee now and then. A figure's colours ride on its vertices
# ("tetragon_colour"), so eight shared materials dress a whole crowd. Linear RGB throughout.
FIGURE_SKIN = [  # fair to deep; a figure's tone lies between two neighbours
    (0.57, 0.375, 0.27),
    (0.5, 0.315, 0.215),
    (0.42, 0.255, 0.165),
    (0.32, 0.19, 0.12),
    (0.2, 0.12, 0.078),
    (0.1, 0.062, 0.042),
]
FIGURE_SKIN_SHARE = (34, 30, 14, 10, 7, 5)
FIGURE_HAIR = {
    "black": (0.009, 0.0075, 0.007),
    "dark": (0.03, 0.019, 0.012),
    "brown": (0.085, 0.05, 0.028),
    "ash": (0.2, 0.15, 0.095),
    "blonde": (0.42, 0.32, 0.18),
    "auburn": (0.17, 0.055, 0.022),
    "grey": (0.27, 0.26, 0.25),
    "white": (0.56, 0.55, 0.53),
}
FIGURE_COLOURS = {
    "black": (0.014, 0.014, 0.016),
    "charcoal": (0.038, 0.04, 0.044),
    "navy": (0.012, 0.019, 0.05),
    "grey": (0.14, 0.14, 0.145),
    "light grey": (0.34, 0.34, 0.33),
    "camel": (0.25, 0.145, 0.068),
    "sand": (0.4, 0.33, 0.23),
    "olive": (0.065, 0.075, 0.038),
    "brown": (0.075, 0.042, 0.024),
    "white": (0.7, 0.7, 0.67),
    "cream": (0.6, 0.55, 0.45),
    "sky": (0.3, 0.42, 0.58),
    "burgundy": (0.11, 0.018, 0.024),
    "red": (0.34, 0.03, 0.025),
    "mustard": (0.4, 0.26, 0.03),
    "forest": (0.022, 0.065, 0.04),
    "rust": (0.26, 0.08, 0.03),
    "pink": (0.62, 0.32, 0.3),
    "cobalt": (0.03, 0.08, 0.32),
}
FIGURE_DENIM = {
    "raw": (0.022, 0.03, 0.062),
    "mid": (0.065, 0.095, 0.17),
    "light": (0.17, 0.23, 0.34),
    "black": (0.03, 0.03, 0.034),
    "grey": (0.11, 0.11, 0.115),
}
FIGURE_LEATHER = {
    "black": (0.016, 0.015, 0.015),
    "brown": (0.07, 0.035, 0.018),
    "cognac": (0.2, 0.08, 0.03),
    "tan": (0.3, 0.17, 0.08),
}
# Copenhagen dresses mostly in black, navy, grey, denim and camel, with rare colour.
_COATS = (
    ("black", 30), ("camel", 14), ("charcoal", 14), ("navy", 12), ("sand", 12), ("grey", 8),
    ("olive", 5), ("brown", 4),
)  # fmt: skip
_JACKETS = (
    ("black", 30), ("navy", 16), ("olive", 10), ("charcoal", 10), ("sand", 8), ("grey", 6),
    ("forest", 3), ("rust", 2), ("cobalt", 2),
)  # fmt: skip
_TOPS = (
    ("black", 20), ("white", 16), ("grey", 12), ("navy", 12), ("cream", 8), ("light grey", 8),
    ("sky", 5), ("camel", 4), ("burgundy", 3), ("forest", 3), ("red", 2), ("mustard", 2),
    ("pink", 2),
)  # fmt: skip
_TROUSERS = (
    ("black", 30), ("charcoal", 12), ("navy", 10), ("sand", 10), ("grey", 10), ("olive", 5),
    ("camel", 4), ("cream", 3),
)  # fmt: skip
_SKIRTS = (
    ("black", 34), ("navy", 12), ("camel", 8), ("grey", 8), ("olive", 6), ("cream", 6),
    ("burgundy", 5), ("forest", 3), ("rust", 3),
)  # fmt: skip
_KIDS = (
    ("navy", 10), ("red", 8), ("cobalt", 8), ("mustard", 6), ("forest", 6), ("pink", 6),
    ("grey", 6), ("black", 4), ("sky", 5), ("rust", 4),
)  # fmt: skip

# The figures' own material slots, after the 24 above that riders still use: skin, hair, cloth
# (woven and knit), denim, technical shell, leather, rubber soles and gloss (phones,
# sunglasses, eyes). See _figure_materials.
SLOT_BODY, SLOT_LOCKS, SLOT_CLOTH, SLOT_DENIM, SLOT_SHELL, SLOT_LEATHER, SLOT_SOLE, SLOT_GLOSS = (
    range(SLOT_SHOES + 2, SLOT_SHOES + 10)
)

# The skeleton: pelvis (the root), spine, chest, neck and head; per side (+1 right, at +x;
# -1 left) clavicle, upper arm, forearm and hand, then thigh, shin, foot and toes.
_PELVIS, _SPINE, _CHEST, _NECK, _HEAD = range(5)
_ARM = {1: (5, 6, 7, 8), -1: (9, 10, 11, 12)}
_LEG = {1: (13, 14, 15, 16), -1: (17, 18, 19, 20)}
_PARENT = (-1, 0, 1, 2, 3, 2, 5, 6, 7, 2, 9, 10, 11, 0, 13, 14, 15, 0, 17, 18, 19)

# Cross-sections at rest as fractions of the stature: height, half-width, reach in front and
# behind, centre forward and squareness (2: an ellipse). Male, then female.
_TORSO = (
    (
        (0.468, 0.072, 0.040, 0.050, 0.000, 2.0),  # crotch
        (0.492, 0.094, 0.052, 0.066, 0.000, 2.0),
        (0.522, 0.099, 0.056, 0.070, 0.000, 2.2),  # seat
        (0.565, 0.094, 0.058, 0.060, 0.000, 2.2),  # iliac crest
        (0.610, 0.088, 0.060, 0.055, 0.000, 2.2),  # waist
        (0.665, 0.093, 0.064, 0.058, 0.000, 2.2),  # ribs
        (0.715, 0.098, 0.070, 0.062, 0.000, 2.3),  # chest
        (0.758, 0.103, 0.066, 0.064, -0.002, 2.4),  # armpits
        (0.790, 0.112, 0.052, 0.056, -0.004, 2.5),  # shoulders
        (0.806, 0.094, 0.044, 0.050, -0.005, 2.3),
        (0.820, 0.064, 0.038, 0.044, -0.006, 2.1),  # trapezius
        (0.832, 0.037, 0.033, 0.034, -0.004, 2.0),  # neck
    ),
    (
        (0.468, 0.076, 0.040, 0.052, 0.000, 2.0),
        (0.492, 0.102, 0.054, 0.072, 0.000, 2.0),
        (0.522, 0.110, 0.057, 0.077, 0.000, 2.2),
        (0.565, 0.099, 0.054, 0.062, 0.000, 2.2),
        (0.610, 0.079, 0.050, 0.052, 0.000, 2.2),
        (0.665, 0.083, 0.058, 0.054, 0.000, 2.2),
        (0.715, 0.089, 0.080, 0.056, 0.000, 2.3),  # bust
        (0.758, 0.093, 0.066, 0.058, -0.002, 2.4),
        (0.790, 0.101, 0.048, 0.052, -0.004, 2.5),
        (0.806, 0.085, 0.040, 0.046, -0.005, 2.3),
        (0.820, 0.058, 0.035, 0.040, -0.006, 2.1),
        (0.832, 0.032, 0.029, 0.030, -0.004, 2.0),
    ),
)
# The bones each torso section follows: bone a, bone b and b's weight.
_TORSO_BONES = (
    (0, 0, 0), (0, 0, 0), (0, 0, 0), (0, 1, 0.5), (1, 1, 0), (1, 2, 0.5), (2, 2, 0),
    (2, 2, 0), (2, 2, 0), (2, 2, 0), (2, 3, 0.25), (2, 3, 0.5),
)  # fmt: skip
# Arm and leg sections about the limb's line: height, half-width, front, back, forward.
_ARM_RINGS = (
    (0.790, 0.026, 0.028, 0.030, 0.000),
    (0.765, 0.031, 0.031, 0.032, 0.000),  # deltoid
    (0.730, 0.029, 0.029, 0.031, 0.000),
    (0.690, 0.026, 0.026, 0.027, 0.000),
    (0.640, 0.023, 0.022, 0.025, -0.002),  # elbow
    (0.600, 0.025, 0.024, 0.022, 0.000),
    (0.545, 0.020, 0.019, 0.018, 0.000),
    (0.500, 0.012, 0.017, 0.016, 0.000),  # wrist
)
_LEG_RINGS = (
    (0.545, 0.058, 0.055, 0.060, 0.000),
    (0.495, 0.056, 0.052, 0.058, 0.002),
    (0.430, 0.050, 0.048, 0.050, 0.004),
    (0.360, 0.042, 0.043, 0.040, 0.004),
    (0.310, 0.035, 0.037, 0.032, 0.003),
    (0.282, 0.032, 0.034, 0.030, 0.002),  # knee
    (0.250, 0.031, 0.029, 0.034, -0.002),
    (0.205, 0.034, 0.026, 0.041, -0.004),  # calf
    (0.150, 0.028, 0.024, 0.031, -0.002),
    (0.095, 0.021, 0.020, 0.022, 0.000),
    (0.060, 0.020, 0.021, 0.019, 0.000),  # ankle
)
# A child's landmarks (ankle, knee, crotch, hip, waist, shoulders, chin) sit lower in their
# height than an adult's: the head is a sixth of it, not an eighth.
_ADULT_MARKS = (0.0, 0.046, 0.285, 0.468, 0.53, 0.61, 0.818, 0.87, 1.0)
_CHILD_MARKS = (0.0, 0.05, 0.27, 0.44, 0.5, 0.58, 0.785, 0.835, 1.0)
# The head in head heights from the chin up: height, half-width, and how far its outline
# reaches forward and back along the middle (the face's line and the back of the skull,
# without the nose); its columns in degrees from the front towards +x; and the face's
# features as (ring, column) -> (outwards, forwards).
_HEAD_RINGS = (
    (0.00, 0.10, 0.31, 0.12),  # under the chin
    (0.05, 0.18, 0.335, 0.0),  # chin
    (0.12, 0.245, 0.315, -0.12),  # jaw
    (0.20, 0.275, 0.35, -0.22),  # lips
    (0.26, 0.29, 0.345, -0.3),
    (0.31, 0.305, 0.33, -0.36),  # nose tip
    (0.37, 0.32, 0.33, -0.41),  # cheekbones
    (0.45, 0.33, 0.335, -0.45),  # eyes
    (0.53, 0.335, 0.35, -0.47),  # brow
    (0.63, 0.34, 0.345, -0.48),
    (0.72, 0.335, 0.32, -0.465),
    (0.82, 0.30, 0.26, -0.42),
    (0.90, 0.23, 0.18, -0.33),
    (0.97, 0.11, 0.06, -0.16),
)
_HEAD_COLUMNS = (0, 14, 28, 45, 65, 90, 115, 140, 162, 180, -162, -140, -115, -90, -65, -45, -28, -14)  # fmt: skip
_FACE = {
    (2, 0): (0, -0.006),  # below the lower lip
    (3, 0): (0, 0.016),  # lips
    (3, 14): (0, 0.006),
    (3, 28): (0, -0.012),  # the mouth's corners
    (4, 0): (0, 0.012),  # upper lip
    (4, 45): (0, -0.008),
    (5, 0): (0, 0.135),  # nose tip
    (5, 14): (0, 0.05),  # nostrils
    (5, 45): (0, -0.01),
    (6, 0): (0, 0.095),
    (6, 14): (0, 0.01),
    (6, 45): (0.01, 0.012),  # cheekbones
    (6, 65): (0.012, 0),
    (7, 0): (0, 0.025),  # bridge
    (7, 14): (0, -0.012),
    (7, 28): (0, -0.045),  # eye sockets
    (7, 45): (0, -0.01),
    (8, 14): (0, 0.018),  # brow
    (8, 28): (0, 0.028),
    (8, 45): (0, 0.014),
}
# The eyes' column on the head: 63-70 mm apart on an adult, as people's are (at 28 degrees
# they stood 85 mm apart). The skin shader draws the eyes, lids, brows, lips and nostrils
# about them in the head's own frame (FACE_FEATURES, the "Face" UV map); the eyeballs sit
# behind the lids.
_EYE_DEG = 21.0
# Where a vertex off the face lies in the "Face" UV map: far from every feature.
_OFF_FACE = (9.0, 9.0)


class _Cage:
    """A figure's control cage at rest, built part by part: vertices with a colour (rgba, see
    _figure_materials) and the bones each follows (bone a, bone b and b's weight, then a third
    bone c and its weight, a taking the rest), faces with their material slots, creased edges,
    the closed outlines of the soles and the named parts' vertex ranges (name -> list of
    (first, end))."""

    def __init__(self):
        self.co, self.rgba, self.bone, self.faces, self.slots = [], [], [], [], []
        self.face = []  # each vertex's place in the face's frame (the "Face" UV map)
        self.creases, self.soles = [], []
        self.parts = {}
        self.n = 0

    def loft(self, rings, slot, rgba, bone, caps=(True, True), name=None, face=_OFF_FACE):
        """Rings (R, S, 3), each a closed loop, into a tube: quads between neighbours, each end
        capped by one face (True), by a strip of quads across a crescent ("strip", see
        _crescent) or left open (False). rgba broadcasts to (R, S, 4), bone to (R, S, 3) or
        (R, S, 5) and face (the "Face" UV map) to (R, S, 2). A `name` records the part's
        vertices. Returns the vertices' indices, (R, S), in the order given."""
        import numpy as np

        rings = np.asarray(rings, float)
        n_rings, n_side = rings.shape[:2]
        rgba = np.broadcast_to(np.asarray(rgba, float), (n_rings, n_side, 4))
        bone = np.asarray(bone, float)
        if bone.shape[-1] == 3:  # no third bone: bone a again, weightless
            bone = np.concatenate([bone, bone[..., :1], 0 * bone[..., :1]], -1)
        bone = np.broadcast_to(bone, (n_rings, n_side, 5))
        face = np.broadcast_to(np.asarray(face, float), (n_rings, n_side, 2))
        # Each loop runs counter-clockwise about the tube's run, so the faces look outwards.
        first = rings[0] - rings[0].mean(0)
        winding = np.cross(first, np.roll(first, -1, 0)).sum(0)
        flip = winding @ (rings[-1].mean(0) - rings[0].mean(0)) < 0
        if flip:
            rings, rgba, bone, face = rings[:, ::-1], rgba[:, ::-1], bone[:, ::-1], face[:, ::-1]
        idx = self.n + np.arange(n_rings * n_side).reshape(n_rings, n_side)
        self.co.append(rings.reshape(-1, 3))
        self.rgba.append(rgba.reshape(-1, 4))
        self.bone.append(bone.reshape(-1, 5))
        self.face.append(face.reshape(-1, 2))
        if name:
            self.parts.setdefault(name, []).append((self.n, self.n + n_rings * n_side))
        self.n += n_rings * n_side
        nxt = np.roll(idx, -1, 1)
        self.faces.append(np.stack([idx[:-1], nxt[:-1], nxt[1:], idx[1:]], -1).reshape(-1, 4))
        self.slots.append(np.full((n_rings - 1) * n_side, slot))
        for end, cap in ((0, caps[0]), (-1, caps[1])):
            ring = idx[end]
            if cap == "strip":
                half = n_side // 2
                j = np.arange(half - 1)
                quads = np.stack(
                    [ring[j], ring[j + 1], ring[n_side - 2 - j], ring[n_side - 1 - j]], -1
                )
                self.faces.append(quads[:, ::-1] if end == 0 else quads)
                self.slots.append(np.full(len(quads), slot))
            elif cap:
                self.faces.append((ring[::-1] if end == 0 else ring)[None])
                self.slots.append(np.full(1, slot))
        return idx[:, ::-1] if flip else idx


def _oval(z, hw, front, back, n, x=0.0, y=0.0, power=2.0):
    """Closed horizontal cross-sections, (R, n, 3) for R heights: half-width hw across (x),
    reaching `front` forwards (+y) and `back` behind from the centre (x, y), squarer as
    `power` grows past 2. Counter-clockwise from +x seen from above."""
    import numpy as np

    z, hw, front, back, x, y, power = (
        np.atleast_1d(np.asarray(v, float))[:, None] for v in (z, hw, front, back, x, y, power)
    )
    t = 2 * np.pi * np.arange(n) / n
    c, s = np.cos(t), np.sin(t)
    e = 2 / power
    px = x + hw * np.sign(c) * np.abs(c) ** e
    py = y + np.where(s >= 0, front, back) * np.sign(s) * np.abs(s) ** e
    return np.stack(np.broadcast_arrays(px, py, z + 0 * px), -1)


def _crescent(z, hw, front, back, thick, gap, m, x=0.0, y=0.0, power=2.0):
    """Cross-sections of a shell `thick` deep open at the front (a coat worn open), `gap`
    radians either side of +y: the outer arc round the back, then the inner arc back again,
    (R, 2m, 3)."""
    import numpy as np

    z, hw, front, back, thick, gap, x, y, power = (
        np.atleast_1d(np.asarray(v, float))[:, None]
        for v in (z, hw, front, back, thick, gap, x, y, power)
    )
    t = np.pi / 2 + gap + (2 * np.pi - 2 * gap) * np.arange(m) / (m - 1)
    c, s = np.cos(t), np.sin(t)
    e = 2 / power

    def arc(inset):
        px = x + (hw - inset) * np.sign(c) * np.abs(c) ** e
        py = y + np.where(s >= 0, front - inset, back - inset) * np.sign(s) * np.abs(s) ** e
        return np.stack(np.broadcast_arrays(px, py, z + 0 * px), -1)

    return np.concatenate([arc(0.0), arc(thick)[:, ::-1]], 1)


def _rot(flex=0.0, abduct=0.0, twist=0.0):
    """A joint's rotation in degrees: `twist` about the bone's own (rest) vertical axis, then
    `abduct` about the forward axis, then `flex` about the axis across the body (positive
    swings a downward bone forwards and an upward one backwards)."""
    import numpy as np

    a, b, c = np.radians((flex, abduct, twist))
    rx = np.array(((1, 0, 0), (0, np.cos(a), -np.sin(a)), (0, np.sin(a), np.cos(a))))
    ry = np.array(((np.cos(b), 0, np.sin(b)), (0, 1, 0), (-np.sin(b), 0, np.cos(b))))
    rz = np.array(((np.cos(c), -np.sin(c), 0), (np.sin(c), np.cos(c), 0), (0, 0, 1)))
    return rx @ ry @ rz


def _bump(f, centre, width):
    """A bump of height 1 at `centre` in a cycle's phase f (0..1), `width` wide."""
    import math

    d = (f - centre + 0.5) % 1.0 - 0.5
    return math.exp(-d * d / (2 * width * width))


def _foot_pitch(f):
    """The foot's pitch in degrees (toes up positive) over a gait cycle from heel strike: the
    heel lands with the toes up, the foot lies flat through stance, the heel rises as the body
    rolls over the toes, then the foot swings through to reach for the next step."""
    if f < 0.08:
        return 14 * (1 - f / 0.08)
    if f < 0.42:
        return 0.0
    if f < 0.62:
        return -32 * (f - 0.42) / 0.2
    t = (f - 0.62) / 0.38
    return -32 + 46 * t * t * (3 - 2 * t)


def walk_pose(phase, stride=1.0, swing=(1.0, 1.0), lean=4.0, elbow=14.0):
    """Joint rotations (see _rot) of a walk at `phase` of its cycle (0: right heel strike):
    hips flex and extend in turn, knees load at heel strike and fold through the swing, the
    feet roll from heel to toe (_foot_pitch), the arms counter-swing with the elbows bent,
    the pelvis turns and drops with the step and the thorax turns against it. `swing` scales
    the right and left arms' swing (less on the side carrying a bag)."""
    import math

    pose = {}
    for side in (1, -1):
        f = (phase + (0 if side == 1 else 0.5)) % 1.0
        hip = (8 + 21 * math.cos(2 * math.pi * (f - 0.02))) * stride
        knee = (5 + 15 * _bump(f, 0.14, 0.06) + 57 * _bump(f, 0.72, 0.1)) * (0.6 + 0.4 * stride)
        pitch = _foot_pitch(f) * (0.6 + 0.4 * stride)
        toes = (
            -pitch
            if 0.42 <= f < 0.62
            else (max(0.0, 32 * (1 - (f - 0.62) / 0.1)) if 0.62 <= f < 0.72 else 0.0)
        )
        thigh, shin, foot, toe = _LEG[side]
        pose[thigh] = _rot(hip, 0, -side * 3)
        pose[shin] = _rot(-knee)
        pose[foot] = ("pitch", pitch)
        pose[toe] = _rot(toes)
        clavicle, upper, fore, hand = _ARM[side]
        arm = -swing[0 if side == 1 else 1] * (hip - 8 * stride) * 0.75
        pose[upper] = _rot(arm)
        pose[fore] = _rot(elbow + 0.5 * max(0.0, arm), 0, side * 10)
        pose[hand] = _rot(6)
    turn = math.cos(2 * math.pi * phase)
    drop = math.sin(2 * math.pi * phase)
    pose[_PELVIS] = _rot(0, -4 * drop, 5 * turn)
    pose[_SPINE] = _rot(-lean * 0.5, 2 * drop, -3 * turn)
    pose[_CHEST] = _rot(-lean * 0.5, 1.5 * drop, -5 * turn)
    pose[_NECK] = _rot(lean * 0.4, 0, 1.5 * turn)
    pose[_HEAD] = _rot(lean * 0.6 - 2, 0, 1.5 * turn)
    return pose


def stand_pose(rng, weight=1, arms="relaxed", hand=1, look=0.0):
    """Joint rotations of someone standing with their weight on one leg (`weight`, +1 right):
    the other knee eases and that foot rests on its ball, the pelvis drops on the free side
    and the shoulders tilt against it. `arms`: "relaxed", "phone" (in `hand`, the head bowed
    to it), "talk" (a gesture with `hand`), "coffee" (a cup in `hand`) or "pockets"."""
    pose = {}
    free = -weight
    thigh, shin, foot, toe = _LEG[weight]
    pose[thigh] = _rot(2, weight * 2, -weight * 6)
    pose[shin] = _rot(-3)
    pose[foot] = ("pitch", 0.0)
    thigh, shin, foot, toe = _LEG[free]
    pose[thigh] = _rot(rng.uniform(6, 14), -free * rng.uniform(2, 6), -free * rng.uniform(8, 16))
    pose[shin] = _rot(-rng.uniform(14, 24))
    pose[foot] = ("pitch", -rng.uniform(4, 9))
    pose[toe] = _rot(6)
    tilt = rng.uniform(2.5, 4.5)
    pose[_PELVIS] = _rot(0, free * tilt, free * rng.uniform(2, 6))
    pose[_SPINE] = _rot(-1, -free * tilt * 0.6, 0)
    pose[_CHEST] = _rot(-1, -free * tilt * 0.7, -free * rng.uniform(1, 4))
    pose[_NECK] = _rot(rng.uniform(-2, 4), weight * rng.uniform(0, 3), look * 0.4)
    pose[_HEAD] = _rot(rng.uniform(-3, 3), weight * rng.uniform(0, 3), look * 0.6)
    for side in (1, -1):
        clavicle, upper, fore, palm = _ARM[side]
        if arms == "phone" and side == hand:
            pose[upper] = _rot(rng.uniform(16, 26), side * 14, 0)
            pose[fore] = _rot(rng.uniform(92, 104), 0, -side * 80)
            pose[palm] = _rot(8)
            pose[_NECK] = _rot(-10, 0, look * 0.3)
            pose[_HEAD] = _rot(-16, 0, 0)
        elif arms == "talk" and side == hand:
            pose[upper] = _rot(rng.uniform(12, 22), side * 6, 0)
            pose[fore] = _rot(rng.uniform(64, 82), 0, -side * 45)
            pose[palm] = _rot(-12)
        elif arms == "coffee" and side == hand:
            pose[upper] = _rot(rng.uniform(6, 14), side * 6, 0)
            pose[fore] = _rot(rng.uniform(80, 92), 0, 0)
            pose[palm] = _rot(0)
        elif arms == "pockets":
            pose[upper] = _rot(rng.uniform(4, 9), -side * 2, 0)
            pose[fore] = _rot(rng.uniform(22, 30), 0, side * 10)
        else:
            pose[upper] = _rot(rng.uniform(-3, 5), 0, 0)
            pose[fore] = _rot(rng.uniform(8, 20), 0, side * 12)
            pose[palm] = _rot(5)
    return pose


def seated_pose(lean=10.0, reach=35.0, knee=88.0):
    """Joint rotations of someone seated, thighs forward, knees bent `knee` degrees and arms
    reaching forward `reach` degrees: for a rider on a saddle or a figure on a bench (the
    caller places the pelvis; see human_figure)."""
    pose = {"seated": True}
    for side in (1, -1):
        thigh, shin, foot, toe = _LEG[side]
        pose[thigh] = _rot(85, -side * 4, -side * 6)
        pose[shin] = _rot(-knee)
        pose[foot] = ("pitch", 0.0)
        clavicle, upper, fore, hand = _ARM[side]
        pose[upper] = _rot(reach, side * 6, 0)
        pose[fore] = _rot(25, 0, -side * 30)
        pose[hand] = _rot(5)
    pose[_SPINE] = _rot(-lean * 0.5)
    pose[_CHEST] = _rot(-lean * 0.5)
    pose[_HEAD] = _rot(lean * 0.8)
    return pose


def _pick(rng, table):
    names, weights = zip(*table, strict=True)
    return rng.choices(names, weights)[0]


def _worn(rng, colour, spread=0.12):
    """`colour` as one garment wears it: up to `spread` lighter or darker, a touch warmer or
    cooler."""
    v = rng.uniform(1 - spread, 1 + spread)
    warm = rng.uniform(-0.04, 0.04)
    r, g, b = colour
    return (r * v * (1 + warm), g * v, b * v * (1 - warm))


def figure_look(rng, child=False):
    """Who a passer-by is and what they wear: sex, age, height (m), build, skin and hair
    colours, hair style, clothes and what they carry, drawn for Copenhagen's street."""
    import numpy as np

    fem = rng.random() < 0.5
    age = "child" if child else ("older" if rng.random() < 0.15 else "adult")
    if child:
        height = rng.uniform(1.06, 1.42)
    else:
        mean = (1.67 if fem else 1.80) - (0.03 if age == "older" else 0.0)
        height = min(1.93, max(1.56, rng.gauss(mean, 0.065)))
    bulk = (
        rng.uniform(0.94, 1.04)
        if child
        else rng.choices((0.9, 1.0, 1.1, 1.22), (22, 46, 22, 10))[0]
    )
    tone = rng.choices(range(len(FIGURE_SKIN) - 1), FIGURE_SKIN_SHARE[:-1])[0] + rng.random()
    i = min(int(tone), len(FIGURE_SKIN) - 2)
    skin = tuple(
        np.interp(tone - i, (0, 1), (a, b))
        for a, b in zip(FIGURE_SKIN[i], FIGURE_SKIN[i + 1], strict=True)
    )
    if age == "older":
        hair = rng.choice(("grey", "white", "grey", "ash"))
    elif tone > 3.2:
        hair = rng.choice(("black", "black", "dark"))
    elif child:
        hair = rng.choice(("blonde", "ash", "brown", "blonde", "dark"))
    else:
        hair = _pick(
            rng,
            (
                ("dark", 26),
                ("brown", 26),
                ("ash", 16),
                ("blonde", 14),
                ("black", 12),
                ("auburn", 4),
                ("grey", 2),
            ),
        )
    if fem:
        style = _pick(
            rng,
            (
                ("long", 30),
                ("shoulder", 20),
                ("bob", 14),
                ("bun", 14),
                ("ponytail", 14),
                ("short", 8),
            ),
        )
        if age == "older":
            style = _pick(rng, (("short", 50), ("bob", 35), ("bun", 15)))
    else:
        style = _pick(rng, (("short", 64), ("crop", 24), ("shoulder", 4), ("curly", 8)))
        if age == "older":
            style = _pick(rng, (("receding", 60), ("short", 40)))
    look = dict(
        fem=fem, age=age, height=height, bulk=bulk, skin=_worn(rng, skin, 0.05),
        hair=_worn(rng, FIGURE_HAIR[hair], 0.15), style=style,
        beard=(not fem and not child and rng.random() < 0.28),
    )  # fmt: skip
    palette = _KIDS if child else None
    # The outer layer: a coat, a jacket or none.
    outer = rng.choices(("none", "coat", "jacket"), (40, 30, 30) if not child else (55, 0, 45))[0]
    if outer == "coat":
        fabric = rng.choices(("cloth", "shell"), (85, 15))[0]
        look["outer"] = dict(
            kind="coat", slot=SLOT_CLOTH if fabric == "cloth" else SLOT_SHELL,
            colour=_worn(rng, FIGURE_COLOURS[_pick(rng, _COATS)]),
            hem=rng.uniform(0.27, 0.33) if not fem else rng.choice((rng.uniform(0.22, 0.27), rng.uniform(0.29, 0.33))),
            open=rng.random() < 0.55, ease=0.024 if fabric == "cloth" else 0.02,
        )  # fmt: skip
    elif outer == "jacket":
        fabric = rng.choices(("cloth", "leather", "denim", "shell"), (42, 18, 10, 30))[0]
        colour = FIGURE_COLOURS[_pick(rng, palette or _JACKETS)]
        slot = {
            "cloth": SLOT_CLOTH,
            "leather": SLOT_LEATHER,
            "denim": SLOT_DENIM,
            "shell": SLOT_SHELL,
        }[fabric]
        if fabric == "leather":
            colour = FIGURE_LEATHER[rng.choice(("black", "black", "brown", "cognac"))]
        elif fabric == "denim":
            colour = FIGURE_DENIM[rng.choice(("mid", "light", "raw"))]
        look["outer"] = dict(
            kind="jacket", slot=slot, colour=_worn(rng, colour), hem=rng.uniform(0.47, 0.51),
            open=rng.random() < 0.45, ease=0.026 if fabric == "shell" else 0.018,
            quilted=fabric == "shell" and rng.random() < 0.5,
        )  # fmt: skip
    # The top: a T-shirt, knitwear or a shirt; a dress for some women.
    dress = fem and not child and outer != "jacket" and rng.random() < 0.2
    kind = rng.choices(("tee", "knit", "shirt"), (25, 45, 30) if outer != "none" else (55, 20, 25))[
        0
    ]
    look["top"] = dict(
        kind="dress" if dress else kind, colour=_worn(rng, FIGURE_COLOURS[_pick(rng, palette or (_SKIRTS if dress else _TOPS))]),
        knit=1.0 if kind == "knit" and not dress else 0.0,
        sleeve=("long" if kind != "tee" or rng.random() < 0.15 else "short") if not dress else rng.choice(("short", "long", "none")),
    )  # fmt: skip
    if dress:
        look["skirt"] = dict(
            colour=look["top"]["colour"], hem=rng.uniform(0.27, 0.34), slot=SLOT_CLOTH
        )
    elif fem and not child and rng.random() < 0.22:
        look["skirt"] = dict(
            colour=_worn(rng, FIGURE_COLOURS[_pick(rng, _SKIRTS)]),
            hem=rng.uniform(0.27, 0.34),
            slot=SLOT_CLOTH,
        )
    if "skirt" in look:
        look["legs"] = (0.05, 0.045, 0.045) if rng.random() < 0.55 else None  # dark tights or bare
    else:
        jeans = rng.random() < (0.5 if not child else 0.6)
        look["trousers"] = dict(
            slot=SLOT_DENIM if jeans else SLOT_CLOTH,
            colour=_worn(rng, FIGURE_DENIM[_pick(rng, (("raw", 30), ("mid", 30), ("light", 12), ("black", 20), ("grey", 8)))]
                         if jeans else FIGURE_COLOURS[_pick(rng, palette or _TROUSERS)]),
            hem=rng.uniform(0.032, 0.045) if rng.random() < 0.85 else rng.uniform(0.07, 0.09),
            cut=rng.choice((0.026, 0.03, 0.034, 0.03)) if not (fem and rng.random() < 0.35) else rng.uniform(0.042, 0.05),
            ease=0.006 if jeans else 0.01,
        )  # fmt: skip
    shoe = _pick(rng, (("trainer", 52), ("shoe", 26), ("boot", 22)))
    if shoe == "trainer":
        upper = rng.choices(
            ((0.62, 0.62, 0.6), (0.02, 0.02, 0.022), (0.2, 0.2, 0.2), (0.04, 0.05, 0.1)),
            (60, 22, 10, 8),
        )[0]
        look["shoes"] = dict(kind=shoe, slot=SLOT_CLOTH, colour=_worn(rng, upper, 0.06),
                             sole=(0.7, 0.69, 0.66) if rng.random() < 0.8 else (0.02, 0.02, 0.02))  # fmt: skip
    else:
        look["shoes"] = dict(kind=shoe, slot=SLOT_LEATHER, colour=_worn(rng, FIGURE_LEATHER[rng.choice(("black", "black", "brown", "cognac"))], 0.08),
                             sole=(0.02, 0.018, 0.016))  # fmt: skip
    if rng.random() < (0.18 if outer == "coat" else 0.06):
        look["scarf"] = _worn(rng, FIGURE_COLOURS[_pick(rng, _TOPS)])
    hat = rng.random()
    if hat < 0.06:
        look["hat"] = dict(kind="beanie", colour=_worn(rng, FIGURE_COLOURS[_pick(rng, _TOPS)]))
    elif hat < 0.1 and not fem:
        look["hat"] = dict(kind="cap", colour=_worn(rng, FIGURE_COLOURS[_pick(rng, _JACKETS)]))
    carry = rng.random()
    if child:
        look["bag"] = "backpack" if carry < 0.4 else None
    else:
        look["bag"] = rng.choices(
            (None, "tote", "backpack", "crossbody"), (55, 16 if fem else 4, 15, 10)
        )[0]
    look["bag_colour"] = _worn(
        rng,
        FIGURE_COLOURS[
            _pick(
                rng,
                (
                    ("black", 44),
                    ("navy", 12),
                    ("sand", 8),
                    ("cream", 5),
                    ("olive", 6),
                    ("charcoal", 10),
                    ("camel", 5),
                ),
            )
        ],
    )
    look["sunglasses"] = not child and rng.random() < 0.1
    return look


def _sweep(path, half_w, half_t, out, n=6):
    """Flattened cross-sections along a 3-D `path` (P, 3): `half_w` across and `half_t` deep
    (scalars or per point), the depth facing `out` (a vector, or one per point): a strap
    lying on the body, a handle, a scarf's tail, a cup. (P, n, 3)."""
    import numpy as np

    path = np.asarray(path, float)
    tangent = np.gradient(path, axis=0)
    tangent /= np.linalg.norm(tangent, axis=1, keepdims=True)
    out = np.broadcast_to(np.asarray(out, float), path.shape)
    out = out - (out * tangent).sum(1, keepdims=True) * tangent
    out /= np.linalg.norm(out, axis=1, keepdims=True)
    side = np.cross(tangent, out)
    t = 2 * np.pi * np.arange(n) / n
    w = np.broadcast_to(np.asarray(half_w, float), len(path))[:, None, None]
    d = np.broadcast_to(np.asarray(half_t, float), len(path))[:, None, None]
    return (
        path[:, None]
        + side[:, None] * w * np.cos(t)[None, :, None]
        + out[:, None] * d * np.sin(t)[None, :, None]
    )


def _head_point(u, theta, out=0.0, wide=1.0):
    """Points on the bare head in head heights (x across, y forward, up from the chin) at
    height u and column theta (degrees from the front towards +x), `out` beyond its surface:
    the skull and jaw of _HEAD_RINGS without the face's features, rounder behind than in
    front. Arrays broadcast."""
    import numpy as np

    rings = np.asarray(_HEAD_RINGS, float)
    u = np.asarray(u, float)
    hw, front, back = (np.interp(u, rings[:, 0], rings[:, k]) for k in (1, 2, 3))
    hw = hw * wide
    yc = 0.5 * (front + back)
    th = np.radians(theta)
    s, c = np.sin(th), np.cos(th)
    ahead = c >= 0
    e = np.where(ahead, np.where((u > 0.1) & (u < 0.6), 2 / 2.5, 1.0), 2 / 2.4)  # a broad face
    reach = np.where(ahead, front - yc, yc - back)
    x = hw * np.sign(s) * np.abs(s) ** e
    y = yc + reach * np.sign(c) * np.abs(c) ** e
    normal = np.stack(
        np.broadcast_arrays(x / hw**2, (y - yc) / reach**2, np.maximum(0.0, u - 0.5) * 9.0), -1
    )
    normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
    point = np.stack(np.broadcast_arrays(x, y, u + 0 * x), -1)
    return point + normal * np.asarray(out, float)[..., None]


def _dressed(rng, look):
    """The control cage (_Cage) of a person in `look` (figure_look) at rest, facing +y, feet
    on the ground at the origin, arms hanging clear of their clothes: body, head, hair,
    clothes and what they carry or hold. Returns the cage and the skeleton's joints."""
    import math

    import numpy as np

    fem, H, bulk = look["fem"], look["height"], look["bulk"]
    child = look["age"] == "child"
    cage = _Cage()

    def zmap(f):
        f = np.asarray(f, float)
        return np.interp(f, _ADULT_MARKS, _CHILD_MARKS) if child else f

    def rgba(colour, extra=0.0):
        return (*colour, extra)

    def bones(a, b=None, w=0.0):
        return np.array((a, a if b is None else b, w), float)

    # The torso's sections in metres, filled out by build.
    table = np.array(_TORSO[1 if fem and not child else 0], float)
    girth = np.full(len(table), bulk**0.6)
    girth[3:6] = bulk**1.1
    tz = zmap(table[:, 0]) * H
    thw = table[:, 1] * H * girth * (0.96 if child else 1.0)
    tfront = table[:, 2] * H * girth
    tfront[3:6] *= bulk**0.5
    tback = table[:, 3] * H * girth
    ty = table[:, 4] * H
    tpower = table[:, 5]
    head_h = H * (0.168 if child else rng.uniform(0.132, 0.14))
    chin = H - head_h
    head_y = 0.002 * H
    neck_z = tz[-1]

    # What they wear decides how far the arms hang from the body.
    outer, top = look.get("outer"), look["top"]
    top_ease = {"tee": 0.008, "knit": 0.014, "shirt": 0.01, "dress": 0.008}[top["kind"]]
    body_ease = (outer["ease"] if outer else top_ease) + (
        0.012 if outer and outer.get("quilted") else 0.0
    )
    seat = int(np.argmax(thw[:4]))
    flare = 0.0
    if "skirt" in look:
        flare = 0.02
    if outer and outer["kind"] == "coat":
        flare = max(flare, 0.025)
    sleeve_ease = (
        (0.55 * outer["ease"] if outer else top_ease) if top["sleeve"] != "none" or outer else 0.0
    )
    shoulder_x = (0.083 if fem else 0.092) * H * bulk**0.3
    wrist_r = 0.014 * H + sleeve_ease + 0.006
    wrist_x = max(shoulder_x + 0.012 * H, thw[seat] + body_ease + flare + wrist_r + 0.004 * H)
    elbow_x = 0.5 * (shoulder_x + wrist_x) + 0.004 * H
    hip_x = (0.054 if fem else 0.05) * H * bulk**0.3
    joints = np.zeros((21, 3))
    joints[_PELVIS] = (0, 0, zmap(0.53) * H)
    joints[_SPINE] = (0, -0.02 * H, zmap(0.6) * H)
    joints[_CHEST] = (0, -0.02 * H, zmap(0.7) * H)
    joints[_NECK] = (0, -0.012 * H, neck_z)
    joints[_HEAD] = (0, head_y - 0.08 * head_h, chin + 0.3 * head_h)
    ball = 0.084 * H
    for side in (1, -1):
        clavicle, upper, fore, hand = _ARM[side]
        joints[clavicle] = (side * 0.02 * H, 0.005 * H, zmap(0.81) * H)
        joints[upper] = (side * shoulder_x, -0.004 * H, zmap(0.79) * H)
        joints[fore] = (side * elbow_x, -0.012 * H, zmap(0.632) * H)
        joints[hand] = (side * wrist_x, -0.004 * H, zmap(0.497) * H)
        thigh, shin, foot, toe = _LEG[side]
        joints[thigh] = (side * hip_x, 0, zmap(0.53) * H)
        joints[shin] = (side * (hip_x - 0.004 * H), 0.006 * H, zmap(0.284) * H)
        joints[foot] = (side * (hip_x - 0.008 * H), -0.004 * H, zmap(0.046) * H)
        joints[toe] = (side * (hip_x - 0.006 * H), ball, 0.012 * H)

    def limb_line(side, zs, kind):
        """The centre of an arm's or a leg's sections at heights zs (m) at rest."""
        names = _ARM[side][1:] if kind == "arm" else _LEG[side][:3]
        line = joints[list(names)]
        order = np.argsort(line[:, 2])
        xs = np.interp(zs, line[order, 2], line[order, 0])
        ys = np.interp(zs, line[order, 2], line[order, 1])
        return xs, ys

    def limb_bones(side, fractions, kind):
        """The bones an arm's or a leg's sections follow, by height as a fraction of an
        adult's stature: (R, 1, 3)."""
        out = []
        for f in np.atleast_1d(fractions):
            if kind == "arm":
                clavicle, upper, fore, hand = _ARM[side]
                if f >= 0.785:
                    out.append(bones(_CHEST, upper, 0.6))
                elif f > 0.67:
                    out.append(bones(upper))
                elif f >= 0.61:
                    out.append(bones(upper, fore, (0.67 - f) / 0.06))
                elif f > 0.52:
                    out.append(bones(fore))
                else:
                    out.append(bones(fore, hand, min(1.0, (0.52 - f) / 0.04)))
            else:
                thigh, shin, foot, toe = _LEG[side]
                if f >= 0.5:
                    out.append(bones(_PELVIS, thigh, min(1.0, 0.35 + (0.545 - f) / 0.06)))
                elif f > 0.31:
                    out.append(bones(thigh))
                elif f >= 0.26:
                    out.append(bones(thigh, shin, (0.31 - f) / 0.05))
                elif f > 0.08:
                    out.append(bones(shin))
                else:
                    out.append(bones(shin, foot, min(0.35, (0.08 - f) / 0.06)))
        return np.array(out)[:, None]

    def limb(
        side,
        kind,
        f0,
        f1,
        ease,
        slot,
        colour,
        caps=(True, True),
        cut=None,
        lip=False,
        crease=0.0,
        name=None,
    ):
        """An arm or a leg (or its sleeve or trouser leg, eased out) from f0 down to f1, as
        fractions of an adult's stature; `cut` straightens it below the knee or elbow to
        that half-width at its end. `name` names the part (see _Cage)."""
        rows = np.array(_ARM_RINGS if kind == "arm" else _LEG_RINGS, float)
        scale = (0.88 if fem else 1.0) * bulk**0.5
        if kind == "leg" and fem:
            scale = bulk**0.5
        fs = np.concatenate([[f0], rows[(rows[:, 0] < f0) & (rows[:, 0] > f1), 0], [f1]])
        fs = np.unique(fs)[::-1]
        hw, fr, bk, yy = (np.interp(fs, rows[::-1, 0], rows[::-1, k]) * H for k in (1, 2, 3, 4))
        hw, fr, bk = hw * scale + ease, fr * scale + ease, bk * scale + ease
        if cut is not None:
            joint = 0.64 if kind == "arm" else 0.3
            t = np.clip((joint - fs) / max(joint - f1, 1e-6), 0, 1)
            straight = np.interp(
                t, (0, 1), (np.interp(joint, rows[::-1, 0], rows[::-1, 1]) * H * scale + ease, cut)
            )
            below = fs < joint
            hw = np.where(below, np.maximum(hw, straight), hw)
            fr = np.where(below, np.maximum(fr, straight), fr)
            bk = np.where(below, np.maximum(bk, straight), bk)
        zs = zmap(fs) * H
        xs, ys = limb_line(side, zs, kind)
        n = 8
        rings = _oval(zs, hw, fr, bk, n, xs, ys + yy)
        if crease:
            rings[:, n // 4, 1] += crease  # a pressed crease down the front
        bone = limb_bones(side, fs, kind)
        if kind == "arm" and caps[0] is True:
            # The top rounds over into the shoulder, inside it, instead of ending flat on it.
            dome = _oval(
                zs[0] + 0.012 * H,
                0.4 * hw[0],
                0.4 * fr[0],
                0.4 * bk[0],
                n,
                xs[0] - side * 0.016 * H,
                ys[0] + yy[0],
            )
            rings = np.concatenate([dome, rings])
            bone = np.concatenate([bone[:1], bone])
        if lip:  # the hem turned in, so the shell has a thickness
            inner = _oval(
                zs[-1] + 0.01,
                hw[-1] - 0.006,
                fr[-1] - 0.006,
                bk[-1] - 0.006,
                n,
                xs[-1],
                ys[-1] + yy[-1],
            )
            rings = np.concatenate([rings, inner])
            bone = np.concatenate([bone, bone[-1:]])
        return cage.loft(
            rings, slot, rgba(colour[:3], colour[3] if len(colour) > 3 else 0.0), bone, caps, name
        )

    def torso_rows(z0, z1, ease, drape=0.0):
        """The torso's sections between heights z0 and z1 (m), eased outwards; below the
        chest a garment hangs from it by `drape` (1: straight down, as a coat does, 0: close
        over the waist and seat), and below the crotch round both legs, flaring a little."""
        skirt = np.linspace(z0, tz[0], 4)[1:-1] if z0 < tz[0] - 0.05 else []
        zs = np.concatenate([[z0], skirt, tz[(tz > z0 + 1e-6) & (tz < z1 - 1e-6)], [z1]])
        cols = [np.interp(zs, tz, col) for col in (thw, tfront, tback, ty, tpower)]
        below = np.clip(tz[0] - zs, 0, None)
        # Below the crotch a garment goes round both legs at the seat's girth; one hanging
        # past it (a coat, a skirt) keeps that girth from the seat down, not drawn in to the
        # crotch's narrow section, where a stride or a weight shift put the thighs through it.
        hangs = zs <= tz[seat] if z0 < tz[0] - 1e-6 else zs < tz[0]
        hw = np.where(hangs, thw[seat] * 1.02, cols[0]) + ease + flare * below / 0.3
        fr = np.where(hangs, tfront[seat] * 1.05, cols[1]) + ease + flare * below / 0.3
        bk = np.where(hangs, tback[seat], cols[2]) + ease + 0.5 * flare * below / 0.3
        if z0 < tz[0] - 1e-6:
            room = np.where(hangs & (zs >= tz[0]), 0.006, 0.0)
            hw, fr, bk = hw + room, fr + room, bk + room
        if drape:
            hang = zs < tz[6]
            drop = np.clip(tz[6] - zs, 0, None)
            hw = np.where(hang, np.maximum(hw, drape * (0.97 * thw[6] + ease)), hw)
            fr = np.where(hang, np.maximum(fr, drape * (tfront[6] + ease) - 0.12 * drop), fr)
            bk = np.where(hang, np.maximum(bk, drape * (0.98 * tback[6] + ease)), bk)
        nearest = np.abs(tz[None, :] - zs[:, None]).argmin(1)
        bone = np.array(_TORSO_BONES, float)[nearest][:, None]
        return zs, hw, fr, bk, cols[3], cols[4], bone

    def front_at(z, ease):
        return np.interp(z, tz, ty + tfront) + ease

    def back_at(z, ease):
        return np.interp(z, tz, ty - tback) - ease

    def surface_y(z, x, ease, ahead=True):
        """How far forward (or back) the torso's surface, eased out, lies at height z and x
        across: on its section (see _oval)."""
        hw = np.interp(z, tz, thw) + ease
        reach = np.interp(z, tz, tfront if ahead else tback) + ease
        p = np.interp(z, tz, tpower)
        r = np.clip(np.abs(x) / hw, 0, 1)
        return np.interp(z, tz, ty) + (1 if ahead else -1) * reach * (1 - r**p) ** (1 / p)

    def skirt_bones(rings, z_top, z_hem):
        """Weights (R, S, 5, see _Cage) for a coat's or a skirt's skirt below z_top: led by
        the pelvis at the top and by the thighs a little way down, each half by its own
        thigh and the middle by both, so a stride or a weight shift carries it with the
        legs instead of pushing a leg through it."""
        z, x = rings[..., 2], rings[..., 0]
        depth = np.clip((z_top - z) / max(z_top - z_hem, 1e-6), 0, 1)
        legs = 0.95 * np.clip(depth / 0.22, 0, 1)
        t = np.clip((x / max(np.abs(x).max(), 1e-6) + 0.15) / 0.3, 0, 1)
        right = t * t * (3 - 2 * t)
        pelvis = np.zeros_like(z)
        return np.stack(
            [pelvis, pelvis + _LEG[-1][0], legs * (1 - right), pelvis + _LEG[1][0], legs * right],
            -1,
        )

    def padded(bone, shape):
        """Two-bone weights (..., 3) as (shape, 5), with no third bone."""
        bone = np.concatenate([bone, bone[..., :1], 0 * bone[..., :1]], -1)
        return np.broadcast_to(bone, shape[:2] + (5,)).copy()

    def thigh_led(rings, weights, z_hem):
        """Weights (R, S, 5) of a coat hanging to z_hem, or of the shirt under it, led by
        the thighs from the iliac crest down (skirt_bones): from the seat down, the front of
        a thigh swung forward showed through it at the hip."""
        low = rings[..., 2] < tz[3]
        weights[low] = skirt_bones(rings, tz[3], z_hem)[low]
        return weights

    # The top: a T-shirt, knitwear or a shirt (a collar), or a dress's bodice.
    bottom_z = zmap(0.585 if "skirt" in look else 0.485 if top["kind"] == "shirt" else 0.5) * H
    if top["kind"] == "dress":
        bottom_z = zmap(0.6) * H
    tucked = "skirt" in look or top["kind"] == "dress"
    zs, hw, fr, bk, yy, pw, bone = torso_rows(bottom_z, neck_z, top_ease, 0.0 if tucked else 0.85)
    if top["kind"] == "knit":  # a ribbed hem, drawn in
        hw[0], fr[0], bk[0] = hw[0] - 0.008, fr[0] - 0.008, bk[0] - 0.008
    top_colour = rgba(top["colour"], top["knit"])
    rings = _oval(zs, hw, fr, bk, 16, 0.0, yy, pw)
    hem_lip = _oval(
        zs[0] + 0.012, hw[0] - 0.006, fr[0] - 0.006, bk[0] - 0.006, 16, 0.0, yy[0], pw[0]
    )
    collar = []
    if top["kind"] == "shirt":
        collar = [
            _oval(
                neck_z + 0.014 * H,
                hw[-1] + 0.004,
                fr[-1] + 0.006,
                bk[-1] + 0.002,
                16,
                0.0,
                yy[-1] - 0.004,
                2.0,
            )
        ]
    neck_lip = _oval(
        neck_z - 0.01 + (0.014 * H if collar else 0),
        hw[-1] - 0.006,
        fr[-1] - 0.006,
        bk[-1] - 0.006,
        16,
        0.0,
        yy[-1],
        2.0,
    )
    rings = np.concatenate([hem_lip, rings, *collar, neck_lip])
    bone = np.concatenate([bone[:1], bone, *(bone[-1:] for _ in collar), bone[-1:]])
    if outer and not tucked and zmap(outer["hem"]) * H < tz[0]:
        # Under a long coat its hem goes with the coat's, or shows through it in a stride.
        bone = thigh_led(rings, padded(bone, rings.shape), zmap(outer["hem"]) * H)
    cage.loft(rings, SLOT_CLOTH, top_colour, bone, caps=(False, False))

    # The outer layer, worn open or closed: open, its fronts part a little at the hem and wide
    # at the chest, and its collar stands.
    if outer:
        z_hem = zmap(outer["hem"]) * H
        zs, hw, fr, bk, yy, pw, bone = torso_rows(
            z_hem, neck_z, outer["ease"] + (0.014 if outer.get("quilted") else 0.0), 1.0
        )
        if outer.get("quilted"):  # a puffer's baffles: a swell every 9 cm
            swell = 0.006 * np.cos(2 * np.pi * (zs - z_hem) / 0.09)
            hw, fr, bk = hw + swell, fr + swell, bk + swell
        collar_z = np.array([neck_z + 0.008 * H, neck_z + 0.022 * H])
        zs = np.concatenate([zs, collar_z])
        hw = np.concatenate([hw, hw[-1] + np.array([0.004, 0.008])])
        fr = np.concatenate([fr, fr[-1] + np.array([0.006, 0.012])])
        bk = np.concatenate([bk, bk[-1] + np.array([0.002, 0.004])])
        yy = np.concatenate([yy, yy[-1] - np.array([0.004, 0.008])])
        pw = np.concatenate([pw, [2.0, 2.0]])
        bone = np.concatenate([bone, bone[-1:], bone[-1:]])
        bone = np.broadcast_to(bone, (len(zs), 1, 3)).copy()
        colour = rgba(outer["colour"], 0.0)
        if outer["open"]:
            gap = np.radians(
                np.interp(zs, zmap(np.array([0.3, 0.6, 0.7, 0.8, 0.84])) * H, (12, 16, 24, 40, 58))
            )
            rings = _crescent(zs, hw, fr, bk, 0.008, gap, 12, 0.0, yy, pw)
            caps = ("strip", "strip")
        else:
            rings = _oval(zs, hw, fr, bk, 16, 0.0, yy, pw)
            inner_hem = _oval(
                zs[0] + 0.012, hw[0] - 0.007, fr[0] - 0.007, bk[0] - 0.007, 16, 0.0, yy[0], pw[0]
            )
            inner_top = _oval(
                zs[-1] - 0.01, hw[-1] - 0.008, fr[-1] - 0.008, bk[-1] - 0.008, 16, 0.0, yy[-1], 2.0
            )
            rings = np.concatenate([inner_hem, rings, inner_top])
            bone = np.concatenate([bone[:1], bone, bone[-1:]])
            caps = (False, False)
        weights = padded(bone, rings.shape)
        if z_hem < tz[0]:
            # From the hips down it follows the thighs more and more, so a stride or a weight
            # shift does not push a leg through it.
            weights = thigh_led(rings, weights, z_hem)
        cage.loft(rings, outer["slot"], colour, weights, caps, "outer")

    # Sleeves and arms. A sleeve ends at the wrist, or above the elbow on a T-shirt; the
    # outer layer's covers the top's.
    for side in (1, -1):
        if outer:
            # Hands in pockets: the sleeve ends closed, at the pocket.
            pocket = bool(look.get("pockets"))
            limb(
                side,
                "arm",
                0.79,
                0.505,
                sleeve_ease,
                outer["slot"],
                rgba(outer["colour"]),
                (True, pocket),
                cut=0.014 * H + sleeve_ease + 0.004,
                lip=not pocket,
            )
        elif top["sleeve"] == "long":
            limb(
                side,
                "arm",
                0.79,
                0.505,
                top_ease,
                SLOT_CLOTH,
                top_colour,
                (True, False),
                cut=0.012 * H + top_ease + 0.004,
                lip=True,
            )
        elif top["sleeve"] == "short":
            limb(
                side,
                "arm",
                0.79,
                0.72,
                top_ease + 0.003,
                SLOT_CLOTH,
                top_colour,
                (True, False),
                lip=True,
            )
            limb(side, "arm", 0.75, 0.497, 0.0, SLOT_BODY, rgba(look["skin"]))
        else:
            limb(side, "arm", 0.785, 0.497, 0.0, SLOT_BODY, rgba(look["skin"]))

    # Hands: a palm and fingers curling a little towards it, and a thumb; none in pockets.
    hands = set() if look.get("pockets") else {1, -1}
    for side in hands:
        wrist = joints[_ARM[side][3]]
        rows = (
            np.array(
                (
                    (-0.03, 0.011, 0.016, 0.0, 0.0),
                    (0.0, 0.0095, 0.016, 0.0, 0.0),
                    (0.018, 0.0095, 0.024, 0.0, 0.002),
                    (0.05, 0.0085, 0.026, -0.002, 0.002),
                    (0.075, 0.0075, 0.022, -0.008, 0.0),
                    (0.095, 0.006, 0.016, -0.016, -0.002),
                )
            )
            * H
            * (1.0 if not fem else 0.92)
        )
        rings = _oval(
            wrist[2] - rows[:, 0],
            rows[:, 1],
            rows[:, 2],
            rows[:, 2],
            8,
            wrist[0] + side * rows[:, 3],
            wrist[1] + rows[:, 4],
        )
        hand_bone = np.array(
            [bones(_ARM[side][2], _ARM[side][3], 0.3)] + [bones(_ARM[side][3])] * 5
        )[:, None]
        cage.loft(rings, SLOT_BODY, rgba(look["skin"]), hand_bone)
        k = H * (1.0 if not fem else 0.92)
        thumb = _sweep(
            wrist + k * np.array(((-side * 0.004, 0.012, -0.012), (-side * 0.009, 0.022, -0.035), (-side * 0.012, 0.026, -0.058))),
            np.array((0.0075, 0.0065, 0.005)) * k, np.array((0.0065, 0.0055, 0.0045)) * k, (side, 0, 0), 6,
        )  # fmt: skip
        cage.loft(thumb, SLOT_BODY, rgba(look["skin"]), bones(_ARM[side][3]))

    # Legs: trousers (a seat and two legs, jeans or pressed trousers with a crease), or a skirt
    # over bare legs or dark tights.
    trousers = look.get("trousers")
    if trousers:
        ease = trousers["ease"]
        zs, hw, fr, bk, yy, pw, bone = torso_rows(tz[0], zmap(0.565) * H, ease * 0.6)
        cage.loft(
            _oval(zs, hw, fr, bk, 16, 0.0, yy, pw),
            trousers["slot"],
            rgba(trousers["colour"]),
            bone,
            (True, False),
        )
        for side in (1, -1):
            limb(
                side, "leg", 0.53, trousers["hem"], ease, trousers["slot"], rgba(trousers["colour"]), (True, False),
                cut=trousers["cut"] * H, lip=True, crease=0.004 if trousers["slot"] == SLOT_CLOTH else 0.0,
            )  # fmt: skip
    else:
        skirt = look["skirt"]
        legs = look["legs"]
        for side in (1, -1):
            limb(
                side,
                "leg",
                0.5,
                0.035,
                0.001 if legs else 0.0,
                SLOT_CLOTH if legs else SLOT_BODY,
                rgba(legs or look["skin"], 0.0),
                name="legs",
            )
        z_hem = zmap(skirt["hem"]) * H
        z_top = zmap(0.615) * H
        zs, hw, fr, bk, yy, pw, bone = torso_rows(z_hem, z_top, 0.012)
        room = np.where(zs < tz[3], 0.008, 0.0)  # snug at the waist, room over the hips
        hw, fr, bk = hw + room, fr + room, bk + room
        rings = _oval(zs, hw, fr, bk, 16, 0.0, yy, pw)
        lip_low = _oval(
            zs[0] + 0.012, hw[0] - 0.006, fr[0] - 0.006, bk[0] - 0.006, 16, 0.0, yy[0], pw[0]
        )
        lip_top = _oval(
            zs[-1] - 0.012, hw[-1] - 0.006, fr[-1] - 0.006, bk[-1] - 0.006, 16, 0.0, yy[-1], pw[-1]
        )
        rings = np.concatenate([lip_low, rings, lip_top])
        weights = padded(np.concatenate([bone[:1], bone, bone[-1:]]), rings.shape)
        low = rings[..., 2] < tz[2]
        weights[low] = skirt_bones(rings, tz[2], z_hem)[low]
        cage.loft(rings, skirt["slot"], rgba(skirt["colour"]), weights, (False, False), "skirt")

    # Shoes: a rubber sole, flat on the ground with creased edges so it stays flat when
    # smoothed, under an upper; a boot's rises above the ankle.
    shoes = look["shoes"]
    sole_t = {"trainer": 0.017, "shoe": 0.009, "boot": 0.013}[shoes["kind"]] * H
    slim = {"trainer": 1.0, "shoe": 0.9, "boot": 0.95}[shoes["kind"]]
    profile = np.array(
        (
            (-0.031, 0.012, 0.022),
            (-0.027, 0.020, 0.036),
            (-0.014, 0.025, 0.046),
            (0.004, 0.026, 0.050),  # the collar, round the ankle
            (0.038, 0.027, 0.044),  # the instep
            (0.074, 0.031, 0.031),  # the ball
            (0.097, 0.029, 0.025),
            (0.112, 0.021, 0.019),
            (0.118, 0.010, 0.014),
        )
    )
    if shoes["kind"] == "boot":
        profile[1:4, 2] = (0.06, 0.08, 0.08)
    if shoes["kind"] == "shoe":
        profile[:, 2] *= 0.9
    for side in (1, -1):
        foot, toe = _LEG[side][2], _LEG[side][3]
        ankle = joints[foot]
        fy, fw, fh = profile[:, 0] * H, profile[:, 1] * H * slim, profile[:, 2] * H
        spring = np.interp(fy, (0.095 * H, 0.118 * H), (0.0, 0.004 * H))
        out = math.radians(-side * 6)

        def place(x, y, z, ankle=ankle, out=out):
            c, s = math.cos(out), math.sin(out)
            return np.stack([ankle[0] + x * c - y * s, ankle[1] + x * s + y * c, z], -1)

        foot_bone = np.array(
            [
                bones(foot)
                if y < 0.07 * H
                else bones(foot, toe, 0.5)
                if y < 0.09 * H
                else bones(toe)
                for y in fy
            ]
        )[:, None]
        sw = fw * 1.06
        section = np.array(((1, 0), (1, 1), (0, 1.15), (-1, 1), (-1, 0), (0, 0)), float)
        x = sw[:, None] * section[None, :, 0]
        z = spring[:, None] + sole_t * section[None, :, 1]
        idx = cage.loft(
            place(x, np.broadcast_to(fy[:, None], x.shape), z),
            SLOT_SOLE,
            rgba(shoes["sole"]),
            foot_bone,
        )
        # Every bottom edge creased; the outline the ground meets runs round the bottom.
        one, other, mid = idx[:, 0], idx[:, 4], idx[:, 5]
        pairs = [np.stack([one[:-1], one[1:]], -1), np.stack([other[:-1], other[1:]], -1)]
        for r in (0, -1):
            pairs.append(np.array([[other[r], mid[r]], [mid[r], one[r]]]))
        cage.creases.append(np.concatenate(pairs))
        cage.soles.append(np.concatenate([one, [mid[-1]], other[::-1], [mid[0]]]))
        upper = np.array((1, 0.98, 0.62, 0, -0.62, -0.98, -1, 0))
        frac = np.array((0, 0.35, 0.94, 1, 0.94, 0.35, 0, 0))
        base = np.array((0.5, 0, 0, 0, 0, 0, 0.5, 0.4)) * sole_t
        ux = fw[:, None] * upper[None, :]
        uz = np.where(frac > 0, sole_t + (fh[:, None] - sole_t) * frac, base) + spring[:, None]
        cage.loft(
            place(ux, np.broadcast_to(fy[:, None], ux.shape), uz),
            shoes["slot"],
            rgba(shoes["colour"]),
            foot_bone,
        )

    # The neck, then the head: skull, jaw, nose, brow, eye sockets, cheekbones, lips and chin,
    # with the lips and cheeks a little redder and the brows in the hair's colour.
    skin = np.array(look["skin"])
    hair = np.array(look["hair"])
    neck_w = (0.036 if not fem else 0.031) * H * bulk**0.4
    nz = np.array([zmap(0.8) * H, neck_z, chin + 0.02 * head_h, chin + 0.3 * head_h])
    ny = np.array([ty[-1] - 0.004 * H, ty[-1], head_y - 0.06 * head_h, head_y - 0.06 * head_h])
    neck_rings = _oval(
        nz,
        neck_w * np.array([1.45, 1.22, 1.06, 1.06]),
        neck_w * np.array([1.05, 1.0, 0.95, 0.95]),
        neck_w * np.array([1.2, 1.1, 1.05, 1.05]),
        10,
        0.0,
        ny,
    )
    cage.loft(
        neck_rings,
        SLOT_BODY,
        rgba(skin),
        np.array([bones(_CHEST, _NECK, 0.3), bones(_NECK), bones(_NECK, _HEAD, 0.5), bones(_HEAD)])[
            :, None
        ],
    )

    wide = rng.uniform(0.95, 1.04) * (0.97 if fem else 1.0)
    nose = rng.uniform(0.8, 1.2) * (0.85 if fem or child else 1.0)
    jaw = (0.95 if fem else 1.06) * (0.95 if child else 1.0)

    def to_rest(p):
        return np.stack(
            [p[..., 0] * head_h, head_y + p[..., 1] * head_h, chin + p[..., 2] * head_h], -1
        )

    rings = np.asarray(_HEAD_RINGS, float)
    cols = np.asarray(_HEAD_COLUMNS, float)
    pts = _head_point(rings[:, 0][:, None], cols[None, :], 0.0, wide)
    pts[:4, :, 0] *= jaw  # the jaw, wider on a man
    colour = np.broadcast_to(skin, pts.shape).copy()
    for (r, col), (out_, fwd) in _FACE.items():
        for c in {col, -col}:
            j = int(np.flatnonzero(cols == c)[0])
            scale = nose if r in (5, 6, 7) and col <= 14 else 1.0
            pts[r, j, 0] += np.sign(c) * out_
            pts[r, j, 1] += fwd * scale
    for c in (45, -45):
        colour[6, int(np.flatnonzero(cols == c)[0])] = skin * (1.04, 0.9, 0.88)
    if not fem and not child and not look["beard"] and rng.random() < 0.5:  # stubble
        jawline = (np.abs(cols) <= 115)[None, :] & (rings[:, 0] <= 0.26)[:, None]
        colour[jawline] = skin * 0.8 + hair * 0.2
    head_rings = to_rest(pts)
    # The face's frame: each vertex where it lies on the plain head (across and up, in head
    # heights), whatever this head's width, jaw and nose, so the skin shader draws the eyes,
    # lids, brows, lips and nostrils alike on every head; the back of the head off the face.
    plain = _head_point(rings[:, 0][:, None], cols[None, :], 0.0)
    face = np.stack([plain[..., 0], plain[..., 2] + 5.0 * (np.abs(cols) >= 90)[None, :]], -1)
    # The brows' strength rides on the colour's alpha: dark brows over fair skin, faint ones
    # in fair hair or a child's.
    lum = np.array((0.2126, 0.7152, 0.0722))
    brows = np.clip(1.0 - (hair @ lum) / max(skin @ lum, 1e-3), 0.2, 0.75) * (0.6 if child else 1)
    cage.loft(
        head_rings,
        SLOT_BODY,
        np.concatenate([colour, np.full(colour.shape[:2] + (1,), brows)], -1),
        bones(_HEAD),
        face=face,
    )
    for side in (1, -1):  # ears
        us = np.array((0.3, 0.35, 0.45, 0.53))
        surface = _head_point(us, 90 * side, 0.0, wide)
        ear = _oval(
            us,
            (0.012, 0.02, 0.02, 0.014),
            (0.05, 0.065, 0.065, 0.05),
            (0.05, 0.07, 0.07, 0.055),
            6,
            surface[:, 0] - side * 0.004,
            surface[:, 1] - 0.045,
        )
        ear[:, :, 0] += side * np.array((0.0, 0.01, 0.014, 0.006))[:, None]
        cage.loft(to_rest(ear), SLOT_BODY, rgba(skin * 0.97), bones(_HEAD))
        eye = _head_point(0.45, _EYE_DEG * side, 0.0, wide)[None]
        eye[0, 1] -= 0.1  # behind the lids the shader draws, straight back
        orb = _oval(
            eye[0, 2] + np.array((-0.04, -0.02, 0.02, 0.04)),
            (0.03, 0.05, 0.05, 0.03),
            (0.03, 0.05, 0.05, 0.03),
            (0.03, 0.05, 0.05, 0.03),
            8,
            eye[0, 0],
            eye[0, 1],
        )
        eye_colour = np.broadcast_to(
            np.array((0.1, 0.085, 0.075, 0.0)), orb.shape[:2] + (4,)
        ).copy()
        eye_colour[1:3, 1:4] = (0.02, 0.014, 0.01, 0.0)  # iris and pupil, looking ahead
        cage.loft(to_rest(orb), SLOT_GLOSS, eye_colour, bones(_HEAD), name="eye")

    # Hair: a shell over the scalp from the hairline up, thicker on top; long styles hang a
    # sheet behind the shoulders, a bob to the jaw; a bun or a ponytail at the back.
    style = look["style"]
    hairline = {
        "short": (0.76, 0.7, 0.57, 0.2), "crop": (0.77, 0.71, 0.58, 0.22), "curly": (0.76, 0.7, 0.57, 0.22),
        "receding": (0.88, 0.82, 0.56, 0.22), "long": (0.78, 0.72, 0.56, 0.3), "shoulder": (0.78, 0.72, 0.56, 0.3),
        "bob": (0.78, 0.72, 0.56, 0.3), "bun": (0.78, 0.72, 0.58, 0.32), "ponytail": (0.78, 0.72, 0.58, 0.32),
    }[style]  # fmt: skip
    thick = {
        "short": 0.05,
        "crop": 0.018,
        "curly": 0.1,
        "receding": 0.02,
        "long": 0.05,
        "shoulder": 0.05,
        "bob": 0.06,
        "bun": 0.035,
        "ponytail": 0.03,
    }[style]
    # The hairline rises a little at the temples before the sideburns come down, as people's
    # does (swept straight down from the middle it read as a helmet's rim).
    front, side, low, back = hairline
    line = np.interp(np.abs(cols), (0, 35, 60, 90, 180), (front, front + 0.02, side, low, back))
    # Up to the crown: the cap's top face is small, so subdivision can't sink it into the
    # scalp (closed one ring lower, at 0.82, a bald spot showed through on top).
    steps = np.array((0.0, 0.18, 0.4, 0.62, 0.82, 0.94, 0.99))[:, None]
    us = line[None, :] + (0.97 - line[None, :]) * steps
    # Thin at the hairline and over the ears, fullest on top and at the crown.
    out = thick * np.clip(steps / 0.35, 0.12, 1.0) * (0.75 + 0.25 * steps)
    out = (
        out * np.interp(np.abs(cols), (0, 45, 90, 135, 180), (1.0, 0.9, 0.55, 0.8, 0.9))[None, :]
        + 0.003
    )
    if style == "curly":
        # Drawn for the first five rings only (the crown's two repeat the fifth's), so the
        # crown's rings don't change the rest of a seeded crowd.
        jitter = [[rng.uniform(0.85, 1.15) for _ in cols] for _ in range(5)]
        out = out * np.array(jitter + jitter[-1:] * (len(steps) - 5))
    cap = _head_point(us, cols[None, :], out, wide)
    edge = _head_point(line[None, :] - 0.012, cols[None, :], 0.003, wide)
    hair_rgba = rgba(hair)
    fade = np.array((0.3, 0.6, 0.88, 1, 1, 1, 1, 1))[:, None, None]  # thins to skin at the hairline
    cap_rgba = np.concatenate([fade * hair + (1 - fade) * skin, np.zeros((len(fade), 1, 1))], -1)
    cage.loft(
        to_rest(np.concatenate([edge, cap])),
        SLOT_LOCKS,
        cap_rgba,
        bones(_HEAD),
        (False, True),
        "hair",
    )
    if style in ("long", "shoulder", "bob"):
        if style == "bob":
            levels = chin + head_h * np.array((0.72, 0.45, 0.25, 0.1))
            w = head_h * np.array((0.34, 0.38, 0.39, 0.38))
            yb = head_y - head_h * np.array((0.46, 0.5, 0.47, 0.44))
            depth = head_h * np.array((0.5, 0.68, 0.7, 0.66))
        else:
            end = zmap(0.74 if style == "long" else 0.8) * H
            low = np.array((min(neck_z, chin - 0.2 * head_h), end))
            levels = np.concatenate([chin + head_h * np.array((0.72, 0.45, 0.2, -0.05)), low])
            w = head_h * np.array((0.34, 0.37, 0.36, 0.36, 0.4, 0.44))
            yb = np.concatenate(
                [
                    head_y - head_h * np.array((0.46, 0.5, 0.47, 0.45)),
                    back_at(low, body_ease + 0.01),
                ]
            )
            yb[3] = min(yb[3], back_at(levels[3], body_ease + 0.01))
            depth = head_h * np.array((0.42, 0.55, 0.48, 0.36, 0.2, 0.14))
        s = np.linspace(-1, 1, 11)
        inner = np.stack(
            np.broadcast_arrays(
                w[:, None] * np.sin(s * np.pi / 2),
                yb[:, None] + depth[:, None] * s**2,
                levels[:, None],
            ),
            -1,
        )
        outer_arc = inner + np.array((0, -0.06 * head_h, 0)) + inner * np.array((0.12, 0, 0))
        mane = np.concatenate([outer_arc, inner[:, ::-1]], 1)
        weight = np.clip((chin - levels) / max(chin - levels[-1], 1e-6), 0, 1)
        mane_bone = np.stack(
            [np.full(len(levels), _HEAD), np.full(len(levels), _CHEST), weight], -1
        )[:, None]
        cage.loft(mane, SLOT_LOCKS, hair_rgba, mane_bone, ("strip", "strip"))
    if style == "bun":
        centre = to_rest(np.array([0.0, -0.4, 0.86]))
        bun = _oval(
            centre[2] + head_h * np.array((-0.11, -0.06, 0.03, 0.1)),
            head_h * np.array((0.07, 0.13, 0.13, 0.06)),
            head_h * np.array((0.07, 0.12, 0.12, 0.06)),
            head_h * np.array((0.07, 0.12, 0.12, 0.06)),
            8,
            0.0,
            centre[1] - 0.06 * head_h,
        )
        cage.loft(bun, SLOT_LOCKS, hair_rgba, bones(_HEAD))
    if style == "ponytail":
        root = to_rest(np.array([0.0, -0.46, 0.66]))
        path = root + head_h * np.array(
            ((0, 0.04, 0), (0, -0.06, -0.1), (0, -0.1, -0.35), (0, -0.1, -0.62))
        )
        tail = _sweep(
            path,
            head_h * np.array((0.09, 0.08, 0.06, 0.02)),
            head_h * np.array((0.07, 0.06, 0.045, 0.015)),
            (0, -1, 0),
            8,
        )
        cage.loft(
            tail,
            SLOT_LOCKS,
            hair_rgba,
            np.array(
                [bones(_HEAD), bones(_HEAD), bones(_HEAD, _CHEST, 0.5), bones(_HEAD, _CHEST, 0.8)]
            )[:, None],
        )
    if look["beard"]:
        # A beard along the jaw and round the mouth, thinning to stubble at its top.
        theta = np.linspace(-105, 105, 13)[None, :]
        us_b = np.array((0.0, 0.07, 0.16, 0.24))[:, None]
        depth = (0.03 if rng.random() < 0.5 else 0.014) * np.array((1.0, 1.0, 0.8, 0.3))[:, None]
        inner = _head_point(us_b, theta, 0.003, wide * jaw)
        outer_b = _head_point(us_b, theta, depth + 0.004, wide * jaw)
        lips = np.where(np.abs(theta) < 30, 0.016, 0.0) * (us_b < 0.22)
        inner[..., 1] += lips
        outer_b[..., 1] += lips
        beard = np.concatenate([outer_b, inner[:, ::-1]], 1)
        beard[0, :, 2] -= 0.02
        fade = np.array((1.0, 1.0, 0.85, 0.45))[:, None, None]
        beard_rgba = np.concatenate([fade * hair + (1 - fade) * skin, np.zeros((4, 1, 1))], -1)
        cage.loft(to_rest(beard), SLOT_LOCKS, beard_rgba, bones(_HEAD), ("strip", "strip"))
    # A beanie (knit, its cuff turned up) or a cap with a brim, over the hair.
    hat = look.get("hat")
    if hat:
        beanie = hat["kind"] == "beanie"
        hat_line = np.interp(
            np.abs(cols),
            (0, 45, 90, 180),
            (0.68, 0.62, 0.52, 0.42) if beanie else (0.66, 0.62, 0.56, 0.5),
        )
        steps = np.array((0.0, 0.1, 0.14, 0.4, 0.7, 0.9))[:, None]
        us = hat_line[None, :] + (0.97 - hat_line[None, :]) * steps
        lift = thick + 0.02
        out = (
            lift
            + (np.array((0.045, 0.05, 0.03, 0.03, 0.03, 0.025)) if beanie else np.full(6, 0.015))[
                :, None
            ]
        )
        shell = _head_point(us, cols[None, :], out, wide)
        edge = _head_point(hat_line[None, :] + 0.03, cols[None, :], thick * 0.5, wide)
        cage.loft(
            to_rest(np.concatenate([edge, shell])),
            SLOT_CLOTH,
            rgba(hat["colour"], 1.0 if beanie else 0.0),
            bones(_HEAD),
            (False, True),
        )
        if not beanie:
            front = _head_point(0.66, 0.0, lift + 0.015, wide)
            brim = _oval(np.array((0.645, 0.662)), 0.3, 0.42, 0.2, 12, 0.0, front[1] - 0.12, 2.2)
            cage.loft(to_rest(brim), SLOT_CLOTH, rgba(hat["colour"], 0.0), bones(_HEAD))
    # Sunglasses: two dark lenses before the eyes on a bridge, their arms back to the ears.
    if look.get("sunglasses"):
        # Lenses about 50 x 35 mm (0.21 x 0.15 head heights) centred on the eyes, deep
        # enough that the render's smoothing keeps their size; the bridge between them.
        lens_y = float(_head_point(0.53, 28.0, 0.0, wide)[1]) + 0.05
        reach = 0.105
        for side in (1, -1):
            centre_x = float(_head_point(0.45, _EYE_DEG * side, 0.0, wide)[0])
            lens = _oval(
                np.array((0.38, 0.41, 0.5, 0.53)),
                np.array((0.075, reach, reach, 0.08)),
                0.012,
                0.012,
                8,
                centre_x,
                lens_y,
            )
            cage.loft(to_rest(lens), SLOT_GLOSS, rgba((0.01, 0.01, 0.012)), bones(_HEAD),
                      name="lens")  # fmt: skip
            arm = np.array(
                (
                    (side * (abs(centre_x) + reach), lens_y - 0.01, 0.48),
                    (side * 0.33, lens_y - 0.2, 0.47),
                    (side * 0.36, -0.1, 0.45),
                )
            )
            cage.loft(
                to_rest(_sweep(arm, 0.012, 0.008, (side, 0, 0), 4)),
                SLOT_GLOSS,
                rgba((0.01, 0.01, 0.012)),
                bones(_HEAD),
            )
        inner = abs(float(_head_point(0.45, 28.0, -0.05, wide)[0])) - reach + 0.01
        bridge = np.array(
            ((-inner, lens_y, 0.48), (0.0, lens_y + 0.012, 0.49), (inner, lens_y, 0.48))
        )
        cage.loft(
            to_rest(_sweep(bridge, 0.012, 0.008, (0, 1, 0), 4)),
            SLOT_GLOSS,
            rgba((0.01, 0.01, 0.012)),
            bones(_HEAD),
        )

    # A scarf wrapped round the neck, one end hanging down the chest.
    if look.get("scarf"):
        sz = neck_z + np.array((-0.008, 0.002, 0.018, 0.032)) * H
        reach = neck_w + body_ease + np.array((0.014, 0.024, 0.024, 0.016)) * H
        wrap = _oval(sz, reach * 1.08, reach, reach, 12, 0.0, ty[-1] - 0.002 * H)
        cage.loft(wrap, SLOT_CLOTH, rgba(look["scarf"], 1.0), bones(_CHEST, _NECK, 0.4))
        zt = np.array((neck_z + 0.004 * H, zmap(0.76) * H, zmap(0.7) * H, zmap(0.66) * H))
        tail = np.stack(
            [
                np.full(4, 0.03 * H),
                front_at(zt, body_ease + 0.012 * H) + np.array((0.03 * H, 0, 0, 0)),
                zt,
            ],
            -1,
        )
        cage.loft(
            _sweep(tail, 0.032 * H, 0.006 * H, (0, 1, 0), 6),
            SLOT_CLOTH,
            rgba(look["scarf"], 1.0),
            bones(_CHEST),
        )
    # A backpack on both shoulders, a tote in one hand or a small bag across the body.
    bag = look.get("bag")
    carry = look.get("carry", 1)
    if bag == "backpack":
        zb = zmap(np.array((0.56, 0.575, 0.66, 0.76, 0.785))) * H
        depth = (0.05 if not child else 0.04) * H
        back = back_at(zb, body_ease + 0.004) - depth * 0.5
        width = np.array((0.05, 0.065, 0.068, 0.066, 0.048)) * H * (0.85 if child else 1.0)
        half = depth * 0.5 * np.array((0.75, 1, 1, 1, 0.7))
        cage.loft(
            _oval(zb, width, half, half, 10, 0.0, back, 3.0),
            SLOT_SHELL,
            rgba(look["bag_colour"]),
            bones(_CHEST),
        )
        for side in (1, -1):
            # Each strap lies on the back, over the shoulder and down the chest, flat on it.
            zs = zmap(np.array((0.62, 0.74, 0.8, 0.821, 0.8, 0.75, 0.69, 0.65))) * H
            xs = side * np.array((0.055, 0.058, 0.062, 0.064, 0.068, 0.074, 0.082, 0.098)) * H
            lie = body_ease + 0.005
            ys = np.concatenate(
                [
                    surface_y(zs[:3], xs[:3], lie, False),
                    [np.interp(zs[3], tz, ty)],
                    surface_y(zs[4:7], xs[4:7], lie, True),
                    [0.0],
                ]
            )
            zs[3] += lie
            out = np.array(
                (
                    (0, -1, 0.15),
                    (0, -1, 0.15),
                    (0, -1, 0.7),
                    (0, 0, 1),
                    (0, 1, 0.7),
                    (0.2 * side, 1, 0.1),
                    (0.35 * side, 1, 0),
                    (side, 0.2, 0),
                )
            )
            strap = _sweep(np.stack([xs, ys, zs], -1), 0.012 * H, 0.003 * H, out, 6)
            cage.loft(strap, SLOT_SHELL, rgba(np.array(look["bag_colour"]) * 0.8), bones(_CHEST))
    elif bag == "tote":
        wrist = joints[_ARM[carry][3]]
        top_z = wrist[2] - 0.11 * H
        zb = top_z - np.array((0.2, 0.19, 0.02, 0.0)) * H
        rings = _oval(
            zb,
            np.array((0.016, 0.022, 0.022, 0.018)) * H,
            0.1 * H,
            0.1 * H,
            10,
            wrist[0],
            wrist[1],
            4.0,
        )
        cage.loft(rings, SLOT_CLOTH, rgba(look["bag_colour"]), bones(_ARM[carry][3]))
        for f in (-1, 1):
            handle = np.array(
                ((wrist[0], f * 0.06 * H, top_z - 0.004 * H), (wrist[0] - carry * 0.006 * H, f * 0.035 * H, wrist[2] - 0.07 * H), (wrist[0] - carry * 0.012 * H, f * 0.008 * H, wrist[2] - 0.05 * H))
            )  # fmt: skip
            cage.loft(
                _sweep(handle, 0.006 * H, 0.002 * H, (carry, 0, 0), 4),
                SLOT_CLOTH,
                rgba(look["bag_colour"]),
                bones(_ARM[carry][3]),
            )
    elif bag == "crossbody":
        cz = zmap(0.55) * H
        cy = front_at(cz, body_ease + 0.014 * H)
        leather = FIGURE_LEATHER[rng.choice(("black", "brown", "cognac"))]
        rings = _oval(
            cz + np.array((-0.04, -0.034, 0.034, 0.04)) * H,
            np.array((0.05, 0.06, 0.06, 0.05)) * H,
            0.012 * H,
            0.012 * H,
            8,
            carry * 0.07 * H,
            cy,
            3.5,
        )
        cage.loft(rings, SLOT_LEATHER, rgba(leather), bones(_PELVIS, _SPINE, 0.5))
        zs = np.array(
            (
                cz + 0.04 * H,
                zmap(0.7) * H,
                zmap(0.78) * H,
                zmap(0.822) * H,
                zmap(0.72) * H,
                zmap(0.6) * H,
            )
        )
        path = np.stack(
            [
                np.array(
                    (carry * 0.07, 0.0, -carry * 0.06, -carry * 0.07, -carry * 0.02, carry * 0.06)
                )
                * H,
                np.concatenate(
                    [
                        [cy],
                        surface_y(zs[1:3], np.array((0.0, -carry * 0.06)) * H, body_ease + 0.004),
                        [-0.012 * H],
                        surface_y(
                            zs[4:],
                            np.array((-carry * 0.02, carry * 0.06)) * H,
                            body_ease + 0.004,
                            False,
                        ),
                    ]
                ),
                zs + np.array((0, 0, 0, body_ease + 0.004, 0, 0)),
            ],
            -1,
        )
        out = path - np.stack([np.zeros(6), np.interp(zs, tz, ty), zs - 0.04 * H], -1)
        cage.loft(
            _sweep(path, 0.008 * H, 0.0022 * H, out, 4),
            SLOT_LEATHER,
            rgba(leather),
            np.array([bones(_PELVIS, _SPINE, 0.5)] + [bones(_CHEST)] * 4 + [bones(_SPINE)])[
                :, None
            ],
        )
    # A phone on the palm, or a coffee in the fist.
    holding = look.get("holding")
    if holding:
        s = look["hand"]
        wrist = joints[_ARM[s][3]]
        k = H * (1.0 if not fem else 0.92)
        if holding == "phone":
            pz = wrist[2] - np.array((0.03, 0.033, 0.1, 0.103)) * k
            rings = _oval(
                pz,
                np.array((0.0018, 0.0026, 0.0026, 0.0018)) * k,
                0.019 * k,
                0.019 * k,
                8,
                wrist[0] - s * 0.0125 * k,
                wrist[1] + 0.002 * k,
                6.0,
            )
            cage.loft(rings, SLOT_GLOSS, rgba((0.012, 0.012, 0.014)), bones(_ARM[s][3]))
        else:
            cx = wrist[0] - s * 0.029 * k
            path = np.array(
                [(cx, y * k, wrist[2] - 0.06 * k) for y in (-0.03, -0.028, 0.03, 0.034)]
            )
            radius = np.array((0.013, 0.015, 0.0185, 0.02)) * k
            cage.loft(
                _sweep(path, radius, radius, (1, 0, 0), 10),
                SLOT_SOLE,
                rgba((0.72, 0.71, 0.68)),
                bones(_ARM[s][3]),
            )
    return cage, joints


def _posed(joints, pose):
    """The skeleton posed: each bone's world rotation (21, 3, 3) and joint (21, 3). `pose`
    maps bones to rotations about their joints in their parent's frame (see _rot), or a foot
    to ("pitch", degrees) for the ankle to flex until the foot pitches so."""
    import math

    import numpy as np

    rot = np.zeros((21, 3, 3))
    pos = np.zeros((21, 3))
    for b, p in enumerate(_PARENT):
        local = pose.get(b, np.eye(3))
        if isinstance(local, tuple):
            ahead = rot[p] @ np.array((0.0, 1.0, 0.0))
            now = math.degrees(math.atan2(ahead[2], math.hypot(ahead[0], ahead[1])))
            local = _rot(local[1] - now)
        if p < 0:
            rot[b], pos[b] = local, joints[b]
        else:
            rot[b] = rot[p] @ local
            pos[b] = pos[p] + rot[p] @ (joints[b] - joints[p])
    return rot, pos


def _skinned(co, bone, joints, rot, pos):
    """Rest vertices (N, 3) moved with the posed skeleton: each among its bones by weight
    (linear blend skinning; see _Cage)."""
    import numpy as np

    def moved(k):
        k = k.astype(int)
        return pos[k] + np.einsum("nij,nj->ni", rot[k], co - joints[k])

    va, vb, vc = moved(bone[:, 0]), moved(bone[:, 1]), moved(bone[:, 3])
    return va + (vb - va) * bone[:, 2:3] + (vc - va) * bone[:, 4:5]


def _drape_on_the_thighs(bone, co, joints, pos):
    """Weights (N, 5, see _Cage) with a coat's or a skirt's middle, led by both thighs
    (skirt_bones), draped from the leading thigh in front and the trailing one behind as
    they part in a stride (`pos`, the posed joints): led half by each, its middle folded in
    between them and showed the leading thigh's inner side through it."""
    import numpy as np

    right, left = _LEG[1][0], _LEG[-1][0]
    both = (bone[:, 1] == left) & (bone[:, 3] == right) & (bone[:, 2] > 0) & (bone[:, 4] > 0)
    ahead = pos[_LEG[1][1], 1] - pos[_LEG[-1][1], 1]  # the right knee ahead of the left
    part = min(abs(ahead) / 0.05, 1.0)
    if not both.any() or part == 0:
        return bone
    bone = bone.copy()
    w = bone[both][:, [2, 4]]
    total = w.sum(1)
    lead = 1 if ahead > 0 else 0
    f = w[:, lead] / total
    s = np.clip((co[both, 1] - joints[_PELVIS][1]) / 0.06, -1, 1) * part * 4 * f * (1 - f)
    f = np.where(s > 0, f + s * (1 - f), f * (1 + s))
    w[:, lead], w[:, 1 - lead] = f * total, (1 - f) * total
    bone[both, 2], bone[both, 4] = w[:, 0], w[:, 1]
    return bone


def human_figure(rng, walking=True, child=False, pose=None, look=None, company=False):
    """One passer-by in local metres, facing +y: the control cage (_Cage) of a person in
    proportion for their sex, age and build (figure_look), dressed and posed, smoothed at
    render. `pose` is a dict from walk_pose, stand_pose or seated_pose, or None: then a walk
    at a random phase or, standing, a weight shift with the arms relaxed, a phone, a coffee,
    hands in pockets or, with `company`, a gesture. Walking or standing, the lower sole rests
    on the ground at the origin; seated, the pelvis keeps its standing height. Returns the
    posed vertices (N, 3) and the cage."""
    import numpy as np

    look = dict(look or figure_look(rng, child))
    hand = 1 if rng.random() < 0.75 else -1
    look["hand"], look["carry"] = hand, -hand if rng.random() < 0.5 else hand
    if pose is None:
        if walking:
            swing = [rng.uniform(0.75, 1.15)] * 2
            if look.get("bag") == "tote":
                swing[0 if look["carry"] == 1 else 1] *= 0.35
            older = look["age"] == "older"
            pose = walk_pose(
                rng.random(),
                stride=rng.uniform(0.75, 0.9) if older else rng.uniform(0.9, 1.08),
                swing=tuple(swing),
                lean=rng.uniform(6, 10) if older else rng.uniform(2, 6),
                elbow=rng.uniform(10, 24),
            )
            if look["bag"] != "tote" and rng.random() < 0.07:
                look["holding"] = "coffee"
        else:
            arms = rng.choices(
                ("relaxed", "phone", "talk", "coffee", "pockets"),
                (30, 10, 40, 12, 12) if company else (30, 34, 0, 18, 18),
            )[0]
            if arms == "pockets" and not look.get("outer"):
                arms = "relaxed"
            if arms in ("phone", "coffee") and look["bag"] == "tote" and look["carry"] == hand:
                look["carry"] = -hand
            look["pockets"] = arms == "pockets"
            look["holding"] = arms if arms in ("phone", "coffee") else None
            pose = stand_pose(rng, rng.choice((1, -1)), arms, hand, rng.uniform(-12, 12))
    cage, joints = _dressed(rng, look)
    rot, pos = _posed(joints, pose)
    rest = np.concatenate(cage.co)
    bone = _drape_on_the_thighs(np.concatenate(cage.bone), rest, joints, pos)
    co = _skinned(rest, bone, joints, rot, pos)
    if not pose.get("seated"):
        # A creased outline smooths to (previous + 4 x vertex + next) / 6, a little above the
        # cage's lowest corner as a heel lands or lifts: that rests on the ground, the corner
        # no more than 1.5 mm into it.
        rims = [co[loop, 2] for loop in cage.soles]
        smoothed = min(((np.roll(z, 1) + 4 * z + np.roll(z, -1)) / 6).min() for z in rims)
        co[:, 2] -= min(smoothed, min(z.min() for z in rims) + 0.0015)
    return co, cage


def _crowd_object(name, figures, collection, mats):
    """One mesh for a crowd's figures, each (x, y, z of the feet, heading, posed vertices,
    cage): their faces, material slots, colours ("tetragon_colour", per vertex), figure
    numbers ("tetragon_figure") and the soles' creases, smoothed by a Subdivision Surface
    (one level in the viewport, two at render)."""
    import numpy as np

    co, rgba, loops, sizes, slots, creases, ids, frames = [], [], [], [], [], [], [], []
    offset = 0
    for index, (x, y, z, heading, verts, cage) in enumerate(figures):
        turn = heading - math.pi / 2  # local +y onto the heading
        c, s = math.cos(turn), math.sin(turn)
        co.append(
            np.stack(
                [
                    x + verts[:, 0] * c - verts[:, 1] * s,
                    y + verts[:, 0] * s + verts[:, 1] * c,
                    z + verts[:, 2],
                ],
                -1,
            )
        )
        rgba.append(np.concatenate(cage.rgba))
        frames.append(np.concatenate(cage.face))
        for face in cage.faces:
            loops.append((face + offset).ravel())
            sizes.append(np.full(len(face), face.shape[1]))
        slots.append(np.concatenate(cage.slots))
        if cage.creases:
            creases.append(np.concatenate(cage.creases) + offset)
        ids.append(np.full(len(verts), index))
        offset += len(verts)
    co, rgba = np.concatenate(co), np.concatenate(rgba)
    loops, sizes = np.concatenate(loops), np.concatenate(sizes)
    mesh = bpy.data.meshes.new(name)
    mesh.vertices.add(len(co))
    mesh.vertices.foreach_set("co", co.astype(np.float32).ravel())
    mesh.loops.add(len(loops))
    mesh.loops.foreach_set("vertex_index", loops.astype(np.int32))
    mesh.polygons.add(len(sizes))
    mesh.polygons.foreach_set("loop_start", (np.cumsum(sizes) - sizes).astype(np.int32))
    mesh.polygons.foreach_set("loop_total", sizes.astype(np.int32))
    mesh.update(calc_edges=True)
    mesh.polygons.foreach_set("material_index", np.concatenate(slots).astype(np.int32))
    mesh.polygons.foreach_set("use_smooth", np.ones(len(sizes), bool))
    colour = mesh.color_attributes.new("tetragon_colour", "FLOAT_COLOR", "POINT")
    colour.data.foreach_set("color", rgba.astype(np.float32).ravel())
    mesh.attributes.new("tetragon_figure", "INT", "POINT").data.foreach_set(
        "value", np.concatenate(ids).astype(np.int32)
    )
    if creases:
        edges = np.empty(len(mesh.edges) * 2, np.int64)
        mesh.edges.foreach_get("vertices", edges)

        def key(pairs):
            pairs = np.sort(np.asarray(pairs, np.int64).reshape(-1, 2), 1)
            return pairs[:, 0] * len(co) + pairs[:, 1]

        sharp = np.isin(key(edges), key(np.concatenate(creases))).astype(np.float32)
        mesh.attributes.new("crease_edge", "FLOAT", "EDGE").data.foreach_set("value", sharp)
    mesh.uv_layers.new(name="Metre coordinates").data.foreach_set("uv", metre_uvs(mesh).ravel())
    mesh.uv_layers.new(name="Face").data.foreach_set(
        "uv", np.concatenate(frames)[loops].astype(np.float32).ravel()
    )
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    for mat in mats:
        obj.data.materials.append(mat)
    smooth = obj.modifiers.new("Smoothed figures", "SUBSURF")
    smooth.levels, smooth.render_levels = 1, 2
    smooth.use_creases = True
    # Subdivided, not pushed to the limit surface: a tenth of the time for the same look.
    smooth.use_limit_surface = False
    return obj


# The face's features in the head's own frame (the "Face" UV map: across and up from the chin,
# in head heights of about 235 mm; see _dressed): the eyes, each a sclera, an iris and a
# pupil under an upper lid's lash line and crease; the brows' arches; the lips and the line
# between them; the nostrils. Drawn by the skin shader at any distance, not by the cage's
# 18 columns, which smoothing blurred to two beads, a smudge and no mouth.
FACE_FEATURES = {
    "eye": (0.45, 0.06, 0.0185),  # height, half-width and half-height of the opening
    "iris": 0.024,
    "pupil": 0.009,
    "brow": (0.085, 0.011),  # its arch's height over the eye, half its thickness
    "mouth": (0.205, 0.098),  # the line's height and half-width
    "lips": (0.03, 0.04),  # the upper and lower lips' depth at the middle
    "nostril": (0.032, 0.29, 0.009),  # across, up, radius
}


def _face_features(mat, node, colour, brows):
    """The skin's colour, roughness and subsurface weight with the face drawn on it from the
    "Face" UV map (FACE_FEATURES): sclera, iris and pupil, glossy and without subsurface;
    the lash line and the lid's crease above; the brows, darkening the skin by `brows` (the
    colour's alpha); redder lips, the line between them; the nostrils. Returns three
    sockets."""
    import numpy as np

    def m(op, a, b=None, c=None):
        inputs = {0: a}
        if b is not None:
            inputs[1] = b
        if c is not None:
            inputs[2] = c
        return node(mat, "ShaderNodeMath", inputs, operation=op).outputs[0]

    def band(value, lo, hi):  # 0 below lo rising smoothly to 1 above hi
        return node(
            mat,
            "ShaderNodeMapRange",
            {"Value": value, "From Min": lo, "From Max": hi},
            interpolation_type="SMOOTHSTEP",
        ).outputs["Result"]

    def inside(value, edge, soft):  # 1 well below edge, 0 above it
        return m("SUBTRACT", 1.0, band(value, edge - soft, edge))

    def ellipse(ax, u, cx, cu, a, b):  # 1 on the ellipse's outline
        return m(
            "ADD",
            m("POWER", m("DIVIDE", m("SUBTRACT", ax, cx), a), 2.0),
            m("POWER", m("DIVIDE", m("SUBTRACT", u, cu), b), 2.0),
        )

    def mix(fac, a, b, blend="MIX"):
        mixed = node(mat, "ShaderNodeMix", {0: fac}, data_type="RGBA", blend_type=blend)
        for socket, value in ((6, a), (7, b)):
            if hasattr(value, "is_output"):
                mat.node_tree.links.new(value, mixed.inputs[socket])
            else:
                mixed.inputs[socket].default_value = (*value, 1.0)
        return mixed.outputs[2]

    uv = node(mat, "ShaderNodeUVMap", uv_map="Face").outputs["UV"]
    xyz = node(mat, "ShaderNodeSeparateXYZ", {0: uv}).outputs
    ax, u = m("ABSOLUTE", xyz[0]), xyz[1]
    plain = _head_point(np.array(FACE_FEATURES["eye"][0]), np.array(_EYE_DEG))
    xe, (ue, a, b) = float(plain[0]), FACE_FEATURES["eye"]
    soft = 0.004
    # The eye: its opening, an iris and a pupil looking ahead, a little under the upper lid.
    eye = ellipse(ax, u, xe, ue, a, b)
    opening = inside(eye, 1.0, 0.25)
    r = m("SQRT", ellipse(ax, u, xe, ue - 0.004, 1.0, 1.0))
    iris = inside(r, FACE_FEATURES["iris"], soft)
    pupil = inside(r, FACE_FEATURES["pupil"], soft * 0.6)
    eyeball = mix(iris, (0.25, 0.225, 0.21), (0.045, 0.03, 0.022))
    eyeball = mix(pupil, eyeball, (0.008, 0.007, 0.007))
    # The lash line along the upper lid, the lid's crease above and the socket's shade.
    above = band(u, ue - 0.006, ue + 0.004)
    lashes = m("MULTIPLY", m("SUBTRACT", band(eye, 0.75, 0.95), band(eye, 1.35, 1.9)), above)
    crease = ellipse(ax, u, xe, ue + 0.012, a * 1.2, b * 2.6)
    socket = m("MULTIPLY", inside(crease, 1.0, 0.45), m("SUBTRACT", 1.0, opening))
    # The brow: an arch over the eye, thickest at its inner end.
    rise, half = FACE_FEATURES["brow"]
    reach = m("SUBTRACT", ax, xe + 0.012)
    arch = m("SUBTRACT", ue + rise, m("MULTIPLY", m("POWER", reach, 2.0), 3.0))
    thick = m("SUBTRACT", half, m("MULTIPLY", reach, 0.06))
    across = m("MULTIPLY", band(ax, xe - 0.075, xe - 0.055), inside(ax, xe + 0.085, 0.025))
    brow = m(
        "MULTIPLY",
        inside(m("DIVIDE", m("ABSOLUTE", m("SUBTRACT", u, arch)), thick), 1.0, 0.5),
        across,
    )
    # The lips and the line between them, its corners a touch lower.
    um, w = FACE_FEATURES["mouth"]
    upper, lower = FACE_FEATURES["lips"]
    line = m("SUBTRACT", um, m("MULTIPLY", m("POWER", m("DIVIDE", ax, w), 2.0), 0.008))
    to_line = m("SUBTRACT", u, line)
    depth = m("ADD", m("MULTIPLY", band(to_line, -0.001, 0.001), upper - lower), lower)
    lips = inside(
        m("ADD", m("POWER", m("DIVIDE", ax, w), 2.0),
          m("POWER", m("DIVIDE", to_line, depth), 2.0)), 1.0, 0.35)  # fmt: skip
    mouth = m("MULTIPLY", inside(m("ABSOLUTE", to_line), 0.006, 0.004), inside(ax, w, 0.02))
    nx, nu, nr = FACE_FEATURES["nostril"]
    nostril = inside(m("SQRT", ellipse(ax, u, nx, nu, 1.0, 0.6)), nr, 0.006)
    # Laid on the skin's colour: lips, then shades, then the eyes over all.
    skin = mix(lips, colour, mix(1.0, colour, (0.86, 0.58, 0.56), "MULTIPLY"))
    for fac, shade in ((socket, 0.86), (nostril, 0.6), (mouth, 0.42)):
        skin = mix(fac, skin, mix(1.0, skin, (shade,) * 3, "MULTIPLY"))
    skin = mix(m("MULTIPLY", brow, brows), skin, mix(1.0, skin, (0.2, 0.16, 0.14), "MULTIPLY"))
    skin = mix(lashes, skin, (0.02, 0.016, 0.014))
    skin = mix(opening, skin, eyeball)
    roughness = m(
        "SUBTRACT", 0.44, m("ADD", m("MULTIPLY", opening, 0.3), m("MULTIPLY", lips, 0.06))
    )
    return skin, roughness, m("SUBTRACT", 1.0, opening)


def _figure_materials():
    """The figures' own materials in slot order from SLOT_BODY, each coloured by its
    vertices' "tetragon_colour": skin (subsurface scattering, a fine mottle and pores), hair
    (an anisotropic sheen along the strands, which run down), cloth (a soft sheen, folds,
    a fine weave and, where the colour's alpha says so, a knit's ribs), denim (a twill's slub
    and folds), a technical shell (a soft gloss), leather, rubber and gloss."""

    def shader(name, roughness, specular=0.5):
        mat = material(name, (0.5, 0.5, 0.5), roughness)
        nodes = mat.node_tree.nodes
        bsdf = nodes.get("Principled BSDF")
        bsdf.inputs["Specular IOR Level"].default_value = specular
        attribute = nodes.new("ShaderNodeAttribute")
        attribute.attribute_name = "tetragon_colour"
        position = nodes.new("ShaderNodeNewGeometry").outputs["Position"]
        return mat, bsdf, attribute, position

    def node(mat, kind, inputs=None, **values):
        """A node in `mat` with its inputs (name or index -> socket or value) and settings."""
        new = mat.node_tree.nodes.new(kind)
        for key, value in values.items():
            setattr(new, key, value)
        for key, value in (inputs or {}).items():
            if hasattr(value, "is_output"):
                mat.node_tree.links.new(value, new.inputs[key])
            else:
                new.inputs[key].default_value = value
        return new

    def noise(mat, position, scale, detail=2.0, stretch=None):
        if stretch:
            position = node(
                mat, "ShaderNodeMapping", {"Vector": position, "Scale": stretch}
            ).outputs["Vector"]
        return node(
            mat, "ShaderNodeTexNoise", {"Vector": position, "Scale": scale, "Detail": detail}
        ).outputs["Fac"]

    def scaled(mat, colour, fac, low, high):
        span = node(
            mat,
            "ShaderNodeMapRange",
            {"Value": fac, "From Min": 0.3, "From Max": 0.7, "To Min": low, "To Max": high},
            clamp=False,
        )
        return node(
            mat,
            "ShaderNodeVectorMath",
            {0: colour, "Scale": span.outputs["Result"]},
            operation="SCALE",
        ).outputs["Vector"]

    def bump(mat, height, strength, distance, normal=None):
        inputs = {"Strength": strength, "Distance": distance, "Height": height}
        if normal is not None:
            inputs["Normal"] = normal
        return node(mat, "ShaderNodeBump", inputs).outputs["Normal"]

    mats = []
    # Skin: subsurface scattering with a fine mottle and pores.
    mat, bsdf, attr, pos = shader("Illustrative passer-by skin", 0.44, 0.45)
    links = mat.node_tree.links
    toned = scaled(mat, attr.outputs["Color"], noise(mat, pos, 45, 3), 0.92, 1.06)
    colour, roughness, glossy = _face_features(mat, node, toned, attr.outputs["Alpha"])
    links.new(colour, bsdf.inputs["Base Color"])
    links.new(roughness, bsdf.inputs["Roughness"])
    links.new(glossy, bsdf.inputs["Subsurface Weight"])
    bsdf.subsurface_method = "RANDOM_WALK_SKIN"
    bsdf.inputs["Subsurface Radius"].default_value = (1.0, 0.4, 0.22)
    bsdf.inputs["Subsurface Scale"].default_value = 0.0045
    bsdf.inputs["IOR"].default_value = 1.4
    links.new(bump(mat, noise(mat, pos, 380, 3), 0.2, 0.0003), bsdf.inputs["Normal"])
    mats.append(mat)
    # Hair: strands running down, an anisotropic sheen along them.
    mat, bsdf, attr, pos = shader("Illustrative passer-by hair", 0.36, 0.55)
    links = mat.node_tree.links
    strands = noise(mat, pos, 260, 4, stretch=(1, 1, 0.08))
    clumps = noise(mat, pos, 40, 2, stretch=(1, 1, 0.15))
    tone = scaled(mat, attr.outputs["Color"], strands, 0.55, 1.4)
    links.new(scaled(mat, tone, clumps, 0.75, 1.2), bsdf.inputs["Base Color"])
    bsdf.inputs["Anisotropic"].default_value = 0.75
    links.new(
        node(mat, "ShaderNodeCombineXYZ", {"Z": 1.0}).outputs["Vector"], bsdf.inputs["Tangent"]
    )
    bsdf.inputs["Sheen Weight"].default_value = 0.3
    bsdf.inputs["Sheen Roughness"].default_value = 0.4
    locks = bump(mat, clumps, 0.6, 0.006)
    links.new(bump(mat, strands, 0.5, 0.002, locks), bsdf.inputs["Normal"])
    mats.append(mat)
    # Cloth: sheen, horizontal folds, a fine weave, and a knit's ribs by the colour's alpha.
    mat, bsdf, attr, pos = shader("Illustrative passer-by cloth", 0.86, 0.3)
    links = mat.node_tree.links
    weave = noise(mat, pos, 420, 1)
    links.new(scaled(mat, attr.outputs["Color"], weave, 0.93, 1.07), bsdf.inputs["Base Color"])
    knit = attr.outputs["Alpha"]
    sheen = node(mat, "ShaderNodeMath", {0: knit, 1: 0.25, 2: 0.18}, operation="MULTIPLY_ADD")
    links.new(sheen.outputs[0], bsdf.inputs["Sheen Weight"])
    bsdf.inputs["Sheen Roughness"].default_value = 0.6
    ribs = node(mat, "ShaderNodeMath", {0: knit, 1: 0.45}, operation="MULTIPLY").outputs[0]
    folds = bump(mat, noise(mat, pos, 7, 3, stretch=(1, 1, 2.6)), 0.8, 0.012)
    fine = bump(mat, weave, 0.12, 0.0004, folds)
    links.new(
        bump(mat, noise(mat, pos, 520, 1, stretch=(1, 1, 0.15)), ribs, 0.001, fine),
        bsdf.inputs["Normal"],
    )
    mats.append(mat)
    # Denim: a lighter weft showing through as slub along the warp, and folds.
    mat, bsdf, attr, pos = shader("Illustrative passer-by denim", 0.8, 0.3)
    links = mat.node_tree.links
    slub = noise(mat, pos, 300, 2, stretch=(1, 1, 0.12))
    links.new(scaled(mat, attr.outputs["Color"], slub, 0.75, 1.4), bsdf.inputs["Base Color"])
    bsdf.inputs["Sheen Weight"].default_value = 0.12
    bsdf.inputs["Sheen Roughness"].default_value = 0.6
    folds = bump(mat, noise(mat, pos, 8, 3, stretch=(1, 1, 3.0)), 0.85, 0.012)
    links.new(bump(mat, slub, 0.15, 0.0004, folds), bsdf.inputs["Normal"])
    mats.append(mat)
    # A technical shell: a soft gloss over broad folds.
    mat, bsdf, attr, pos = shader("Illustrative passer-by shell", 0.34, 0.55)
    links = mat.node_tree.links
    links.new(attr.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Sheen Weight"].default_value = 0.1
    links.new(
        bump(mat, noise(mat, pos, 7, 2, stretch=(1, 1, 1.6)), 0.5, 0.008), bsdf.inputs["Normal"]
    )
    mats.append(mat)
    # Leather: a waxy gloss and fine creases.
    mat, bsdf, attr, pos = shader("Illustrative passer-by leather", 0.4, 0.5)
    links = mat.node_tree.links
    grain = noise(mat, pos, 55, 3)
    links.new(scaled(mat, attr.outputs["Color"], grain, 0.88, 1.12), bsdf.inputs["Base Color"])
    bsdf.inputs["Coat Weight"].default_value = 0.25
    bsdf.inputs["Coat Roughness"].default_value = 0.3
    links.new(bump(mat, grain, 0.2, 0.0008), bsdf.inputs["Normal"])
    mats.append(mat)
    for name, roughness, specular, coat in (("rubber", 0.55, 0.4, 0.0), ("gloss", 0.08, 0.6, 1.0)):
        mat, bsdf, attr, pos = shader(f"Illustrative passer-by {name}", roughness, specular)
        mat.node_tree.links.new(attr.outputs["Color"], bsdf.inputs["Base Color"])
        bsdf.inputs["Coat Weight"].default_value = coat
        mats.append(mat)
    return mats


def _open_floor(scene, depsgraph, x, y, ground, blockers):
    """The height of open, level ground at (x, y), or None. Rays down from 3 m above the
    street, at the figure's centre and 0.45 m round it, must all land on level surfaces within
    4 cm of each other and within 1.2 m of the street's level: not a bench, a table, a step's
    edge, a kerb, a bollard, a tree or a low roof. And no part of the building may stand above
    it (an eave, an arcade, a floor inside it)."""
    heights = []
    for dx, dy in ((0, 0), (0.45, 0), (-0.45, 0), (0, 0.45), (0, -0.45)):
        origin = Vector((x + dx, y + dy, ground + 3.0))
        hit, point, normal, _i, _obj, _m = scene.ray_cast(
            depsgraph, origin, Vector((0, 0, -1)), distance=6.0
        )
        if not hit or normal.z < 0.95:
            return None
        heights.append(point.z)
    if max(heights) - min(heights) > 0.04 or not ground - 1.0 <= heights[0] <= ground + 1.2:
        return None
    hit, _p, _n, _i, obj, _m = scene.ray_cast(
        depsgraph, Vector((x, y, heights[0] + 0.05)), Vector((0, 0, 1)), distance=80.0
    )
    if hit and obj is not None and obj.name in blockers:
        return None
    return heights[0]


def build_crowds(layout, ground, collection, seed, blockers=(), camera=None):
    """Illustrative passers-by (rendering.Crowd): for each crowd, about per_100_m2 figures per
    100 m2 of its polygon (at most 400; the fractions carried from crowd to crowd), at least
    0.8 m apart, each on open, level ground (see
    _open_floor), walking or standing, one mesh per crowd: each a human_figure, a companion now
    and then a child. `blockers` names the building's objects. None stands within the crowd's
    `clear_of_camera_m` (20 m unless given) of `camera` (x, y, z): nearer, a procedural figure
    fills enough of the frame to show its simplified face and hands. Returns the number placed."""
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    scene = bpy.context.scene
    blockers = set(blockers)
    mats = _crowd_materials()
    taken, total = [], 0
    owed, given = 0.0, 0  # the figures asked for so far, and the whole ones handed out
    for index, crowd in enumerate(layout):
        rng = random.Random(seed * 97 + crowd.get("seed", 0) * 131 + index * 7 + 11)
        poly = crowd["points_m"]
        edges = list(zip(poly, poly[1:] + poly[:1], strict=True))
        area = abs(sum(ax * by - bx * ay for (ax, ay), (bx, by) in edges)) / 2
        # Rounded over the crowds so far, not crowd by crowd: many small crowds (street_life's
        # pavement stretches, under one figure each) then add up to the density asked for.
        owed += area * crowd.get("per_100_m2", 1.0) / 100
        want = min(400, round(owed) - given)
        given += want
        xs, ys = [p[0] for p in poly], [p[1] for p in poly]
        spots, tries = [], 0

        clear = crowd.get("clear_of_camera_m", 20.0)

        def free(x, y, gap, edges=edges, clear=clear):
            inside = False
            for (ax, ay), (bx, by) in edges:
                if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
                    inside = not inside
            if not inside or any((x - a) ** 2 + (y - b) ** 2 < gap**2 for a, b in taken):
                return None
            if camera is not None and (x - camera[0]) ** 2 + (y - camera[1]) ** 2 < clear**2:
                return None
            return _open_floor(scene, depsgraph, x, y, ground, blockers)

        while len(spots) < want and tries < want * 40:
            tries += 1
            x, y = rng.uniform(min(xs), max(xs)), rng.uniform(min(ys), max(ys))
            z = free(x, y, 0.8)
            if z is None:
                continue
            walking = rng.random() >= crowd.get("standing_share", 0.25)
            if crowd.get("heading_deg") is not None:
                way = math.pi if rng.random() < 0.5 else 0.0
                heading = math.radians(crowd["heading_deg"]) + way + rng.uniform(-0.12, 0.12)
            else:
                heading = rng.uniform(0, 2 * math.pi)
            spots.append((x, y, z, heading, walking, None))
            taken.append((x, y))
            lead = len(spots) - 1
            # People come in twos and threes: walkers side by side, those standing face to face.
            company = rng.choices((0, 1, 2), (0.55, 0.33, 0.12))[0]
            for n in range(1, company + 1):
                if len(spots) >= want:
                    break
                if walking:
                    side = 0.68 * n * (1 if n == 1 else -0.5 * n)
                    ox, oy = -math.sin(heading) * side, math.cos(heading) * side
                    their = heading + rng.uniform(-0.05, 0.05)
                else:
                    turn_to = heading + math.pi * (n == 1) + (2.1 if n == 2 else 0.0)
                    ox, oy = math.cos(heading) * 0.9, math.sin(heading) * 0.9
                    if n == 2:
                        ox, oy = math.cos(heading + 1.1) * 0.85, math.sin(heading + 1.1) * 0.85
                    their = turn_to
                cz = free(x + ox, y + oy, 0.55)
                if cz is not None:
                    spots.append((x + ox, y + oy, cz, their, walking, lead))
                    taken.append((x + ox, y + oy))
        if not spots:
            continue
        # Some walk with a child; those standing in company talk.
        led = {spot[5] for spot in spots if spot[5] is not None}
        bodies, figures = [], []
        for n, (x, y, z, heading, walking, leader) in enumerate(spots):
            child = leader is not None and rng.random() < (0.2 if walking else 0.08)
            verts, cage = human_figure(rng, walking, child, company=leader is not None or n in led)
            bodies.append((x, y, z, heading, verts, cage))
            figures += [x, y, z, float(verts[:, 2].max())]
        obj = _crowd_object(f"Illustrative passers-by {index + 1}", bodies, collection, mats)
        obj["TetragonPeople"] = len(spots)
        obj["TetragonFigures"] = figures  # x, y, z of the feet and the height, per figure
        total += len(spots)
    return total


def _crowd_materials():
    """The passers-by's materials in slot order: skin, hair, clothes and shoes as riders wear
    them (see SLOT_*), then the figures' own (see _figure_materials)."""
    return (
        [material(f"Illustrative passer-by skin {i}", c, 0.5) for i, c in enumerate(CROWD_SKIN)]
        + [material(f"Illustrative passer-by hair {i}", c, 0.55) for i, c in enumerate(CROWD_HAIR)]
        + [
            material(f"Illustrative passer-by clothes {i}", c, 0.86)
            for i, c in enumerate(CROWD_CLOTHES)
        ]
        + [
            material("Illustrative passer-by shoes", (0.02, 0.02, 0.022), 0.45),
            material("Illustrative passer-by trainers", (0.62, 0.62, 0.6), 0.6),
        ]
        + _figure_materials()
    )


# Traffic. Car paints in linear RGB as Copenhagen's streets show them, mostly black, white,
# silver, grey and dark blue, each with its metallic share: the flake under the clear coat.
CAR_PAINTS = [
    (0.010, 0.010, 0.011),  # black
    (0.68, 0.68, 0.66),  # white
    (0.42, 0.43, 0.44),  # silver
    (0.075, 0.08, 0.085),  # graphite
    (0.010, 0.018, 0.050),  # dark blue
    (0.16, 0.165, 0.17),  # grey
    (0.55, 0.54, 0.50),  # pearl white
    (0.20, 0.012, 0.012),  # red
    (0.14, 0.13, 0.11),  # champagne
    (0.02, 0.045, 0.035),  # dark green
]
CAR_PAINT_METAL = (0.0, 0.0, 0.9, 0.75, 0.6, 0.0, 0.3, 0.25, 0.7, 0.5)
CAR_PAINT_SHARE = (15, 12, 10, 9, 7, 5, 3, 2, 2, 2)
BIKE_FRAMES = [
    (0.022, 0.024, 0.026),  # black
    (0.028, 0.082, 0.048),  # forest green
    (0.025, 0.048, 0.095),  # navy
    (0.58, 0.54, 0.45),  # cream
    (0.16, 0.032, 0.042),  # burgundy
    (0.20, 0.36, 0.40),  # mint
    (0.50, 0.50, 0.48),  # white
]
BIKE_FRAME_SHARE = (10, 3, 3, 2, 2, 1, 2)
# Slots after the crowd's (riders', then the figures' own): paints, glass, tyre, rim, head-
# and tail-lights, frames, saddle, then the trim the cars, vans, buses and bikes share.
SLOT_PAINT = SLOT_GLOSS + 1
SLOT_GLASS = SLOT_PAINT + len(CAR_PAINTS)
SLOT_TYRE, SLOT_RIM, SLOT_HEAD, SLOT_TAIL = (
    SLOT_GLASS + 1,
    SLOT_GLASS + 2,
    SLOT_GLASS + 3,
    SLOT_GLASS + 4,
)
SLOT_FRAME = SLOT_GLASS + 5
SLOT_SADDLE = SLOT_FRAME + len(BIKE_FRAMES)
(
    SLOT_TRIM,  # gloss black: window surrounds, pillars, grilles
    SLOT_PLASTIC,  # grained black: bumpers' lower edges, arches, wheel wells
    SLOT_CHROME,
    SLOT_PLATE,
    SLOT_PLATE_BORDER,
    SLOT_CABIN,  # seats, dashboard, steering wheel
    SLOT_DISC,
    SLOT_RIM_DARK,
    SLOT_PRIVACY,  # the rear windows' darker glass
    SLOT_BUS,
    SLOT_WICKER,
    SLOT_TIMBER,
    SLOT_AMBER,
    SLOT_DRL,  # daytime running lights, lit by day as Danish law has it
) = range(SLOT_SADDLE + 1, SLOT_SADDLE + 15)
PAINT = -1  # in a vehicle's template: the vehicle's own paint
VEHICLE_BODIES = ("hatch", "saloon", "estate", "crossover", "van", "bus")


def _car_shell(mat):
    """A body panel's inside, seen through the windows, is the cabin's dark lining."""
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    lining = nodes.new("ShaderNodeBsdfDiffuse")
    lining.inputs["Color"].default_value = (0.018, 0.018, 0.02, 1)
    facing = nodes.new("ShaderNodeNewGeometry")
    mix = nodes.new("ShaderNodeMixShader")
    links.new(facing.outputs["Backfacing"], mix.inputs[0])
    links.new(nodes.get("Principled BSDF").outputs[0], mix.inputs[1])
    links.new(lining.outputs[0], mix.inputs[2])
    links.new(mix.outputs[0], nodes.get("Material Output").inputs["Surface"])
    return mat


def _car_paint(name, color, metal):
    """Paint under a clear coat; a metallic paint's flake sparkles where the sun catches it."""
    mat = material(name, color, 0.42 if metal else 0.3, metal)
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    bsdf.inputs["Coat Weight"].default_value = 1.0
    bsdf.inputs["Coat Roughness"].default_value = 0.035
    if metal:
        coord = nodes.new("ShaderNodeTexCoord")
        flake = nodes.new("ShaderNodeTexNoise")
        flake.inputs["Scale"].default_value = 2600.0
        flake.inputs["Detail"].default_value = 0.0
        links.new(coord.outputs["Object"], flake.inputs["Vector"])
        bump = nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.4 * metal
        bump.inputs["Distance"].default_value = 0.0003
        links.new(flake.outputs[0], bump.inputs["Height"])
        links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return _car_shell(mat)


def _car_glass(name, tint):
    """Thin tinted glass: the sky's reflection at a glancing angle, the cabin face on."""
    mat = material(name, tint, 0.0)
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    nodes.remove(nodes.get("Principled BSDF"))
    fresnel = nodes.new("ShaderNodeLayerWeight")
    fresnel.inputs["Blend"].default_value = 0.14
    clear = nodes.new("ShaderNodeBsdfTransparent")
    clear.inputs["Color"].default_value = (*tint, 1)
    gloss = nodes.new("ShaderNodeBsdfGlossy")
    gloss.inputs["Roughness"].default_value = 0.0
    mix = nodes.new("ShaderNodeMixShader")
    links.new(fresnel.outputs["Fresnel"], mix.inputs[0])
    links.new(clear.outputs[0], mix.inputs[1])
    links.new(gloss.outputs[0], mix.inputs[2])
    links.new(mix.outputs[0], nodes.get("Material Output").inputs["Surface"])
    return mat


def _bus_paint():
    """A city bus's yellow livery under a thinner coat, so it stays yellow in the sun."""
    mat = _car_paint("Illustrative bus paint", (0.9, 0.42, 0.0), 0.0)
    mat.node_tree.nodes.get("Principled BSDF").inputs["Coat Weight"].default_value = 0.35
    return mat


def _traffic_materials(lights_on=0.0):
    """Cars', vans', buses' and bikes' materials in slot order after the crowd's (see SLOT_*).
    At dusk (lights_on > 0) the head-lights glow warm white, the tail-lights red and a bus's
    destination sign amber."""
    mats = [
        _car_paint(f"Illustrative car paint {i}", c, CAR_PAINT_METAL[i])
        for i, c in enumerate(CAR_PAINTS)
    ]
    mats.append(_car_glass("Illustrative car glass", (0.34, 0.38, 0.37)))
    mats.append(material("Illustrative car tyre", (0.022, 0.022, 0.024), 0.78))
    mats.append(material("Illustrative car rim", (0.62, 0.63, 0.64), 0.2, 1.0))
    head = material("Illustrative car head-light", (0.16, 0.165, 0.17), 0.04, 1.0)
    tail = material("Illustrative car tail-light", (0.30, 0.006, 0.008), 0.08)
    amber = material("Illustrative vehicle sign", (0.03, 0.025, 0.02), 0.2)
    for lamp, glow, strength in (
        (head, (1.0, 0.92, 0.8), 25.0),
        (tail, (1.0, 0.04, 0.02), 10.0),
        (amber, (1.0, 0.45, 0.05), 4.0),
    ):
        bsdf = lamp.node_tree.nodes.get("Principled BSDF")
        bsdf.inputs["Coat Weight"].default_value = 1.0
        if lights_on > 0:
            bsdf.inputs["Emission Color"].default_value = (*glow, 1)
            bsdf.inputs["Emission Strength"].default_value = strength
    mats += [head, tail]
    running = material("Illustrative car running light", (0.8, 0.8, 0.78), 0.1)
    glow = running.node_tree.nodes.get("Principled BSDF")
    glow.inputs["Emission Color"].default_value = (1.0, 0.97, 0.92, 1)
    glow.inputs["Emission Strength"].default_value = 30.0 if lights_on > 0 else 4.0
    for i, c in enumerate(BIKE_FRAMES):
        frame = material(f"Illustrative bike frame {i}", c, 0.28, 0.35)
        frame.node_tree.nodes.get("Principled BSDF").inputs["Coat Weight"].default_value = 0.6
        mats.append(frame)
    mats.append(material("Illustrative bike saddle", (0.03, 0.022, 0.018), 0.5))
    trim = material("Illustrative car trim", (0.006, 0.006, 0.007), 0.1)
    trim.node_tree.nodes.get("Principled BSDF").inputs["Coat Weight"].default_value = 0.6
    mats += [
        _car_shell(trim),
        _car_shell(material("Illustrative car plastic", (0.014, 0.014, 0.015), 0.62)),
        material("Illustrative car chrome", (0.85, 0.86, 0.87), 0.06, 1.0),
        material("Illustrative number plate", (0.78, 0.78, 0.75), 0.35),
        material("Illustrative number plate border", (0.42, 0.01, 0.012), 0.4),
        material("Illustrative car cabin", (0.028, 0.028, 0.03), 0.75),
        material("Illustrative brake disc", (0.3, 0.3, 0.3), 0.38, 0.9),
        material("Illustrative dark rim", (0.05, 0.052, 0.055), 0.28, 0.7),
        _car_glass("Illustrative car privacy glass", (0.1, 0.11, 0.11)),
        _bus_paint(),
        material("Illustrative bike basket", (0.20, 0.12, 0.05), 0.8),
        material("Illustrative cargo bike box", (0.26, 0.15, 0.07), 0.55),
        amber,
        running,
    ]
    return mats


def _quads(rows, cols, closed_cols=False, closed_rows=False):
    """The quads of a rows x cols grid of vertices, row by row: (rows - 1) x (cols - 1) of them,
    or one more each way where the grid closes on itself."""
    import numpy as np

    r = np.arange(rows if closed_rows else rows - 1)[:, None]
    c = np.arange(cols if closed_cols else cols - 1)[None, :]
    r1, c1 = (r + 1) % rows, (c + 1) % cols
    return np.stack(
        np.broadcast_arrays(r * cols + c, r * cols + c1, r1 * cols + c1, r1 * cols + c), -1
    ).reshape(-1, 4)


def _revolve(profile, seg, closed=False, phase=0.0):
    """A profile of (radius, x) points turned round the x axis. Walking the profile, the
    surface faces to its left in (x, radius): out of a tread walked toward +x."""
    import numpy as np

    p = np.asarray(profile, dtype=float)
    t = phase + 2 * np.pi * np.arange(seg) / seg
    verts = np.stack(
        np.broadcast_arrays(p[:, 1:2], p[:, 0:1] * np.cos(t), p[:, 0:1] * np.sin(t)), -1
    ).reshape(-1, 3)
    return verts, _quads(len(p), seg, closed_cols=True, closed_rows=closed)


def _obox(c, ax, ay, az):
    """A box centred on c with half-axes ax, ay, az (a right-handed set)."""
    import numpy as np

    c, ax, ay, az = (np.asarray(v, dtype=float) for v in (c, ax, ay, az))
    verts = [c + x * ax + y * ay + z * az for z in (-1, 1) for y in (-1, 1) for x in (-1, 1)]
    faces = ((0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5))
    return np.array(verts), np.array(faces)


def _vtube(a, b, r0, r1, seg=8, depth=1.0, caps=True):
    """A tapered tube from a to b, elliptical (its depth `depth` times its width), capped."""
    import numpy as np

    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    d = b - a
    d /= max(np.linalg.norm(d), 1e-9)
    across = np.array([1.0, 0, 0]) if abs(d[0]) < 0.95 else np.array([0, 1.0, 0])
    u = across - d * across.dot(d)
    u /= np.linalg.norm(u)
    v = np.cross(d, u)
    t = 2 * np.pi * np.arange(seg) / seg
    ring = np.cos(t)[:, None] * u + depth * np.sin(t)[:, None] * v
    verts = np.concatenate([a + r0 * ring, b + r1 * ring])
    i = np.arange(seg)
    faces = [tuple(f) for f in np.stack([i, (i + 1) % seg, seg + (i + 1) % seg, seg + i], 1)]
    if caps:
        faces += [tuple(reversed(range(seg))), tuple(range(seg, 2 * seg))]
    return verts, faces


def _vpath(points, r, seg=8, depth=1.0):
    """A tube along a polyline, its joints mitred, its ends capped."""
    import numpy as np

    pts = np.asarray(points, dtype=float)
    n = len(pts)
    tangents = np.gradient(pts, axis=0)
    tangents /= np.linalg.norm(tangents, axis=1)[:, None]
    radii = np.broadcast_to(np.asarray(r, dtype=float), (n,))
    ref = np.array([1.0, 0, 0]) if abs(tangents[0][0]) < 0.9 else np.array([0, 0, 1.0])
    t = 2 * np.pi * np.arange(seg) / seg
    verts = []
    for p, d, rad in zip(pts, tangents, radii, strict=True):
        u = ref - d * ref.dot(d)
        u /= np.linalg.norm(u)
        v = np.cross(d, u)
        ref = u
        verts.append(p + rad * (np.cos(t)[:, None] * u + depth * np.sin(t)[:, None] * v))
    faces = [tuple(f) for f in _quads(n, seg, closed_cols=True)]
    faces += [tuple(reversed(range(seg))), tuple(range((n - 1) * seg, n * seg))]
    return np.concatenate(verts), faces


def _vblob(c, rx, ry, rz, seg=10, rings=7):
    """An ellipsoid centred on c."""
    import numpy as np

    phi = np.pi * np.arange(1, rings) / rings
    t = 2 * np.pi * np.arange(seg) / seg
    ring = np.stack(
        np.broadcast_arrays(
            rx * np.sin(phi)[:, None] * np.cos(t),
            ry * np.sin(phi)[:, None] * np.sin(t),
            rz * np.cos(phi)[:, None],
        ),
        -1,
    ).reshape(-1, 3)
    verts = np.concatenate([[[0, 0, rz]], ring, [[0, 0, -rz]]]) + np.asarray(c, dtype=float)
    last = len(verts) - 1

    def at(j, i):
        return 1 + (j - 1) * seg + i % seg

    faces = [(0, at(1, i), at(1, i + 1)) for i in range(seg)]
    faces += [
        (at(j, i), at(j + 1, i), at(j + 1, i + 1), at(j, i + 1))
        for j in range(1, rings - 1)
        for i in range(seg)
    ]
    faces += [(last, at(rings - 1, i + 1), at(rings - 1, i)) for i in range(seg)]
    return verts, faces


class _Shape:
    """A vehicle's mesh in local metres, facing +y, its wheels on the ground: vertices, faces,
    each face's material slot (PAINT: the vehicle's own) and the creases its subdivision
    surface keeps, per vertex (a part creased all over) and per edge (a body's panel lines)."""

    def __init__(self):
        self.verts, self.loops, self.sizes, self.slots, self.soft = [], [], [], [], []
        self.edges = []
        self.count = 0

    def add(self, verts, faces, slot, crease=0.0, flip=False):
        import numpy as np

        verts = np.asarray(verts, dtype=float).reshape(-1, 3)
        if isinstance(faces, np.ndarray):
            faces = faces[:, ::-1] if flip else faces
            loops, sizes = faces.ravel(), np.full(len(faces), faces.shape[1])
        else:
            faces = [tuple(f)[::-1] for f in faces] if flip else faces
            loops = np.fromiter((i for f in faces for i in f), dtype=np.int64)
            sizes = np.fromiter((len(f) for f in faces), dtype=np.int64)
        base = self.count
        self.verts.append(verts)
        self.loops.append(loops.astype(np.int64) + base)
        self.sizes.append(sizes.astype(np.int64))
        self.slots.append(np.broadcast_to(np.asarray(slot, dtype=np.int64), sizes.shape).copy())
        self.soft.append(np.full(len(verts), float(crease)))
        self.count += len(verts)
        return base

    def mirrored(self, verts, faces, slot, crease=0.0):
        """Add a part on the right (+x) and its mirror image on the left."""
        import numpy as np

        verts = np.asarray(verts, dtype=float).reshape(-1, 3)
        self.add(verts, faces, slot, crease)
        self.add(verts * (-1, 1, 1), faces, slot, crease, flip=True)

    def crease(self, a, b, weight):
        import numpy as np

        a = np.asarray(a, dtype=np.int64).ravel()
        b = np.asarray(b, dtype=np.int64).ravel()
        self.edges.append((a, b, np.broadcast_to(np.asarray(weight, dtype=float), a.shape)))

    def done(self, **info):
        import numpy as np

        edges = self.edges or [(np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros(0))]
        out = {
            "verts": np.concatenate(self.verts),
            "loops": np.concatenate(self.loops),
            "sizes": np.concatenate(self.sizes),
            "slots": np.concatenate(self.slots),
            "soft": np.concatenate(self.soft),
            "ea": np.concatenate([e[0] for e in edges]),
            "eb": np.concatenate([e[1] for e in edges]),
            "ew": np.concatenate([e[2] for e in edges]),
        }
        out.update(info)
        return out


def _profile(points, ys):
    """A side profile through (y, z) points, sampled at stations ys."""
    import numpy as np

    pts = sorted(points)
    return np.interp(ys, [p[0] for p in pts], [p[1] for p in pts])


def _bonnet(f, bonnet, nose, belt):
    """A bonnet's centre line from its leading edge back to the windscreen, rounded over the
    front."""
    import numpy as np

    t = np.array([0.0, 0.25, 0.55, 1.0])
    ys = f - 0.07 - (bonnet - 0.07) * t
    return list(zip(ys, nose + (belt + 0.01 - nose) * (1 - (1 - t) ** 1.3), strict=True))


def _body_spec(kind, rng):
    """One model of a car body type, in local metres facing +y: its proportions (length,
    wheelbase, overhangs, wheels, belt and roof heights, the windscreen's rake), its side
    profiles and where its glass, pillars, lamps and doors fall."""
    u = rng.uniform
    if kind == "hatch":
        L, W, H = u(3.98, 4.35), u(1.75, 1.81), u(1.43, 1.48)
        fo, ro, R, rim = u(0.8, 0.88), u(0.64, 0.72), 0.325, rng.choice((0.203, 0.216))
        zb, belt, nose, bonnet, rake = 0.16, u(0.94, 0.98), u(0.77, 0.81), u(1.05, 1.16), u(26, 29)
    elif kind == "saloon":
        L, W, H = u(4.62, 4.88), u(1.79, 1.85), u(1.42, 1.47)
        fo, ro, R, rim = u(0.86, 0.93), u(0.98, 1.06), 0.33, rng.choice((0.216, 0.229))
        zb, belt, nose, bonnet, rake = 0.15, u(0.93, 0.97), u(0.74, 0.78), u(1.24, 1.34), u(24, 27)
    elif kind == "estate":
        L, W, H = u(4.58, 4.85), u(1.79, 1.85), u(1.46, 1.5)
        fo, ro, R, rim = u(0.86, 0.93), u(1.0, 1.08), 0.33, rng.choice((0.203, 0.216, 0.229))
        zb, belt, nose, bonnet, rake = 0.15, u(0.94, 0.98), u(0.75, 0.79), u(1.2, 1.3), u(25, 28)
    else:  # a compact SUV or crossover
        L, W, H = u(4.3, 4.55), u(1.82, 1.87), u(1.56, 1.59)
        fo, ro, R, rim = u(0.86, 0.92), u(0.8, 0.88), 0.355, rng.choice((0.216, 0.229))
        zb, belt, nose, bonnet, rake = 0.21, u(1.04, 1.08), u(0.9, 0.94), u(1.12, 1.24), u(29, 32)
    f, r = L / 2, -L / 2
    fa, ra = f - fo, r + ro
    arch = R + (0.05 if kind == "crossover" else 0.036)
    wedge = 0.05
    tail_belt = belt + wedge
    yc = f - bonnet
    yrf = yc - (H - 0.012 - belt - 0.01) / math.tan(math.radians(rake))
    top = [(f, nose - 0.025), *_bonnet(f, bonnet, nose, belt), (yrf, H - 0.012)]
    top.append((yrf - 0.3, H - 0.002))
    if kind == "hatch":
        yrr = ra + u(0.0, 0.1)
        rw = r + 0.15
        top += [(yrr + 0.3, H - 0.012), (yrr, H - 0.04), (yrr - 0.06, H - 0.055)]
        top += [(rw, tail_belt + 0.1), (r + 0.07, tail_belt + 0.03), (r, tail_belt - 0.15)]
        back, side_end = (rw + 0.02, yrr - 0.07), yrr - 0.16
    elif kind == "saloon":
        yrr = ra + u(0.32, 0.4)
        deck = ra - 0.22
        top += [(yrr + 0.3, H - 0.015), (yrr, H - 0.05), (deck, tail_belt + 0.07)]
        top += [(r + 0.12, tail_belt + 0.045), (r + 0.035, tail_belt), (r, tail_belt - 0.12)]
        back, side_end = (deck + 0.03, yrr - 0.03), yrr - 0.24
    elif kind == "estate":
        yrr = r + u(0.26, 0.3)
        top += [(yrr + 0.5, H - 0.02), (yrr, H - 0.04), (yrr - 0.03, H - 0.06)]
        top += [(r + 0.1, tail_belt + 0.08), (r + 0.03, tail_belt - 0.02), (r, tail_belt - 0.14)]
        back, side_end = (r + 0.11, yrr - 0.05), yrr - 0.1
    else:
        yrr = ra - u(0.02, 0.1)
        rw = r + 0.17
        top += [(yrr + 0.3, H - 0.012), (yrr, H - 0.035), (yrr - 0.05, H - 0.05)]
        top += [(rw, tail_belt + 0.12), (r + 0.08, tail_belt + 0.04), (r, tail_belt - 0.15)]
        back, side_end = (rw + 0.02, yrr - 0.07), yrr - 0.12
    shoulder = [
        (f, nose - 0.06),
        (f - 0.12, nose - 0.035),
        (yc + 0.15, belt - 0.015),
        (yc, belt),
        (ra, belt + 0.85 * wedge),
        (r + 0.25, tail_belt),
        (r + 0.06, tail_belt - 0.04),
        (r, tail_belt - 0.12),
    ]
    bottom = [
        (f, zb + 0.1),
        (f - 0.05, zb + 0.065),
        (f - 0.25, zb + 0.03),
        (fa - arch - 0.1, zb),
        (ra + arch + 0.1, zb),
        (r + 0.3, zb + 0.07),
        (r + 0.06, zb + 0.14),
        (r, zb + 0.23),
    ]
    side_front = yc - 0.13
    pillar_b = side_front - 0.52 * (side_front - side_end)
    pillars = [pillar_b]
    if kind == "estate":
        pillars.append(ra + arch + 0.18)
    door_cuts = [min(fa - arch - 0.05, side_front + 0.05), pillar_b, ra + arch + 0.1]
    plastic = (-1, 0, 1, 2) if kind == "crossover" else (-1, 0, 1)
    tail = [((0, 1), "all", SLOT_PLASTIC), ((5, 6, 7), "outer", SLOT_TAIL)]
    if rng.random() < 0.3:  # a light bar across the tail
        tail.append(((7,), "all", SLOT_TAIL))
    s = {
        "kind": kind,
        "length": L,
        "width": W,
        "height": H,
        "axles": (fa, ra),
        "wheel": R,
        "rim": rim,
        "tyre_width": 0.225 if kind == "crossover" else u(0.2, 0.225),
        "hub": R - 0.006,
        "arch": arch,
        "belt": belt,
        "floor": zb,
        "cowl": yc,
        "top": top,
        "shoulder": shoulder,
        "bottom": bottom,
        "crown": 0.03 if kind == "crossover" else 0.035,
        "tumble": {"hatch": 0.19, "saloon": 0.19, "estate": 0.18}.get(kind, 0.17),
        "hips": 0.012,
        "nose_round": (0.42, 0.24),
        "tail_round": (0.34, 0.2),
        "nose_lean": (0.13, 0.11, 0.075, 0.035, 0.008, 0, 0.004, 0.014, 0.028, *[0.038] * 7),
        "tail_lean": (0.09, 0.07, 0.045, 0.02, 0.005, 0, 0, 0.005, 0.012, *[0.02] * 7),
        "bow": (0.035, 0.02),
        "screen": (yrf, yc),
        "wrap": (yrf, yc, 0.06),
        "roof_span": (yrr, yrf),
        "back": back,
        "side_glass": (side_end, side_front),
        "pillars": pillars,
        "door_cuts": door_cuts,
        "head": (0.3, (5, 6, 7)),
        "tail": (0.24, (5, 6, 7)),
        "plastic": plastic,
        "arch_plastic": (1, 2, 3) if kind == "crossover" else (1,),
        "belt_slot": SLOT_CHROME if rng.random() < 0.25 else SLOT_TRIM,
        "roof_slot": SLOT_TRIM if rng.random() < (0.35 if kind == "crossover" else 0.15) else PAINT,
        "privacy": kind != "saloon",
        "front_cap": [
            ((0, 1), "all", SLOT_PLASTIC),
            ((5, 6, 7), "outer", SLOT_HEAD),
            ((7,), "outer", SLOT_DRL),
            ((5,), "inner", SLOT_PLASTIC),
            ((6, 7), "inner", SLOT_TRIM),
            ((1, 2, 3), "inner", SLOT_PLASTIC),
            ((2, 3), "outer", SLOT_PLASTIC),
        ],
        "tail_cap": [*tail, ((0, 1, 2), "inner", SLOT_PLASTIC)],
        "plates": ((4, 5), (5, 8)),
    }
    s["breaks"] = _breaks(s, [yc + 0.02, yc - 0.04, yrf, yrf - 0.04, yrr, yrr + 0.04, *back])
    return s


def _breaks(s, extra):
    """Stations at the edges of the glass, pillars, doors and door glass, so their lines stay
    crisp."""
    side_end, side_front = s["side_glass"]
    ys = [*extra, side_front, side_front + 0.03, side_end, side_end - 0.03]
    half = s.get("pillar_w", 0.07)
    for y in s["pillars"]:
        ys += [y - half, y - 0.04, y + 0.04, y + half]
    for y in s.get("door_cuts", ()):
        ys += [y - 0.005, y, y + 0.005]
    for y0, y1 in s.get("doors", ()):
        mid = (y0 + y1) / 2
        ys += [y0, y0 + 0.04, mid - 0.015, mid + 0.015, y1 - 0.04, y1]
    return ys


def _van_spec(rng):
    """A panel van, 4.95 to 5.3 m long, with a low (about 1.95 m) or a high roof (2.45 m):
    a short sloping bonnet, glass in the cab doors only, a sliding side door and two rear
    doors, black bumpers and tall lamps at the corners."""
    u = rng.uniform
    high = rng.random() < 0.5
    L, W = u(4.95, 5.3), u(1.94, 2.0)
    H = u(2.42, 2.52) if high else u(1.93, 2.0)
    fo, ro, R = u(0.92, 0.98), u(0.95, 1.05), 0.335
    zb, belt, nose, bonnet, rake = 0.24, u(1.1, 1.15), u(1.0, 1.05), u(0.62, 0.72), u(37, 41)
    f, r = L / 2, -L / 2
    fa, ra = f - fo, r + ro
    arch = R + 0.05
    yc = f - bonnet
    cab = min(H, 2.0) - 0.04
    yrf = yc - (cab - belt - 0.01) / math.tan(math.radians(rake))
    top = [(f, nose - 0.03), *_bonnet(f, bonnet, nose, belt), (yrf, cab)]
    if high:
        top += [(yrf - 0.2, cab + 0.08), (yrf - 0.7, H - 0.01), (yrf - 1.0, H)]
    else:
        top += [(yrf - 0.3, H)]
    top += [(r + 0.12, H - 0.005), (r + 0.03, H - 0.04), (r, H - 0.1)]
    side_front, side_end = yc - 0.12, yc - 0.86
    windows = rng.random() < 0.5
    s = {
        "kind": "van",
        "length": L,
        "width": W,
        "height": H,
        "axles": (fa, ra),
        "wheel": R,
        "rim": 0.203,
        "tyre_width": 0.215,
        "hub": R - 0.007,
        "arch": arch,
        "belt": belt,
        "floor": zb,
        "cowl": yc,
        "top": top,
        "shoulder": [
            (f, nose - 0.05),
            (f - 0.12, nose - 0.02),
            (yc + 0.12, belt - 0.01),
            (yc, belt),
            (r + 0.06, belt + 0.01),
            (r, belt - 0.03),
        ],
        "bottom": [
            (f, zb + 0.13),
            (f - 0.05, zb + 0.08),
            (f - 0.25, zb + 0.03),
            (fa - arch - 0.1, zb),
            (ra + arch + 0.1, zb),
            (r + 0.25, zb + 0.04),
            (r + 0.04, zb + 0.12),
            (r, zb + 0.2),
        ],
        "crown": 0.05,
        "tumble": 0.07,
        "hips": 0.01,
        "step": 0.15,
        "nose_round": (0.38, 0.2),
        "tail_round": (0.12, 0.06),
        "nose_lean": (0.08, 0.065, 0.045, 0.022, 0.006, 0, 0.004, 0.014, 0.028, *[0.038] * 7),
        "tail_lean": (0.04, 0.03, 0.02, 0.01, *[0.0] * 12),
        "bow": (0.03, 0.0),
        "screen": (yrf, yc),
        "wrap": (yrf, yc, 0.05),
        "roof_span": (r + 0.01, yrf),
        "back": None,
        "side_glass": (side_end, side_front),
        "pillars": [],
        "door_cuts": [min(fa - arch - 0.04, side_front + 0.04), side_end - 0.06, side_end - 1.3],
        "head": (0.25, (5, 6, 7)),
        "tail": (0.1, (4, 5, 6, 7)),
        "plastic": (-1, 0, 1, 2),
        "arch_plastic": (1, 2, 3),
        "belt_slot": SLOT_TRIM,
        "roof_slot": PAINT,
        "privacy": True,
        "front_cap": [
            ((0, 1, 2, 3, 4), "all", SLOT_PLASTIC),
            ((5, 6, 7), "outer", SLOT_HEAD),
            ((7,), "outer", SLOT_DRL),
            ((5, 6), "inner", SLOT_PLASTIC),
            ((7,), "inner", SLOT_TRIM),
        ],
        "tail_cap": [
            ((0, 1, 2), "all", SLOT_PLASTIC),
            ((4, 5, 6, 7), "outer", SLOT_TAIL),
            *([((9, 10), "inner", SLOT_PRIVACY)] if windows else []),
        ],
        "split_tail": True,
        "plates": ((2, 4), (1, 3)),
    }
    s["breaks"] = _breaks(s, [yc + 0.02, yc - 0.04, yrf, yrf - 0.04])
    return s


def _bus_spec(rng):
    """A 12 m low-floor city bus: a raked windscreen wrapping round the front corners under a
    destination sign, a band of glass down each side, double doors on the kerb side (front,
    middle and, on some, behind the rear axle), a livery under a white roof."""
    import numpy as np

    u = rng.uniform
    L, W, H = u(11.9, 12.1), 2.55, u(3.0, 3.06)
    fo, ro, R = 2.7, 3.4, 0.48
    zb, belt = 0.33, u(1.0, 1.05)
    f, r = L / 2, -L / 2
    fa, ra = f - fo, r + ro
    arch = R + 0.07
    mid = (fa + ra) / 2 + 0.6
    doors = [(f - 1.45, f - 0.3), (mid - 0.62, mid + 0.62)]
    if rng.random() < 0.5:
        doors.append((ra - arch - 1.35, ra - arch - 0.12))
    pillars = [
        y
        for y in np.arange(r + 1.0, f - 1.5, 1.3)
        if all(not y0 - 0.15 < y < y1 + 0.15 for y0, y1 in doors)
    ]
    s = {
        "kind": "bus",
        "length": L,
        "width": W,
        "height": H,
        "axles": (fa, ra),
        "wheel": R,
        "rim": 0.29,
        "tyre_width": 0.28,
        "hub": R - 0.01,
        "arch": arch,
        "belt": belt,
        "floor": zb,
        "cowl": f - 0.3,
        "top": [
            (f, H - 0.1),
            (f - 0.12, H - 0.02),
            (f - 0.4, H),
            (r + 0.3, H),
            (r + 0.08, H - 0.02),
            (r, H - 0.12),
        ],
        "shoulder": [
            (f, 0.9),
            (f - 0.3, belt - 0.02),
            (f - 0.6, belt),
            (r + 0.3, belt + 0.04),
            (r, belt + 0.04),
        ],
        "bottom": [
            (f, zb + 0.06),
            (f - 0.08, zb + 0.02),
            (f - 0.3, zb),
            (r + 0.3, zb + 0.02),
            (r + 0.05, zb + 0.08),
            (r, zb + 0.12),
        ],
        "crown": 0.17,
        "roof_x": (0.05, 0.9, 0.5),
        "roof_z": (0.5, 0.85, 0.97),
        "tumble": 0.045,
        "belt_step": 0.018,
        "hips": 0.0,
        "step": 0.25,
        "nose_round": (0.3, 0.1),
        "tail_round": (0.25, 0.08),
        "nose_lean": (
            0.02,
            0.02,
            0.015,
            0.01,
            0.005,
            *[0.0] * 4,
            0.03,
            0.06,
            0.09,
            0.11,
            0.12,
            0.13,
            0.13,
        ),
        "tail_lean": (0.02, 0.015, 0.01, 0.005, *[0.0] * 5, 0.01, 0.02, 0.03, *[0.04] * 4),
        "bow": (0.06, 0.03),
        "screen": None,
        "wrap": None,
        "roof_span": (r - 1, f + 1),
        "back": None,
        "side_glass": (r + 0.45, f - 0.05),
        "pillars": pillars,
        "pillar_w": 0.05,
        "doors": doors,
        "front_glass": (0.3, (9, 10)),
        "head": (0.18, (4, 5, 6)),
        "tail": (0.14, (3, 4, 5, 6, 7)),
        "plastic": (-1, 0, 1),
        "arch_plastic": (1,),
        "body_slot": SLOT_BUS,
        "belt_slot": SLOT_TRIM,
        "roof_slot": PAINT,
        "privacy": False,
        "front_cap": [
            ((0, 1, 2, 3), "all", SLOT_PLASTIC),
            ((4, 5), "outer", SLOT_HEAD),
            ((6,), "outer", SLOT_DRL),
            ((7,), "all", SLOT_TRIM),
            ((8, 9, 10), "all", SLOT_GLASS),
            ((11,), "outer", SLOT_TRIM),
            ((11,), "inner", SLOT_AMBER),
        ],
        "tail_cap": [
            ((0, 1, 2), "all", SLOT_PLASTIC),
            ((3, 4, 5, 6, 7), "outer", SLOT_TAIL),
            ((8, 11), "inner", SLOT_TRIM),
            ((9, 10), "inner", SLOT_PRIVACY),
        ],
        "plates": ((3, 5), (2, 4)),
    }
    s["breaks"] = _breaks(s, [f - 0.3, r + 0.3])
    return s


def _stations(s):
    """Where the body's cross-sections stand along its length: every 13 cm or so, closer
    round the nose and tail, round the wheel arches and at every window, pillar and door
    edge, so subdivision keeps those lines crisp."""
    import numpy as np

    f, r = s["length"] / 2, -s["length"] / 2
    arch = s["arch"]
    ys = [*np.arange(r + 0.06, f - 0.06, s.get("step", 0.13)), *s["breaks"]]
    ys += [f - d for d in (0.012, 0.04, 0.085, 0.15, 0.23, 0.33, 0.45)]
    ys += [r + d for d in (0.012, 0.04, 0.085, 0.15, 0.23, 0.33, 0.45)]
    ys = [y for y in ys if all(not arch - 0.025 < abs(y - w) < arch + 0.07 for w in s["axles"])]
    for w in s["axles"]:
        ys += [*(w + arch * np.cos(np.linspace(0, np.pi, 13))), w - arch - 0.02, w + arch + 0.02]
    ys = sorted(y for y in ys if r < y < f)
    out = [r]
    for y in ys:
        if y - out[-1] >= 0.004 and f - y >= 0.004:
            out.append(y)
    return np.array([*out, f])


def _body(shape, s):
    """A vehicle body's shell as one closed surface: cross-sections round the body at
    stations along it, each 16 points a side from the floor up the sill, the door, the
    shoulder, the window and the roof's edge to its crown, across the roof and back down the
    other side, and the nose and tail closed by grids across them. The wheel arches are cut by
    lifting the lower points over each wheel. Faces take the paint, glass, black trim, lamps
    or plastic by where they fall, and their edges are creased so the panels stay crisp."""
    import numpy as np

    C = 5
    N = 32 + 2 * C
    W = s["width"]
    f, r = s["length"] / 2, -s["length"] / 2
    ys = _stations(s)
    S = len(ys)
    top = _profile(s["top"], ys)
    zs = _profile(s["shoulder"], ys)
    zb = _profile(s["bottom"], ys)
    crown = np.minimum(s["crown"], 0.5 * np.maximum(top - zs, 0.0))
    edge = top - crown
    if s.get("wrap"):
        y0, y1, amount = s["wrap"]
        ramp = np.clip((ys - y0 + 0.15) / 0.15, 0, 1) * np.clip((y1 + 0.15 - ys) / 0.15, 0, 1)
        edge = np.minimum(edge, _profile(s["top"], ys + amount * ramp) - crown)
    edge = np.maximum(edge, zs + 0.012)
    top = np.maximum(top, edge + 0.004)
    crown = top - edge
    g = edge - zs
    half = np.full(S, W / 2)
    for end, (zone, taper) in ((f, s["nose_round"]), (r, s["tail_round"])):
        t = np.clip((zone - np.abs(ys - end)) / zone, 0, 1)
        half -= taper * (1 - np.sqrt(1 - t**2))
    for w in s["axles"]:
        half += s["hips"] * np.exp(-(((ys - w) / 0.6) ** 2))
    tall = np.clip(g / 0.3, 0, 1)
    wr = half - 0.10 - (s["tumble"] - 0.10) * tall
    d = zs - zb
    f11 = 0.93
    if s.get("screen"):
        f11 = 0.93 - 0.13 * np.clip((ys - s["screen"][0] + 0.12) / 0.2, 0, 1)
    step = s.get("belt_step", 0.062)
    x9, x11 = half - step - 0.016, wr + 0.014
    dx13, f14, f15 = s.get("roof_x", (0.075, 0.62, 0.3))
    z13, z14, z15 = s.get("roof_z", (0.3, 0.75, 0.95))
    X = np.stack(
        [
            half - 0.30,
            half - 0.07,
            half - 0.03,
            half - 0.02,
            half - 0.011,
            half - 0.002,
            half + 0.004,
            half - 0.024,
            half - step,
            x9,
            (x9 + x11) / 2 + 0.012 * tall,
            x11,
            wr - 0.012,
            wr - dx13,
            f14 * wr,
            f15 * wr,
        ],
        1,
    )
    Z = np.stack(
        [
            zb,
            zb,
            zb + 0.03,
            zb + 0.10,
            zb + 0.32 * d,
            zb + 0.6 * d,
            zb + 0.84 * d,
            zs - 0.032,
            zs,
            zs + 0.045 * g,
            zs + 0.5 * g,
            zs + f11 * g,
            edge,
            edge + z13 * crown,
            edge + z14 * crown,
            edge + z15 * crown,
        ],
        1,
    )
    inside = np.zeros(S, dtype=bool)
    for w in s["axles"]:
        dy = ys - w
        arch = np.abs(dy) <= s["arch"] + 1e-6
        za = s["hub"] + np.sqrt(np.maximum(s["arch"] ** 2 - dy**2, 0.0))
        for k, off in enumerate((0.0, 0.0, 0.02, 0.05, 0.09, 0.14, 0.18, 0.21)):
            Z[arch, k] = np.maximum(Z[arch, k], za[arch] + off)
        inside |= arch
    for k in range(1, 16):
        Z[:, k] = np.maximum(Z[:, k], Z[:, k - 1] + (0.002 if k < 13 else 0.0))
    Y = np.repeat(ys[:, None], 16, 1)
    zone = 0.5
    lean = np.asarray(s["nose_lean"])
    m = ys > f - zone
    Y[m] = (f - lean) - (f - ys[m, None]) * ((f - lean) - (f - zone)) / zone
    lean = np.asarray(s["tail_lean"])
    m = ys < r + zone
    Y[m] = (r + lean) + (ys[m, None] - r) * ((r + zone) - (r + lean)) / zone
    across = 1 - 2 * np.arange(1, C + 1) / (C + 1)
    dome = 1 - across**2
    P = np.empty((S, N, 3))
    P[:, :16] = np.stack([X, Y, Z], -1)
    P[:, 16 : 16 + C] = np.stack(
        np.broadcast_arrays(
            X[:, 15:16] * across,
            Y[:, 15:16],
            Z[:, 15:16] + (top - Z[:, 15])[:, None] * dome,
        ),
        -1,
    )
    P[:, 16 + C : 32 + C] = np.stack([-X[:, ::-1], Y[:, ::-1], Z[:, ::-1]], -1)
    P[:, 32 + C :] = np.stack(
        np.broadcast_arrays(X[:, 0:1] * across[::-1], Y[:, 0:1], zb[:, None]), -1
    )
    bow_front, bow_tail = s["bow"]
    P[-1, 16 : 16 + C, 1] += bow_front * dome
    P[-1, 32 + C :, 1] += bow_front * 0.5 * dome[::-1]
    P[0, 16 : 16 + C, 1] -= bow_tail * dome
    P[0, 32 + C :, 1] -= bow_tail * 0.5 * dome[::-1]
    # Each ring segment's band (0-14 up the side, 15 across the roof, -1 the floor) and side.
    band = np.array([*range(15), *[15] * (C + 1), *range(14, -1, -1), *[-1] * (C + 1)])
    side = np.array([*[1] * 15, *[0] * (C + 1), *[-1] * 15, *[0] * (C + 1)])
    F = _body_slots(s, ys, band, side, inside)
    # Inward normals, to set glass and lamps into their frames and to groove the doors.
    di = np.roll(P, -1, axis=1) - np.roll(P, 1, axis=1)
    ds = np.empty_like(P)
    ds[1:-1] = P[2:] - P[:-2]
    ds[0], ds[-1] = P[1] - P[0], P[-1] - P[-2]
    n = np.cross(di, ds)
    n /= np.maximum(np.linalg.norm(n, axis=-1), 1e-9)[..., None]
    lamps = (SLOT_HEAD, SLOT_TAIL, SLOT_DRL)
    for slots, depth in (((SLOT_GLASS, SLOT_PRIVACY), 0.008), (lamps, 0.012)):
        hit = np.zeros((S + 1, N), dtype=bool)
        hit[1:-1] = np.isin(F, slots)
        full = hit[:-1] & hit[1:]
        full &= np.roll(full, 1, axis=1)
        P[full] += n[full] * depth
    rows = np.r_[2:9]
    sides = np.r_[rows, 31 + C - rows]
    for y in s.get("door_cuts", ()):
        k = int(np.argmin(np.abs(ys - y)))
        P[k, sides] += n[k, sides] * 0.004
    if s.get("screen"):  # the bonnet's shut line, along its edge
        k = np.ix_(np.nonzero((ys > s["screen"][1] + 0.04) & (ys < f - 0.12))[0], [10, 21 + C])
        P[k] += n[k] * 0.004
    # The nose and tail: a grid of 16 rows by C + 2 columns across each end.
    caps = []
    for e, sign, bow, end in ((S - 1, 1, bow_front, "front_cap"), (0, -1, bow_tail, "tail_cap")):
        grid = np.empty((16, C + 2), dtype=np.int64)
        grid[:, 0] = e * N + np.arange(16)
        grid[:, C + 1] = e * N + 31 + C - np.arange(16)
        grid[15, 1 : C + 1] = e * N + 16 + np.arange(C)
        grid[0, 1 : C + 1] = e * N + 31 + 2 * C - np.arange(C)
        inner = np.stack(
            np.broadcast_arrays(
                X[e, 1:15, None] * across,
                Y[e, 1:15, None] + sign * bow * dome,
                Z[e, 1:15, None],
            ),
            -1,
        )
        cs = _cap_slots(s, s[end], C)
        # Set the grilles and intakes back behind the bumper's face; split a van's rear doors.
        hit = np.zeros((17, C + 3), dtype=bool)
        hit[1:-1, 1:-1] = cs == SLOT_PLASTIC
        full = hit[:-1, :-1] & hit[1:, :-1] & hit[:-1, 1:] & hit[1:, 1:]
        inner[..., 1] -= sign * 0.03 * full[1:15, 1 : C + 1]
        if sign < 0 and s.get("split_tail"):
            inner[5:, C // 2, 1] += 0.005
        caps.append((sign, grid, inner, cs))
    base = shape.count
    verts = [P.reshape(-1, 3)]
    count = S * N
    faces = [_quads(S, N, closed_cols=True)]
    slots = [F.ravel()]
    for sign, grid, inner, cs in caps:
        grid[1:15, 1 : C + 1] = count + np.arange(14 * C).reshape(14, C)
        count += 14 * C
        verts.append(inner.reshape(-1, 3))
        cap = grid.ravel()[_quads(16, C + 2)]
        faces.append(cap if sign > 0 else cap[:, ::-1])
        slots.append(cs.ravel())
    faces = np.concatenate(faces)
    verts = np.concatenate(verts)
    # The ring's faces: wind them out of the body (the right side's normals point to +x).
    probe = faces[: (S - 1) * N].reshape(S - 1, N, 4)[S // 2, 5]
    a, b, c = verts[probe[0]], verts[probe[1]], verts[probe[3]]
    if np.cross(b - a, c - a)[0] < 0:
        faces[: (S - 1) * N] = faces[: (S - 1) * N, ::-1]
    shape.add(verts, faces, np.concatenate(slots))
    # Creases: where the slot changes (glass in its frame, a lamp in the body, trim on paint),
    # along the character, belt and roof lines, and round each arch's lip.
    idx = np.arange(S * N).reshape(S, N) + base
    differ = F != np.roll(F, 1, axis=1)  # edges along the body, between faces i - 1 and i
    shape.crease(idx[:-1][differ], idx[1:][differ], 0.75)
    differ = F[1:] != F[:-1]  # edges round a station, between faces s - 1 and s
    shape.crease(idx[1:-1][differ], np.roll(idx, -1, axis=1)[1:-1][differ], 0.75)
    for i, weight in ((6, 0.35), (8, 0.5), (12, 0.4)):
        for j in (i, 31 + C - i):
            shape.crease(idx[:-1, j], idx[1:, j], weight)
    lip = inside[:-1] & inside[1:]
    for j in (2, 29 + C):
        shape.crease(idx[:-1, j][lip], idx[1:, j][lip], 0.7)
    for _sign, grid, _inner, cs in caps:
        g = grid + base
        differ = cs[:, 1:] != cs[:, :-1]  # edges up the grid, between columns j - 1 and j
        shape.crease(g[:-1, 1:-1][differ], g[1:, 1:-1][differ], 0.75)
        differ = cs[1:] != cs[:-1]  # edges across it, between rows k - 1 and k
        shape.crease(g[1:-1, :-1][differ], g[1:-1, 1:][differ], 0.75)
        shape.crease(g[8, :-1], g[8, 1:], 0.5)  # the bonnet's or boot's edge
    return {"ys": ys, "half": half, "edge": edge, "top": top, "zs": zs, "P": P, "C": C}


def _body_slots(s, ys, band, side, inside):
    """Each face's slot round the body: paint, the glass, black frames and pillars, the roof,
    doors' glass, lamps at the corners and black plastic underneath and round the arches."""
    import numpy as np

    ym = ((ys[1:] + ys[:-1]) / 2)[:, None]
    b = band[None, :]
    right = (side > 0)[None, :]
    F = np.full((len(ym), len(band)), s.get("body_slot", PAINT))
    F[:] = np.where(np.isin(b, s["plastic"]), SLOT_PLASTIC, F)
    arch = (inside[1:] & inside[:-1])[:, None]
    F[:] = np.where(arch & np.isin(b, s["arch_plastic"]), SLOT_PLASTIC, F)
    step = (inside[1:] != inside[:-1])[:, None]
    F[:] = np.where(step & (b <= 5), SLOT_PLASTIC, F)
    y0, y1 = s["side_glass"]
    frame = (ym > y0 - 0.03) & (ym < y1 + 0.03)
    glass = (ym > y0) & (ym < y1)
    pillar_w = s.get("pillar_w", 0.07)
    for p in s["pillars"]:
        glass &= np.abs(ym - p) > 0.04
    yrr, yrf = s["roof_span"]
    F[:] = np.where(frame & (b == 8), s["belt_slot"], F)
    F[:] = np.where(frame & ((b == 9) | (b == 10)), SLOT_TRIM, F)
    F[:] = np.where(frame & (b == 11) & (ym < yrf - 0.03), SLOT_TRIM, F)
    for p in s["pillars"]:
        F[:] = np.where((np.abs(ym - p) < pillar_w) & (b >= 8) & (b <= 11), SLOT_TRIM, F)
    F[:] = np.where(glass & ((b == 9) | (b == 10)), SLOT_GLASS, F)
    if s.get("screen"):
        sr, sc = s["screen"]
        sail = (ym > y1) & (ym < sc) & (b >= 8) & (b <= 10)
        F[:] = np.where(sail, SLOT_TRIM, F)
        F[:] = np.where((ym > sr) & (ym < sc - 0.04) & (b == 12), SLOT_TRIM, F)
        F[:] = np.where((ym > sr) & (ym < sc - 0.04) & (b >= 13), SLOT_GLASS, F)
        F[:] = np.where((ym >= sc - 0.04) & (ym < sc + 0.02) & (b >= 9), SLOT_TRIM, F)
    F[:] = np.where((ym > yrr) & (ym < yrf) & (b >= 12), s["roof_slot"], F)
    if s.get("back"):
        b0, b1 = s["back"]
        window = (ym > b0) & (ym < b1)
        F[:] = np.where(window & (b == 12), SLOT_TRIM, F)
        F[:] = np.where(window & (b >= 13), SLOT_PRIVACY if s["privacy"] else SLOT_GLASS, F)
    for d0, d1 in s.get("doors", ()):  # a bus's double doors, on the kerb side
        door = right & (ym > d0) & (ym < d1) & (b >= 2) & (b <= 11)
        F[:] = np.where(door, SLOT_TRIM, F)
        pane = (ym > d0 + 0.04) & (ym < d1 - 0.04) & (np.abs(ym - (d0 + d1) / 2) > 0.015)
        F[:] = np.where(door & pane & (b >= 3) & (b <= 10), SLOT_GLASS, F)
    f, r = s["length"] / 2, -s["length"] / 2
    if s.get("front_glass"):  # a bus's windscreen, round the corners
        depth, bands = s["front_glass"]
        F[:] = np.where((ym > f - depth) & np.isin(b, bands), SLOT_GLASS, F)
    depth, bands = s["head"]
    F[:] = np.where((ym > f - depth) & np.isin(b, bands), SLOT_HEAD, F)
    F[:] = np.where((ym > f - depth) & (b == bands[-1]), SLOT_DRL, F)
    depth, bands = s["tail"]
    F[:] = np.where((ym < r + depth) & np.isin(b, bands), SLOT_TAIL, F)
    return F


def _cap_slots(s, layout, C):
    """The slots of the grid across the nose or the tail, from its layout: (bands, columns,
    slot) in order, the columns "all", "outer" (where the lamps go) or "inner"."""
    import numpy as np

    k = np.arange(15)[:, None]
    j = np.arange(C + 1)[None, :]
    outer = (j == 0) | (j == C)
    cols = {"all": np.ones_like(outer), "outer": outer, "inner": ~outer}
    F = np.full((15, C + 1), s.get("body_slot", PAINT))
    for bands, where, slot in layout:
        F[:] = np.where(np.isin(k, bands) & cols[where], slot, F)
    return F


def _spoke(phi, rho0, rho1, w0, w1, x0, x1, depth):
    """One spoke of a rim from radius rho0 (its face at x0) out to rho1 (x1): a face and two
    sides, w0 to w1 wide and `depth` deep."""
    import numpy as np

    u = np.array([0.0, math.cos(phi), math.sin(phi)])
    t = np.array([0.0, -math.sin(phi), math.cos(phi)])
    verts = []
    for a in (0.0, 0.5, 1.0):
        rho, w, x = rho0 + (rho1 - rho0) * a, (w0 + (w1 - w0) * a) / 2, x0 + (x1 - x0) * a
        for back, side in ((depth, 1), (0.0, 1), (0.0, -1), (depth, -1)):
            verts.append(np.array([x - back, 0.0, 0.0]) + rho * u + side * w * t)
    return np.array(verts), _quads(3, 4)


def _wheel_parts(R, tw, rim, style, finish, seg=28):
    """One wheel in local metres, centred on its hub, its outer face toward +x: the tyre with
    its sidewalls' bulge and tread grooves, the rim's lip and barrel, its spokes (alloy) or its
    dished disc (steel), the hub, and the brake disc and caliper behind. Returns (verts, faces,
    slot, crease) parts."""
    import numpy as np

    h = tw / 2
    parts = []
    tyre = [
        (rim + 0.012, -h + 0.016),
        (rim + 0.035, -h - 0.003),
        (R - 0.07, -h - 0.008),
        (R - 0.028, -h + 0.004),
        (R - 0.007, -h + 0.02),
        (R, -h + 0.042),
        (R, -0.03),
        (R - 0.009, -0.024),
        (R - 0.009, -0.012),
        (R, -0.006),
        (R, h - 0.042),
        (R - 0.007, h - 0.02),
        (R - 0.028, h - 0.004),
        (R - 0.07, h + 0.008),
        (rim + 0.035, h + 0.003),
        (rim + 0.012, h - 0.016),
    ]
    parts.append((*_revolve(tyre, seg), SLOT_TYRE, 0.0))
    face = SLOT_RIM_DARK if finish == "dark" else SLOT_RIM
    side = SLOT_RIM_DARK if finish in ("dark", "machined") else SLOT_RIM
    lip = [
        (rim + 0.011, h - 0.012),
        (rim - 0.006, h - 0.006),
        (rim - 0.016, h - 0.016),
        (rim - 0.02, h - 0.045),
        (rim - 0.024, -h + 0.03),
    ]
    lip_v, lip_q = _revolve(lip, seg)
    parts.append((lip_v, lip_q, np.repeat([face, side, SLOT_RIM_DARK, SLOT_RIM_DARK], seg), 0.0))
    hub_x = h - 0.055
    if style in ("steel", "bus"):
        holes = 8 if style == "steel" else 10
        dish = [
            (rim - 0.02, h - 0.03),
            (rim - 0.045, h - 0.05),
            (0.16, h - 0.056),
            (0.13, h - 0.04),
            (0.07, h - 0.034),
        ]
        verts, quads = _revolve(dish, seg)
        faces = [tuple(q) for q in quads] + [tuple(range(4 * seg, 5 * seg))]
        parts.append((verts, faces, SLOT_RIM, 0.0))
        ring = (rim - 0.045 + 0.16) / 2
        for i in range(holes):
            phi = 2 * math.pi * i / holes
            u = np.array([0.0, math.cos(phi), math.sin(phi)])
            t = np.array([0.0, -math.sin(phi), math.cos(phi)])
            c = np.array([h - 0.052, 0, 0]) + ring * u
            parts.append((*_obox(c, (0.004, 0, 0), u * 0.012, t * 0.03), SLOT_PLASTIC, 1.0))
    else:
        spokes, twin, w0, w1 = {
            "five": (5, False, 0.034, 0.05),
            "twin": (5, True, 0.018, 0.026),
            "ten": (10, False, 0.018, 0.024),
            "multi": (15, False, 0.011, 0.016),
        }[style]
        for i in range(spokes):
            phi = 2 * math.pi * i / spokes + math.pi / 2
            for p in (phi - 0.11, phi + 0.11) if twin else (phi,):
                verts, quads = _spoke(p, 0.07, rim - 0.014, w0, w1, hub_x + 0.004, h - 0.016, 0.03)
                parts.append((verts, quads, np.tile([side, face, side], 2), 0.45))
        hub = [(0.085, hub_x - 0.03), (0.085, hub_x), (0.045, hub_x + 0.008)]
        verts, quads = _revolve(hub, 16)
        faces = [tuple(q) for q in quads] + [tuple(range(32, 48))]
        parts.append((verts, faces, face, 0.0))
    outer = rim - 0.05
    disc = [(outer, 0.001), (0.09, 0.001), (0.09, -0.021), (outer, -0.021)]
    parts.append((*_revolve(disc, 24, closed=True), SLOT_DISC, 0.5))
    phi = math.radians(108)
    u = np.array([0.0, math.cos(phi), math.sin(phi)])
    t = np.array([0.0, -math.sin(phi), math.cos(phi)])
    caliper = _obox(np.array([0.002, 0, 0]) + (outer - 0.03) * u, (0.032, 0, 0), u * 0.03, t * 0.06)
    parts.append((*caliper, SLOT_PLASTIC, 0.6))
    return parts


def _wheels(shape, s, body, rng, style=None, finish=None):
    """Four wheels in the arches, their tyres' contact patches flat on the ground."""
    import numpy as np

    style = style or rng.choice(("five", "twin", "ten", "multi"))
    finish = finish or rng.choices(("silver", "machined", "dark"), (5, 3, 2))[0]
    tw = s["tyre_width"]
    parts = _wheel_parts(s["wheel"], tw, s["rim"], style, finish)
    for y in s["axles"]:
        x = float(np.interp(y, body["ys"], body["half"])) - 0.014 - tw / 2
        for verts, faces, slot, crease in parts:
            for sign in (1, -1):
                v = verts * (sign, 1, 1) + (sign * x, y, s["hub"])
                v[:, 2] = np.maximum(v[:, 2], 0.0)
                shape.add(v, faces, slot, crease, flip=sign < 0)


def _number_plate(shape, y, z, facing):
    """A blank Danish plate, white in a thin red border, its face toward `facing` (+1 or -1)."""
    border = _obox((0, y, z), (0.254, 0, 0), (0, 0.005, 0), (0, 0, 0.059))
    shape.add(*border, SLOT_PLATE_BORDER, 1.0)
    face = _obox((0, y + facing * 0.003, z), (0.246, 0, 0), (0, 0.005, 0), (0, 0, 0.051))
    shape.add(*face, SLOT_PLATE, 1.0)


def _mirror(shape, x0, y, z, size, slot):
    """Door mirrors either side: a head on an arm out from the body, its glass behind."""
    hx, hy, hz = size
    head = _obox((x0 + 0.07 + hx, y - 0.02, z + 0.02), (hx, 0, 0), (0, hy, 0), (0, 0, hz))
    shape.mirrored(*head, slot, 0.3)
    arm = _obox((x0 + 0.05, y, z - 0.015), (0.06, 0, 0), (0, 0.035, 0), (0, 0, 0.018))
    shape.mirrored(*arm, SLOT_TRIM, 0.5)
    c = (x0 + 0.07 + hx, y - 0.021 - hy, z + 0.02)
    glass = _obox(c, (hx - 0.013, 0, 0), (0, 0.004, 0), (0, 0, hz - 0.012))
    shape.mirrored(*glass, SLOT_CHROME, 1.0)


def _vehicle_details(shape, s, body, rng):
    """Number plates front and back, and by kind: door mirrors, door handles, projector
    lenses in the head-lamps, slats across the intake, wipers, a roof antenna, roof rails on
    some estates and crossovers, a van's sliding-door rail, a bus's mirrors and roof pods."""
    import numpy as np

    ys, P = body["ys"], body["P"]
    kind = s["kind"]

    def hw(y):
        return float(np.interp(y, ys, body["half"]))

    def belt(y):
        return float(np.interp(y, ys, body["zs"]))

    bow_front, bow_tail = s["bow"]
    (fa, fb), (ta, tb) = s["plates"]
    z = (P[-1, fa, 2] + P[-1, fb, 2]) / 2
    _number_plate(shape, (P[-1, fa, 1] + P[-1, fb, 1]) / 2 + bow_front + 0.006, z, 1)
    z = (P[0, ta, 2] + P[0, tb, 2]) / 2
    _number_plate(shape, (P[0, ta, 1] + P[0, tb, 1]) / 2 - bow_tail - 0.006, z, -1)
    if kind == "bus":
        _bus_details(shape, s)
        return
    yc = s["cowl"]
    side_end, side_front = s["side_glass"]
    ym = (side_front + yc) / 2 + 0.01
    size = (0.12, 0.06, 0.13) if kind == "van" else (0.095, 0.05, 0.058)
    slot = SLOT_TRIM if kind == "van" or rng.random() < 0.3 else PAINT
    _mirror(shape, hw(ym) - 0.06, ym, belt(ym) + 0.075 + (0.05 if kind == "van" else 0), size, slot)
    slot = rng.choice((PAINT, PAINT, SLOT_CHROME, SLOT_TRIM)) if kind != "van" else SLOT_PLASTIC
    if kind == "van":
        handles = (side_end + 0.1, s["door_cuts"][2] + 0.15)
    else:
        handles = (s["pillars"][0] + 0.12, s["door_cuts"][2] + 0.12)
    for y in handles:
        handle = _obox(
            (hw(y) + 0.004, y, belt(y) - 0.075), (0.012, 0, 0), (0, 0.085, 0), (0, 0, 0.014)
        )
        shape.mirrored(*handle, slot, 0.6)
    # Projector lenses in the head-lamps: chrome rings either side.
    across = 1 - 2 * np.arange(1, 6) / 6
    lens = _revolve([(0.03, 0.004), (0.017, 0.004), (0.017, -0.004), (0.03, -0.004)], 16, True)
    k0, k1 = s["head"][1][0], s["head"][1][-1]
    centre = (
        P[-1, k0, 0] * (1 + across[0]) / 2,
        P[-1, k0, 1] + 0.004,
        (P[-1, k0, 2] + P[-1, k1, 2]) / 2,
    )
    shape.mirrored(lens[0][:, [1, 0, 2]] + centre, lens[1][:, ::-1], SLOT_CHROME, 0.0)
    if kind != "van":  # slats across the lower intake, set back in it
        slot = SLOT_CHROME if rng.random() < 0.3 else SLOT_TRIM
        for k in (1.6, 2.4):
            lo = int(k)
            z = P[-1, lo, 2] + (P[-1, lo + 1, 2] - P[-1, lo, 2]) * (k - lo)
            y = P[-1, lo, 1] + bow_front - 0.012
            slat = _obox((0, y, z), (P[-1, lo, 0] * 0.6, 0, 0), (0, 0.01, 0), (0, 0, 0.006))
            shape.add(*slat, slot, 0.8)
    ztop = float(np.interp(yc - 0.07, ys, body["top"]))
    for x in (-0.3, 0.22):
        wiper = _obox((x, yc - 0.07, ztop + 0.008), (0.26, 0, 0), (0, 0.012, 0), (0, 0, 0.007))
        shape.add(*wiper, SLOT_TRIM, 0.6)
    yrr, yrf = s["roof_span"]
    if kind in ("hatch", "saloon", "crossover"):
        y = yrr + 0.12
        z = float(np.interp(y, ys, body["top"])) + 0.014
        shape.add(*_obox((0, y, z), (0.02, 0, 0), (0, 0.07, 0), (0, 0, 0.024)), PAINT, 0.25)
    if kind in ("estate", "crossover") and rng.random() < 0.6:
        slot = SLOT_CHROME if rng.random() < 0.4 else SLOT_TRIM
        rail = np.linspace(yrr + 0.06, yrf - 0.12, 5)
        edge = np.interp(rail, ys, body["edge"])
        x = np.interp(rail, ys, body["half"]) - s["tumble"] - 0.03
        shape.mirrored(*_vpath(np.stack([x, rail, edge + 0.028], 1), 0.013, 8), slot, 0.0)
    if kind == "van" and any(slot == SLOT_PRIVACY for *_, slot in s["tail_cap"]):
        z0, z1 = P[0, 9, 2], P[0, 11, 2]  # the rear doors' meeting stile between their windows
        stile = _obox(
            (0, P[0, 9, 1] - 0.004, (z0 + z1) / 2),
            (0.025, 0, 0),
            (0, 0.006, 0),
            (0, 0, (z1 - z0) / 2),
        )
        shape.add(*stile, SLOT_TRIM, 0.8)
    if kind == "van":  # the sliding door's rail, on the kerb side
        y0, y1 = -s["length"] / 2 + 0.25, s["door_cuts"][2] - 0.05
        y = (y0 + y1) / 2
        rail = _obox(
            (hw(y) + 0.006, y, belt(y) + 0.3), (0.008, 0, 0), (0, (y1 - y0) / 2, 0), (0, 0, 0.014)
        )
        shape.add(*rail, SLOT_TRIM, 0.6)


def _bus_details(shape, s):
    """A bus's mirrors on arms from the roof's front corners, the air-conditioning and
    battery pods on its roof, and the seats seen through its windows."""
    import numpy as np

    f, r, W, H = s["length"] / 2, -s["length"] / 2, s["width"], s["height"]
    for sign in (1, -1):
        arm = [
            (sign * (W / 2 - 0.1), f - 0.35, H - 0.2),
            (sign * (W / 2 + 0.08), f - 0.1, H - 0.35),
            (sign * (W / 2 + 0.12), f + 0.12, H - 0.8),
        ]
        shape.add(*_vpath(arm, 0.018, 6), SLOT_TRIM, 0.0)
        head = _obox(
            (sign * (W / 2 + 0.12), f + 0.14, H - 0.95), (0.09, 0, 0), (0, 0.05, 0), (0, 0, 0.18)
        )
        shape.add(*head, SLOT_TRIM, 0.4)
    shape.add(*_obox((0, f - 3.2, H + 0.11), (0.85, 0, 0), (0, 1.0, 0), (0, 0, 0.11)), PAINT, 0.5)
    shape.add(*_obox((0, -1.8, H + 0.1), (0.8, 0, 0), (0, 1.8, 0), (0, 0, 0.1)), PAINT, 0.5)
    for y in np.arange(r + 1.3, f - 2.0, 0.8):
        if any(d0 - 0.3 < y < d1 + 0.3 for d0, d1 in s["doors"]):
            continue
        for x in (W / 2 - 0.5, 0.5 - W / 2):
            seat = _obox((x, y, 0.98), (0.42, 0, 0), (0, 0.04, 0), (0, 0, 0.26))
            shape.add(*seat, SLOT_CABIN, 0.5)


def _car_cabin(shape, s, body, rear_seats=True):
    """What shows through the glass: a dashboard, the steering wheel (on the left), the front
    seats with their headrests and a rear bench, or a van's bulkhead behind its seats. Each
    row sits low enough for its headrests to clear the roof above them."""
    import numpy as np

    yc, belt = s["cowl"], s["belt"]
    lift = s["floor"] - 0.16 + (0.1 if s["kind"] == "van" else 0.0)
    W = s["width"]
    r = -s["length"] / 2
    dash = _obox((0, yc - 0.32, belt - 0.1), (W / 2 - 0.16, 0, 0), (0, 0.26, 0), (0, 0, 0.1))
    shape.add(*dash, SLOT_CABIN, 0.5)
    a = np.linspace(0, 2 * np.pi, 8, endpoint=False)
    ring = np.stack([0.175 + 0.016 * np.cos(a), 0.016 * np.sin(a)], 1)
    verts, quads = _revolve(ring, 20, closed=True)
    n = np.array([0.0, -0.82, 0.57])
    e1 = np.array([1.0, 0, 0])
    wheel = verts[:, :1] * n + verts[:, 1:2] * e1 + verts[:, 2:3] * np.cross(n, e1)
    shape.add(wheel + (-0.37, yc - 0.64, belt - 0.02), quads, SLOT_CABIN, 0.0)
    lean = math.radians(14)
    up = np.array([0.0, -math.sin(lean), math.cos(lean)])
    thick = np.array([0.0, math.cos(lean), math.sin(lean)])
    rows = [(yc - 1.1, ((-0.37, 0.25), (0.37, 0.25)), (-0.37, 0.37))]
    if rear_seats:
        rows.append((max(yc - 1.95, r + 0.82), ((0.0, W / 2 - 0.2),), (-0.45, 0.45)))
    for y, seats, heads in rows:
        back = np.array([0.0, y - 0.26 - 0.3 * math.sin(lean), 0.53 + lift + 0.3 * math.cos(lean)])
        crown = back + up * 0.42
        roof = float(np.interp(crown[1], body["ys"], body["edge"]))
        back[2] -= max(0.0, crown[2] + 0.09 - (roof - 0.06))
        for x, width in seats:
            cushion = _obox((x, y, 0.46 + lift), (width, 0, 0), (0, 0.25, 0), (0, 0, 0.07))
            shape.add(*cushion, SLOT_CABIN, 0.45)
            rest = _obox(back + (x, 0, 0), (width, 0, 0), thick * 0.06, up * 0.3)
            shape.add(*rest, SLOT_CABIN, 0.45)
        for x in heads:
            head = _obox(back + up * 0.42 + (x, -0.01, 0), (0.13, 0, 0), (0, 0.05, 0), (0, 0, 0.09))
            shape.add(*head, SLOT_CABIN, 0.5)
    if not rear_seats:
        z0, z1 = s["floor"], s["height"] - 0.12
        wall = _obox(
            (0, yc - 1.55, (z0 + z1) / 2), (W / 2 - 0.1, 0, 0), (0, 0.02, 0), (0, 0, (z1 - z0) / 2)
        )
        shape.add(*wall, SLOT_CABIN, 0.5)


def _car_template(kind, rng):
    """One car model of a body type (see _body_spec): body, wheels, details and cabin."""
    s = _body_spec(kind, rng)
    shape = _Shape()
    body = _body(shape, s)
    _wheels(shape, s, body, rng)
    _vehicle_details(shape, s, body, rng)
    _car_cabin(shape, s, body)
    return shape.done(length=s["length"], body=kind)


def _van_template(rng):
    """One panel van model (see _van_spec), on steel wheels under covers or on alloys."""
    s = _van_spec(rng)
    shape = _Shape()
    body = _body(shape, s)
    if rng.random() < 0.6:
        _wheels(shape, s, body, rng, "steel", "silver")
    else:
        _wheels(shape, s, body, rng, rng.choice(("five", "ten")))
    _vehicle_details(shape, s, body, rng)
    _car_cabin(shape, s, body, rear_seats=False)
    return shape.done(length=s["length"], body="van")


def _bus_template(rng):
    """One city bus model (see _bus_spec)."""
    s = _bus_spec(rng)
    shape = _Shape()
    body = _body(shape, s)
    _wheels(shape, s, body, rng, "bus", "silver")
    _vehicle_details(shape, s, body, rng)
    return shape.done(length=s["length"], body="bus")


def _bike_wheel(shape, hub, R, slot_rim=None):
    """A bike's wheel standing on the ground: a balloon tyre, a box-section rim, 16 spokes
    and the hub."""
    import numpy as np

    hub = np.asarray(hub, dtype=float)
    a = np.linspace(0, 2 * np.pi, 6, endpoint=False)
    tyre = np.stack([R - 0.022 + 0.022 * np.cos(a), 0.022 * np.sin(a)], 1)
    verts, quads = _revolve(tyre, 32, closed=True)
    verts = verts + hub
    verts[:, 2] = np.maximum(verts[:, 2], 0.0)
    shape.add(verts, quads, SLOT_TYRE, 0.0)
    rim = [(R - 0.035, 0.011), (R - 0.052, 0.009), (R - 0.052, -0.009), (R - 0.035, -0.011)]
    verts, quads = _revolve(rim, 32, closed=True)
    shape.add(verts + hub, quads, slot_rim or SLOT_RIM, 0.5)
    for i in range(16):
        t = 2 * np.pi * (i + 0.5 * (i % 2)) / 16
        side = 0.032 if i % 2 else -0.032
        outer = hub + (0, (R - 0.05) * math.cos(t), (R - 0.05) * math.sin(t))
        inner = hub + (side, 0.022 * math.cos(t + 0.4), 0.022 * math.sin(t + 0.4))
        shape.add(*_vtube(inner, outer, 0.0014, 0.0014, 3), SLOT_RIM, 1.0)
    shape.add(*_vtube(hub - (0.045, 0, 0), hub + (0.045, 0, 0), 0.022, 0.022, 10), SLOT_RIM, 0.4)


def _mudguard(shape, hub, radius, start, end, slot):
    """A mudguard over a wheel, from angle `start` to `end` (degrees from the front, up)."""
    import numpy as np

    t = np.radians(np.linspace(start, end, 14))[:, None]
    across = np.array([-0.028, 0.0, 0.028])[None, :]
    lift = np.array([0.0, 0.008, 0.0])[None, :]
    rho = radius + lift
    verts = np.stack(np.broadcast_arrays(across, rho * np.cos(t), rho * np.sin(t)), -1)
    shape.add(verts.reshape(-1, 3) + hub, _quads(14, 3), slot, 0.3)


def _open_box(shape, c, hx, hy, hz, slot):
    """A box open at the top: a basket or a cargo bike's box."""
    verts, faces = _obox(c, (hx, 0, 0), (0, hy, 0), (0, 0, hz))
    shape.add(verts, [f for i, f in enumerate(faces) if i != 1], slot, 0.6)


def _limb(a, b, length_1, length_2, pole):
    """Where a knee or elbow bends: between a and b, the two bones' lengths given, bowed
    toward `pole`."""
    import numpy as np

    a, b, pole = (np.asarray(v, dtype=float) for v in (a, b, pole))
    reach = b - a
    d = min(np.linalg.norm(reach), (length_1 + length_2) * 0.999)
    direction = reach / max(np.linalg.norm(reach), 1e-9)
    along = (d**2 + length_1**2 - length_2**2) / (2 * d)
    lift = math.sqrt(max(length_1**2 - along**2, 0.0))
    bow = pole - direction * pole.dot(direction)
    bow /= max(np.linalg.norm(bow), 1e-9)
    return a + direction * along + bow * lift


def cyclist(rng):
    """A rider on a Danish city bike in local metres, wheels on the ground, facing +y: a
    step-through or a diamond frame in one of BIKE_FRAMES, 28-inch wheels with balloon tyres
    and spokes, mudguards, a chain guard, a rear carrier with its lamp, a front lamp, a
    kickstand, upright swept-back bars, a sprung saddle, a basket on some, and now and then a
    long-john cargo bike with a box in front. The rider sits upright, leaning 6 to 16 degrees,
    pedals and legs in step and hands on the grips; some wear a helmet or carry a backpack.
    Returns its template (see _Shape)."""
    import numpy as np

    shape = _Shape()

    def tube(a, b, r0, r1, slot, seg=8, crease=0.0, depth=1.0):
        # Its end rings creased, so subdivision rounds the tube but keeps its length.
        base = shape.add(*_vtube(a, b, r0, r1, seg, depth), slot, crease)
        ring = np.arange(seg)
        for start in (base, base + seg):
            shape.crease(start + ring, start + (ring + 1) % seg, 1.0)

    def path(points, r, slot, seg=8):
        shape.add(*_vpath(points, r, seg), slot, 0.0)

    frame = SLOT_FRAME + rng.choices(range(len(BIKE_FRAMES)), BIKE_FRAME_SHARE)[0]
    cargo = rng.random() < 0.08
    step = rng.random() < 0.55
    R = 0.35
    rear = np.array([0.0, -0.56, R - 0.003])
    front = np.array([0.0, 1.4, 0.247]) if cargo else np.array([0.0, 0.56, R - 0.003])
    bb = np.array([0.0, -0.07, 0.29])
    k = rng.uniform(0.94, 1.06)
    seat = np.array([0.0, -0.25, 0.8])
    saddle = np.array([0.0, -0.275, 0.95 + 0.35 * (k - 1)])
    head_top, head_bottom = np.array([0.0, 0.4, 0.86]), np.array([0.0, 0.44, 0.66])
    guard = rng.choices((frame, SLOT_TRIM, SLOT_CHROME), (5, 3, 2))[0]
    _bike_wheel(shape, rear, R)
    _bike_wheel(shape, front, 0.25 if cargo else R)
    # The frame.
    tube(head_bottom, head_top, 0.019, 0.019, frame, 10)
    tube(bb, seat, 0.017, 0.016, frame)
    if step:
        path([head_bottom + (0, -0.01, 0.06), (0, 0.3, 0.5), (0, 0.12, 0.34), bb], 0.019, frame)
        if rng.random() < 0.5:
            path([head_bottom + (0, -0.03, 0.17), (0, 0.27, 0.6), (0, 0.06, 0.4), bb], 0.013, frame)
    else:
        tube(head_top - (0, 0.005, 0.03), seat + (0, 0.01, 0.0), 0.016, 0.016, frame)
        tube(head_bottom + (0, -0.005, 0.03), bb, 0.019, 0.018, frame)
    for side in (-1, 1):
        tube(bb + (side * 0.03, 0, 0), rear + (side * 0.062, 0, 0), 0.011, 0.009, frame, 6)
        tube(seat + (side * 0.02, 0, -0.02), rear + (side * 0.062, 0, 0), 0.01, 0.008, frame, 6)
    if cargo:
        path([bb, (0, 0.4, 0.24), (0, 1.15, 0.26), front + (0, -0.12, 0.08)], 0.022, frame)
        tube(head_bottom, (0, 0.42, 0.25), 0.017, 0.017, frame)
        for side in (-1, 1):
            tube((side * 0.05, 1.27, 0.5), front + (side * 0.045, 0, 0), 0.012, 0.01, frame, 6)
        tube((0, 1.25, 0.56), (0, 1.29, 0.44), 0.02, 0.02, frame)
        tube((0.0, 0.42, 0.62), (0, 1.25, 0.5), 0.006, 0.006, SLOT_RIM, 6)
        box = rng.choice((SLOT_TIMBER, SLOT_TIMBER, frame))
        _open_box(shape, (0, 0.8, 0.5), 0.28, 0.33, 0.2, box)
    else:
        for side in (-1, 1):
            path(
                [
                    head_bottom + (side * 0.03, 0.005, 0),
                    head_bottom + (side * 0.045, 0.06, -0.18),
                    front + (side * 0.048, 0, 0),
                ],
                0.011,
                frame,
                6,
            )
    # Bars, stem, grips, saddle and seatpost.
    stem_top = head_top + (0, -0.03, 0.16)
    tube(head_top, stem_top, 0.014, 0.014, SLOT_CHROME)
    bar = [
        (-0.27, 0.2, 1.0),
        (-0.22, 0.31, 1.02),
        (-0.08, 0.37, 1.02),
        (0.08, 0.37, 1.02),
        (0.22, 0.31, 1.02),
        (0.27, 0.2, 1.0),
    ]
    bar = np.asarray(bar) + (0, 0, stem_top[2] - 1.02)
    path(bar, 0.011, SLOT_CHROME, 6)
    for end, inward in ((bar[0], bar[1]), (bar[-1], bar[-2])):
        tube(end + (inward - end) * 0.02, end + (inward - end) * 0.9, 0.016, 0.016, SLOT_SADDLE, 8)
    tube(seat, saddle - (0, 0, 0.03), 0.013, 0.013, SLOT_CHROME)
    shape.add(*_vblob(saddle, 0.085, 0.13, 0.032, 10, 6), SLOT_SADDLE, 0.0)
    for side in (-1, 1):
        tube(
            saddle + (side * 0.05, -0.08, -0.02),
            saddle + (side * 0.05, -0.08, -0.07),
            0.012,
            0.012,
            SLOT_CHROME,
            6,
        )
    # Mudguards, chain guard, carrier, lamps, kickstand and cranks.
    _mudguard(shape, rear, R + 0.018, 40, 205, guard)
    if not cargo:
        _mudguard(shape, front, R + 0.018, -25, 140, guard)
    shape.add(*_vtube((0.07, 0.06, 0.3), (0.07, -0.56, 0.34), 0.012, 0.01, 8, 6.0), guard, 0.3)
    for side in (-1, 1):
        path(
            [
                (side * 0.07, -0.3, 0.79),
                (side * 0.07, -0.86, 0.79),
                (side * 0.065, -0.84, 0.6),
                rear + (side * 0.065, 0, 0),
            ],
            0.006,
            SLOT_TRIM,
            6,
        )
    for y in (-0.42, -0.62, -0.82):
        tube((-0.07, y, 0.79), (0.07, y, 0.79), 0.005, 0.005, SLOT_TRIM, 6)
    shape.add(
        *_obox((0, -0.875, 0.74), (0.035, 0, 0), (0, 0.012, 0), (0, 0, 0.022)), SLOT_TAIL, 0.5
    )
    lamp = (0, 1.27, 0.62) if cargo else head_bottom + (0, 0.1, 0.06)
    tube(lamp, np.asarray(lamp) + (0, 0.06, 0), 0.026, 0.03, SLOT_HEAD, 10)
    tube((-0.05, -0.12, 0.28), (-0.06, -0.44, 0.2), 0.008, 0.007, SLOT_RIM, 6)
    if not cargo and rng.random() < 0.4:
        _open_box(
            shape, front + (0, 0.1, 0.52), 0.17, 0.14, 0.11, rng.choice((SLOT_WICKER, SLOT_TRIM))
        )
        for side in (-1, 1):
            tube(
                front + (side * 0.12, 0.1, 0.41),
                front + (side * 0.05, 0, 0),
                0.005,
                0.005,
                SLOT_TRIM,
                6,
            )
    phase = rng.uniform(0, 2 * np.pi)
    pedals = []
    for side, turn in ((-1, 0.0), (1, np.pi)):
        a = phase + turn
        pedal = bb + (side * 0.11, 0.17 * math.cos(a), 0.17 * math.sin(a))
        tube(bb + (side * 0.07, 0, 0), pedal, 0.011, 0.01, SLOT_RIM, 6)
        shape.add(
            *_obox(pedal + (side * 0.04, 0, 0), (0.045, 0, 0), (0, 0.04, 0), (0, 0, 0.01)),
            SLOT_TRIM,
            0.5,
        )
        pedals.append(pedal)
    # The rider: pelvis, legs to the pedals, torso, arms to the grips, neck and head, the
    # joints rounded over.
    skin = SLOT_SKIN + rng.randrange(len(CROWD_SKIN))
    hair = SLOT_HAIR + rng.randrange(len(CROWD_HAIR))
    shares = (16, 12, 10, 4, 5, 5, 3, 7, 9, 2, 2, 4)
    top = SLOT_CLOTHES + rng.choices(range(len(CROWD_CLOTHES)), shares)[0]
    legs = SLOT_CLOTHES + rng.choices((0, 1, 2, 7, 8, 3, 5), (20, 10, 8, 16, 6, 2, 3))[0]
    shoes = SLOT_SHOES + (1 if rng.random() < 0.15 else 0)
    hip = saddle + (0, 0.02, 0.075)
    lean = math.radians(rng.uniform(6, 16))
    up = np.array([0.0, math.sin(lean), math.cos(lean)])
    fwd = np.array([0.0, math.cos(lean), -math.sin(lean)])
    tube(hip + (-0.15 * k, 0, 0), hip + (0.15 * k, 0, 0), 0.1 * k, 0.1 * k, legs, 10, 0.0, 1.2)
    for side, pedal in zip((-1, 1), pedals, strict=True):
        h = hip + (side * 0.09 * k, 0.03, -0.01)
        ankle = pedal + (side * 0.04, -0.01, 0.07)
        knee = _limb(h, ankle, 0.45 * k, 0.44 * k, (0, 1, 0.3))
        tube(h, knee, 0.078 * k, 0.056 * k, legs, 10)
        tube(knee, ankle, 0.053 * k, 0.038 * k, legs, 10)
        shape.add(*_vblob(knee, 0.057 * k, 0.057 * k, 0.057 * k, 8, 5), legs, 0.0)
        shoe = _obox(
            pedal + (side * 0.04, 0.03, 0.035), (0.045, 0, 0), (0, 0.125, 0), (0, 0, 0.035)
        )
        shape.add(*shoe, shoes, 0.45)
    shoulder = hip + up * 0.5 * k
    tube(hip + up * 0.02, shoulder - up * 0.05, 0.15 * k, 0.178 * k, top, 12, 0.0, 0.74)
    shape.add(*_vblob(shoulder - up * 0.05, 0.19 * k, 0.11 * k, 0.075 * k, 12, 6), top, 0.0)
    if rng.random() < 0.35:  # a jacket's skirt over the hips
        tube(shoulder - up * 0.25, hip - up * 0.05, 0.172 * k, 0.19 * k, top, 12, 0.0, 0.7)
    neck = shoulder + up * 0.01 + (0, 0.015, 0.05 * k)
    tube(shoulder - up * 0.04, neck, 0.054 * k, 0.05 * k, skin, 8)
    face = neck + (0, 0.025, 0.1 * k)
    shape.add(*_vblob(face, 0.074 * k, 0.092 * k, 0.108 * k, 10, 7), skin, 0.0)
    if rng.random() < 0.25:  # a helmet
        helmet = SLOT_CLOTHES + rng.choice((0, 1, 2, 6, 8))
        cap = _vblob(face + (0, -0.012, 0.045 * k), 0.094 * k, 0.118 * k, 0.088 * k, 10, 6)
        shape.add(*cap, helmet, 0.0)
    else:
        cap = _vblob(face + (0, -0.024 * k, 0.03 * k), 0.08 * k, 0.09 * k, 0.095 * k, 10, 7)
        shape.add(*cap, hair, 0.0)
        if rng.random() < 0.3:  # long hair down the back
            tail = _vblob(face + (0, -0.07 * k, -0.07 * k), 0.07 * k, 0.04 * k, 0.11 * k, 8, 6)
            shape.add(*tail, hair, 0.0)
    if rng.random() < 0.2:  # a backpack
        pack = _obox(
            hip + up * 0.3 * k - fwd * 0.17 * k, (0.14 * k, 0, 0), fwd * 0.07, up * 0.2 * k
        )
        shape.add(*pack, SLOT_CLOTHES + rng.choice((0, 1, 2, 5)), 0.6)
    for side, grip in (
        (-1, bar[0] + (bar[1] - bar[0]) * 0.4),
        (1, bar[-1] + (bar[-2] - bar[-1]) * 0.4),
    ):
        s = shoulder + (side * 0.17 * k, 0.0, -0.06 * k)
        elbow = _limb(s, grip, 0.3 * k, 0.29 * k, (side * 0.6, -0.4, -0.7))
        shape.add(*_vblob(s, 0.055 * k, 0.055 * k, 0.055 * k, 8, 5), top, 0.0)
        tube(s, elbow, 0.056 * k, 0.046 * k, top, 8)
        shape.add(*_vblob(elbow, 0.046 * k, 0.046 * k, 0.046 * k, 8, 5), top, 0.0)
        tube(elbow, grip, 0.044 * k, 0.033 * k, top, 8)
        shape.add(*_vblob(grip + (0, 0.0, 0.012), 0.032, 0.045, 0.03, 8, 5), skin, 0.0)
    return shape.done(body="cargo" if cargo else "bike")


def _vehicle_template(kind, rng):
    """One model of a body type (VEHICLE_BODIES) in local metres facing +y."""
    if kind == "van":
        return _van_template(rng)
    if kind == "bus":
        return _bus_template(rng)
    return _car_template(kind, rng)


def _traffic_object(name, placed, mats, collection):
    """One mesh for a lane's vehicles, each (template, x, y, z, heading, paint slot), its edges
    creased as the templates say, under a Subdivision Surface modifier that smooths it at
    render. Vertices, faces and creases go in as arrays: 40 cars are 400 000 numbers."""
    import numpy as np

    verts, loops, sizes, slots, soft, ea, eb, ew = ([] for _ in range(8))
    base = 0
    for shp, x, y, z, heading, paint in placed:
        turn = heading - math.pi / 2
        c, s = math.cos(turn), math.sin(turn)
        v = shp["verts"]
        w = np.empty_like(v)
        w[:, 0] = x + v[:, 0] * c - v[:, 1] * s
        w[:, 1] = y + v[:, 0] * s + v[:, 1] * c
        w[:, 2] = z + v[:, 2]
        verts.append(w)
        loops.append(shp["loops"] + base)
        sizes.append(shp["sizes"])
        slots.append(np.where(shp["slots"] == PAINT, paint, shp["slots"]))
        soft.append(shp["soft"])
        ea.append(shp["ea"] + base)
        eb.append(shp["eb"] + base)
        ew.append(shp["ew"])
        base += len(v)
    verts, loops, sizes = np.concatenate(verts), np.concatenate(loops), np.concatenate(sizes)
    starts = np.zeros(len(sizes), dtype=np.int32)
    starts[1:] = np.cumsum(sizes)[:-1]
    mesh = bpy.data.meshes.new(name)
    mesh.vertices.add(len(verts))
    mesh.vertices.foreach_set("co", verts.astype(np.float32).ravel())
    mesh.loops.add(len(loops))
    mesh.loops.foreach_set("vertex_index", loops.astype(np.int32))
    mesh.polygons.add(len(sizes))
    mesh.polygons.foreach_set("loop_start", starts)
    mesh.polygons.foreach_set("loop_total", sizes.astype(np.int32))
    mesh.update(calc_edges=True)
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    for mat in mats:
        mesh.materials.append(mat)
    mesh.polygons.foreach_set("material_index", np.concatenate(slots).astype(np.int32))
    mesh.polygons.foreach_set("use_smooth", np.ones(len(sizes), dtype=bool))
    edges = np.empty(len(mesh.edges) * 2, dtype=np.int32)
    mesh.edges.foreach_get("vertices", edges)
    edges = edges.reshape(-1, 2).astype(np.int64)
    soft = np.concatenate(soft)
    crease = np.minimum(soft[edges[:, 0]], soft[edges[:, 1]])
    ea, eb, ew = np.concatenate(ea), np.concatenate(eb), np.concatenate(ew)
    if len(ea):
        n = len(verts)
        keys = edges.min(1) * n + edges.max(1)
        order = np.argsort(keys)
        wanted = np.minimum(ea, eb) * n + np.maximum(ea, eb)
        at = np.clip(np.searchsorted(keys[order], wanted), 0, len(keys) - 1)
        hit = keys[order][at] == wanted
        np.maximum.at(crease, order[at[hit]], ew[hit])
    mesh.attributes.new("crease_edge", "FLOAT", "EDGE").data.foreach_set(
        "value", crease.astype(np.float32)
    )
    mesh.attributes.new("sharp_edge", "BOOLEAN", "EDGE").data.foreach_set("value", crease >= 0.99)
    smooth = obj.modifiers.new("Subdivision", "SUBSURF")
    smooth.levels, smooth.render_levels, smooth.use_creases = 0, 1, True
    return obj


# A parking bay along a parking lane, and how near an explicit camera a parked car may stand.
PARKED_BAY_M, PARKED_CLEAR_M = 5.8, 12.0


def build_traffic(layout, ground, collection, seed, lights_on=0.0, blockers=(), camera=None):
    """Illustrative traffic (rendering.TrafficLane): for each lane, vehicles along its centre
    line, heading from its first point to its last, about per_100_m of them every 100 m (at
    most 200), a car at least 8 m from the next and a bike 3 m, each a little off the line and
    on open, level road (see _open_floor), none within 25 m of `camera` (x, y, z). A "car"
    lane has hatchbacks, saloons, estates and crossovers; a "mixed" lane cars and vans and, if
    it is 80 m or more, one city bus 11 m clear of the rest; a "bike" lane cyclists. A parked
    lane parks cars (and vans, on a "mixed" lane) nose to tail in seeded bays, within 0.06 m of
    its line, unlit at dusk and none within PARKED_CLEAR_M of `camera`. Each car and van model
    is built once and shared; one mesh per lane. Returns how many cars, bikes, vans and buses
    were placed."""
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    scene = bpy.context.scene
    blockers = set(blockers)
    riders = _crowd_materials()
    mats = riders + _traffic_materials(lights_on)
    unlit = None  # parked cars' materials at dusk: their lights off
    counts = {"car": 0, "bike": 0, "van": 0, "bus": 0}
    models = {}

    def model(body, variant):
        if (body, variant) not in models:
            rng = random.Random(seed * 1009 + VEHICLE_BODIES.index(body) * 101 + variant * 7 + 5)
            models[body, variant] = _vehicle_template(body, rng)
        return models[body, variant]

    def extent(body, variant):
        """A model's length and the middle of it along its local +y."""
        ys = model(body, variant)["verts"][:, 1]
        return float(ys.max() - ys.min()), float(ys.max() + ys.min()) / 2

    for index, lane in enumerate(layout):
        rng = random.Random(seed * 89 + lane.get("seed", 0) * 151 + index * 13 + 3)
        points = [Vector((x, y, 0.0)) for x, y in lane["points_m"]]
        legs = [(a, b, (b - a).length) for a, b in zip(points, points[1:], strict=False)]
        total = sum(length for *_, length in legs)
        kind = lane["kind"]
        gap = 3.0 if kind == "bike" else 8.0
        want = min(200, round(total * lane.get("per_100_m", 2.0) / 100))
        parked = bool(lane.get("parked"))
        stations = []
        if parked:
            # Bays nose to tail from the lane's start, each taken (by the model chosen for it)
            # or left empty, so that about per_100_m of every 100 m are taken.
            taken = min(1.0, lane.get("per_100_m", 2.0) * PARKED_BAY_M / 100)
            t = rng.uniform(0.2, 1.2)
            while len(stations) < 200:
                body = (
                    "van"
                    if kind == "mixed" and rng.random() < 0.16
                    else rng.choices(VEHICLE_BODIES[:4], (30, 18, 20, 32))[0]
                )
                variant = rng.randrange(2 if body == "van" else 3)
                length, middle = extent(body, variant)
                if t + length > total:
                    break
                if rng.random() < taken:
                    stations.append((t + length / 2 - middle, (body, variant)))
                    t += length + rng.uniform(0.6, 1.4)
                else:
                    t += PARKED_BAY_M + rng.uniform(-0.3, 0.3)
        else:
            if kind == "mixed" and total >= 80.0 and want:
                stations.append((rng.uniform(6.0, total - 6.0), "bus"))
            for _ in range(want * 30):
                if len(stations) >= want:
                    break
                t = rng.uniform(0, total)
                if all(abs(t - u) >= (11.0 if what == "bus" else gap) for u, what in stations):
                    stations.append((t, None))
        placed, spots, bodies = [], [], []
        for t, what in sorted(stations):
            leg = 0
            while leg < len(legs) - 1 and t > legs[leg][2]:
                t -= legs[leg][2]
                leg += 1
            a, b, _ = legs[leg]
            direction = (b - a).normalized()
            across = Vector((-direction.y, direction.x, 0))
            sway = 0.06 if parked else 0.25
            spot = a + direction * t + across * rng.uniform(-sway, sway)
            clear = PARKED_CLEAR_M if parked else 25.0
            if (
                camera is not None
                and (spot.x - camera[0]) ** 2 + (spot.y - camera[1]) ** 2 < clear**2
            ):
                continue
            z = _open_floor(scene, depsgraph, spot.x, spot.y, ground, blockers)
            if z is None:
                continue
            heading = math.atan2(direction.y, direction.x) + rng.uniform(-0.02, 0.02)
            if parked:
                body, variant = what
                shp = model(body, variant)
                share = (1, 30, 4, 3, 2, 2, 1, 1, 0, 0) if body == "van" else CAR_PAINT_SHARE
                paint = SLOT_PAINT + rng.choices(range(len(CAR_PAINTS)), share)[0]
            elif kind == "bike":
                shp, paint = cyclist(rng), 0
            else:
                body = what or (
                    "van"
                    if kind == "mixed" and rng.random() < 0.18
                    else rng.choices(VEHICLE_BODIES[:4], (30, 18, 20, 32))[0]
                )
                shp = model(body, rng.randrange(2 if body == "van" else 1 if body == "bus" else 3))
                share = (1, 30, 4, 3, 2, 2, 1, 1, 0, 0) if body == "van" else CAR_PAINT_SHARE
                paint = SLOT_PAINT + rng.choices(range(len(CAR_PAINTS)), share)[0]
                if body == "bus":  # a white roof over the livery
                    paint = SLOT_PAINT + 1
            placed.append((shp, spot.x, spot.y, z, heading, paint))
            spots += [spot.x, spot.y, z, heading]
            bodies.append(shp.get("body", "bike"))
        if not placed:
            continue
        name = {"car": "cars", "bike": "cyclists", "mixed": "traffic"}[kind]
        lane_mats = mats
        if parked:
            name = "parked cars"
            if lights_on > 0:
                unlit = unlit or riders + _traffic_materials(0.0)
                lane_mats = unlit
        obj = _traffic_object(f"Illustrative {name} {index + 1}", placed, lane_mats, collection)
        obj["TetragonVehicles"] = len(placed)
        obj["TetragonVehicleSpots"] = spots  # x, y, z and heading (radians) of each
        obj["TetragonVehicleBodies"] = " ".join(bodies)
        for body in bodies:
            counts["bike" if kind == "bike" else body if body in ("van", "bus") else "car"] += 1
    return counts


STATUE_FINISHES = {
    # Linear RGB, roughness, metallic.
    "gilt": ((1.0, 0.71, 0.29), 0.26, 1.0),
    "bronze": ((0.16, 0.12, 0.075), 0.42, 1.0),
    "stone": ((0.58, 0.56, 0.51), 0.82, 0.0),
}


def statue_figure(prop, ground, collection, seed):
    """A statue (rendering.CourtyardProp, kind "statue"): a standing human_figure, a man in a
    long coat, his weight on one leg and his arms relaxed, scaled to `height_m`, facing `rotation_deg` (0 along +x) on a
    base `elevation_m` over the ground, cast whole in its `finish`. Bronze darkens to verdigris
    in its folds; gilt keeps a polished sheen with a little tarnish. Returns the object."""
    import numpy as np

    rng = random.Random(seed)
    # A statue's subject is a man in a long coat, the nearest the figures come to a robe:
    # drawn until one is, without a hat, a bag or anything in his hands.
    look = figure_look(rng)
    for _ in range(200):
        if (
            not look["fem"]
            and look["age"] != "child"
            and look.get("outer", {}).get("kind") == "coat"
        ):
            break
        look = figure_look(rng)
    for key in ("bag", "hat", "holding", "phone"):
        look.pop(key, None)
    pose = stand_pose(rng, arms="relaxed")
    verts, cage = human_figure(rng, walking=False, pose=pose, look=look)
    verts = np.asarray(verts, dtype=np.float64)
    verts *= prop.get("height_m", 2.5) / max(float(verts[:, 2].max()), 1e-6)
    x, y = prop["position_m"]
    heading = math.radians(prop.get("rotation_deg", 0.0))
    z = ground + prop.get("elevation_m", 0.0)
    rgb, rough, metal = STATUE_FINISHES[prop.get("finish", "bronze")]
    cast = material(f"Illustrative statue {prop.get('finish', 'bronze')}", rgb, rough, metal)
    nodes, links = cast.node_tree.nodes, cast.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    occlusion = nodes.new("ShaderNodeAmbientOcclusion")
    occlusion.inputs["Distance"].default_value = 0.08
    weathered = nodes.new("ShaderNodeMix")
    weathered.data_type = "RGBA"
    # In its folds: bronze turns to verdigris, gilt to a dull brown, stone to grime.
    folds = {"bronze": (0.08, 0.17, 0.13), "gilt": (0.32, 0.22, 0.09), "stone": (0.22, 0.21, 0.19)}
    links.new(occlusion.outputs["AO"], weathered.inputs[0])
    weathered.inputs[6].default_value = (*folds[prop.get("finish", "bronze")], 1.0)
    weathered.inputs[7].default_value = (*rgb, 1.0)
    links.new(weathered.outputs[2], bsdf.inputs["Base Color"])
    obj = _crowd_object(
        "Illustrative statue", [(x, y, z, heading, verts.astype(np.float32), cage)], collection, []
    )
    obj.data.materials.append(cast)
    obj.data.polygons.foreach_set("material_index", np.zeros(len(obj.data.polygons), np.int32))
    obj["TetragonStatue"] = prop.get("finish", "bronze")
    return obj


def build_courtyard_props(
    layout, ground, collection, seed, mats, photoreal=True, lib=None, lights_on=0.0
):
    """Illustrative Copenhagen courtyard furnishings: granite lawn curbs, photo-scanned picnic
    tables, urban benches, galvanized bicycle racks with parked city bikes, planter boxes with
    botanical shrubs, and cast-iron courtyard lamps."""
    rng = random.Random(seed * 73 + 41)
    # Speckled Danish granite kerb material.
    granite = material("Illustrative courtyard granite", (0.28, 0.28, 0.27), 0.72)
    g_nodes, g_links = granite.node_tree.nodes, granite.node_tree.links
    g_bsdf = g_nodes.get("Principled BSDF")
    g_geom = g_nodes.new("ShaderNodeNewGeometry")
    g_vor = g_nodes.new("ShaderNodeTexVoronoi")
    g_vor.inputs["Scale"].default_value = 95.0
    g_links.new(g_geom.outputs["Position"], g_vor.inputs["Vector"])
    g_ramp = g_nodes.new("ShaderNodeValToRGB")
    g_ramp.color_ramp.elements[0].color = (0.10, 0.10, 0.098, 1)
    g_ramp.color_ramp.elements[1].color = (0.24, 0.238, 0.230, 1)
    g_links.new(g_vor.outputs["Distance"], g_ramp.inputs[0])
    g_links.new(g_ramp.outputs["Color"], g_bsdf.inputs["Base Color"])
    g_bump = g_nodes.new("ShaderNodeBump")
    g_bump.inputs["Distance"].default_value = 0.0025
    g_bump.inputs["Strength"].default_value = 0.45
    g_links.new(g_vor.outputs["Distance"], g_bump.inputs["Height"])
    g_links.new(g_bump.outputs["Normal"], g_bsdf.inputs["Normal"])

    timber = material("Illustrative courtyard oak", (0.27, 0.165, 0.082), 0.48)
    timber.node_tree.nodes.get("Principled BSDF").inputs["Coat Weight"].default_value = 0.18
    galv = galvanised("Illustrative courtyard steel")
    dark_steel = material("Illustrative bench steel", (0.042, 0.046, 0.048), 0.34, 0.35)
    corten = material("Illustrative planter timber", (0.16, 0.105, 0.065), 0.76)
    soil = material("Illustrative courtyard soil", (0.025, 0.020, 0.012), 1.0)
    tire_mat = material("Illustrative bike tire", (0.025, 0.025, 0.026), 0.82)
    rim_mat = material("Illustrative bike alloy", (0.58, 0.59, 0.60), 0.25, 0.90)
    saddle_mat = material("Illustrative bike saddle", (0.18, 0.085, 0.038), 0.45)
    frame_mats = [
        material(f"Illustrative bike frame {i}", c, 0.22, 0.35)
        for i, c in enumerate(
            [
                (0.022, 0.024, 0.026),  # matte black
                (0.028, 0.082, 0.048),  # forest green
                (0.025, 0.048, 0.095),  # dark navy
                (0.58, 0.54, 0.45),  # cream
                (0.16, 0.032, 0.042),  # burgundy
                (0.065, 0.11, 0.15),  # slate blue
            ]
        )
    ]
    for fm in frame_mats:
        fm.node_tree.nodes.get("Principled BSDF").inputs["Coat Weight"].default_value = 0.55
        fm.node_tree.nodes.get("Principled BSDF").inputs["Coat Roughness"].default_value = 0.12
    shrub_mats = [
        leaf_material(f"Courtyard shrub {i}", c, 0.44, 0.28, photoreal)
        for i, c in enumerate([(0.038, 0.095, 0.020), (0.080, 0.165, 0.035), (0.135, 0.225, 0.050)])
    ]

    for idx, prop in enumerate(layout):
        kind = prop["kind"]
        if kind == "curb":
            pts = prop["points_m"]
            w, h = prop.get("width_m", 0.14), prop.get("height_m", 0.09)
            pairs = list(zip(pts, pts[1:], strict=False))
            if prop.get("closed", True) and len(pts) >= 3:
                pairs.append((pts[-1], pts[0]))
            for j, (a, b) in enumerate(pairs):
                seg_len = math.dist(a, b)
                if seg_len < 0.05:
                    continue
                ang = math.atan2(b[1] - a[1], b[0] - a[0])
                mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
                obj = box(
                    f"Illustrative courtyard curb {idx}.{j}",
                    (0, 0, 0),
                    (seg_len + w, w, h),
                    granite,
                    collection,
                )
                obj.location = (mx, my, ground + h / 2 - 0.01)
                obj.rotation_euler.z = ang
                bev = obj.modifiers.new("Bevel", "BEVEL")
                bev.width, bev.segments = 0.008, 2
            continue

        px, py = prop["position_m"]
        rot = math.radians(prop.get("rotation_deg", 0.0))
        ca, sa = math.cos(rot), math.sin(rot)

        def to_world(lx, ly, lz, px=px, py=py, ca=ca, sa=sa):
            return (px + lx * ca - ly * sa, py + lx * sa + ly * ca, ground + lz)

        def part(name, lx, ly, lz, size, mat, tilt_x=0.0, rot=rot):
            obj = box(f"Illustrative courtyard {name}", (0, 0, 0), size, mat, collection)
            obj.location = to_world(lx, ly, lz)
            obj.rotation_euler = (tilt_x, 0.0, rot)
            bev = obj.modifiers.new("Bevel", "BEVEL")
            bev.width, bev.segments = 0.004, 2
            return obj

        if kind == "picnic_table":
            if lib is not None:
                lib.instance(
                    "wooden_picnic_table",
                    f"Illustrative scanned picnic {idx}",
                    (px, py, ground),
                    rotation_z=rot + math.pi / 2,
                    scale=0.68,
                    collection=collection,
                )
                continue
            # Classic Danish bord-bænkesæt (1.80 m long, 5 tabletop planks + 2 benches + steel A-frames).
            length = 1.80
            for i in range(5):
                part(
                    f"picnic top {idx}.{i}",
                    0.0,
                    -0.30 + i * 0.15,
                    0.74,
                    (length, 0.135, 0.04),
                    timber,
                )
            for side in (-1, 1):
                for j in (-0.075, 0.075):
                    part(
                        f"picnic bench {idx}.{side}.{j}",
                        0.0,
                        side * 0.62 + j,
                        0.45,
                        (length, 0.135, 0.04),
                        timber,
                    )
            for end in (-0.64, 0.64):
                part(f"picnic tie {idx}.{end}", end, 0.0, 0.42, (0.045, 1.48, 0.045), galv)
                part(f"picnic top rail {idx}.{end}", end, 0.0, 0.70, (0.045, 0.72, 0.045), galv)
                for side in (-1, 1):
                    verts, faces = [], []
                    _append_tube(
                        verts,
                        faces,
                        to_world(end, side * 0.66, 0.0),
                        to_world(end, side * 0.24, 0.71),
                        0.022,
                        0.022,
                        segs=6,
                    )
                    mesh_object(
                        f"Illustrative courtyard leg {idx}.{end}.{side}",
                        verts,
                        faces,
                        galv,
                        collection,
                    )

        elif kind == "bench":
            if lib is not None:
                bench_parts = (
                    "arm_rest_01",
                    "arm_rest_02",
                    "back_support_l",
                    "back_support_r",
                    "crossbar",
                    "legs_double",
                    "legs_single",
                    "seat",
                    "seat_back",
                )
                lib.instance(
                    "modular_street_seating",
                    f"Illustrative scanned bench {idx}",
                    (px, py, ground),
                    rotation_z=rot,
                    scale=0.82,
                    collection=collection,
                    keep_meshes=bench_parts,
                )
                continue
            length = 1.65
            for i in range(4):
                part(
                    f"bench seat {idx}.{i}",
                    0.0,
                    -0.15 + i * 0.10,
                    0.45,
                    (length, 0.085, 0.032),
                    timber,
                )
            for i in range(3):
                part(
                    f"bench back {idx}.{i}",
                    0.0,
                    -0.24 - i * 0.02,
                    0.59 + i * 0.105,
                    (length, 0.030, 0.085),
                    timber,
                    tilt_x=-0.18,
                )
            for end in (-0.64, 0.64):
                for y in (-0.18, 0.18):
                    part(f"bench leg {idx}.{end}.{y}", end, y, 0.22, (0.04, 0.04, 0.44), dark_steel)
                part(f"bench arm {idx}.{end}", end, 0.0, 0.43, (0.04, 0.44, 0.04), dark_steel)
                part(
                    f"bench post {idx}.{end}",
                    end,
                    -0.24,
                    0.66,
                    (0.035, 0.035, 0.46),
                    dark_steel,
                    tilt_x=-0.18,
                )

        elif kind == "statue":
            statue_figure(prop, ground, collection, seed * 101 + idx)

        elif kind == "street_lamp":
            if lib is not None:
                _, size = lib.instance(
                    "street_lamp_01",
                    f"Illustrative courtyard lamp {idx}",
                    (px, py, ground),
                    rotation_z=rot,
                    scale=0.88,
                    collection=collection,
                )
                if size and lights_on > 0:
                    # Lit at dusk: a warm point light in the lantern, under its cap.
                    glow = bpy.data.lights.new(f"Illustrative lamp light {idx}", "POINT")
                    glow.energy = 220.0
                    glow.color = (1.0, 0.74, 0.46)
                    glow.shadow_soft_size = 0.12
                    light = bpy.data.objects.new(f"Illustrative lamp light {idx}", glow)
                    light.location = (px, py, ground + size[2] * 0.88 - 0.38)
                    collection.objects.link(light)
                    bulb = material(f"Illustrative lamp bulb {idx}", (1.0, 0.85, 0.65), 0.4)
                    bulb_bsdf = bulb.node_tree.nodes.get("Principled BSDF")
                    bulb_bsdf.inputs["Emission Color"].default_value = (1.0, 0.76, 0.48, 1.0)
                    bulb_bsdf.inputs["Emission Strength"].default_value = 120.0
                    bpy.ops.mesh.primitive_uv_sphere_add(
                        radius=0.11, segments=12, ring_count=8, location=light.location
                    )
                    globe = bpy.context.active_object
                    globe.name = f"Illustrative lamp bulb {idx}"
                    globe.data.materials.append(bulb)
                    for coll in list(globe.users_collection):
                        coll.objects.unlink(globe)
                    collection.objects.link(globe)
            else:
                street_lamp_post(idx, to_world, collection, lights_on)

        elif kind == "trash_can":
            if lib is not None:
                lib.instance(
                    "metal_trash_can",
                    f"Illustrative courtyard bin {idx}",
                    (px, py, ground),
                    rotation_z=rot,
                    scale=0.88,
                    collection=collection,
                    keep_meshes=(
                        "metal_trash_can",
                        "metal_trash_can_handle_left",
                        "metal_trash_can_handle_right",
                        "metal_trash_can_lid",
                    ),
                )
            else:
                street_bin(idx, to_world, rot, prop.get("width_m", 0.14), collection, rng)

        elif kind == "drain":
            # Flush cast-iron Danish courtyard stormwater drain grate.
            iron = material(f"Illustrative drain iron {idx}", (0.055, 0.058, 0.060), 0.52, 0.74)
            part(f"drain rim {idx}", 0.0, 0.0, 0.005, (0.36, 0.36, 0.012), iron)
            for bi in range(-3, 4):
                part(
                    f"drain bar {idx}.{bi}",
                    bi * 0.044,
                    0.0,
                    0.012,
                    (0.014, 0.31, 0.006),
                    dark_steel,
                )

        elif kind == "planter":
            if lib is not None:
                lib.instance(
                    "planter_box_01",
                    f"Illustrative scanned planter {idx}",
                    (px, py, ground),
                    rotation_z=rot,
                    scale=1.05,
                    collection=collection,
                )
                part(f"planter soil {idx}", 0.0, 0.0, 0.38, (0.86, 0.36, 0.04), soil)
                for sx in (-0.22, 0.04, 0.26):
                    lib.instance(
                        "shrub_04",
                        f"Illustrative planter shrub {idx}.{sx}",
                        to_world(sx, rng.uniform(-0.04, 0.04), 0.36),
                        rotation_z=rng.uniform(0, 2 * math.pi),
                        scale=rng.uniform(1.4, 2.0),
                        collection=collection,
                    )
                continue
            w, h = prop.get("width_m", 0.90), prop.get("height_m", 0.55)
            part(f"planter box {idx}", 0.0, 0.0, h / 2, (w, w, h), corten)
            part(f"planter rim {idx}", 0.0, 0.0, h + 0.015, (w + 0.04, w + 0.04, 0.03), dark_steel)
            part(f"planter soil {idx}", 0.0, 0.0, h - 0.02, (w - 0.06, w - 0.06, 0.04), soil)
            for _ in range(3):
                ox, oy = rng.uniform(-w * 0.22, w * 0.22), rng.uniform(-w * 0.22, w * 0.22)
                foliage(
                    to_world(ox, oy, h + rng.uniform(0.24, 0.44)),
                    (w * 0.34, w * 0.34, rng.uniform(0.26, 0.46)),
                    750,
                    rng,
                    shrub_mats,
                    collection,
                )

        elif kind == "bike_rack":
            n_slots = prop.get("count", 5)
            spacing = 0.62
            rack_len = (n_slots - 1) * spacing + 0.50
            part(f"rack rail {idx}", 0.0, 0.0, 0.025, (rack_len, 0.08, 0.035), galv)
            r_verts, r_faces = [], []
            for s in range(n_slots):
                sx = (s - (n_slots - 1) / 2) * spacing
                for dy in (-0.08, 0.08):
                    _append_tube(
                        r_verts,
                        r_faces,
                        to_world(sx + dy, -0.18, 0.02),
                        to_world(sx + dy, -0.18, 0.46),
                        0.012,
                        0.012,
                        6,
                    )
                _append_tube(
                    r_verts,
                    r_faces,
                    to_world(sx - 0.08, -0.18, 0.46),
                    to_world(sx + 0.08, -0.18, 0.46),
                    0.012,
                    0.012,
                    6,
                )
            mesh_object(
                f"Illustrative courtyard rack hoops {idx}", r_verts, r_faces, galv, collection
            )

            # Populate ~70% of slots with realistic minimalist Danish city bikes.
            for s in range(n_slots):
                if rng.random() > 0.72:
                    continue
                sx = (s - (n_slots - 1) / 2) * spacing + rng.uniform(-0.04, 0.04)
                sy = 0.52 + rng.uniform(-0.08, 0.08)
                yaw = rot + math.pi / 2 + rng.uniform(-0.14, 0.14)
                lean = rng.uniform(-0.10, 0.10)
                cy, sy_ = math.cos(yaw), math.sin(yaw)
                cl, sl = math.cos(lean), math.sin(lean)
                bx0, by0, _ = to_world(sx, sy, 0.0)

                def bp(x, y, z, bx0=bx0, by0=by0, cy=cy, sy_=sy_, cl=cl, sl=sl):
                    ly = y * cl - z * sl
                    lz = y * sl + z * cl
                    return (bx0 + x * cy - ly * sy_, by0 + x * sy_ + ly * cy, ground + lz)

                f_mat = frame_mats[rng.randrange(len(frame_mats))]
                t_verts, t_faces = [], []
                m_verts, m_faces = [], []
                f_verts, f_faces = [], []
                w_norm = Vector((-sy_ * cl, cy * cl, sl))
                # Rear & front wheels (tires + alloy rims + thin spokes).
                for wx in (-0.52, 0.52):
                    wc = bp(wx, 0.0, 0.34)
                    _append_torus(t_verts, t_faces, wc, 0.32, 0.022, w_norm, 22, 6)
                    _append_torus(m_verts, m_faces, wc, 0.295, 0.010, w_norm, 22, 6)
                    for sp in range(8):
                        sa_ = sp * math.pi / 4
                        p_rim = bp(wx + 0.29 * math.cos(sa_), 0.0, 0.34 + 0.29 * math.sin(sa_))
                        _append_tube(m_verts, m_faces, wc, p_rim, 0.0025, 0.0025, 4)
                # Classic Danish city frame tubes.
                bb = bp(-0.08, 0.0, 0.28)
                seat_top = bp(-0.18, 0.0, 0.78)
                head_bot = bp(0.41, 0.0, 0.62)
                head_top = bp(0.37, 0.0, 0.84)
                stem_top = bp(0.36, 0.0, 0.99)
                rear_ax = bp(-0.52, 0.0, 0.34)
                front_ax = bp(0.52, 0.0, 0.34)
                for a, b, r in (
                    (bb, seat_top, 0.016),
                    (bb, head_bot, 0.017),
                    (seat_top, head_top, 0.014),
                    (head_bot, head_top, 0.017),
                    (bb, rear_ax, 0.011),
                    (seat_top, rear_ax, 0.010),
                    (head_bot, front_ax, 0.012),
                ):
                    _append_tube(f_verts, f_faces, a, b, r, r, 6)
                # Swept handlebars & seatpost in alloy.
                _append_tube(m_verts, m_faces, head_top, stem_top, 0.012, 0.012, 6)
                _append_tube(m_verts, m_faces, seat_top, bp(-0.20, 0.0, 0.89), 0.012, 0.012, 6)
                for side in (-1, 1):
                    mid_h = bp(0.35, side * 0.16, 0.99)
                    grip = bp(0.22, side * 0.26, 0.97)
                    _append_tube(m_verts, m_faces, stem_top, mid_h, 0.010, 0.010, 6)
                    _append_tube(m_verts, m_faces, mid_h, grip, 0.011, 0.011, 6)
                # Leather saddle.
                s_obj = box(
                    f"Illustrative bike saddle {idx}.{s}",
                    (0, 0, 0),
                    (0.24, 0.14, 0.045),
                    saddle_mat,
                    collection,
                )
                s_obj.location = bp(-0.21, 0.0, 0.91)
                s_obj.rotation_euler = (lean, 0.0, yaw)
                for name_s, vs, fs, m_s in (
                    (f"bike tires {idx}.{s}", t_verts, t_faces, tire_mat),
                    (f"bike alloy {idx}.{s}", m_verts, m_faces, rim_mat),
                    (f"bike frame {idx}.{s}", f_verts, f_faces, f_mat),
                ):
                    o_b = mesh_object("Illustrative " + name_s, vs, fs, m_s, collection)
                    for poly in o_b.data.polygons:
                        poly.use_smooth = True

        elif kind == "cargo_bike":
            # Iconic Danish Christiania 3-wheel cargo bike (ladcykel) with beveled plywood cargo
            # box, alloy corner trim, 3 spoked wheels, step-through frame & Brooks leather saddle.
            box_col = (0.17, 0.105, 0.052) if rng.random() < 0.65 else (0.025, 0.028, 0.030)
            box_mat = material(f"Illustrative cargo box {idx}", box_col, 0.56)
            box_mat.node_tree.nodes.get("Principled BSDF").inputs[
                "Coat Weight"
            ].default_value = 0.12
            f_mat = frame_mats[rng.randrange(len(frame_mats))]
            t_v, t_f, m_v, m_f, fr_v, fr_f = [], [], [], [], [], []
            w_norm = Vector((-sa, ca, 0.0))
            # Two front cargo wheels (r=0.23 m) & one larger rear drive wheel (r=0.30 m).
            for wx, wy, wr in ((0.46, -0.37, 0.23), (0.46, 0.37, 0.23), (-0.64, 0.0, 0.30)):
                wc = to_world(wx, wy, wr + 0.02)
                _append_torus(t_v, t_f, wc, wr, 0.022, w_norm, 20, 6)
                _append_torus(m_v, m_f, wc, wr - 0.024, 0.010, w_norm, 20, 6)
                for sp in range(8):
                    ang_s = sp * math.pi / 4
                    pr = to_world(
                        wx + (wr - 0.026) * math.cos(ang_s),
                        wy,
                        wr + 0.02 + (wr - 0.026) * math.sin(ang_s),
                    )
                    _append_tube(m_v, m_f, wc, pr, 0.0025, 0.0025, 4)
            # Front axle & bumper rail + classic step-through rear triangle & handlebars.
            _append_tube(
                fr_v, fr_f, to_world(0.46, -0.37, 0.25), to_world(0.46, 0.37, 0.25), 0.015, 0.015, 6
            )
            _append_tube(
                fr_v, fr_f, to_world(0.94, -0.33, 0.38), to_world(0.94, 0.33, 0.38), 0.013, 0.013, 6
            )
            _append_tube(
                fr_v, fr_f, to_world(0.06, 0.0, 0.30), to_world(-0.16, 0.0, 0.28), 0.020, 0.020, 6
            )
            _append_tube(
                fr_v, fr_f, to_world(-0.16, 0.0, 0.28), to_world(-0.32, 0.0, 0.80), 0.017, 0.017, 6
            )
            _append_tube(
                fr_v, fr_f, to_world(-0.16, 0.0, 0.28), to_world(-0.64, 0.0, 0.32), 0.013, 0.012, 6
            )
            _append_tube(
                fr_v, fr_f, to_world(-0.32, 0.0, 0.80), to_world(-0.64, 0.0, 0.32), 0.011, 0.011, 6
            )
            # Swept cargo handlebar bolted across rear of wooden box.
            for side in (-1, 1):
                _append_tube(
                    m_v,
                    m_f,
                    to_world(0.06, side * 0.28, 0.82),
                    to_world(-0.08, side * 0.28, 0.94),
                    0.011,
                    0.011,
                    6,
                )
            _append_tube(
                m_v, m_f, to_world(-0.08, -0.28, 0.94), to_world(-0.08, 0.28, 0.94), 0.012, 0.012, 6
            )
            _append_tube(
                m_v, m_f, to_world(-0.32, 0.0, 0.80), to_world(-0.34, 0.0, 0.92), 0.013, 0.013, 6
            )
            # Beveled wooden front cargo box (floor + 4 walls + aluminum corner trims).
            part(f"cargo floor {idx}", 0.48, 0.0, 0.30, (0.86, 0.62, 0.03), timber)
            part(f"cargo front {idx}", 0.90, 0.0, 0.56, (0.028, 0.62, 0.50), box_mat)
            part(f"cargo back {idx}", 0.06, 0.0, 0.58, (0.028, 0.62, 0.54), box_mat)
            for side in (-1, 1):
                part(
                    f"cargo side {idx}.{side}",
                    0.48,
                    side * 0.305,
                    0.57,
                    (0.86, 0.028, 0.52),
                    box_mat,
                )
                part(
                    f"cargo trim {idx}.{side}",
                    0.48,
                    side * 0.31,
                    0.83,
                    (0.88, 0.036, 0.026),
                    rim_mat,
                )
            part(f"cargo saddle {idx}", -0.35, 0.0, 0.94, (0.25, 0.16, 0.05), saddle_mat)
            for name_s, vs, fs, m_s in (
                (f"cargo tires {idx}", t_v, t_f, tire_mat),
                (f"cargo alloy {idx}", m_v, m_f, rim_mat),
                (f"cargo frame {idx}", fr_v, fr_f, f_mat),
            ):
                oc = mesh_object("Illustrative " + name_s, vs, fs, m_s, collection)
                for poly in oc.data.polygons:
                    poly.use_smooth = True

        elif kind == "bollard":
            # Classic Copenhagen cast-iron plaza bollard (Københavner-pullert); count > 1 lays an
            # aligned street-edge row spaced by width_m along local +X.
            n_bol = prop.get("count", 1)
            step = prop.get("width_m", 2.4) if n_bol > 1 else 0.0
            bol_mat = material(
                f"Illustrative bollard iron {idx}", (0.042, 0.046, 0.050), 0.40, 0.68
            )
            bol_mat["TetragonRole"] = "metal"
            b_verts, b_faces = [], []
            for bi in range(n_bol):
                ox = (bi - (n_bol - 1) / 2) * step
                # Profile rings: stepped plinth base -> tapered fluted shaft -> double collar -> dome.
                profile = (
                    (0.00, 0.095),
                    (0.08, 0.092),
                    (0.11, 0.078),
                    (0.70, 0.064),
                    (0.73, 0.074),
                    (0.76, 0.060),
                    (0.80, 0.070),
                    (0.84, 0.064),
                    (0.88, 0.048),
                    (0.91, 0.022),
                    (0.92, 0.004),
                )
                for (z0, r0), (z1, r1) in zip(profile, profile[1:], strict=False):
                    _append_tube(
                        b_verts, b_faces, to_world(ox, 0.0, z0), to_world(ox, 0.0, z1), r0, r1, 14
                    )
            ob = mesh_object(f"Illustrative bollards {idx}", b_verts, b_faces, bol_mat, collection)
            for poly in ob.data.polygons:
                poly.use_smooth = True

        elif kind == "traffic_light":
            # Authentic Copenhagen dark-charcoal cantilevered traffic signal gantry with hooded
            # red/amber/green Fresnel lenses & pedestrian signal box.
            pole_mat = material(
                f"Illustrative signal steel {idx}", (0.075, 0.082, 0.086), 0.38, 0.62
            )
            hood_mat = material(
                f"Illustrative signal housing {idx}", (0.025, 0.028, 0.030), 0.42, 0.25
            )
            p_v, p_f = [], []
            _append_tube(p_v, p_f, to_world(0, 0, 0.0), to_world(0, 0, 0.22), 0.14, 0.11, 12)
            _append_tube(p_v, p_f, to_world(0, 0, 0.22), to_world(0, 0, 5.45), 0.088, 0.062, 12)
            _append_tube(p_v, p_f, to_world(0, 0, 5.20), to_world(2.65, 0, 5.20), 0.058, 0.045, 10)
            op = mesh_object(f"Illustrative signal mast {idx}", p_v, p_f, pole_mat, collection)
            for poly in op.data.polygons:
                poly.use_smooth = True
            # Signal head boxes (main cantilevered + pole-side repeater) + hooded Fresnel lenses.
            lens_specs = (
                ((0.72, 0.04, 0.02), 1.8 if idx % 2 == 0 else 0.0),  # red
                ((0.78, 0.42, 0.02), 0.0),  # amber
                ((0.03, 0.62, 0.18), 0.0 if idx % 2 == 0 else 2.2),  # green
            )
            lens_mats = []
            for li, (col_l, em_l) in enumerate(lens_specs):
                lm = material(f"Illustrative signal lens {idx}.{li}", col_l, 0.12)
                bs = lm.node_tree.nodes.get("Principled BSDF")
                if em_l > 0:
                    bs.inputs["Emission Color"].default_value = (*col_l, 1.0)
                    bs.inputs["Emission Strength"].default_value = em_l
                lens_mats.append(lm)
            for hx, hz in ((2.15, 4.75), (0.0, 2.75)):
                part(f"signal box {idx}.{hx}", hx, 0.0, hz, (0.30, 0.26, 0.92), hood_mat)
                for li, dz in enumerate((0.28, 0.0, -0.28)):
                    part(
                        f"signal visor {idx}.{hx}.{li}",
                        hx,
                        0.18,
                        hz + dz + 0.07,
                        (0.20, 0.20, 0.02),
                        hood_mat,
                    )
                    lv, lf = [], []
                    _append_tube(
                        lv,
                        lf,
                        to_world(hx, 0.12, hz + dz),
                        to_world(hx, 0.15, hz + dz),
                        0.095,
                        0.095,
                        12,
                    )
                    mesh_object(
                        f"Illustrative signal lens {idx}.{hx}.{li}",
                        lv,
                        lf,
                        lens_mats[li],
                        collection,
                    )

        elif kind == "cafe_set":
            # Copenhagen summer outdoor bistro table, 3 organically rotated chairs & backlit canvas parasol.
            canv_col = (0.74, 0.69, 0.59) if idx % 2 == 0 else (0.075, 0.145, 0.105)
            canv_mat = material(f"Illustrative parasol canvas {idx}", canv_col, 0.84)
            if photoreal:
                cn, cl = canv_mat.node_tree.nodes, canv_mat.node_tree.links
                c_bsdf = cn.get("Principled BSDF")
                c_trans = cn.new("ShaderNodeBsdfTranslucent")
                c_trans.inputs["Color"].default_value = (*canv_col, 1.0)
                c_mix = cn.new("ShaderNodeMixShader")
                c_mix.inputs["Fac"].default_value = 0.26
                cl.new(c_bsdf.outputs["BSDF"], c_mix.inputs[1])
                cl.new(c_trans.outputs["BSDF"], c_mix.inputs[2])
                cl.new(c_mix.outputs["Shader"], cn.get("Material Output").inputs["Surface"])
            marble = material(f"Illustrative cafe marble {idx}", (0.64, 0.61, 0.56), 0.26)
            tv, tf = [], []
            _append_tube(tv, tf, to_world(0, 0, 0.0), to_world(0, 0, 0.04), 0.26, 0.18, 14)
            _append_tube(tv, tf, to_world(0, 0, 0.04), to_world(0, 0, 0.72), 0.035, 0.032, 10)
            _append_tube(tv, tf, to_world(0, 0, 0.72), to_world(0, 0, 2.46), 0.022, 0.018, 10)
            ot = mesh_object(f"Illustrative cafe stand {idx}", tv, tf, dark_steel, collection)
            for poly in ot.data.polygons:
                poly.use_smooth = True
            # Round bistro tabletop.
            top_v, top_f = [], []
            _append_tube(top_v, top_f, to_world(0, 0, 0.71), to_world(0, 0, 0.745), 0.42, 0.42, 20)
            # Cap top disc
            c_idx = len(top_v)
            top_v.append(to_world(0, 0, 0.746))
            for k in range(20):
                a0 = 2 * math.pi * k / 20
                top_v.append(to_world(0.42 * math.cos(a0), 0.42 * math.sin(a0), 0.746))
            for k in range(20):
                top_f.append((c_idx, c_idx + 1 + k, c_idx + 1 + (k + 1) % 20))
            mesh_object(f"Illustrative cafe top {idx}", top_v, top_f, marble, collection)
            # 3 bistro chairs rotated naturally around table (subtle human asymmetry!).
            for ci in range(3):
                ca_i = ci * (2 * math.pi / 3) + rng.uniform(-0.26, 0.26)
                cd = rng.uniform(0.62, 0.76)
                cx_l, cy_l = math.cos(ca_i) * cd, math.sin(ca_i) * cd
                c_rot = rot + ca_i + math.pi / 2 + rng.uniform(-0.22, 0.22)
                part(
                    f"cafe seat {idx}.{ci}",
                    cx_l,
                    cy_l,
                    0.45,
                    (0.40, 0.38, 0.032),
                    timber,
                    rot=c_rot,
                )
                part(
                    f"cafe back {idx}.{ci}",
                    cx_l + math.cos(ca_i) * 0.17,
                    cy_l + math.sin(ca_i) * 0.17,
                    0.72,
                    (0.40, 0.028, 0.24),
                    timber,
                    rot=c_rot,
                )
                for ldx in (-0.16, 0.16):
                    for ldy in (-0.15, 0.15):
                        lx_c = (
                            cx_l
                            + ldx * math.cos(ca_i + math.pi / 2)
                            - ldy * math.sin(ca_i + math.pi / 2)
                        )
                        ly_c = (
                            cy_l
                            + ldx * math.sin(ca_i + math.pi / 2)
                            + ldy * math.cos(ca_i + math.pi / 2)
                        )
                        part(
                            f"cafe leg {idx}.{ci}.{ldx}.{ldy}",
                            lx_c,
                            ly_c,
                            0.22,
                            (0.022, 0.022, 0.44),
                            dark_steel,
                            rot=c_rot,
                        )
            # Octagonal summer parasol canopy with subtle scalloped fabric sag.
            pv, pf = [to_world(0, 0, 2.52)], []
            r_par = 1.28
            for k in range(16):
                a_p = 2 * math.pi * k / 16
                is_rib = k % 2 == 0
                r_k = r_par if is_rib else r_par * 0.94
                z_k = 2.08 if is_rib else 2.13
                pv.append(to_world(r_k * math.cos(a_p), r_k * math.sin(a_p), z_k))
            for k in range(16):
                pf.append((0, 1 + k, 1 + (k + 1) % 16))
            # Short valance skirt around perimeter
            sk_off = len(pv)
            for k in range(16):
                a_p = 2 * math.pi * k / 16
                r_k = r_par if k % 2 == 0 else r_par * 0.94
                z_k = 1.94 if k % 2 == 0 else 1.98
                pv.append(to_world(r_k * math.cos(a_p), r_k * math.sin(a_p), z_k))
            for k in range(16):
                nk = (k + 1) % 16
                pf.append((1 + k, 1 + nk, sk_off + nk, sk_off + k))
            op_c = mesh_object(f"Illustrative cafe parasol {idx}", pv, pf, canv_mat, collection)
            for poly in op_c.data.polygons:
                poly.use_smooth = True

        elif kind == "flagpole":
            # Monumental Nordic flagpole with tapered white mast, gilded orb & wind-rippled 3D Dannebrog.
            mast_h = prop.get("height_m", 9.5)
            if mast_h < 2.5:
                mast_h = 9.5
            mast_mat = material(f"Illustrative flagpole mast {idx}", (0.76, 0.75, 0.72), 0.34)
            orb_mat = material(f"Illustrative flagpole gold {idx}", (0.68, 0.48, 0.14), 0.22, 0.92)
            red_mat = material(f"Illustrative flag red {idx}", (0.44, 0.032, 0.038), 0.76)
            wht_mat = material(f"Illustrative flag white {idx}", (0.78, 0.76, 0.72), 0.78)
            if photoreal:
                for fm, col_f in (
                    (red_mat, (0.58, 0.05, 0.06, 1.0)),
                    (wht_mat, (0.85, 0.83, 0.80, 1.0)),
                ):
                    fn, fl = fm.node_tree.nodes, fm.node_tree.links
                    fb = fn.get("Principled BSDF")
                    ft = fn.new("ShaderNodeBsdfTranslucent")
                    ft.inputs["Color"].default_value = col_f
                    fmx = fn.new("ShaderNodeMixShader")
                    fmx.inputs["Fac"].default_value = 0.28
                    fl.new(fb.outputs["BSDF"], fmx.inputs[1])
                    fl.new(ft.outputs["BSDF"], fmx.inputs[2])
                    fl.new(fmx.outputs["Shader"], fn.get("Material Output").inputs["Surface"])
            mv, mf = [], []
            _append_tube(mv, mf, to_world(0, 0, 0.0), to_world(0, 0, 0.45), 0.12, 0.095, 10)
            _append_tube(mv, mf, to_world(0, 0, 0.45), to_world(0, 0, mast_h), 0.075, 0.034, 12)
            om = mesh_object(f"Illustrative flagpole {idx}", mv, mf, mast_mat, collection)
            for poly in om.data.polygons:
                poly.use_smooth = True
            ov, of = [], []
            _append_tube(
                ov, of, to_world(0, 0, mast_h), to_world(0, 0, mast_h + 0.14), 0.055, 0.055, 10
            )
            mesh_object(f"Illustrative flagpole orb {idx}", ov, of, orb_mat, collection)
            # Sculpted wind-billowing 3D Dannebrog cloth mesh (2.2 m x 1.45 m).
            fl_len, fl_h = 2.25, 1.45
            nx_f, nz_f = 18, 10
            fv, ff, fmids = [], [], []
            phase = rng.uniform(0, 2 * math.pi)
            for iz in range(nz_f + 1):
                vz = iz / nz_f
                for ix in range(nx_f + 1):
                    ux = ix / nx_f
                    amp = 0.16 * (ux**1.15)
                    wy = math.sin(ux * 6.5 + vz * 1.4 + phase) * amp
                    droop = -0.22 * (ux**1.4)
                    fv.append(
                        to_world(0.05 + ux * fl_len, wy, mast_h - 0.18 - fl_h * (1.0 - vz) + droop)
                    )
            for iz in range(nz_f):
                for ix in range(nx_f):
                    a = iz * (nx_f + 1) + ix
                    ff.append((a, a + 1, a + nx_f + 2, a + nx_f + 1))
                    uc, vc = (ix + 0.5) / nx_f, (iz + 0.5) / nz_f
                    is_cross = (0.28 <= uc <= 0.40) or (0.42 <= vc <= 0.58)
                    fmids.append(1 if is_cross else 0)
            ofl = mesh_object(f"Illustrative flagpole cloth {idx}", fv, ff, red_mat, collection)
            ofl.data.materials.append(wht_mat)
            for poly, mi in zip(ofl.data.polygons, fmids, strict=True):
                poly.material_index = mi
                poly.use_smooth = True

        elif kind == "kiosk":
            # Historic 1900s Copenhagen hexagonal/octagonal copper-cupola plaza kiosk (Københavnerkiosk).
            k_green = material(f"Illustrative kiosk green {idx}", (0.048, 0.098, 0.068), 0.44)
            k_cop = material(f"Illustrative kiosk copper {idx}", (0.14, 0.28, 0.21), 0.52, 0.36)
            k_cop["TetragonRole"] = "zinc"
            k_glass = material(f"Illustrative kiosk glass {idx}", (0.025, 0.032, 0.038), 0.03)
            k_glass.node_tree.nodes.get("Principled BSDF").inputs["Coat Weight"].default_value = 1.0
            k_gold = material(f"Illustrative kiosk gold {idx}", (0.68, 0.48, 0.14), 0.22, 0.92)
            r_k = 1.18
            # Granite octagonal plinth -> panelled green base -> dark glazed drum -> cornice -> ogee cupola!
            for label, z0, z1, r0, r1, mat_k in (
                ("plinth", 0.0, 0.22, r_k + 0.08, r_k + 0.06, granite),
                ("wainscot", 0.22, 1.18, r_k, r_k, k_green),
                ("glass", 1.18, 2.55, r_k - 0.04, r_k - 0.04, k_glass),
                ("frieze", 2.55, 2.88, r_k + 0.02, r_k + 0.05, k_green),
                ("eave", 2.88, 3.04, r_k + 0.24, r_k + 0.20, k_cop),
                ("cupola_a", 3.04, 3.65, r_k + 0.18, r_k * 0.62, k_cop),
                ("cupola_b", 3.65, 4.18, r_k * 0.62, r_k * 0.22, k_cop),
                ("cupola_c", 4.18, 4.55, r_k * 0.22, 0.04, k_cop),
                ("finial", 4.55, 5.05, 0.05, 0.015, k_gold),
            ):
                kv, kf = [], []
                _append_tube(kv, kf, to_world(0, 0, z0), to_world(0, 0, z1), r0, r1, 8)
                mesh_object(f"Illustrative kiosk {label} {idx}", kv, kf, mat_k, collection)
            # 8 corner pilasters framing the kiosk windows.
            pv_k, pf_k = [], []
            for ki in range(8):
                ang_k = ki * math.pi / 4
                cx_k, cy_k = r_k * math.cos(ang_k), r_k * math.sin(ang_k)
                _append_tube(
                    pv_k,
                    pf_k,
                    to_world(cx_k, cy_k, 0.22),
                    to_world(cx_k, cy_k, 2.88),
                    0.065,
                    0.058,
                    6,
                )
            mesh_object(f"Illustrative kiosk pilasters {idx}", pv_k, pf_k, k_green, collection)

        elif kind == "zebra_crossing":
            # Weathered thermoplastic Copenhagen pedestrian crosswalk stripes + blue cycle lane strip.
            n_str = prop.get("count", 10)
            bar_len = prop.get("width_m", 3.4)
            bar_w = 0.50
            pitch = 1.00
            z_mat = material(f"Illustrative zebra paint {idx}", (0.70, 0.69, 0.65), 0.76)
            if photoreal:
                zn, zl = z_mat.node_tree.nodes, z_mat.node_tree.links
                zbsdf = zn.get("Principled BSDF")
                zgeom = zn.new("ShaderNodeNewGeometry")
                zn_wear = zn.new("ShaderNodeTexNoise")
                zn_wear.inputs["Scale"].default_value = 3.2
                zn_wear.inputs["Detail"].default_value = 6.0
                zl.new(zgeom.outputs["Position"], zn_wear.inputs["Vector"])
                zm = zn.new("ShaderNodeMapRange")
                zm.clamp = True
                zm.inputs["From Min"].default_value = 0.42
                zm.inputs["From Max"].default_value = 0.78
                zm.inputs["To Min"].default_value = 0.0
                zm.inputs["To Max"].default_value = 0.52
                zl.new(zn_wear.outputs["Fac"], zm.inputs["Value"])
                zmix = zn.new("ShaderNodeMix")
                zmix.data_type = "RGBA"
                zl.new(zm.outputs["Result"], zmix.inputs[0])
                zmix.inputs[6].default_value = (0.68, 0.67, 0.63, 1.0)
                zmix.inputs[7].default_value = (0.09, 0.095, 0.10, 1.0)
                zl.new(zmix.outputs[2], zbsdf.inputs["Base Color"])
            # Road asphalt sits at ground - 0.12 m in street_layout! Read optional z offset via height_m if needed.
            z_road = -0.115
            for si in range(n_str):
                ox = (si - (n_str - 1) / 2) * pitch
                obj_z = box(
                    f"Illustrative zebra bar {idx}.{si}",
                    (0, 0, 0),
                    (bar_w, bar_len, 0.012),
                    z_mat,
                    collection,
                )
                obj_z.location = to_world(ox, 0.0, z_road)
                obj_z.rotation_euler = (0.0, 0.0, rot)
            # Signature Copenhagen muted blue cycle-crossing band beside the zebra crosswalk.
            cyc_mat = material(f"Illustrative cycle blue {idx}", (0.075, 0.185, 0.30), 0.78)
            obj_c = box(
                f"Illustrative cycle crossing {idx}",
                (0, 0, 0),
                (n_str * pitch + 0.6, 1.75, 0.010),
                cyc_mat,
                collection,
            )
            obj_c.location = to_world(0.0, bar_len * 0.5 + 1.25, z_road - 0.001)
            obj_c.rotation_euler = (0.0, 0.0, rot)


def landscape(bounds, collection, rng, view, materials, terrain_elevation=None):
    x0, y0, z0, x1, y1, _ = bounds
    ground = min(0, z0) if terrain_elevation is None else terrain_elevation
    lawn = lawn_material(materials)
    box(
        "Illustrative ground",
        ((x0 + x1) / 2, (y0 + y1) / 2, ground - 0.15),
        (200, 200, 0.30),
        lawn,
        collection,
    )
    gravel = materials.get("gravel") or material("Illustrative gravel", (0.32, 0.30, 0.25), 0.95)
    if "gravel" not in materials:
        nodes, links = gravel.node_tree.nodes, gravel.node_tree.links
        grain = nodes.new("ShaderNodeTexNoise")
        coord = nodes.new("ShaderNodeTexCoord")
        links.new(coord.outputs["UV"], grain.inputs["Vector"])
        grain.inputs["Scale"].default_value = 180
        bump = nodes.new("ShaderNodeBump")
        bump.inputs["Distance"].default_value = 0.004
        links.new(grain.outputs["Fac"], bump.inputs["Height"])
        links.new(bump.outputs["Normal"], nodes.get("Principled BSDF").inputs["Normal"])
    box(
        "Illustrative garden path",
        ((x0 + x1) / 2, y0 - 2, ground - 0.005),
        (x1 - x0 + 5, 1.4, 0.02),
        gravel,
        collection,
    )
    leaf_mats = [
        material("Leaf " + str(i), color, 0.85)
        for i, color in enumerate(
            [(0.07, 0.13, 0.024), (0.16, 0.22, 0.045), (0.24, 0.30, 0.075), (0.10, 0.18, 0.035)]
        )
    ]
    for mat in leaf_mats:
        mat.node_tree.nodes.get("Principled BSDF").inputs["Subsurface Weight"].default_value = 0.08
    bark = material("Bark", (0.13, 0.09, 0.047), 0.95)
    for x, y, height in [(x0 - 1, y0 - 10, 8.5), (x1 + 4, y1 - 2, 9), (x0 - 5, y1 + 3, 8)]:
        if view == "detail" and y < y0:
            continue
        branch((x, y, ground), (x + 0.3, y, height * 0.7 + ground), 0.19, 0.06, bark, collection)
        for i in range(9):
            angle = i * 2.399
            end = (
                x + math.cos(angle) * 1.7,
                y + math.sin(angle) * 1.7,
                ground + height * (0.65 + 0.03 * i),
            )
            branch((x + 0.15, y, ground + height * 0.45), end, 0.065, 0.012, bark, collection)
            foliage(end, (1.6, 1.5, 1.3), 1600, rng, leaf_mats, collection)
    for x in [x0 + 2 + i * 2.7 for i in range(max(1, int((x1 - x0 - 4) / 2.7)))]:
        foliage((x, y1 + 3, ground + 0.8), (1.5, 0.65, 0.8), 1300, rng, leaf_mats, collection)
    for x in (x0 + 4, x0 + 10, x0 + 16, x0 + 22):
        h = rng.uniform(0.32, 0.72)
        foliage(
            (x + rng.uniform(-0.4, 0.4), y0 - rng.uniform(0.75, 1.1), ground + h),
            (rng.uniform(0.6, 1.1), rng.uniform(0.4, 0.65), h),
            rng.randint(1500, 2700),
            rng,
            leaf_mats,
            collection,
        )

    # Short, randomly leaning blades retain a fine silhouette over the scanned ground.
    def sample():
        x, y = rng.uniform(x0 - 7, x1 + 7), rng.uniform(y0 - 12, y1 + 7)
        if x0 - 0.3 < x < x1 + 0.3 and y0 - 0.3 < y < y1 + 0.3 or abs(y - (y0 - 2)) < 0.75:
            return None
        return x, y

    grass_blades("Illustrative grass blades", 240000, sample, ground, rng, collection)


def _capped_tube(verts, faces, a, b, r0, r1, segs=12):
    """A tapered tube from a to b, closed at both ends."""
    base = len(verts)
    _append_tube(verts, faces, a, b, r0, r1, segs)
    if len(verts) > base:
        faces.append(tuple(base + i for i in reversed(range(segs))))
        faces.append(tuple(base + segs + i for i in range(segs)))


def _shared(name, color, roughness, metal=0.0):
    return bpy.data.materials.get(name) or material(name, color, roughness, metal)


def street_lamp_post(idx, to_world, collection, lights_on=0.0):
    """A Copenhagen street lamp post, procedural: a tapered dark grey steel mast 5.8 m tall on a
    collar, a short arm along local +x (over the street) and a flat round luminaire at its end,
    its diffuser glowing with a warm light under it at dusk (lights_on)."""
    steel = _shared("Illustrative lamp post steel", (0.055, 0.06, 0.062), 0.42, 0.55)
    steel["TetragonRole"] = "metal"
    lens = _shared("Illustrative lamp diffuser", (0.62, 0.62, 0.6), 0.25)
    verts, faces = [], []
    _capped_tube(verts, faces, to_world(0, 0, 0), to_world(0, 0, 0.55), 0.11, 0.095, 16)
    _capped_tube(verts, faces, to_world(0, 0, 0.55), to_world(0, 0, 5.8), 0.07, 0.048, 16)
    _capped_tube(verts, faces, to_world(0, 0, 5.72), to_world(0.62, 0, 5.84), 0.034, 0.03, 10)
    _capped_tube(verts, faces, to_world(0.66, 0, 5.9), to_world(0.66, 0, 5.74), 0.27, 0.3, 24)
    post = mesh_object(f"Illustrative street lamp {idx}", verts, faces, steel, collection)
    for poly in post.data.polygons:
        poly.use_smooth = True
    verts, faces = [], []
    _capped_tube(verts, faces, to_world(0.66, 0, 5.745), to_world(0.66, 0, 5.72), 0.27, 0.25, 24)
    mesh_object(f"Illustrative street lamp diffuser {idx}", verts, faces, lens, collection)
    if lights_on > 0:
        bsdf = lens.node_tree.nodes.get("Principled BSDF")
        bsdf.inputs["Emission Color"].default_value = (1.0, 0.8, 0.55, 1.0)
        bsdf.inputs["Emission Strength"].default_value = 40.0
        glow = bpy.data.lights.new(f"Illustrative street lamp light {idx}", "SPOT")
        glow.energy, glow.color, glow.shadow_soft_size = 900.0, (1.0, 0.76, 0.5), 0.2
        glow.spot_size, glow.spot_blend = math.radians(150), 0.6
        light = bpy.data.objects.new(f"Illustrative street lamp light {idx}", glow)
        light.location = to_world(0.66, 0, 5.68)
        collection.objects.link(light)


def street_bin(idx, to_world, rot, width, collection, rng):
    """A bin, procedural: a Copenhagen street bin (a dark green barrel with a lid on a post),
    or, `width` 0.6 m or more, a courtyard's wheeled refuse container that wide, its body in
    grey or green under a black lid, on four small wheels."""
    if width < 0.6:
        steel = _shared("Illustrative street bin steel", (0.022, 0.045, 0.034), 0.5, 0.35)
        verts, faces = [], []
        _capped_tube(verts, faces, to_world(0, 0, 0), to_world(0, 0, 1.0), 0.035, 0.035, 10)
        _capped_tube(verts, faces, to_world(0, -0.2, 0.36), to_world(0, -0.2, 0.98), 0.2, 0.21, 20)
        _capped_tube(verts, faces, to_world(0, -0.2, 0.98), to_world(0, -0.2, 1.04), 0.225, 0.2, 20)
        obj = mesh_object(f"Illustrative street bin {idx}", verts, faces, steel, collection)
        for poly in obj.data.polygons:
            poly.use_smooth = True
        return
    body = _shared(
        "Illustrative refuse container green"
        if rng.random() < 0.5
        else "Illustrative refuse container grey",
        (0.028, 0.07, 0.04) if rng.random() < 0.5 else (0.09, 0.095, 0.1),
        0.55,
    )
    lid = _shared("Illustrative refuse container lid", (0.012, 0.012, 0.013), 0.45)
    rubber = _shared("Illustrative refuse container wheel", (0.01, 0.01, 0.01), 0.8)
    depth, height = 0.78, 1.12
    for name, centre, size, mat in (
        ("body", (0, 0, 0.12 + height / 2), (width, depth, height), body),
        ("lid", (0, -0.02, 0.12 + height + 0.025), (width + 0.04, depth + 0.06, 0.05), lid),
    ):
        part = box(f"Illustrative refuse container {name} {idx}", (0, 0, 0), size, mat, collection)
        part.location = to_world(*centre)
        part.rotation_euler.z = rot
        bevel = part.modifiers.new("Bevel", "BEVEL")
        bevel.width, bevel.segments = 0.02, 2
    verts, faces = [], []
    for sx in (-1, 1):
        for sy in (-1, 1):
            x, y = sx * (width / 2 - 0.12), sy * (depth / 2 - 0.1)
            _capped_tube(
                verts,
                faces,
                to_world(x - 0.03, y, 0.07),
                to_world(x + 0.03, y, 0.07),
                0.07,
                0.07,
                12,
            )
    mesh_object(f"Illustrative refuse container wheels {idx}", verts, faces, rubber, collection)


def _open_site(scene, depsgraph, x, y, radius, ground, blockers):
    """Whether (x, y) is open, level ground for something `radius` wide standing on it: rays
    down at its centre and four points `radius` round it land on level surfaces within 3 cm of
    each other and 1.2 m of the street's level, and nothing of the building (`blockers`)
    stands over it."""
    heights = []
    for dx, dy in ((0, 0), (radius, 0), (-radius, 0), (0, radius), (0, -radius)):
        hit, point, normal, _i, _obj, _m = scene.ray_cast(
            depsgraph, Vector((x + dx, y + dy, ground + 3.0)), Vector((0, 0, -1)), distance=6.0
        )
        if not hit or normal.z < 0.95:
            return False
        heights.append(point.z)
    if max(heights) - min(heights) > 0.03 or not ground - 1.0 <= heights[0] <= ground + 1.2:
        return False
    hit, _p, _n, _i, obj, _m = scene.ray_cast(
        depsgraph, Vector((x, y, heights[0] + 0.05)), Vector((0, 0, 1)), distance=80.0
    )
    return not (hit and obj is not None and obj.name in blockers)


def _crown_clear(scene, depsgraph, x, y, crown, height, ground):
    """Whether a crown `crown` wide over (x, y), up to `height`, has open sky over it: nothing
    (the building, a balcony, an eave, a neighbour) above its middle or eight points round it."""
    for k in range(9):
        r = 0.0 if k == 8 else crown
        a = 2 * math.pi * k / 8
        hit, *_ = scene.ray_cast(
            depsgraph,
            Vector((x + r * math.cos(a), y + r * math.sin(a), ground + 0.3)),
            Vector((0, 0, 1)),
            distance=height + 1.0,
        )
        if hit:
            return False
    return True


# Street trees that grow their own skeleton (build_trees' heroes): the two nearest the camera.
STREET_LIFE_HEROES = 2


def build_street_life(life, ground, collection, cad, seed, photoreal=True, lib=None,
                      lights_on=0.0, north=(0.0, 1.0), camera=None):  # fmt: skip
    """The street life tetragon.street_life laid out (`life`): its trees and street furniture
    where the ground is open and level and nothing of the building stands over them (a crown
    needing open sky over all of it), then its passers-by, moving traffic and parked cars with
    their own checks (build_crowds, build_traffic). All made here, by Tetragon's generators:
    the furniture without the scanned asset library. Returns the groups clear_street_life may
    leave out of a view (each a label, its kind's near field and its objects) and the counts."""
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    scene = bpy.context.scene
    blockers = {o.name for o in cad.objects}
    near = life.get("near_m", {})
    trees = [
        t
        for t in life.get("trees", [])
        if _open_site(scene, depsgraph, *t["position_m"], 0.45, ground, blockers)
        and _crown_clear(
            scene, depsgraph, *t["position_m"], t["crown_radius_m"], t["height_m"], ground
        )
    ]
    props = [
        p
        for p in life.get("props", [])
        if _open_site(scene, depsgraph, *p["position_m"], 0.2, ground, blockers)
    ]
    groups, counts = [], {}

    def built(make):
        before = set(collection.objects)
        result = make()
        return result, [o for o in collection.objects if o not in before]

    def by_site(objects, sites, kind, reach):
        """Each site's objects: those whose middle lies nearest it, within `reach`."""
        bpy.context.view_layer.update()  # their matrices, after their locations were set
        own = [[] for _ in sites]
        for obj in objects:
            corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
            mx = sum(c.x for c in corners) / 8
            my = sum(c.y for c in corners) / 8
            best = min(
                range(len(sites)),
                key=lambda i: (
                    (sites[i]["position_m"][0] - mx) ** 2 + (sites[i]["position_m"][1] - my) ** 2
                ),
                default=None,
            )
            if best is not None and math.dist(sites[best]["position_m"], (mx, my)) <= reach:
                own[best].append(obj)
            else:
                groups.append(
                    dict(label=obj.name, kind=kind, near_m=near.get(kind, 6.0), objects=[obj])
                )
        for site, objects_ in zip(sites, own, strict=True):
            if objects_:
                label = f"{site.get('kind', 'tree')} at {site['position_m'][0]:.1f}, {site['position_m'][1]:.1f}"
                groups.append(
                    dict(label=label, kind=kind, near_m=near.get(kind, 6.0), objects=objects_)
                )

    if trees:
        _, objects = built(
            lambda: build_trees(
                trees,
                ground,
                collection,
                seed,
                photoreal=photoreal,
                lib=lib,
                camera=camera,
                north=north,
                heroes=STREET_LIFE_HEROES,
            )  # fmt: skip
        )
        by_site(objects, trees, "tree", 8.0)
    if props:
        _, objects = built(
            lambda: build_courtyard_props(
                props,
                ground,
                collection,
                seed,
                {},
                photoreal=photoreal,
                lib=None,
                lights_on=lights_on,
            )
        )
        by_site(objects, props, "prop", 2.5)
    people, objects = built(
        lambda: build_crowds(life.get("crowds", []), ground, collection, seed, blockers)
    )
    for obj in objects:
        groups.append(
            dict(label=obj.name, kind="person", near_m=near.get("person", 14.0), objects=[obj])
        )
    moving, objects = built(
        lambda: build_traffic(
            life.get("traffic", []), ground, collection, seed, lights_on, blockers
        )
    )
    for obj in objects:
        groups.append(
            dict(label=obj.name, kind="vehicle", near_m=near.get("vehicle", 12.0), objects=[obj])
        )
    parked, objects = built(
        lambda: build_traffic(
            life.get("parked", []), ground, collection, seed + 1, lights_on, blockers
        )
    )
    for obj in objects:
        groups.append(
            dict(label=obj.name, kind="vehicle", near_m=near.get("vehicle", 12.0), objects=[obj])
        )
    counts = {
        "trees": len(trees),
        "props": len(props),
        "people": people,
        "cars": moving["car"],
        "bikes": moving["bike"],
        "parked_cars": parked["car"],
        "parked_vans": parked["van"],
        "left_out_on_site": len(life.get("trees", []))
        - len(trees)
        + len(life.get("props", []))
        - len(props),
        "culled_out_of_view": life.get("culled", 0),
    }
    return groups, counts


def clear_street_life(scene, camera, groups, boxes, skip=(), framed=()):
    """Leave out of this view the street life (build_street_life's groups) that stands in its
    near field (a group's objects nearer the camera, in plan, than its kind's near_m) or hides
    any part of a balcony or of the framed elements that would be seen without it: the sight
    lines to a 3 x 3 x 3 grid in each box of `boxes` (name -> bounds; "targets" the framed
    elements' together), those in frame. `skip` passes through what is already left out (cut
    away massing). Returns the record for the report (the groups left out, and each balcony's
    visible share without the street life and with what is left of it, the same by
    construction) and the objects left out."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    origin = camera.matrix_world.translation
    owner = {obj: k for k, group in enumerate(groups) for obj in group["objects"]}
    everything = set(owner)
    for obj in everything:
        obj.hide_render = False
    left_out, reasons = set(), {}
    for k, group in enumerate(groups):
        for obj in group["objects"]:
            corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
            xs, ys = [c.x for c in corners], [c.y for c in corners]
            dx = max(min(xs) - origin.x, 0.0, origin.x - max(xs))
            dy = max(min(ys) - origin.y, 0.0, origin.y - max(ys))
            if math.hypot(dx, dy) < group["near_m"]:
                left_out.add(k)
                reasons[k] = "near"
                break
    points = {}
    for name, (x0, y0, z0, x1, y1, z1) in boxes.items():
        grid = [
            Vector((x0 + fx * (x1 - x0), y0 + fy * (y1 - y0), z0 + fz * (z1 - z0)))
            for fx in (0.05, 0.5, 0.95)
            for fy in (0.05, 0.5, 0.95)
            for fz in (0.05, 0.5, 0.95)
        ]
        grid = in_frame(scene, camera, grid)
        if grid:
            points[name] = grid
    framed = set(framed)

    def seen(name, hit):
        if hit is None:
            return True
        element = hit.get("TetragonElementId")
        return element == name or (name == "targets" and element in framed)

    skip = set(skip)
    clear = {
        name: [
            p for p in pts if seen(name, first_hit(scene, depsgraph, origin, p, skip | everything))
        ]
        for name, pts in points.items()
    }
    for _ in range(12):
        hidden = {obj for k in left_out for obj in groups[k]["objects"]}
        blocking = set()
        for pts in clear.values():
            for p in pts:
                hit = first_hit(scene, depsgraph, origin, p, skip | hidden)
                if hit in owner and owner[hit] not in left_out:
                    blocking.add(owner[hit])
        if not blocking:
            break
        left_out |= blocking
        reasons.update({k: "view" for k in blocking})
    hidden = {obj for k in left_out for obj in groups[k]["objects"]}
    for obj in hidden:
        obj.hide_render = True
    without, with_life = {}, {}
    for name, pts in points.items():
        if name == "targets":
            continue
        without[name] = round(len(clear[name]) / len(pts), 3)
        kept = sum(seen(name, first_hit(scene, depsgraph, origin, p, skip | hidden)) for p in pts)
        with_life[name] = round(kept / len(pts), 3)
    record = {
        "groups": len(groups),
        "left_out": sorted(f"{groups[k]['label']} ({reasons[k]})" for k in left_out),
        "balcony_visibility_without": without,
        "balcony_visibility": with_life,
    }
    return record, hidden


def frame_camera(
    bounds,
    z0,
    azimuth_deg,
    direction,
    lens,
    sensor,
    aspect,
    eye,
    converging=False,
    margin=1.18,
    lift=0.0,
):
    """Location, aim point and vertical shift that fit `bounds` in frame from `azimuth_deg`.

    Whole-building views need vertical extent as well as the footprint; selected elements
    (a balcony stack) are framed the same way from the same side. Parallel verticals keep a
    level camera at eye height and shift the frame up; converging verticals tilt the camera
    at the middle of the height instead, as a close wide-angle street photo does. `lift`
    centres the near face that share of the frame height above the middle, with a downward
    shift, and fits its height into the 1 - 2 * lift that leaves, so ground shows below.
    """
    fx0, fy0, fz0, fx1, fy1, fz1 = bounds
    azimuth = math.radians(azimuth_deg)
    out = Vector((math.sin(azimuth), direction * math.cos(azimuth), 0))
    side = Vector((-out.y, out.x, 0))
    width = abs(side.x) * (fx1 - fx0) + abs(side.y) * (fy1 - fy0)
    depth = abs(out.x) * (fx1 - fx0) + abs(out.y) * (fy1 - fy0)
    tan_x = sensor / (2 * lens)
    tan_y = tan_x * aspect
    fit_height = (fz1 - fz0) / (1 - 2 * lift) if lift else fz1 - fz0
    distance = max(width / (2 * tan_x), fit_height / (2 * tan_y)) * margin + depth / 2
    target = Vector(((fx0 + fx1) / 2, (fy0 + fy1) / 2, z0 + eye))
    location = target + out * distance
    if lift:
        # Place the near face, where the fit is made: the middle of the depth sits lower and
        # would let the near top edge run out. The shift is in frame widths.
        near, lowered = target + out * (depth / 2), lift * aspect
        if converging:
            return location, Vector((near.x, near.y, (fz0 + fz1) / 2)), -lowered
        rise = ((fz0 + fz1) / 2 - target.z) / (2 * max(distance - depth / 2, 1e-3) * tan_x)
        return location, target, rise - lowered
    if converging:
        return location, Vector((target.x, target.y, (fz0 + fz1) / 2)), 0.0
    return location, target, ((fz0 + fz1) / 2 - target.z) / (2 * max(distance, 1e-3) * tan_x)


def framing_summary(groups, view):
    """Project bounding boxes through the camera; report containment per group.

    ``view`` maps a world point to (x, y, depth) with the frame spanning 0..1. Corners
    are conservative: an inside box is fully visible in frame (occlusion aside).
    """
    summary = {}
    for name, (x0, y0, z0, x1, y1, z1) in groups.items():
        points = [view((x, y, z)) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
        us, vs = [p[0] for p in points], [p[1] for p in points]
        in_front = all(p[2] > 0 for p in points)
        area = (max(us) - min(us)) * (max(vs) - min(vs))
        clipped = max(0.0, min(max(us), 1) - max(min(us), 0)) * max(
            0.0, min(max(vs), 1) - max(min(vs), 0)
        )
        summary[name] = {
            "inside": in_front and 0 <= min(us) and max(us) <= 1 and 0 <= min(vs) and max(vs) <= 1,
            "margin": round(min(min(us), 1 - max(us), min(vs), 1 - max(vs)), 4),
            "visible_fraction": round(clipped / area, 4) if area > 0 and in_front else 0.0,
            "frame": [round(v, 4) for v in (min(us), min(vs), max(us), max(vs))],
        }
    return summary


def aim_camera(
    camera, location, target, lens, converging, aperture=None, focus=None, blades=0, sensor_mm=None
):
    """An explicit perspective camera, as RenderOptions camera_location_m and camera_target_m
    set one: level with the frame shifted onto the target (parallel verticals) or tilted onto
    it (converging), with depth of field at `aperture` focused on the target or at `focus`."""
    data = camera.data
    data.type = "PERSP"
    data.lens = lens
    if sensor_mm is not None:
        data.sensor_fit = "HORIZONTAL"
        data.sensor_width = sensor_mm
    camera.location = location
    target = Vector(target)
    data.shift_y = 0.0
    if not converging:
        reach = (target - Vector(camera.location)).xy.length
        if reach > 1e-6:
            tan_x = data.sensor_width / (2 * data.lens)
            data.shift_y = (target.z - camera.location.z) / (2 * reach * tan_x)
            target = Vector((target.x, target.y, camera.location.z))
    camera.rotation_euler = (target - Vector(camera.location)).to_track_quat("-Z", "Y").to_euler()
    data.clip_end = max(data.clip_end, 2 * (target - Vector(camera.location)).length + 500)
    data.dof.use_dof = bool(aperture)
    if aperture:
        data.sensor_fit = "HORIZONTAL"
        if sensor_mm is None and not data.sensor_width:
            data.sensor_width = 36.0
        data.dof.aperture_fstop = aperture
        if blades:
            data.dof.aperture_blades = blades
        data.dof.focus_distance = focus or (Vector(location) - Vector(target)).length


def encode_video(frames, path, fps):
    """An H.264 MP4 of the frames (8-bit sRGB PNGs, in order), through Blender's own video
    sequencer, so no ffmpeg need be installed. The frames are already display-referred: the
    sequencer scene's view transform is Standard."""
    import shutil

    folder = Path(path).parent / "video-frames"
    folder.mkdir()
    try:
        for i, frame in enumerate(frames):
            shutil.copyfile(frame, folder / f"{i:05d}.png")
        first = bpy.data.images.load(str(folder / "00000.png"))
        width, height = first.size
        bpy.data.images.remove(first)
        scene = bpy.data.scenes.new("Tetragon timelapse")
        scene.render.resolution_x, scene.render.resolution_y = width, height
        scene.render.resolution_percentage = 100
        scene.render.fps = fps
        editor = scene.sequence_editor_create()
        strips = editor.strips if hasattr(editor, "strips") else editor.sequences
        strip = strips.new_image("frames", str(folder / "00000.png"), 1, 1)
        for i in range(1, len(frames)):
            strip.elements.append(f"{i:05d}.png")
        scene.frame_start, scene.frame_end = 1, len(frames)
        settings = scene.render.image_settings
        if "media_type" in settings.bl_rna.properties:
            settings.media_type = "VIDEO"
        settings.file_format = "FFMPEG"
        scene.render.ffmpeg.format = "MPEG4"
        scene.render.ffmpeg.codec = "H264"
        scene.render.ffmpeg.constant_rate_factor = "HIGH"
        scene.view_settings.view_transform = "Standard"
        scene.render.filepath = str(path)
        bpy.ops.render.render(animation=True, scene=scene.name)
        bpy.data.scenes.remove(scene)
    finally:
        for frame in folder.iterdir():
            frame.unlink()
        folder.rmdir()
    written = sorted(Path(path).parent.glob(Path(path).stem + "*.mp4"))
    if written and written[0] != Path(path):
        written[0].rename(path)  # Blender may add the frame range to the name
    return {"file": Path(path).name, "frames": len(frames), "fps": fps}


# A series shot rebuilds the world and sun when any of these differ from the shot before.
SKY_KEYS = (
    "sun_position",
    "sky",
    "sky_air",
    "sky_dust",
    "sky_ozone",
    "environment_strength",
    "environment_rotation_deg",
    "sun_strength",
    "street_reflections",
    "reflection_rotation_deg",
)


def series_shots(shots, state):
    """Shots 1.. of a series in the scene shot 0 built (photoreal render packs, step 6): for
    each, the world and sun rebuilt when they change (build_sky), the camera aimed
    (aim_camera, or kept), the context massing cut away again for its view, its tone, white
    balance and exposure (a number, the default, metered on its own probe, or shot 0's with
    the series lock), then rendered to series/NNN/render.png with its look-gate metrics.
    Cycles keeps its scene data between shots (use_persistent_data). Returns each shot's
    record for the report; `state` holds the scene's parts from main()."""
    scene, camera, directory = state["scene"], state["camera"], state["directory"]
    records = []
    for index, shot in enumerate(shots, start=1):
        started = time.monotonic()
        folder = directory / "series" / f"{index:03d}"
        folder.mkdir(parents=True)
        sky_key = json.dumps({k: shot.get(k) for k in SKY_KEYS}, sort_keys=True, default=str)
        if sky_key != state["sky_key"]:
            old_world, old_lamp = scene.world, state["lamp_object"]
            if old_lamp is not None:
                light = old_lamp.data
                bpy.data.objects.remove(old_lamp)
                bpy.data.lights.remove(light)
            world, lamp, source, lamp_object, _ = build_sky(
                scene, directory, shot, state["assets"], shot.get("sun_position")
            )
            if state["mist"]:
                world.mist_settings.start, world.mist_settings.depth = state["mist"]
                world.mist_settings.falloff = "QUADRATIC"
            if old_world is not None:
                bpy.data.worlds.remove(old_world)
            shot_sun = shot.get("sun_position")
            apply_twilight_interior_scale(shot_sun["elevation_deg"] if shot_sun else None)
            state.update(sky_key=sky_key, lamp=lamp, sun_source=source, lamp_object=lamp_object)
        shot_sun = shot.get("sun_position")
        shot_el = shot_sun["elevation_deg"] if shot_sun else None
        shot_vis = shot.get("visibility_km")
        shot_sky = shot.get("sky", "auto")
        shot_twilight = bool(shot_sun) and shot_sun["elevation_deg"] < 0
        shot_eff_sky = (
            "overcast"
            if shot_sky == "overcast"
            else (
                "auto"
                if (state["assets"].get("environment") and not shot_twilight and shot_sky == "auto")
                else "physical"
            )
        )
        shot_haze = 0 if (shot_twilight or shot_vis is not None) else state["base_aerial_haze"]
        haze_key = (
            (shot_vis, haze_airlight_rgb(shot_el, shot_eff_sky))
            if shot_vis is not None
            else ("legacy", shot_haze)
        )
        if haze_key != state["haze_key"]:
            scene.view_layers[0].use_pass_z = shot_vis is not None
            scene.view_layers[0].use_pass_mist = bool(shot_haze)
            if shot_haze and scene.world is not None:
                scene.world.mist_settings.start = 14.0
                scene.world.mist_settings.depth = 135.0
                scene.world.mist_settings.falloff = "QUADRATIC"
            old_tree = scene.compositing_node_group
            scene.compositing_node_group = None
            if old_tree is not None:
                bpy.data.node_groups.remove(old_tree)
            state["setup_finish"](shot_haze, shot_vis, shot_el, shot_eff_sky)
            state["haze_key"] = haze_key
            state["mist"] = (14.0, 135.0) if shot_haze else None
        if shot.get("camera_location_m"):
            aim_camera(
                camera,
                shot["camera_location_m"],
                shot["camera_target_m"],
                shot.get("camera_lens_mm") or 48,
                shot.get("vertical_lines") == "converging",
                shot.get("aperture_fstop"),
                shot.get("focus_distance_m"),
                shot.get("aperture_blades") or (9 if state["photoreal"] else 0),
                sensor_mm=shot.get("camera_sensor_mm"),
            )
        view = scene.view_settings
        if (
            state["lock"] == "series"
            and shot.get("agx_look") == "auto"
            and state.get("series_look")
        ):
            view.look = state["series_look"]
        else:
            view.look = agx_look_name(shot["agx_look"]) if shot.get("agx_look") else "None"
        view.use_white_balance = shot.get("white_balance_kelvin") is not None
        if view.use_white_balance:
            view.white_balance_temperature = shot["white_balance_kelvin"]
        bpy.context.view_layer.update()
        groups = state["groups"](shot.get("frame_element_ids") or [])
        from bpy_extras.object_utils import world_to_camera_view

        framing = framing_summary(
            groups, lambda p: tuple(world_to_camera_view(scene, camera, Vector(p)))
        )
        hidden, visibility, cut, life = [], {}, set(), None
        if state["massing"]:
            for obj, _ in state["massing"]:
                obj.hide_render = False
            samples = state["samples"](groups)
            hidden, cut = cut_away(scene, camera, state["massing"], samples)
        if state.get("street_life"):
            # Left out again for this view: clear_street_life shows the rest first.
            life, life_hidden = clear_street_life(
                scene,
                camera,
                state["street_life"],
                {k: v for k, v in groups.items() if k != "building"},
                cut,
                shot.get("frame_element_ids") or [],
            )
            cut = cut | life_hidden
        if state["massing"]:
            visibility = balcony_visibility(
                scene, camera, {k: v for k, v in samples.items() if k != "targets"}, cut
            )
        exposure, metered = shot.get("exposure"), None
        shot_base_ev = 0 if shot_eff_sky == "auto" else -2.3
        probe_started = time.monotonic()
        if state["lock"] == "series":
            view.exposure = state["series_ev"]
        elif exposure == "auto":
            try:
                metered = meter_exposure(
                    scene, folder, state["cad"], state["context"], shot["exposure_meter"],
                    shot_base_ev,
                )  # fmt: skip
            except Exception as error:
                view.exposure = shot_base_ev
                metered = {"mode": "auto", "ev": shot_base_ev, "error": str(error)}
            metered["probe_s"] = round(time.monotonic() - probe_started, 2)
        else:
            view.exposure = shot_base_ev if exposure is None else exposure
        supersample = state["supersample"]
        scene.render.filepath = str(
            folder / ("render.png" if supersample == 1 else "render-full.png")
        )
        rendered_at = time.monotonic()
        take_down = (
            gate_mask_output(scene, folder, state["cad"], state["context"])
            if state["gates"]
            else None
        )
        bpy.ops.render.render(write_still=True)
        if take_down:
            take_down()
        if supersample > 1:
            downsample(folder / "render-full.png", folder / "render.png", supersample)
        render_s = time.monotonic() - rendered_at
        metrics = None
        if state["gates"]:
            try:
                metrics = measure_render(folder, supersample)
            except Exception as error:
                metrics = {"error": f"{type(error).__name__}: {error}"}
        record = {
            "index": index,
            "image": f"series/{index:03d}/render.png",
            "framing": framing,
            "exposure_ev": round(view.exposure, 3),
            "camera_location_m": [round(v, 3) for v in camera.location],
            **({"exposure": metered} if metered else {}),
            **({"look_metrics": metrics} if metrics else {}),
            **(
                {"sun_lamp_irradiance": state["lamp"], "sun_source": state["sun_source"]}
                if state["lamp"]
                else {}
            ),
            **(
                {"context_cut_away": hidden, "balcony_visibility": visibility}
                if state["massing"]
                else {}
            ),
            **({"street_life": life} if life else {}),
            "timings_s": {
                "setup_s": round(probe_started - started, 1),
                **({"probe_s": metered["probe_s"]} if metered else {}),
                "render_s": round(render_s, 1),
            },
        }
        records.append(record)
    return records


def build_sky(scene, directory, options, assets, sun):
    """The scene's world and sun for `sun` (a request's sun_position, or None): the asset
    pack's HDRI with its own sun moved into a lamp, the physical sky (also at twilight) or the
    overcast sky, and the street reflections. Returns the world, the lamp's irradiance and its
    source, the lamp object and whether the sun is below the horizon (twilight)."""
    lamp, sun_source, lamp_object = None, None, None
    world = bpy.data.worlds.new("Danish daylight - illustrative")
    world.use_nodes = True
    scene.world = world
    nodes, links = world.node_tree.nodes, world.node_tree.links
    # A sun below the horizon (dusk, blue hour) has no daylight HDRI to stand for its sky: the
    # physical sky is computed for it instead, its glow low where the sun has set.
    twilight = bool(sun) and sun["elevation_deg"] < 0
    sky_kind = options.get("sky", "auto")
    if sky_kind == "overcast":
        overcast_sky(nodes, links, options.get("environment_strength", 1))
        world["TetragonSky"] = "CIE standard overcast"
    elif assets.get("environment") and not twilight and sky_kind == "auto":
        environment = nodes.new("ShaderNodeTexEnvironment")
        environment.image = bpy.data.images.load(str(directory / "assets" / assets["environment"]))
        environment.image.pack()
        environment.image.filepath = "//assets/" + assets["environment"]
        coordinates = nodes.new("ShaderNodeTexCoord")
        mapping = nodes.new("ShaderNodeMapping")
        mapping.inputs["Rotation"].default_value[2] = math.radians(
            options.get("environment_rotation_deg", 0)
        )
        links.new(coordinates.outputs["Generated"], mapping.inputs["Vector"])
        links.new(mapping.outputs["Vector"], environment.inputs["Vector"])
        sky_colour = environment.outputs["Color"]
        if sun:
            # The HDRI's sun moves into a lamp at the asked position: its disc is clamped out
            # of the sky, and the sky turns so its glow lies where the lamp shines from.
            found = hdri_sun(environment.image)
            sky_colour = clamp_sky(nodes, links, sky_colour, found["threshold"])
            source, target = found["direction"], sun["direction"]
            mapping.inputs["Rotation"].default_value[2] = math.atan2(
                source.y, source.x
            ) - math.atan2(target[1], target[0])
            strength = options.get("environment_strength", 1)
            strength *= options.get("sun_strength", 1)
            lamp = found["irradiance"]
            # An HDRI whose sun is hidden (low in haze, behind cloud) leaves almost nothing to
            # move into the lamp: a clear sky's sun at the asked elevation stands in for it.
            model = clear_sky_sun(sun["elevation_deg"], found["sky_horizontal"])
            if luminance_of(lamp) < 0.1 * luminance_of(model):
                lamp, sun_source = model, "clear-sky model"
            else:
                sun_source = "HDRI"
            lamp = [v * strength for v in lamp]
            lamp_object = sun_lamp(scene.collection, target, lamp)
        links.new(sky_colour, nodes.get("Background").inputs["Color"])
        nodes.get("Background").inputs["Strength"].default_value = options.get(
            "environment_strength", 1
        )
        world["TetragonHDRI"] = assets["environment"]
        world["Attribution"] = assets["attribution"]
        world["License"] = assets["license"]
    else:
        sky = nodes.new("ShaderNodeTexSky")
        sky_types = sky.bl_rna.properties["sky_type"].enum_items.keys()
        sky.sky_type = "MULTIPLE_SCATTERING" if "MULTIPLE_SCATTERING" in sky_types else "NISHITA"
        sky.sun_elevation = math.radians(32)
        sky.sun_rotation = math.radians(225)
        if sun:
            # The sky's sun rotation is a bearing clockwise from +Y (measured in Blender 5.2).
            sky.sun_elevation = math.radians(sun["elevation_deg"])
            sky.sun_rotation = math.atan2(sun["direction"][0], sun["direction"][1])
            sky.sun_intensity *= options.get("sun_strength", 1)
        sky.sun_size = math.radians(0.7)
        for key, prop in (
            ("sky_air", "air_density"),
            ("sky_dust", "aerosol_density"),
            ("sky_ozone", "ozone_density"),
        ):
            if options.get(key) is not None and hasattr(sky, prop):
                setattr(sky, prop, options[key])
        links.new(sky.outputs["Color"], nodes.get("Background").inputs["Color"])
        nodes.get("Background").inputs["Strength"].default_value = 0.35 * (
            options.get("environment_strength", 1) if twilight else 1
        )
        if twilight:
            world["TetragonSky"] = "physical twilight"
    if options.get("street_reflections"):
        street_reflections(world, directory, assets, options)
    return world, lamp, sun_source, lamp_object, twilight


def main(directory):
    started = time.monotonic()
    options = json.loads((directory / "request.json").read_text())
    data = json.loads((directory / "mesh.json").read_text())
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    scene = bpy.context.scene
    cad = bpy.data.collections.new("FreeCAD geometry - authoritative")
    context = bpy.data.collections.new("Illustrative context - NOT SURVEYED")
    scene.collection.children.link(cad)
    scene.collection.children.link(context)
    mats = {
        "brick": textured(
            "Danish yellow masonry - illustrative",
            [(0.47, 0.37, 0.20), (0.66, 0.55, 0.34), (0.34, 0.32, 0.26)],
            0.228,
            0.066,
            0.0045,
            0.004,
        ),
        "tile": textured(
            "Clay tiles - illustrative",
            [(0.32, 0.075, 0.032), (0.38, 0.10, 0.045), (0.15, 0.046, 0.022)],
            0.235,
            0.34,
            0.002,
            0.008,
        ),
        "glass": material("Glazing", (0.96, 0.985, 1.0), 0.025),
        "frosted": frosted("Frosted glass - illustrative"),
        "joinery": material("Painted timber", (0.055, 0.065, 0.062), 0.28),
        "metal": material("Powder coated balcony steel", (0.045, 0.052, 0.050), 0.4, 0.30),
        "zinc": material("Weathered zinc", (0.38, 0.41, 0.43), 0.4, 0.8),
        "stone": material("Limestone sill and cornice", (0.56, 0.55, 0.48), 0.78),
        "concrete": material("Rendered plinth", (0.32, 0.32, 0.28), 0.86),
        "deck": textured(
            "Timber decking",
            [(0.22, 0.13, 0.06), (0.34, 0.23, 0.12), (0.05, 0.04, 0.025)],
            2.5,
            0.12,
            0.003,
            0.002,
        ),
        "plaster": material("Plaster", (0.76, 0.74, 0.68), 0.85),
        "soffit": material("White iBOND underside", (0.91, 0.91, 0.91), 0.45),
        # A toposurface's ground; the look's lawn replaces it below.
        "lawn": material("Grass topography", (0.10, 0.22, 0.05), 0.92),
    }
    assets = options.get("assets") or {}
    photoreal = bool(options.get("photoreal"))
    lib = (
        PhotorealAssetLib(options["photoreal_lib"])
        if photoreal
        and options.get("photoreal_lib")
        and Path(options["photoreal_lib"], "manifest.json").is_file()
        else None
    )
    for role, spec in assets.get("materials", {}).items():
        mats[role] = image_material(
            "Scanned " + role + " / illustrative", spec, directory, photoreal=photoreal, role=role
        )
        banding, tone = options.get("flatten_banding"), options.get("flatten_tone")
        if (banding or tone) and role in ("brick", "tile", "paving"):
            node = mats[role].node_tree.nodes["Tetragon albedo"]
            original = node.image
            if banding:
                # A window of about a course or slate row: a sixteenth of the map.
                node.image = flatten_banding(original, max(1, original.size[1] // 16))
            if tone:
                banded = node.image
                # A quarter of the map each way. A brick is about a fifth of a scanned map wide
                # and a course a sixteenth tall, so the window holds about five bricks: a streak
                # of several darker bricks evens out, while one brick makes up a fifth of the
                # local mean about it and keeps most of its tone. A third of the map keeps more
                # of each brick's tone but evens less.
                columns, rows = banded.size
                node.image = flatten_tone(banded, (max(1, rows // 4), max(1, columns // 4)))
                if banded is not original:
                    bpy.data.images.remove(banded)
            if not original.users:
                bpy.data.images.remove(original)
    # A toposurface is the site's ground: grass, as the garden's lawn. The flat context ground
    # goes under it, at its lowest surveyed point, unless the render sets a terrain height.
    lows = [e["terrain_low_m"] for e in data["meshes"] if "terrain_low_m" in e]
    if lows:
        mats["lawn"] = lawn_material(mats, photoreal=photoreal, lib=lib)
        if options.get("terrain_elevation_m") is None:
            options["terrain_elevation_m"] = round(min(lows) - 0.02, 4)
    if photoreal and lib is not None:
        # Upgrade plaster to real photo-scanned exterior painted_plaster_wall (replaces blotchy raw concrete).
        scanned_plaster = lib.load_pbr_material(
            "Scanned painted plaster / illustrative",
            "painted_plaster",
            photoreal=True,
            role="plaster",
        )
        if scanned_plaster is not None:
            mats["plaster"] = scanned_plaster
        # Upgrade courtyard/plaza paving slabs to 2K photo-scanned natural stone flagstones with
        # broad tonal & roughness variation (normal+bump keeps Metal GPU fast on large plazas!).
        scanned_paving = lib.load_pbr_material(
            "Scanned stone flagstones / illustrative",
            "pavement_slabs",
            photoreal=True,
            role="paving",
            displacement_m=0.0,
        )
        if scanned_paving is not None:
            pn, pl = scanned_paving.node_tree.nodes, scanned_paving.node_tree.links
            pbsdf = pn.get("Principled BSDF")
            p_geom = pn.new("ShaderNodeNewGeometry")
            p_patch = pn.new("ShaderNodeTexNoise")
            p_patch.inputs["Scale"].default_value = 0.09
            p_patch.inputs["Detail"].default_value = 5.0
            pl.new(p_geom.outputs["Position"], p_patch.inputs["Vector"])
            p_gain = pn.new("ShaderNodeMapRange")
            p_gain.inputs["From Min"].default_value = 0.25
            p_gain.inputs["From Max"].default_value = 0.75
            p_gain.inputs["To Min"].default_value = 0.76
            p_gain.inputs["To Max"].default_value = 1.18
            pl.new(p_patch.outputs["Fac"], p_gain.inputs["Value"])
            p_mul = pn.new("ShaderNodeVectorMath")
            p_mul.operation = "SCALE"
            pl.new(pbsdf.inputs["Base Color"].links[0].from_socket, p_mul.inputs[0])
            pl.new(p_gain.outputs["Result"], p_mul.inputs["Scale"])
            pl.new(p_mul.outputs["Vector"], pbsdf.inputs["Base Color"])
            p_rmap = pn.new("ShaderNodeMapRange")
            p_rmap.inputs["From Min"].default_value = 0.25
            p_rmap.inputs["From Max"].default_value = 0.75
            p_rmap.inputs["To Min"].default_value = 0.48
            p_rmap.inputs["To Max"].default_value = 0.88
            pl.new(p_patch.outputs["Fac"], p_rmap.inputs["Value"])
            pl.new(p_rmap.outputs["Result"], pbsdf.inputs["Roughness"])
            pbsdf.inputs["Specular IOR Level"].default_value = 0.46
            mats["paving"] = scanned_paving
    finishes = {}
    needed = {entry.get("finish") for entry in data["meshes"] if entry["role"] == "metal"}
    if "aluminium" in needed:
        finishes["aluminium"] = material("Satin aluminium", (0.82, 0.85, 0.88), 0.34, 1.0)
    if "stainless" in needed:
        finishes["stainless"] = material("Satin stainless steel", (0.56, 0.58, 0.60), 0.28, 1.0)
    if options.get("metal_finish") == "galvanised":
        # Painted steel (render_mesh.coated_metal: powder-coated, lacquered or painted) keeps its
        # paint; bare steel goes galvanised.
        finishes["coated"] = mats["metal"]
        mats["metal"] = galvanised("Hot-dip galvanised steel - illustrative")
    if options.get("zinc_finish") == "patinated":
        # The carbonate patina is a matte film over the metal: mostly diffuse, a little sheen.
        mats["zinc"] = material("Patinated zinc", (0.38, 0.41, 0.43), 0.7, 0.2)
    for role, mat in mats.items():
        mat["TetragonRole"] = role
    for finish_mat in finishes.values():
        finish_mat["TetragonRole"] = "metal"
    detail = bool(options.get("surface_detail"))
    weathering = options.get("weathering") or 0
    if detail:
        # A scanned map keeps its own detail; grain would replace its albedo.
        for role, settings in (
            ("plaster", dict(mottle=0.09, scale=0.6, bump=0.45)),
            ("concrete", dict(mottle=0.09, scale=0.6)),
            ("stone", dict(mottle=0.05, bump=0.2)),
            ("zinc", dict(mottle=0.08, scale=1.5, bump=0)),
        ):
            if role not in assets.get("materials", {}) and not (
                photoreal and lib is not None and role == "plaster"
            ):
                grain(mats[role], **settings)
    if options.get("zinc_finish") == "patinated":
        standing_seams(mats["zinc"])  # after the grain, so the seams sit on its mottle
    # Weathering keeps a texture's detail and some of its hue under a swatch (the swatch is
    # still its mean): as much hue as weathering.
    keep = dict(keep_texture=detail or bool(weathering), chroma=min(1.0, weathering))

    def linear(swatch):
        rgb = [int(swatch[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        return [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]

    # Display colours are illustrative sRGB swatches, converted to scene-linear RGB.
    for role, swatch in options.get("material_colors", {}).items():
        if role in mats:  # paving is tinted with the context below
            tint(mats[role], linear(swatch), **keep)
    bevel_samples = 2 if photoreal else 4
    if assets:
        for role in ("joinery", "metal", "zinc", "stone"):
            edge_highlights(mats[role], samples=bevel_samples)
        for finish_mat in finishes.values():
            edge_highlights(finish_mat, samples=bevel_samples)
    if options.get("edge_bevel_mm"):
        radius = options["edge_bevel_mm"] / 1000
        for role, mat in mats.items():
            if role not in ("glass", "frosted"):
                # Bars, frames, sheet and handrails keep their section: at most 2 mm.
                thin = role in ("joinery", "metal", "zinc", "deck")
                round_edges(mat, min(radius, 0.002) if thin else radius, samples=bevel_samples)
        for finish_mat in finishes.values():
            round_edges(finish_mat, min(radius, 0.002), samples=bevel_samples)
    if photoreal:
        for role in ("joinery", "soffit", "stone", "concrete", "zinc"):
            if role in mats:
                enhance_photoreal_material(mats[role], role)
        if "metal" in mats:
            # Enhance base powder-coated metal; coloured gilded metals are enhanced per swatch below.
            enhance_photoreal_material(mats["metal"], "metal")
        for finish_mat in finishes.values():
            enhance_photoreal_material(finish_mat, "metal")
    glass = mats["glass"].node_tree.nodes.get("Principled BSDF")
    glass.inputs["Transmission Weight"].default_value = 1
    glass.inputs["IOR"].default_value = 1.52
    if options.get("glazing") == "reflective":
        # Double glazing: two panes reflect about twice one surface, and the interior, seen
        # through tinted panes twice over, reads darker. Illustrative, not a product.
        glass.inputs["Base Color"].default_value = (0.5, 0.53, 0.55, 1)
        glass.inputs["Specular IOR Level"].default_value = 1.0
    coloured_materials, stik_materials = {}, {}
    terracotta_mats = set()
    for entry in data["meshes"]:
        finish = entry.get("finish") if entry["role"] == "metal" else None
        mat = finishes.get(finish, mats[entry["role"]])
        colour = entry.get("display_color")
        if colour:
            colour = options.get("display_color_map", {}).get(colour.lower(), colour)
            key = (entry["role"], colour) + ((finish,) if finish in finishes else ())
            if key not in coloured_materials:
                rgb = linear(key[1])
                is_terracotta = entry["role"] == "tile" and rgb[0] > rgb[1] * 1.35 and rgb[0] > 0.12
                is_slate = entry["role"] == "tile" and not is_terracotta
                is_red_brick = entry["role"] == "brick" and rgb[0] > rgb[2] * 1.35
                if photoreal and is_terracotta and lib is not None:
                    # Photo-scanned 2K weathered clay pantiles with true Cycles 3D micro-displacement!
                    clay = lib.load_pbr_material(
                        "Illustrative scanned clay tiles / " + colour,
                        "clay_tile",
                        photoreal=True,
                        role="tile",
                        displacement_m=0.028,
                    )
                    if clay is not None:
                        tint(clay, rgb, keep_texture=True, chroma=min(1.0, max(0.55, weathering)))
                        custom = clay
                        terracotta_mats.add(custom)
                    else:
                        custom = mat.copy()
                        custom.name = "Illustrative " + " / ".join(key)
                        tint(custom, rgb, **keep)
                        enhance_photoreal_material(custom, entry["role"], rgb=rgb)
                        terracotta_mats.add(custom)
                elif photoreal and is_slate and lib is not None:
                    # Photo-scanned 2K weathered natural roof slates with crisp layered courses!
                    slate = lib.load_pbr_material(
                        "Illustrative scanned natural slate / " + colour,
                        "roof_slate",
                        photoreal=True,
                        role="tile",
                        displacement_m=0.012,
                    )
                    if slate is not None:
                        tint(slate, rgb, keep_texture=True, chroma=min(1.0, max(0.65, weathering)))
                        enhance_photoreal_material(slate, "tile", rgb=rgb)
                        custom = slate
                    else:
                        custom = mat.copy()
                        custom.name = "Illustrative " + " / ".join(key)
                        tint(custom, rgb, **keep)
                        enhance_photoreal_material(custom, entry["role"], rgb=rgb)
                elif photoreal and is_red_brick and lib is not None:
                    # Photo-scanned 2K historic red brick with natural grey lime mortar joints!
                    rbrick = lib.load_pbr_material(
                        "Illustrative scanned red brick / " + colour,
                        "context_brick",
                        photoreal=True,
                        role="brick",
                        displacement_m=0.005,
                    )
                    if rbrick is not None:
                        tint(rbrick, rgb, keep_texture=True, chroma=min(1.0, max(0.75, weathering)))
                        enhance_photoreal_material(rbrick, "brick", rgb=rgb)
                        custom = rbrick
                    else:
                        custom = mat.copy()
                        custom.name = "Illustrative " + " / ".join(key)
                        tint(custom, rgb, **keep)
                else:
                    custom = mat.copy()
                    custom.name = "Illustrative " + " / ".join(key)
                    tint(custom, rgb, **keep)
                    if photoreal:
                        # Explicit coatings and alloys override the warm ornament heuristic.
                        if (
                            entry["role"] == "metal"
                            and not finish
                            and rgb[0] > rgb[2] * 1.8
                            and rgb[0] > 0.12
                        ):
                            custom["TetragonPhotorealEnhanced"] = False
                        enhance_photoreal_material(custom, entry["role"], rgb=rgb)
                        if is_terracotta:
                            terracotta_mats.add(custom)
                coloured_materials[key] = custom
            mat = coloured_materials[key]
        elif photoreal and entry["role"] == "tile":
            enhance_photoreal_material(mat, "tile")
            mc = mean_color(mat)
            if mc and mc[0] > mc[1] * 1.35 and mc[0] > 0.12:
                terracotta_mats.add(mat)
        uvs = None
        if entry.get("joint_pitch_m"):
            # A brick head arch: radial joints from its own UVs; a scanned brick keeps courses
            # unless asked to stand on end, in its swatch.
            key = (mat.name, entry["joint_pitch_m"])
            if key not in stik_materials:
                arch = stik(mat, entry["joint_pitch_m"], bool(options.get("stik_on_end")))
                if arch is not None and arch.get("TetragonFromScan") and colour:
                    tint(arch, linear(colour), **keep)
                stik_materials[key] = arch
            if stik_materials[key]:
                mat, uvs = stik_materials[key], entry["uv"]
        obj = mesh_object(
            entry["element_id"] + " / " + entry["role"],
            entry["vertices"],
            entry["triangles"],
            mat,
            cad,
            uvs,
        )
        obj["TetragonElementId"] = entry["element_id"]
        obj["GeometryAuthority"] = "FreeCAD tessellation 0.5 mm; coordinates in metres"
        if entry["role"] == "lawn":
            smooth_ground(obj)
    glass_summary = None
    if photoreal and options.get("glass_preset"):
        # Photoreal glazing whatever the weathering: each pane tagged, then the preset's shader.
        glazed, panes = {}, 0
        for obj in cad.objects:
            mat = obj.active_material
            if mat is not None and mat.get("TetragonRole") == "glass":
                panes += tag_panes(obj, options["seed"])
                glazed[mat.name] = mat
        for mat in glazed.values():
            glass_shader(
                mat, options["glass_preset"], options.get("pane_tilt_deg"), options.get("pillow_mm")
            )
        glass_summary = {"preset": options["glass_preset"], "panes": panes}
    points = [Vector(v) for entry in data["meshes"] for v in entry["vertices"]]
    bounds = (
        [min(p[i] for p in points) for i in range(3)]
        + [max(p[i] for p in points) for i in range(3)]
        if points
        else [-1.0, -1.0, 0.0, 1.0, 1.0, 3.0]
    )
    x0, y0, z0, x1, y1, z1 = bounds
    element_bounds = {}
    for entry in data["meshes"]:
        box_ = element_bounds.setdefault(entry["element_id"], [math.inf] * 3 + [-math.inf] * 3)
        for v in entry["vertices"]:
            for i in range(3):
                box_[i], box_[i + 3] = min(box_[i], v[i]), max(box_[i + 3], v[i])
    targets = options.get("frame_element_ids") or []
    target_bounds = None
    if targets:
        boxes = [element_bounds[t] for t in targets if t in element_bounds]
        if boxes:
            target_bounds = [min(b[i] for b in boxes) for i in range(3)] + [
                max(b[i] for b in boxes) for i in range(3, 6)
            ]
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    span, height = max(x1 - x0, y1 - y0, 1.0), max(z1 - z0, 1.0)
    sun = options.get("sun_position")
    sun_el = sun["elevation_deg"] if sun else None
    if photoreal:
        # Real 3D recessed rooms & sunlit matte-white reveals behind every window + 3D roof details.
        build_window_interiors(
            cad,
            context,
            scene,
            options["seed"],
            lib=lib,
            lights_on=options.get("lights_on", 0),
            floodlights=bool(options.get("floodlights")),
            # The street's level, as the ground below is laid (see `ground` further on).
            ground=(
                options["terrain_elevation_m"]
                if options.get("terrain_elevation_m") is not None
                else min(0, z0)
            ),
            room_brightness=options.get("room_brightness", 1),
            sun_elevation_deg=sun_el,
            plain_ids=set(options.get("plain_interior_ids") or ()),
            # Only actual open windows get portals. Guards also skip room boxes.
            open_ids=set(options.get("open_window_ids") or ()).union(
                entry["element_id"]
                for entry in data["meshes"]
                if entry.get("room_backing") is False
            ),
        )
        add_roof_3d_details(cad, context, terracotta_mats, mats)
    balcony_summary = []
    if options["context"] in ("street", "courtyard"):
        street_context(
            bounds,
            data.get("balconies", []),
            context,
            mats,
            options.get("terrain_elevation_m"),
            detail,
            options["context"] == "street",
            options.get("street_layout") or (),
            photoreal=photoreal,
            lib=lib,
            courtyard_ground=options.get("courtyard_ground", "paving"),
        )
        if options.get("balcony_staging"):
            balcony_summary = balcony_context(
                data.get("balconies", []),
                context,
                options.get("balcony_layout", []),
                mats,
                photoreal=photoreal,
                lib=lib,
            )
    elif options["context"] == "garden":
        landscape(
            bounds,
            context,
            random.Random(options["seed"]),
            options["view"],
            mats,
            options.get("terrain_elevation_m"),
        )
        if options.get("balcony_staging"):
            balcony_summary = balcony_context(
                data.get("balconies", []),
                context,
                options.get("balcony_layout", []),
                mats,
                photoreal=photoreal,
                lib=lib,
            )
    else:
        # Under an orthophoto ground the studio's own lies lower, so the photo shows; past the
        # photo's edge it carries on.
        drop = 0.1 if options.get("ortho_ground_image") else 0.0
        box(
            "Studio ground",
            (cx, cy, z0 - 0.05 - drop),
            (span * 20, span * 20, 0.1),
            material("Studio", (0.67, 0.66, 0.62), 0.9),
            context,
        )
    ground = (
        options["terrain_elevation_m"]
        if options.get("terrain_elevation_m") is not None
        else min(0, z0)
    )
    if options.get("ortho_ground_image") and options.get("ortho_ground_extent_m"):
        build_ortho_ground(
            options["ortho_ground_image"],
            options["ortho_ground_extent_m"],
            bounds,
            ground,
            context,
            # With no ground of its own round the building (the studio), the photo runs up to it.
            street_collar_m=(
                14.0 if options["context"] in ("street", "courtyard", "garden") else None
            ),
            delight=float(options.get("ortho_ground_delight") or 0.0),
        )
    massing = (
        context_massing(
            options["context_buildings"],
            ground,
            context,
            options.get("context_windows"),
            photoreal=photoreal,
            subject_bounds=bounds,
            roof_albedo=options.get("context_roof_albedo", 1.0),
            style=options.get("context_style", "real"),
            detail_m=options.get("context_detail_m", 90.0),
        )
        if options.get("context_buildings")
        else []
    )
    if options.get("planting_layout"):
        plantings(
            options["planting_layout"],
            ground,
            context,
            random.Random(options["seed"] + 1),
            mats,
            photoreal=photoreal,
            lib=lib,
            camera=options.get("camera_location_m"),
        )
    if options.get("tree_layout"):
        north = math.radians(options.get("north_angle_deg") or 0)
        scene["TetragonLeaves"] = build_trees(
            options["tree_layout"],
            ground,
            context,
            options["seed"],
            photoreal=photoreal,
            lib=lib,
            camera=options.get("camera_location_m"),
            north=(math.sin(north), math.cos(north)),
        )
    if options.get("courtyard_prop_layout"):
        build_courtyard_props(
            options["courtyard_prop_layout"],
            ground,
            context,
            options["seed"],
            mats,
            photoreal=photoreal,
            lib=lib,
            lights_on=options.get("lights_on", 0),
        )
    scene["TetragonPeople"] = (
        build_crowds(
            options["crowds"],
            ground,
            context,
            options["seed"],
            {o.name for o in cad.objects},
            camera=options.get("camera_location_m"),
        )
        if options.get("crowds")
        else 0
    )
    traffic = (
        build_traffic(
            options["traffic"],
            ground,
            context,
            options["seed"],
            lights_on=options.get("lights_on", 0),
            blockers={o.name for o in cad.objects},
            camera=options.get("camera_location_m"),
        )
        if options.get("traffic")
        else {"car": 0, "bike": 0, "van": 0, "bus": 0}
    )
    life_groups, life_counts = [], None
    if (options.get("street_life_layout") or {}).get("mode") in ("auto", "fixtures"):
        north = math.radians(options.get("north_angle_deg") or 0)
        life_groups, life_counts = build_street_life(
            options["street_life_layout"],
            ground,
            context,
            cad,
            options["seed"],
            photoreal=photoreal,
            lib=lib,
            lights_on=options.get("lights_on", 0),
            north=(math.sin(north), math.cos(north)),
            camera=options.get("camera_location_m"),
        )
    paving = {
        obj.active_material
        for obj in context.objects
        if obj.name.startswith(("Illustrative urban ground", "Illustrative pavement slab"))
    }
    for mat in paving:
        mat["TetragonRole"] = "paving"
        if "paving" in options.get("material_colors", {}):
            tint(mat, linear(options["material_colors"]["paving"]), **keep)
    if options.get("occlusion"):
        # Every opaque material in the scene, once; glass, frosted panels and interior lights stay clear.
        ao_samples = 2 if photoreal else 4
        used = {s.material for c in (cad, context) for o in c.objects for s in o.material_slots}
        for mat in used:
            bsdf = mat.node_tree.nodes.get("Principled BSDF") if mat else None
            if (
                bsdf
                and not bsdf.inputs["Transmission Weight"].default_value
                and not bsdf.inputs["Emission Strength"].default_value
            ):
                contact_shading(mat, options["occlusion"], samples=ao_samples)
    if weathering:
        north = math.radians(options.get("north_angle_deg") or 0)
        used = {s.material for c in (cad, context) for o in c.objects for s in o.material_slots}
        for mat in sorted((m for m in used if m), key=lambda m: m.name):
            weather(
                mat, weathering, ground, (math.sin(north), math.cos(north)), photoreal=photoreal
            )
    world, lamp, sun_source, lamp_object, twilight = build_sky(
        scene, directory, options, assets, sun
    )
    camera_data = bpy.data.cameras.new("Architectural camera")
    camera = bpy.data.objects.new("Architectural camera", camera_data)
    scene.collection.objects.link(camera)
    target = Vector((cx, cy, z0 + height * 0.42))
    direction = -1 if options["view"] != "street" else 1
    camera.location = (cx + span * 0.42, cy + direction * span * 1.55, z0 + height * 0.42)
    camera_data.lens = 48
    if options["view"] == "detail":
        target = Vector((x0 + span * 0.24, y0 + 1, z0 + height * 0.28))
        camera.location = (x0 - 3, y0 - 12, z0 + height * 0.4)
        camera_data.lens = 45
    elif options["view"] == "axonometric":
        camera.location = (cx + span, cy - span, z0 + span)
        camera_data.type = "ORTHO"
        camera_data.ortho_scale = span * 1.6
    if camera_data.type == "PERSP":
        if options.get("camera_azimuth_deg") is not None:
            azimuth = math.radians(options["camera_azimuth_deg"])
            distance = (Vector(camera.location) - target).xy.length
            camera.location.x = target.x + distance * math.sin(azimuth)
            camera.location.y = target.y + direction * distance * math.cos(azimuth)
        if options.get("camera_height_m") is not None:
            camera.location.z = z0 + options["camera_height_m"]
            target.z = camera.location.z
            camera_data.shift_y = 0.06 if options["view"] == "detail" else 0.12
    if options.get("camera_lens_mm"):
        camera_data.lens = options["camera_lens_mm"]
    if options.get("camera_sensor_mm"):
        camera_data.sensor_fit = "HORIZONTAL"
        camera_data.sensor_width = options["camera_sensor_mm"]
    if (options.get("frame_building") or target_bounds) and camera_data.type == "PERSP":
        camera.location, target, camera_data.shift_y = frame_camera(
            target_bounds or bounds,
            z0,
            options.get("camera_azimuth_deg") or 0,
            direction,
            camera_data.lens,
            camera_data.sensor_width,
            options["height"] / options["width"],
            options.get("camera_height_m") or 1.7,
            options.get("vertical_lines") == "converging",
            options.get("frame_margin") or 1.18,
            options.get("frame_lift") or 0.0,
        )
    if options.get("camera_location_m") and camera_data.type == "PERSP":
        camera.location = options["camera_location_m"]
        target = Vector(options["camera_target_m"])
        camera_data.shift_y = 0.0
        if options.get("vertical_lines") != "converging":
            # Level, with the frame shifted onto the target (shift is in frame widths).
            reach = (target - Vector(camera.location)).xy.length
            if reach > 1e-6:
                tan_x = camera_data.sensor_width / (2 * camera_data.lens)
                camera_data.shift_y = (target.z - camera.location.z) / (2 * reach * tan_x)
                target = Vector((target.x, target.y, camera.location.z))
    camera.rotation_euler = (target - Vector(camera.location)).to_track_quat("-Z", "Y").to_euler()
    if options.get("open_window_ids"):  # an interior view: portals over its windows
        interior_portal_count = interior_portals(
            cad, set(options["open_window_ids"]), tuple(camera.location)
        )
    else:
        interior_portal_count = 0
    # A far camera (a photo-matched oblique, a kilometre or two out) sees past the default clip.
    camera_data.clip_end = max(
        camera_data.clip_end, 2 * (target - Vector(camera.location)).length + 500
    )
    if options.get("aperture_fstop") and camera_data.type == "PERSP":
        # Full-frame 36 mm default tilt-shift camera unless caller explicitly set sensor width.
        camera_data.sensor_fit = "HORIZONTAL"
        if not options.get("camera_sensor_mm"):
            camera_data.sensor_width = 36.0
        camera_data.dof.use_dof = True
        camera_data.dof.aperture_fstop = options["aperture_fstop"]
        blades = options.get("aperture_blades") or (9 if photoreal else 0)
        if blades:
            camera_data.dof.aperture_blades = blades
        camera_data.dof.focus_distance = (
            options.get("focus_distance_m") or (target - Vector(camera.location)).length
        )
    # Koschmieder aerial perspective (visibility_km) uses the Depth pass with sky-matched
    # airlight even at twilight. Without visibility_km, legacy aerial_haze stays off at twilight.
    visibility_km = options.get("visibility_km")
    sky_kind = options.get("sky", "auto")
    effective_sky = (
        "overcast"
        if sky_kind == "overcast"
        else (
            "auto"
            if (assets.get("environment") and not twilight and sky_kind == "auto")
            else "physical"
        )
    )
    aerial_haze = 0 if (twilight or visibility_km is not None) else options.get("aerial_haze", 0)
    if visibility_km is not None:
        scene.view_layers[0].use_pass_z = True
    elif aerial_haze:
        scene.view_layers[0].use_pass_mist = True
        world.mist_settings.start = 14.0
        world.mist_settings.depth = 135.0
        world.mist_settings.falloff = "QUADRATIC"
    scene.camera = camera
    scene.render.engine = "CYCLES"
    device_name = "CPU"
    if options["device"] == "auto":
        preferences = bpy.context.preferences.addons["cycles"].preferences
        for device_type in ("METAL", "OPTIX", "CUDA", "HIP"):
            try:
                preferences.compute_device_type = device_type
                preferences.get_devices()
                devices = [d for d in preferences.devices if d.type == device_type]
                if devices:
                    for device in preferences.devices:
                        device.use = device.type == device_type
                    scene.cycles.device = "GPU"
                    device_name = ", ".join(d.name for d in devices)
                    break
            except (TypeError, RuntimeError):
                continue
    scene.cycles.samples = options["samples"]
    scene.cycles.use_denoising = True
    scene.cycles.seed = options["seed"]
    scene.cycles.max_bounces = 10 if photoreal else 8
    if photoreal:
        scene.cycles.diffuse_bounces = 5
        scene.cycles.glossy_bounces = 5
        scene.cycles.transmission_bounces = 6
        scene.cycles.transparent_max_bounces = 16
        scene.cycles.sample_clamp_indirect = 10.0
        scene.cycles.use_adaptive_sampling = True
        scene.cycles.adaptive_threshold = 0.018
        scene.cycles.denoising_input_passes = "RGB_ALBEDO_NORMAL"
        scene.cycles.pixel_filter_type = "BLACKMAN_HARRIS"
        scene.cycles.filter_width = 1.25
    scene.render.resolution_x = options["width"]
    scene.render.resolution_y = options["height"]
    supersample = options.get("supersample") or 1
    scene.render.resolution_percentage = 100 * supersample
    scene.render.image_settings.file_format = "PNG"
    # Beside the request, not relative to the .blend: without keep_scene none is saved.
    scene.render.filepath = str(
        directory / ("render.png" if supersample == 1 else "render-full.png")
    )
    lens = options.get("lens_distortion", 0), options.get("chromatic_aberration", 0)
    film_grain = options.get("film_grain", 0)

    def setup_finish(haze_amt, vis_km, el, sky_k):
        if (
            options.get("vignette")
            or options.get("bloom")
            or options.get("saturation", 1) != 1
            or any(lens)
            or haze_amt
            or vis_km is not None
            or film_grain
        ):
            photo_finish(
                scene,
                options.get("vignette", 0),
                options.get("bloom", 0),
                options.get("saturation", 1),
                *lens,
                aerial_haze=haze_amt,
                film_grain=film_grain,
                photoreal=photoreal,
                visibility_km=vis_km,
                airlight_rgb=haze_airlight_rgb(el, sky_k) if vis_km is not None else None,
            )

    setup_finish(aerial_haze, visibility_km, sun_el, effective_sky)
    scene.view_settings.view_transform = (
        "Khronos PBR Neutral" if options.get("tone_mapping") == "neutral" else "AgX"
    )
    if options.get("agx_look"):
        scene.view_settings.look = agx_look_name(options["agx_look"])
    if options.get("white_balance_kelvin") is not None:
        scene.view_settings.use_white_balance = True
        scene.view_settings.white_balance_temperature = options["white_balance_kelvin"]
    exposure = options.get("exposure")
    base_ev = 0 if assets.get("environment") else -2.3
    scene.view_settings.exposure = base_ev if exposure in (None, "auto") else exposure
    from bpy_extras.object_utils import world_to_camera_view

    # Camera matrices are only current after a depsgraph update.
    bpy.context.view_layer.update()

    def view_groups(frame_ids):
        groups = {"building": bounds}
        if frame_ids:
            boxes = [element_bounds[t] for t in frame_ids if t in element_bounds]
            if boxes:
                groups["targets"] = [min(b[i] for b in boxes) for i in range(3)] + [
                    max(b[i] for b in boxes) for i in range(3, 6)
                ]
        for balcony in data.get("balconies", []):
            if balcony["id"] in element_bounds:
                groups[balcony["id"]] = element_bounds[balcony["id"]]
        return groups

    def view_samples(groups):
        # The view of every balcony (its box's corners, drawn in 5 %, and centre) and of the
        # framed targets must stay clear.
        samples = {}
        for name, (bx0, by0, bz0, bx1, by1, bz1) in groups.items():
            if name == "building":
                continue
            centre = Vector(((bx0 + bx1) / 2, (by0 + by1) / 2, (bz0 + bz1) / 2))
            samples[name] = [centre] + [
                centre.lerp(Vector((x, y, z)), 0.95)
                for x in (bx0, bx1)
                for y in (by0, by1)
                for z in (bz0, bz1)
            ]
        return samples

    groups = view_groups(targets)
    framing = framing_summary(
        groups, lambda p: tuple(world_to_camera_view(scene, camera, Vector(p)))
    )
    hidden, visibility, cut, life = [], {}, set(), None
    if massing:
        samples = view_samples(groups)
        hidden, cut = cut_away(scene, camera, massing, samples)
    if life_counts is not None:
        # The street life that stands in the near field or before a balcony or the framed
        # elements stays out of this view.
        life, life_hidden = clear_street_life(
            scene,
            camera,
            life_groups,
            {k: v for k, v in groups.items() if k != "building"},
            cut,
            targets,
        )
        life = {**life_counts, **life}
        cut = cut | life_hidden
    if massing:
        visibility = balcony_visibility(
            scene, camera, {k: v for k, v in samples.items() if k != "targets"}, cut
        )
    scene["TetragonProject"] = data["project_id"]
    scene["TetragonRevision"] = data["project_revision"]
    scene["ContextStatus"] = "ILLUSTRATIVE - not surveyed, no solar study claim"
    built = time.monotonic()
    metered = None
    if exposure == "auto":
        # Metered on a probe render before the scene is saved, so its .blend has the EV.
        try:
            metered = meter_exposure(
                scene, directory, cad, context, options["exposure_meter"], base_ev
            )
        except Exception as error:  # no meter (e.g. no OpenImageIO): the default exposure
            scene.view_settings.exposure = base_ev
            metered = {"mode": "auto", "ev": base_ev, "error": f"{type(error).__name__}: {error}"}
        metered["probe_s"] = round(time.monotonic() - built, 2)
        built = time.monotonic()
    if options.get("keep_scene", True):
        bpy.ops.wm.save_as_mainfile(filepath=str(directory / "scene.blend"), compress=True)
    saved = time.monotonic()
    gates = options.get("gates", "report") != "off"
    if options.get("series"):
        # Shots after this one render the same scene: Cycles keeps its data between them.
        scene.render.use_persistent_data = True
    # The look gates measure the final image; an object index pass tells sky, model, context
    # and each window apart. The image is unchanged, and the saved scene has none of it.
    take_down = gate_mask_output(scene, directory, cad, context) if gates else None
    bpy.ops.render.render(write_still=True)
    if take_down:
        take_down()
    if supersample > 1:
        downsample(directory / "render-full.png", directory / "render.png", supersample)
    rendered = time.monotonic()
    metrics = None
    if gates:
        try:
            metrics = measure_render(directory, supersample)
        except Exception as error:  # a measurement never costs the render
            metrics = {"error": f"{type(error).__name__}: {error}"}
    # How long the worker took to build the scene, save it and render it, for the report.
    timings = {"scene_s": built - started, "save_s": saved - built,
               "render_s": rendered - saved}  # fmt: skip
    if gates:
        timings["metrics_s"] = time.monotonic() - rendered
    if metered:
        timings["probe_s"] = metered["probe_s"]
    series, video = [], None
    if options.get("series"):
        series = series_shots(
            options["series"],
            dict(
                scene=scene,
                camera=camera,
                directory=directory,
                cad=cad,
                context=context,
                massing=massing,
                street_life=life_groups,
                assets=assets,
                photoreal=photoreal,
                supersample=supersample,
                gates=gates,
                base_ev=base_ev,
                lock=options.get("exposure_lock", "none"),
                series_ev=scene.view_settings.exposure,
                series_look=scene.view_settings.look,
                groups=view_groups,
                samples=view_samples,
                lamp=lamp,
                sun_source=sun_source,
                lamp_object=lamp_object,
                mist=(14.0, 135.0) if aerial_haze else None,
                base_aerial_haze=options.get("aerial_haze", 0),
                haze_key=(
                    (visibility_km, haze_airlight_rgb(sun_el, effective_sky))
                    if visibility_km is not None
                    else ("legacy", aerial_haze)
                ),
                setup_finish=setup_finish,
                sky_key=json.dumps(
                    {k: options.get(k) for k in SKY_KEYS}, sort_keys=True, default=str
                ),
            ),
        )
        timings["series_s"] = sum(sum(r["timings_s"].values()) for r in series)
    if options.get("video"):
        encoded = time.monotonic()
        frames = [directory / "render.png"] + [directory / r["image"] for r in series]
        video = encode_video(frames, directory / "timelapse.mp4", options["video"]["fps"])
        timings["video_s"] = time.monotonic() - encoded
    (directory / "result.json").write_text(
        json.dumps(
            {
                "blender_version": bpy.app.version_string,
                "engine": "Cycles",
                "device": device_name,
                "cad_meshes": len(data["meshes"]),
                "cad_bounds_m": bounds,
                "width": options["width"],
                "height": options["height"],
                "samples": options["samples"],
                "context_objects": len(context.objects),
                "balcony_staging": balcony_summary,
                "packed_images": len([i for i in bpy.data.images if i.packed_file]),
                "hdri": bool(assets.get("environment")),
                "pbr_roles": list(assets.get("materials", {})),
                **({"sun_lamp_irradiance": lamp, "sun_source": sun_source} if lamp else {}),
                **(
                    {
                        "context_buildings": len(massing),
                        "context_cut_away": hidden,
                        "balcony_visibility": visibility,
                        "camera_location_m": [round(v, 3) for v in camera.location],
                    }
                    if massing
                    else {}
                ),
                "framing": framing,
                **({"glass": glass_summary} if glass_summary else {}),
                **({"interior_portals": interior_portal_count} if interior_portal_count else {}),
                **({"look_metrics": metrics} if metrics else {}),
                **({"exposure": metered} if metered else {}),
                **({"series": series} if series else {}),
                **({"video": video} if video else {}),
                "timings_s": {k: round(v, 1) for k, v in timings.items()},
                **({"street_life": life} if life is not None else {}),
                "people": scene.get("TetragonPeople", 0),
                "traffic": {
                    "cars": traffic["car"],
                    "bikes": traffic["bike"],
                    "vans": traffic["van"],
                    "buses": traffic["bus"],
                },
                "night": {
                    key: scene.get("Tetragon" + key.title().replace("_", ""), 0)
                    for key in (
                        "lit_rooms",
                        "floodlights",
                        "washers",
                        "tower_lights",
                        "windows_found",
                    )
                },
            }
        )
    )


if __name__ == "__main__":
    main(Path(sys.argv[sys.argv.index("--") + 1]))
