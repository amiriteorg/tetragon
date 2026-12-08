"""Bundled Blender entry point. Receives geometry and verified local assets, never scripts."""

import json
import math
import random
import sys
import time
import zlib
from pathlib import Path

import bpy
from mathutils import Vector


def material(name, color, roughness=0.65, metal=0):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (*color, 1)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metal
    return mat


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
    # not white/light blue (renders of 2026-11-19).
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
        wrapped = numpy.concatenate([profile[-window:], profile, profile[:window]])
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

    def load_collection(self, asset_id, keep_meshes=None, leaf_translucency=0.28):
        key = (asset_id, tuple(sorted(keep_meshes)) if keep_meshes else None)
        if key in self._templates:
            return self._templates[key]
        spec = self.manifest.get("models", {}).get(asset_id)
        if not spec:
            return None, None
        gltf_path = self.root / spec["gltf"]
        if not gltf_path.is_file():
            return None, None
        before = set(bpy.data.objects)
        before_imgs = set(bpy.data.images)
        # Import into an empty scene of its own: the importer selects, deselects and updates
        # every object of the scene it imports into, which takes seconds per asset once the
        # model and its context stand in the render scene.
        staging = bpy.data.scenes.new("Tetragon asset import")
        try:
            with bpy.context.temp_override(scene=staging, view_layer=staging.view_layers[0]):
                bpy.ops.import_scene.gltf(filepath=str(gltf_path))
        finally:
            for o in list(staging.collection.all_objects):
                for coll in list(o.users_collection):
                    coll.objects.unlink(o)
            for coll in list(staging.collection.children):
                staging.collection.children.unlink(coll)
            bpy.data.scenes.remove(staging)
        added = [o for o in bpy.data.objects if o not in before]
        for img in set(bpy.data.images) - before_imgs:
            try:
                img.pack()
            except RuntimeError:
                pass
        kept = []
        keep_set = set(keep_meshes) if keep_meshes else None
        for o in added:
            if o.type == "MESH" and (
                keep_set is None or any(o.name == k or o.name.startswith(k + ".") for k in keep_set)
            ):
                kept.append(o)
        if not kept:
            for o in added:
                bpy.data.objects.remove(o, do_unlink=True)
            self._templates[key] = (None, None)
            return None, None
        # Bake world transforms into standalone mesh objects & drop unused empties/sub-meshes.
        bpy.context.view_layer.update()
        tmpl = bpy.data.collections.new(f"PhotorealLib::{asset_id}")
        # Compute combined world bbox of kept meshes.
        all_pts = [o.matrix_world @ Vector(c) for o in kept for c in o.bound_box]
        lo = Vector(
            (min(p.x for p in all_pts), min(p.y for p in all_pts), min(p.z for p in all_pts))
        )
        hi = Vector(
            (max(p.x for p in all_pts), max(p.y for p in all_pts), max(p.z for p in all_pts))
        )
        offset = Vector(((lo.x + hi.x) / 2.0, (lo.y + hi.y) / 2.0, lo.z))
        size = (hi.x - lo.x, hi.y - lo.y, hi.z - lo.z)
        kept_set = set(kept)
        for o in kept:
            mat_w = o.matrix_world.copy()
            o.parent = None
            o.matrix_world = mat_w
            o.location -= offset
            for coll in list(o.users_collection):
                coll.objects.unlink(o)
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
        for o in added:
            if o not in kept_set:
                bpy.data.objects.remove(o, do_unlink=True)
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


def build_window_interiors(
    cad, context, scene, seed, lib=None, lights_on=0.0, floodlights=False, ground=0.0
):
    """Automatically build real 3D recessed Scandinavian room interiors & matte-white window
    reveals behind every glass pane in the CAD model, and disable opaque glass shadows so real
    Cycles sunlight pours through the dark mullions onto bright white reveals, proud windowsills,
    wooden floors, framed artwork, and subtle windowsill plants/lamps (no curtains or blinds)."""
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    rng = random.Random(seed * 41 + 7)
    reveal_mat = material("Illustrative interior white reveal", (0.58, 0.56, 0.53), 0.86)
    sill_mat = material("Illustrative interior white sill", (0.64, 0.62, 0.58), 0.40)
    ceil_mat = material("Illustrative interior ceiling", (0.52, 0.50, 0.47), 0.88)
    floor_mat = material("Illustrative interior oak floor", (0.14, 0.085, 0.045), 0.48)
    frame_mat = material("Illustrative interior art frame", (0.06, 0.05, 0.04), 0.52)
    opal_mat = material("Illustrative interior opal lamp", (0.98, 0.90, 0.74), 0.25)
    opal_bsdf = opal_mat.node_tree.nodes.get("Principled BSDF")
    opal_bsdf.inputs["Emission Color"].default_value = (1.0, 0.84, 0.58, 1.0)
    opal_bsdf.inputs["Emission Strength"].default_value = 3.2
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
    # Varied interior luminance so rooms break up uniform window rows (-2.5 to -5.5 EV vs sun).
    for i, wm in enumerate(wall_mats):
        wbsdf = wm.node_tree.nodes.get("Principled BSDF")
        wbsdf.inputs["Emission Color"].default_value = wbsdf.inputs["Base Color"].default_value[:]
        wbsdf.inputs["Emission Strength"].default_value = (
            0.028,
            0.005,
            0.012,
            0.022,
            0.007,
            0.003,
        )[i]
    ceil_bsdf = ceil_mat.node_tree.nodes.get("Principled BSDF")
    ceil_bsdf.inputs["Emission Color"].default_value = (0.65, 0.62, 0.58, 1.0)
    ceil_bsdf.inputs["Emission Strength"].default_value = 0.014

    # A room with its lights on: a warm (about 2700 K) ceiling light that fills the room box,
    # so the window glows at dusk, bright against the sky. RenderOptions.lights_on is the
    # share of rooms lit; their pick has its own seed, so the rooms themselves don't change.
    lit_mat = material("Illustrative interior ceiling light", (0.9, 0.86, 0.8), 0.6)
    lit_bsdf = lit_mat.node_tree.nodes.get("Principled BSDF")
    lit_bsdf.inputs["Emission Color"].default_value = (1.0, 0.70, 0.42, 1.0)
    lit_bsdf.inputs["Emission Strength"].default_value = 40.0
    lit_wall = material("Illustrative interior lit wall", (0.55, 0.50, 0.44), 0.9)
    lit_wall_bsdf = lit_wall.node_tree.nodes.get("Principled BSDF")
    lit_wall_bsdf.inputs["Emission Color"].default_value = (1.0, 0.74, 0.48, 1.0)
    lit_wall_bsdf.inputs["Emission Strength"].default_value = 2.5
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

        # Subtle lived-in Scandinavian room details (no curtains or blinds!):
        # 1. Framed minimalist art on the back wall (~42% of wider windows).
        if rw >= 0.34 and rng.random() < 0.42:
            aw = min(0.32, rw * 0.55)
            ah = min(0.38, hh * 0.45)
            ac_z = (rh_bot + rh_top) * 0.5 + rng.uniform(-0.08, 0.10)
            ac_u = rng.uniform(-rw * 0.25, rw * 0.25)
            add_box(pt(ac_u, ac_z, depth - 0.02), right, in_dir, aw + 0.025, 0.018, ah + 0.025, 4)
            add_quad(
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
                lib.instance(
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
                add_box(pt(sill_u, rh_bot + 0.09, 0.15), right, in_dir, 0.032, 0.032, 0.085, 1)
                add_box(pt(sill_u, rh_bot + 0.22, 0.15), right, in_dir, 0.085, 0.085, 0.060, 5)

        # 3. Minimalist Nordic pendant lamp hanging inside ~22% of rooms.
        if rw >= 0.30 and rng.random() < 0.22:
            p_d = rng.uniform(0.75, 1.20)
            p_u = rng.uniform(-rw * 0.22, rw * 0.22)
            p_z = bz1 - 0.34
            add_box(pt(p_u, (bz1 + p_z) * 0.5, p_d), right, in_dir, 0.006, 0.006, 0.17, 4)
            add_box(pt(p_u, p_z, p_d), right, in_dir, 0.13, 0.13, 0.085, 5)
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
    scene["TetragonFloodlights"] = len(uplights)
    scene["TetragonWashers"] = len(washers)
    scene["TetragonTowerLights"] = (
        len(tower_floodlights(cad, context, ground, seed=seed)) if floodlights else 0
    )
    scene["TetragonWindowsFound"] = len(facade_spots)


TOWER_WALL_ROLES = ("brick", "stone", "plaster", "concrete")


def tower_floodlights(cad, collection, ground, seed=0):
    """Towers lit at night, as a city hall's or a church's is. The building's walls (brick,
    stone, plaster, concrete) that rise well above its eaves, their tops more than 1.8 times
    the eaves' height over the street and 15 m above the eaves, are gathered by plan into
    towers 3 to 25 m across: merlons, chimneys and finials are narrower. The eaves are the
    walls' 80th-percentile top. Each tower gets a narrow warm spot at each face, standing on
    the roof below (found by a ray cast down) 5 m out from the face and aimed at the face two
    thirds of the way up its rise above the eaves; the lamps show neither to the camera nor in
    reflections. Returns the lights placed."""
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
    return placed


def floodlight_facades(
    collection, spots, ground, scene, depsgraph, spacing=4.5, seed=0, wash_spacing=12.0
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
    Returns the uplights and the washers placed."""
    rng = random.Random(seed * 71 + 5)
    placed, washers = [], []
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
        beam.energy = 3500.0 * rng.uniform(0.82, 1.18)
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
        washer.energy = 14000.0 * rng.uniform(0.9, 1.1)
        washer.color = (1.0, 0.72 + rng.uniform(-0.02, 0.02), 0.45 + rng.uniform(-0.03, 0.03))
        washer.spot_size = math.radians(70.0)
        washer.spot_blend = 0.9
        washer.shadow_soft_size = 0.25
        lamp = bpy.data.objects.new(washer.name, washer)
        lamp.location = wall - inward * out + Vector((0, 0, 8.0))
        lamp.visible_camera = False
        target = wall + Vector((0, 0, 12.0))
        lamp.rotation_euler = (target - lamp.location).to_track_quat("-Z", "Y").to_euler()
        collection.objects.link(lamp)
        washers.append((wall, lamp))
    return placed, [lamp for _, lamp in washers]


def build_ortho_ground(image_path, extent_m, bounds, ground, collection, street_collar_m=14.0):
    """Lay a model-aligned georeferenced orthophoto plane outside the immediate building + street
    corridor so foreground 3D asphalt, kerbs & paving stay razor-sharp while distant surroundings
    match real Danish aerial context."""
    path = Path(image_path)
    if not path.is_file():
        return
    ex0, ey0, ex1, ey1 = extent_m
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
    links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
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
        seam.inputs["Scale"].default_value = 1.75
        seam.inputs["Distortion"].default_value = 0.08
        links.new(coord.outputs["UV"], seam.inputs["Vector"])
        seam_ramp = nodes.new("ShaderNodeMapRange")
        seam_ramp.inputs["From Min"].default_value = 0.88
        seam_ramp.inputs["From Max"].default_value = 0.99
        seam_ramp.inputs["To Min"].default_value = 0.0
        seam_ramp.inputs["To Max"].default_value = 1.0
        links.new(seam.outputs["Fac"], seam_ramp.inputs["Value"])
        seam_bump = nodes.new("ShaderNodeBump")
        seam_bump.inputs["Distance"].default_value = 0.008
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
        dark_seam.inputs[1].default_value = 0.48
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
    threshold = max(numpy.percentile(ring, 99), numpy.percentile(luminance[distance >= 8], 99.99))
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
):
    """Compositor: physical aerial perspective haze (Cycles Mist pass), colour saturation,
    optical highlight bloom, lens distortion & chromatic aberration, radial vignetting, and
    subtle full-frame camera sensor micro-grain."""
    tree = bpy.data.node_groups.new("Tetragon photographic finish", "CompositorNodeTree")
    tree.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    nodes, links = tree.nodes, tree.links
    rl = nodes.new("CompositorNodeRLayers")
    image = rl.outputs["Image"]
    if aerial_haze and "Mist" in rl.outputs:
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


def recoloured(mat, color, cache):
    """A copy of a context finish in a neighbour's own colour (#rrggbb, sRGB): every stop of its
    seeded palette and every unlinked base tint set to it, so its weathering, tone and grain still
    vary it. One copy per finish and colour."""
    key = (mat.name, color)
    if key not in cache:
        rgb = hex_linear(color)
        copy = mat.copy()
        copy.name = f"{mat.name} {color}"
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
        # rather than one barracks: bays 2.7-3.5 m, storeys 2.85-3.25 m, windows 36-50 % of a
        # bay wide and 1.45-1.85 m tall with a stone sill, over a ground floor 3.4-4.0 m tall
        # that is a shopfront (glass under a dark fascia) for two in three of them. A bump
        # round each pane reads as its reveal. Painted, not modelled: context stays
        # subordinate to the subject.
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

        bsdf = nodes.get("Principled BSDF")
        colour, rough = bsdf.inputs["Base Color"].links[0].from_socket, 0.9
        for mask, tone, value in (
            (op("LESS_THAN", z, 0.4), (0.13, 0.13, 0.125, 1), 0.85),  # plinth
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


def context_massing(buildings, ground, collection, windows, photoreal=False, subject_bounds=None):
    """Neighbouring buildings as plain volumes (see tetragon.rendering.ContextBuilding): walls
    from just below the ground to the eave, a flat top there, and the roof from its outline up
    to the inset cap. When photoreal & windows are enabled, nearby neighbours automatically get
    real 3D architectural relief (eave cornices, plinth bands, protruding window sills, slim
    multi-pane frames, and reflective glass) integrated into each neighbour's mesh so cut-aways
    keep working cleanly. Illustrative context, not surveyed."""
    wall, gable, roof = massing_materials(ground, windows, photoreal=photoreal)
    trim_mat = frame_mat = ctx_glass = dark_frame_mat = plinth_mat = awning_mat = None
    if photoreal and windows:
        trim_mat = material("Context massing 3D trim - illustrative", (0.30, 0.28, 0.25), 0.85)
        trim_mat["TetragonRole"] = "stone"
        frame_mat = material(
            "Context massing 3D window frame - illustrative", (0.34, 0.33, 0.30), 0.42
        )
        dark_frame_mat = material(
            "Context massing 3D dark window frame - illustrative", (0.045, 0.05, 0.052), 0.4
        )
        plinth_mat = material("Context massing 3D plinth - illustrative", (0.14, 0.14, 0.135), 0.88)
        plinth_mat["TetragonRole"] = "concrete"
        ctx_glass = material(
            "Context massing 3D glass - illustrative", (0.028, 0.036, 0.042), 0.025
        )
        g_nodes, g_links = ctx_glass.node_tree.nodes, ctx_glass.node_tree.links
        g_bsdf = g_nodes.get("Principled BSDF")
        g_bsdf.inputs["Specular IOR Level"].default_value = 1.0
        g_bsdf.inputs["Coat Weight"].default_value = 1.0
        g_bsdf.inputs["Coat IOR"].default_value = 1.56
        g_bsdf.inputs["Coat Roughness"].default_value = 0.012
        # Per-window Voronoi interior shade variance (dark rooms vs soft backlit curtains) + float-glass wave!
        g_geom = g_nodes.new("ShaderNodeNewGeometry")
        g_cell = g_nodes.new("ShaderNodeTexVoronoi")
        g_cell.inputs["Scale"].default_value = 0.52
        g_cell.inputs["Randomness"].default_value = 0.08
        g_links.new(g_geom.outputs["Position"], g_cell.inputs["Vector"])
        g_var = g_nodes.new("ShaderNodeTexNoise")
        g_var.inputs["Scale"].default_value = 0.65
        g_var.inputs["Detail"].default_value = 2.0
        g_links.new(g_geom.outputs["Position"], g_var.inputs["Vector"])
        g_ramp = g_nodes.new("ShaderNodeValToRGB")
        g_ramp.color_ramp.elements[0].position = 0.25
        g_ramp.color_ramp.elements[0].color = (0.012, 0.016, 0.020, 1.0)
        e_mid = g_ramp.color_ramp.elements.new(0.72)
        e_mid.color = (0.048, 0.056, 0.062, 1.0)
        g_ramp.color_ramp.elements[2].position = 0.90
        g_ramp.color_ramp.elements[2].color = (0.14, 0.135, 0.125, 1.0)  # occasional sheer curtain
        g_links.new(g_cell.outputs["Color"], g_ramp.inputs[0])
        g_links.new(g_ramp.outputs["Color"], g_bsdf.inputs["Base Color"])
        g_wb = g_nodes.new("ShaderNodeBump")
        g_wb.inputs["Distance"].default_value = 0.0025
        g_wb.inputs["Strength"].default_value = 0.26
        g_links.new(g_var.outputs["Fac"], g_wb.inputs["Height"])
        g_links.new(g_wb.outputs["Normal"], g_bsdf.inputs["Coat Normal"])
        # Historic Copenhagen ground-floor canvas shopfront awning palette (seeded per building).
        awning_mat = material("Context massing 3D awning - illustrative", (0.06, 0.12, 0.08), 0.86)
        an_n, an_l = awning_mat.node_tree.nodes, awning_mat.node_tree.links
        an_pal = an_n.new("ShaderNodeValToRGB")
        an_pal.color_ramp.interpolation = "CONSTANT"
        aw_cols = [
            (0.032, 0.082, 0.052),  # classic Copenhagen forest green
            (0.145, 0.028, 0.034),  # deep historic burgundy
            (0.030, 0.048, 0.088),  # midnight navy
            (0.052, 0.054, 0.056),  # weathered charcoal canvas
            (0.28, 0.24, 0.18),  # warm weathered cream canvas
        ]
        ae = an_pal.color_ramp.elements
        ae[0].color, ae[1].position = (*aw_cols[0], 1), 1 / len(aw_cols)
        ae[1].color = (*aw_cols[1], 1)
        for ia, ac in enumerate(aw_cols[2:], start=2):
            ae.new(ia / len(aw_cols)).color = (*ac, 1)
        an_l.new(an_n.new("ShaderNodeObjectInfo").outputs["Random"], an_pal.inputs["Fac"])
        an_l.new(an_pal.outputs["Color"], an_n.get("Principled BSDF").inputs["Base Color"])

    def add_3d_box(verts, faces, idxs, origin, tang, out_n, u0, u1, z0, z1, d0, d1, m_idx):
        off = len(verts)
        for z in (z0, z1):
            for d in (d0, d1):
                for u in (u0, u1):
                    p = origin + tang * u + out_n * d + Vector((0, 0, z))
                    verts.append((p.x, p.y, p.z))
        for q in (
            (0, 2, 3, 1),
            (4, 5, 7, 6),
            (0, 1, 5, 4),
            (2, 6, 7, 3),
            (0, 4, 6, 2),
            (1, 3, 7, 5),
        ):
            faces.append(tuple(off + k for k in q))
            idxs.append(m_idx)

    def add_quad(verts, faces, idxs, pts, normal, m_idx):
        """A quad wound so its normal agrees with `normal` (shading and occlusion read it)."""
        a, b, c = (Vector(q) for q in pts[:3])
        if (b - a).cross(c - a).dot(normal) < 0:
            pts = pts[::-1]
        off = len(verts)
        verts.extend(tuple(q) for q in pts)
        faces.append(tuple(range(off, off + 4)))
        idxs.append(m_idx)

    def facade(verts, faces, idxs, building, orig, tang, out_n, elen, base, top):
        """One street or yard wall of a near neighbour, in the manner of the subject's: the wall
        plane holed for a seeded window grid (plinth, storeys, bays), each opening with real
        reveals, recessed glass, a light or dark frame with mullion and transom, and an outer
        stone sill; a stepped eave cornice, a belt course over the ground floor and a darker
        plinth. Seeded per building, so a neighbour keeps one rhythm on every wall and view."""
        rng_b = random.Random(f"{building['id']}:facade")
        bay = rng_b.uniform(2.55, 3.15)
        win_w = rng_b.uniform(1.05, 1.3)
        win_h = rng_b.uniform(1.55, 1.85)
        reveal = rng_b.uniform(0.16, 0.24)
        plinth_h = rng_b.uniform(0.7, 1.1)
        storey = rng_b.uniform(2.85, 3.15)
        frame_idx = 6 if rng_b.random() < 0.35 else 4
        mullion, transom = rng_b.random() < 0.75, rng_b.random() < 0.7
        up = Vector((0, 0, 1))

        def at(u, z, d):
            q = orig + tang * u + out_n * d
            return (q.x, q.y, z)

        def wall_rect(u0, u1, z0, z1):
            if u1 - u0 > 1e-3 and z1 - z0 > 1e-3:
                add_quad(
                    verts,
                    faces,
                    idxs,
                    [at(u0, z0, 0), at(u1, z0, 0), at(u1, z1, 0), at(u0, z1, 0)],
                    out_n,
                    1,
                )

        zf0 = ground + plinth_h
        usable = top - zf0 - 0.55
        floors = max(1, int(usable / storey + 0.5))
        hs = usable / floors
        margin = max(0.7, bay * 0.35)
        span = elen - 2 * margin
        n_bays = int(span / bay + 0.5) if span > win_w + 0.4 else 0
        bay_w = span / n_bays if n_bays else 0.0
        win_w = min(win_w, bay_w - 0.5) if n_bays else 0.0
        rows = []
        if n_bays and win_w >= 0.6 and hs >= 2.3:
            for k in range(floors):
                sill = zf0 + k * hs + (0.75 if k == 0 else 0.85)
                head = min(sill + win_h, zf0 + (k + 1) * hs - 0.35, top - 0.6)
                if head - sill >= 0.9:
                    rows.append((sill, head))
        if not rows:
            wall_rect(0.0, elen, base, top)
        else:
            cols = [
                (margin + (i + 0.5) * bay_w - win_w / 2, margin + (i + 0.5) * bay_w + win_w / 2)
                for i in range(n_bays)
            ]
            z = base
            for sill, head in rows:
                wall_rect(0.0, elen, z, sill)
                edges_u = [0.0] + [u for c in cols for u in c] + [elen]
                for j in range(0, len(edges_u), 2):
                    wall_rect(edges_u[j], edges_u[j + 1], sill, head)
                z = head
                for u0, u1 in cols:
                    # Reveals: jambs, head and the inner sill, back to the glass.
                    add_quad(
                        verts,
                        faces,
                        idxs,
                        [
                            at(u0, sill, 0),
                            at(u0, sill, -reveal),
                            at(u0, head, -reveal),
                            at(u0, head, 0),
                        ],
                        tang,
                        1,
                    )
                    add_quad(
                        verts,
                        faces,
                        idxs,
                        [
                            at(u1, sill, 0),
                            at(u1, head, 0),
                            at(u1, head, -reveal),
                            at(u1, sill, -reveal),
                        ],
                        -tang,
                        1,
                    )
                    add_quad(
                        verts,
                        faces,
                        idxs,
                        [
                            at(u0, head, 0),
                            at(u0, head, -reveal),
                            at(u1, head, -reveal),
                            at(u1, head, 0),
                        ],
                        -up,
                        1,
                    )
                    add_quad(
                        verts,
                        faces,
                        idxs,
                        [
                            at(u0, sill, 0),
                            at(u1, sill, 0),
                            at(u1, sill, -reveal),
                            at(u0, sill, -reveal),
                        ],
                        up,
                        3,
                    )
                    # Glass set back in the opening, the frame just in front of it.
                    dg = -reveal * 0.72
                    add_quad(
                        verts,
                        faces,
                        idxs,
                        [at(u0, sill, dg), at(u1, sill, dg), at(u1, head, dg), at(u0, head, dg)],
                        out_n,
                        5,
                    )
                    fd0, fd1 = dg, dg + 0.045
                    add_3d_box(
                        verts,
                        faces,
                        idxs,
                        orig,
                        tang,
                        out_n,
                        u0,
                        u0 + 0.065,
                        sill,
                        head,
                        fd0,
                        fd1,
                        frame_idx,
                    )
                    add_3d_box(
                        verts,
                        faces,
                        idxs,
                        orig,
                        tang,
                        out_n,
                        u1 - 0.065,
                        u1,
                        sill,
                        head,
                        fd0,
                        fd1,
                        frame_idx,
                    )
                    add_3d_box(
                        verts,
                        faces,
                        idxs,
                        orig,
                        tang,
                        out_n,
                        u0,
                        u1,
                        head - 0.065,
                        head,
                        fd0,
                        fd1,
                        frame_idx,
                    )
                    add_3d_box(
                        verts,
                        faces,
                        idxs,
                        orig,
                        tang,
                        out_n,
                        u0,
                        u1,
                        sill,
                        sill + 0.065,
                        fd0,
                        fd1,
                        frame_idx,
                    )
                    if mullion:
                        uc = (u0 + u1) / 2
                        add_3d_box(
                            verts,
                            faces,
                            idxs,
                            orig,
                            tang,
                            out_n,
                            uc - 0.03,
                            uc + 0.03,
                            sill,
                            head,
                            fd0,
                            fd1 - 0.005,
                            frame_idx,
                        )
                    if transom:
                        zt = head - (head - sill) * 0.3
                        add_3d_box(
                            verts,
                            faces,
                            idxs,
                            orig,
                            tang,
                            out_n,
                            u0,
                            u1,
                            zt - 0.03,
                            zt + 0.03,
                            fd0,
                            fd1 - 0.005,
                            frame_idx,
                        )
                    # Outer stone sill, proud of the wall.
                    add_3d_box(
                        verts,
                        faces,
                        idxs,
                        orig,
                        tang,
                        out_n,
                        u0 - 0.06,
                        u1 + 0.06,
                        sill - 0.07,
                        sill,
                        -0.02,
                        0.075,
                        3,
                    )
            wall_rect(0.0, elen, z, top)
            # Subtle understated ground-floor shopfront awnings on ~22% of street-facing neighbours.
            if rows and rng_b.random() < 0.22 and elen >= 8.0:
                aw_z_top = rows[0][1] + 0.14
                aw_z_bot = aw_z_top - 0.36
                aw_proj = 1.08
                for u0, u1 in cols:
                    ua, ub = u0 - 0.22, u1 + 0.22
                    # Sloped canvas canopy + short vertical front valance (slot 8 = awning_mat).
                    add_quad(
                        verts,
                        faces,
                        idxs,
                        [
                            at(ua, aw_z_top, 0.0),
                            at(ub, aw_z_top, 0.0),
                            at(ub, aw_z_bot, aw_proj),
                            at(ua, aw_z_bot, aw_proj),
                        ],
                        (out_n * 0.35 + up).normalized(),
                        8,
                    )
                    add_3d_box(
                        verts,
                        faces,
                        idxs,
                        orig,
                        tang,
                        out_n,
                        ua,
                        ub,
                        aw_z_bot - 0.18,
                        aw_z_bot,
                        aw_proj - 0.03,
                        aw_proj,
                        8,
                    )
        # Stepped eave cornice and plinth, run past both ends by their projection so corners close.
        for z0, z1, proj in (
            (top - 0.44, top - 0.3, 0.05),
            (top - 0.3, top - 0.15, 0.14),
            (top - 0.15, top + 0.02, 0.26),
        ):
            add_3d_box(
                verts, faces, idxs, orig, tang, out_n, -proj, elen + proj, z0, z1, -0.01, proj, 3
            )
        if rows and floors > 1:
            zb = zf0 + hs
            add_3d_box(
                verts,
                faces,
                idxs,
                orig,
                tang,
                out_n,
                -0.06,
                elen + 0.06,
                zb - 0.06,
                zb + 0.08,
                -0.01,
                0.06,
                3,
            )
        add_3d_box(
            verts,
            faces,
            idxs,
            orig,
            tang,
            out_n,
            -0.04,
            elen + 0.04,
            ground - 0.1,
            zf0 - 0.05,
            -0.01,
            0.04,
            7,
        )

    def chimneys(verts, faces, idxs, building, top, ridge, cap):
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
        orig = Vector((a[0], a[1], 0.0)) - side * 0.3
        for _ in range(rng_c.randint(1, 3)):
            u = length * rng_c.uniform(0.15, 0.85)
            h = rng_c.uniform(0.8, 1.3)
            add_3d_box(
                verts,
                faces,
                idxs,
                orig,
                tang,
                side,
                u - 0.45,
                u + 0.45,
                ridge - 0.8,
                ridge + h,
                0.0,
                0.6,
                1,
            )
            add_3d_box(
                verts,
                faces,
                idxs,
                orig,
                tang,
                side,
                u - 0.52,
                u + 0.52,
                ridge + h,
                ridge + h + 0.08,
                -0.07,
                0.67,
                3,
            )

    def roof_dormers(verts, faces, idxs, building, orig, tang, out_n, elen, top, ridge):
        """Rhythmic Copenhagen pitched roof dormers along sloped neighbour eaves."""
        if ridge - top < 2.0 or elen < 7.5:
            return
        rng_d = random.Random(f"{building['id']}:dormers")
        spacing = rng_d.uniform(5.2, 7.0)
        n_d = max(1, int((elen - 3.6) / spacing))
        step = (elen - 3.6) / max(1, n_d)
        dw, dh = 1.38, min(1.65, (ridge - top) * 0.62)
        inset = -0.85
        for di in range(n_d):
            uc = 1.8 + (di + 0.5) * step
            # Dormer cheeks & rear housing set into the roof slope (slot 2 = roof material).
            add_3d_box(
                verts,
                faces,
                idxs,
                orig,
                tang,
                out_n,
                uc - dw / 2,
                uc + dw / 2,
                top + 0.10,
                top + 0.10 + dh,
                inset - 1.4,
                inset,
                2,
            )
            # Overhanging stone/zinc dormer cap pediment (slot 3 = trim_mat).
            add_3d_box(
                verts,
                faces,
                idxs,
                orig,
                tang,
                out_n,
                uc - dw / 2 - 0.12,
                uc + dw / 2 + 0.12,
                top + 0.10 + dh,
                top + 0.24 + dh,
                inset - 1.45,
                inset + 0.16,
                3,
            )
            # Recessed dormer window glass (slot 5) & slim vertical mullion (slot 4).
            add_3d_box(
                verts,
                faces,
                idxs,
                orig,
                tang,
                out_n,
                uc - dw * 0.38,
                uc + dw * 0.38,
                top + 0.26,
                top + dh - 0.12,
                inset - 0.02,
                inset + 0.03,
                5,
            )
            add_3d_box(
                verts,
                faces,
                idxs,
                orig,
                tang,
                out_n,
                uc - 0.035,
                uc + 0.035,
                top + 0.24,
                top + dh - 0.10,
                inset + 0.01,
                inset + 0.06,
                4,
            )

    objects = []
    recolour_cache = {}
    for building in buildings:
        ring, top = building["ring"], building["eave_m"]
        roof_ring, cap, ridge = building["roof"], building["cap"], building["ridge_m"]
        n, m = len(ring), len(roof_ring)
        base = ground - 0.3
        vertices = [(x, y, base) for x, y in ring] + [(x, y, top) for x, y in ring]
        vertices += [(x, y, top) for x, y in roof_ring] + [(x, y, ridge) for x, y in cap]
        # Nearby photoreal neighbours (measured from the subject's perimeter AABB so large civic
        # buildings still dress across-the-street neighbours) use real 3D windows/cornices!
        bx_c = sum(p[0] for p in ring) / n
        by_c = sum(p[1] for p in ring) / n
        if subject_bounds is None:
            near_dist = 0.0
        else:
            dx_s = max(subject_bounds[0] - bx_c, 0.0, bx_c - subject_bounds[3])
            dy_s = max(subject_bounds[1] - by_c, 0.0, by_c - subject_bounds[4])
            near_dist = math.hypot(dx_s, dy_s)
        near_3d = bool(photoreal and windows and near_dist < 125.0)
        area2 = sum(
            ring[i][0] * ring[(i + 1) % n][1] - ring[(i + 1) % n][0] * ring[i][1] for i in range(n)
        )
        ccw = area2 > 0

        def edge_frame(i, ring=ring, ccw=ccw, n=n):
            (ax, ay), (bx, by) = ring[i], ring[(i + 1) % n]
            elen = math.hypot(bx - ax, by - ay)
            if elen < 1e-6:
                return None
            tang = Vector(((bx - ax) / elen, (by - ay) / elen, 0.0))
            out_n = Vector((tang.y, -tang.x, 0.0)) if ccw else Vector((-tang.y, tang.x, 0.0))
            return Vector((ax, ay, 0.0)), tang, out_n, elen

        # Near neighbours' street and yard walls are built as holed facades (below); every other
        # wall stays one plain face from just below the ground to the eave.
        dressed = {
            i
            for i in range(n)
            if near_3d
            and not building["party"][i]
            and top - ground >= 3.5
            and (f := edge_frame(i)) is not None
            and f[3] >= 2.2
        }
        faces = [(i, (i + 1) % n, n + (i + 1) % n, n + i) for i in range(n) if i not in dressed]
        indices = [
            1 if (building["party"][i] or near_3d) else 0 for i in range(n) if i not in dressed
        ]
        faces.append(tuple(range(n, 2 * n)))  # flat at the eave (bays; under the roof)
        indices.append(2)
        r, c = 2 * n, 2 * n + m
        if ridge > top:
            faces += [(r + i, r + (i + 1) % m, c + (i + 1) % m, c + i) for i in range(m)]
            faces.append(tuple(range(c, c + m)))
            indices += [2] * (m + 1)

        if near_3d:
            for i in sorted(dressed):
                orig, tang, out_n, elen = edge_frame(i)
                facade(vertices, faces, indices, building, orig, tang, out_n, elen, base, top)
                roof_dormers(
                    vertices, faces, indices, building, orig, tang, out_n, elen, top, ridge
                )
            chimneys(vertices, faces, indices, building, top, ridge, cap)

        # A neighbour's own colours (its roof read from the orthophoto, say) replace the
        # seeded palette in copies of its wall, gable and roof finishes.
        own_wall, own_gable, own_roof = wall, gable, roof
        if building.get("wall_color"):
            own_wall = recoloured(wall, building["wall_color"], recolour_cache)
            own_gable = recoloured(gable, building["wall_color"], recolour_cache)
        if building.get("roof_color"):
            own_roof = recoloured(roof, building["roof_color"], recolour_cache)
        obj = mesh_object(
            "Context massing " + building["id"], vertices, faces, own_wall, collection
        )
        obj.data.materials.append(own_gable)
        obj.data.materials.append(own_roof)
        if near_3d:
            obj.data.materials.append(trim_mat)
            obj.data.materials.append(frame_mat)
            obj.data.materials.append(ctx_glass)
            obj.data.materials.append(dark_frame_mat)
            obj.data.materials.append(plinth_mat)
            obj.data.materials.append(awning_mat)
        obj.data.polygons.foreach_set("material_index", indices)
        obj["GeoDanmarkId"] = building["id"]
        obj["ContextStatus"] = "Illustrative massing from GeoDanmark roof-edge outlines"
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
    ramp.color_ramp.elements[0].color = (0.018, 0.048, 0.008, 1)
    e_mid = ramp.color_ramp.elements.new(0.54)
    e_mid.color = (0.048, 0.102, 0.016, 1)
    ramp.color_ramp.elements[2].position = 0.82
    ramp.color_ramp.elements[2].color = (0.095, 0.145, 0.025, 1)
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
    vertices, faces, material_ids = [], [], []
    lean_k = 0.62 if photoreal else 0.4
    for _ in range(count):
        point = sample()
        if point is None:
            continue
        x, y = point
        for _ in range(3):
            a = rng.uniform(0, 2 * math.pi)
            h, w = rng.uniform(0.022, 0.068 if photoreal else 0.08), rng.uniform(0.002, 0.004)
            dx, dy = math.cos(a), math.sin(a)
            offset = len(vertices)
            vertices.extend(
                [
                    (x - dy * w, y + dx * w, ground),
                    (x + dy * w, y - dx * w, ground),
                    (x + dx * h * lean_k, y + dy * h * lean_k, ground + h),
                ]
            )
            faces.append((offset, offset + 1, offset + 2))
            material_ids.append(rng.randrange(len(grass_mats)))
    blades = mesh_object(name, vertices, faces, grass_mats[0], collection)
    for mat in grass_mats[1:]:
        blades.data.materials.append(mat)
    blades.data.polygons.foreach_set("material_index", material_ids)
    return blades


HEDGE_LEAVES_PER_M2 = 650


def plantings(layout, ground, collection, rng, materials, photoreal=False, lib=None):
    """Front gardens from rendering.planting_layout: lawns as grass over their triangles, just
    above the ground, and clipped hedges (see hedge). With `lib`, scatters GPU-instanced
    photo-scanned botanical grass tufts over scanned grass turf."""
    lawn = lawn_material(materials, photoreal=photoreal, lib=lib)
    leaf_mats = [
        material("Hedge leaf " + str(i), color, 0.48 if photoreal else 0.8)
        for i, color in enumerate(
            [(0.035, 0.085, 0.018), (0.07, 0.15, 0.03), (0.12, 0.21, 0.045), (0.05, 0.12, 0.028)]
        )
    ]
    for mat in leaf_mats:
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        bsdf.inputs["Subsurface Weight"].default_value = 0.22 if photoreal else 0.08
        if photoreal:
            bsdf.inputs["Subsurface Scale"].default_value = 0.015
            bsdf.inputs["Specular IOR Level"].default_value = 0.55
    core = material("Hedge core", (0.012, 0.03, 0.008), 1)
    for k, item in enumerate(layout):
        if item["kind"] == "lawn":
            vertices, faces = [], []
            for triangle in item["triangles"]:
                faces.append(tuple(range(len(vertices), len(vertices) + 3)))
                vertices.extend((x, y, ground + 0.012) for x, y in triangle)
            mesh_object(f"Illustrative lawn {k}", vertices, faces, lawn, collection)
            weights = []
            for (ax, ay), (bx, by), (cx, cy) in item["triangles"]:
                weights.append(abs((bx - ax) * (cy - ay) - (by - ay) * (cx - ax)) / 2)

            def sample(triangles=item["triangles"], weights=weights):
                (ax, ay), (bx, by), (cx, cy) = rng.choices(triangles, weights)[0]
                u, v = rng.random(), rng.random()
                if u + v > 1:
                    u, v = 1 - u, 1 - v
                return ax + u * (bx - ax) + v * (cx - ax), ay + u * (by - ay) + v * (cy - ay)

            if photoreal and lib is not None:
                # Continuous velvety mowed 3D grass blades across courtyard/boulevard lawns;
                # keep huge distant park expanses (> 1,500 m²) lean so Metal GPU stays fast!
                blade_count = (
                    24000
                    if item["area_m2"] > 1500.0
                    else max(18000, min(90000, int(item["area_m2"] * 1200)))
                )
                grass_blades(
                    f"Illustrative lawn blades {k}",
                    blade_count,
                    sample,
                    ground + 0.011,
                    rng,
                    collection,
                    photoreal=True,
                )
                # Tuck a small number of delicate botanical meadow herbs near lawn borders.
                has_cel = "celandine_01" in lib.manifest.get("models", {})
                if has_cel:
                    pts_ring = [p for t in item["triangles"] for p in t]
                    xs, ys = [p[0] for p in pts_ring], [p[1] for p in pts_ring]
                    lx0, lx1, ly0, ly1 = min(xs), max(xs), min(ys), max(ys)
                    cel = (
                        "celandine_01_a_LOD0",
                        "celandine_01_b_LOD0",
                        "celandine_01_c_LOD0",
                    )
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
                continue

            grass_blades(
                f"Illustrative lawn blades {k}",
                int(item["area_m2"] * (420 if photoreal else 260)),
                sample,
                ground + 0.012,
                rng,
                collection,
                photoreal=photoreal,
            )
            continue
        hedge(item, k, ground, collection, rng, leaf_mats, core)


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


def hedge(item, k, ground, collection, rng, leaf_mats, core):
    """One hedge from planting_layout, leg by leg: a dark core, inset 0.1 m, of the hedge's rounded
    profile, and leaves (and flowers) scattered over its sides, top and ends, a few cm in or out
    of the clipped surface, which billows in and out by up to billow_m in slow waves."""
    w, h, billow = item["width_m"], item["height_m"], item.get("billow_m", 0)
    share = item.get("flower_share", 0) if item.get("flower_color") else 0
    flower_mats = []
    if share:
        base = hex_linear(item["flower_color"])
        for i, f in enumerate((1.0, 1.25, 0.8)):
            mat = material(f"Hedge flower {k}.{i}", tuple(min(1, c * f) for c in base), 0.55)
            mat.node_tree.nodes.get("Principled BSDF").inputs[
                "Subsurface Weight"
            ].default_value = 0.1
            flower_mats.append(mat)
    perimeter, at, inside = hedge_profile(w, h)
    inner_perimeter, inner_at, _ = hedge_profile(w - 0.2, h - 0.1)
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

        # The core: the inner profile swept along the leg, 0.1 m short of each end, capped.
        ring = [inner_at(inner_perimeter * i / 24) for i in range(25)]
        ring = [(y + 0.1, z) for (y, z), _ in ring]
        verts = [tuple(world(x, y, z)) for x in (0.1, length - 0.1) for y, z in ring]
        n = len(ring)
        quads = [(i, i + 1, n + i + 1, n + i) for i in range(n - 1)] + [(n - 1, 0, n, 2 * n - 1)]
        caps = [tuple(range(n))[::-1], tuple(range(n, 2 * n))]
        mesh_object(f"Illustrative hedge core {k}.{j}", verts, quads + caps, core, collection)
        waves = [
            (rng.uniform(0.7, 1.6), rng.uniform(0.5, 1.1), rng.uniform(0, 6.3), rng.uniform(0, 6.3))
            for _ in range(3)
        ]

        def bulge(t, s, waves=waves):
            return (
                billow
                * sum(
                    math.sin(2 * math.pi * t / a + p) * math.sin(2 * math.pi * s / b + q)
                    for a, b, p, q in waves
                )
                / len(waves)
                * 1.6
            )

        mantle, ends = perimeter * length, 2 * end_area
        count = int((mantle + ends) * HEDGE_LEAVES_PER_M2 * (1 + share))
        groups = {"leaves": ([], [], []), "flowers": ([], [], [])}
        for _ in range(count):
            # Flowers (forsythia's clusters along the twigs) crowd the outer surface; leaves
            # reach further in.
            flower = rng.random() < share
            depth = rng.uniform(-0.03, 0.04) if flower else rng.uniform(-0.07, 0.035)
            if rng.random() * (mantle + ends) < mantle:
                t, s = rng.random() * length, rng.random() * perimeter
                (ly, lz), (ny, nz) = at(s)
                out = bulge(t, s) + depth
                lx, ly, lz = t, ly + ny * out, lz + nz * out
            else:
                while True:
                    ly, lz = rng.random() * w, rng.random() * h
                    if inside(ly, lz):
                        break
                out = bulge(0, ly + lz) + depth  # outward from the end
                lx = -out if rng.random() < 0.5 else length + out
            vertices, tris, material_ids = groups["flowers" if flower else "leaves"]
            point = world(lx, ly, lz)
            size = rng.uniform(0.022, 0.036) if flower else rng.uniform(0.03, 0.06)
            u = Vector([rng.uniform(-1, 1) for _ in range(3)]).normalized() * size
            v = u.cross(Vector((0.2, 0.4, 1))).normalized() * size * (0.8 if flower else 0.5)
            offset = len(vertices)
            vertices.append(tuple(point + u.cross(v).normalized() * size * 0.09))
            for i in range(6):
                a = i * math.pi / 3
                vertices.append(tuple(point + u * math.cos(a) + v * math.sin(a)))
            index = rng.randrange(len(flower_mats if flower else leaf_mats))
            for i in range(6):
                tris.append((offset, offset + 1 + i, offset + 1 + (i + 1) % 6))
                material_ids.append(index)
        for name, mats in (("leaves", leaf_mats), ("flowers", flower_mats)):
            vertices, tris, material_ids = groups[name]
            if not tris:
                continue
            obj = mesh_object(
                f"Illustrative hedge {name} {k}.{j}", vertices, tris, mats[0], collection
            )
            for mat in mats[1:]:
                obj.data.materials.append(mat)
            obj.data.polygons.foreach_set("material_index", material_ids)
            obj.data.polygons.foreach_set("use_smooth", [True] * len(material_ids))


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


def _bark_material(name, birch=False, ground=0.0):
    """Procedural multi-scale European tree bark: deep vertical fissures with subtle mossy basal
    dampness for linden/elm/plane, or peeling papery lenticel bark with rugged dark base for birch."""
    mat = material(name, (0.58, 0.56, 0.52) if birch else (0.095, 0.076, 0.058), 0.88)
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    geom = nodes.new("ShaderNodeNewGeometry")
    sep_z = nodes.new("ShaderNodeSeparateXYZ")
    links.new(geom.outputs["Position"], sep_z.inputs[0])
    scale = nodes.new("ShaderNodeVectorMath")
    scale.operation = "MULTIPLY"
    scale.inputs[1].default_value = (3.6, 3.6, 26.0) if birch else (18.0, 18.0, 2.2)
    links.new(geom.outputs["Position"], scale.inputs[0])
    noise = nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 1.0
    noise.inputs["Detail"].default_value = 4.0
    noise.inputs["Roughness"].default_value = 0.68
    links.new(scale.outputs["Vector"], noise.inputs["Vector"])
    vor = nodes.new("ShaderNodeTexVoronoi")
    vor.feature = "DISTANCE_TO_EDGE"
    vor.inputs["Scale"].default_value = 1.4 if birch else 1.8
    links.new(scale.outputs["Vector"], vor.inputs["Vector"])
    comb = nodes.new("ShaderNodeMath")
    comb.operation = "MULTIPLY_ADD"
    comb.inputs[1].default_value = 0.35 if birch else 0.58
    links.new(vor.outputs["Distance"], comb.inputs[0])
    links.new(noise.outputs["Fac"], comb.inputs[2])
    ramp = nodes.new("ShaderNodeValToRGB")
    if birch:
        ramp.color_ramp.elements[0].position = 0.28
        ramp.color_ramp.elements[0].color = (0.055, 0.050, 0.045, 1)
        e1 = ramp.color_ramp.elements.new(0.44)
        e1.color = (0.50, 0.48, 0.44, 1)
        ramp.color_ramp.elements[2].position = 0.78
        ramp.color_ramp.elements[2].color = (0.72, 0.70, 0.65, 1)
    else:
        ramp.color_ramp.elements[0].position = 0.25
        ramp.color_ramp.elements[0].color = (0.020, 0.016, 0.013, 1)
        e1 = ramp.color_ramp.elements.new(0.56)
        e1.color = (0.062, 0.050, 0.038, 1)
        ramp.color_ramp.elements[2].position = 0.86
        ramp.color_ramp.elements[2].color = (0.105, 0.088, 0.070, 1)
    links.new(comb.outputs[0], ramp.inputs[0])
    # Subtle dark mossy / rugged bark band near the base of the trunk (Z < ground + 1.35 m).
    base_m = nodes.new("ShaderNodeMapRange")
    base_m.clamp = True
    base_m.inputs["From Min"].default_value = ground + 0.05
    base_m.inputs["From Max"].default_value = ground + (0.95 if birch else 1.45)
    base_m.inputs["To Min"].default_value = 0.72 if birch else 0.38
    base_m.inputs["To Max"].default_value = 0.0
    links.new(sep_z.outputs["Z"], base_m.inputs["Value"])
    base_mix = nodes.new("ShaderNodeMix")
    base_mix.data_type = "RGBA"
    links.new(base_m.outputs["Result"], base_mix.inputs[0])
    links.new(ramp.outputs["Color"], base_mix.inputs[6])
    base_mix.inputs[7].default_value = (
        (0.042, 0.038, 0.033, 1.0) if birch else (0.024, 0.038, 0.014, 1.0)
    )
    links.new(base_mix.outputs[2], bsdf.inputs["Base Color"])
    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Distance"].default_value = 0.010 if birch else 0.020
    bump.inputs["Strength"].default_value = 0.45 if birch else 0.80
    links.new(noise.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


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


def botanical_foliage(sprays, n_mats, leaf_scale, width_k, is_birch, is_blossom, per_spray, seed):
    """A tree's leaves round its twig sprays ((tip, direction, cloud radius, height / tree
    height) each), as numpy (vertices, triangles, material indices): `per_spray` V-folded
    leaves per spray, 7-11 cm across times leaf_scale, spread through an ellipsoidal cloud
    and denser towards its surface, facing out and up with a jitter, and coloured from dark
    inside low down to light at the sunlit top (material index), as _append_botanical_leaf
    makes one."""
    import numpy

    rng = numpy.random.default_rng(seed)
    tips = numpy.array([tuple(t[0]) for t in sprays], dtype=numpy.float64)
    dirs = numpy.array([tuple(t[1]) for t in sprays], dtype=numpy.float64)
    crad = numpy.array([t[2] for t in sprays], dtype=numpy.float64)
    hnorm = numpy.array([t[3] for t in sprays], dtype=numpy.float64)
    n = per_spray
    count = len(sprays) * n
    tip = numpy.repeat(tips, n, axis=0)
    tdir = numpy.repeat(dirs, n, axis=0)
    rad_xy = numpy.repeat(crad * rng.uniform(0.85, 1.15, len(sprays)), n)
    rad_z = numpy.repeat(crad * rng.uniform(0.60, 0.85, len(sprays)), n)
    h_n = numpy.repeat(hnorm, n)
    ang = rng.uniform(0, 2 * math.pi, count)
    elev = rng.uniform(-0.75, 0.9, count)
    dist = rng.uniform(0.12, 1.0, count) ** 0.55  # denser towards the cloud's surface
    off = numpy.stack(
        [
            numpy.cos(ang) * numpy.cos(elev) * rad_xy * dist,
            numpy.sin(ang) * numpy.cos(elev) * rad_xy * dist,
            numpy.sin(elev) * rad_z * dist,
        ],
        axis=1,
    )
    pt = tip + off

    def unit(v):
        return v / numpy.maximum(numpy.linalg.norm(v, axis=1, keepdims=True), 1e-9)

    out = unit(off + tdir * 0.35 + numpy.array([0.0, 0.0, 0.25]))
    jitter = rng.uniform(-1, 1, (count, 3)) * numpy.array([0.45, 0.45, 0.35])
    fwd = unit(out + jitter)
    ref = numpy.where(numpy.abs(fwd[:, 2:3]) > 0.9, [[1.0, 0, 0]], [[0, 0, 1.0]])
    side = unit(numpy.cross(fwd, ref))
    up = unit(numpy.cross(fwd, side))
    size = (rng.uniform(0.052, 0.085, count) * leaf_scale)[:, None]
    w = size * width_k
    verts = numpy.stack(
        [
            pt - fwd * size * 0.46,
            pt + up * size * 0.08,
            pt - side * w + up * size * 0.16 - fwd * size * 0.06,
            pt + side * w + up * size * 0.16 - fwd * size * 0.06,
            pt + fwd * size * 0.56 - up * size * 0.06,
        ],
        axis=1,
    ).reshape(-1, 3)
    base = (numpy.arange(count) * 5)[:, None]
    tris = base[:, None, :] + numpy.array([[0, 1, 2], [0, 3, 1], [1, 4, 2], [1, 3, 4]])[None]
    tris = tris.reshape(-1, 3)
    sun = numpy.clip(h_n * 0.65 + dist * 0.35 + rng.uniform(-0.28, 0.28, count), 0, 1)
    if is_blossom:
        mids = rng.integers(0, n_mats, count)
    elif not is_birch and n_mats >= 6:
        # Lit leaves light at the top and the outside, dark low inside; a few (5.5 %) bronze.
        mids = numpy.minimum(4, (sun * 4.99).astype(int))
        mids[rng.random(count) < 0.055] = 5
    else:
        mids = numpy.minimum(n_mats - 1, (sun * (n_mats - 0.01)).astype(int))
    return verts, tris, numpy.repeat(mids, 4)


def crown_shell(sprays, count, seed):
    """Spray-like (tip, direction, cloud radius, height / tree height) entries spread over the
    outer shell of the crown the sprays span: an ellipsoid round them, lumpy (a few broad
    waves push its surface in and out by up to a fifth) so the crown reads as masses of
    foliage with gaps between them, as a linden's or a plane's does, rather than as separate
    tufts at the twig tips. botanical_foliage puts leaves round them."""
    import numpy

    rng = numpy.random.default_rng(seed)
    tips = numpy.array([tuple(t[0]) for t in sprays], dtype=numpy.float64)
    h_top = max(t[0].z / max(t[3], 1e-6) for t in sprays)
    lo, hi = numpy.percentile(tips, 4, axis=0), numpy.percentile(tips, 96, axis=0)
    centre = (lo + hi) / 2
    radii = numpy.maximum((hi - lo) / 2 * numpy.array([1.08, 1.08, 1.12]), 0.6)
    u = rng.normal(size=(count, 3))
    u /= numpy.linalg.norm(u, axis=1, keepdims=True)
    waves = (
        sum(numpy.sin(u @ rng.normal(size=3) * f + rng.uniform(0, 6.3)) for f in (2.0, 3.0, 5.0))
        / 3
    )
    depth = rng.uniform(0.72, 1.0, count) * (1 + 0.2 * waves)
    points = centre + u * radii * depth[:, None]
    keep = points[:, 2] > lo[2] - 0.2 * radii[2]  # no foliage hanging below the lowest limbs
    radius = float(numpy.mean(radii[:2]) * 0.22)
    return [
        (Vector(p), Vector(d), radius, float(p[2] / h_top))
        for p, d in zip(points[keep], u[keep], strict=True)
    ]


def build_trees(layout, ground, collection, seed, photoreal=True, lib=None):
    """Bespoke procedural botanical European urban trees (Linden/Elm/Plane, Silver Birch, Blossom):
    4-level recursive branching skeletons with root buttresses, deep procedural furrowed/lenticel
    bark, thousands of sculpted 3D V-folded translucent backlit leaves with crown-height colour
    variance, cast-iron Copenhagen tree grates inside bevelled granite pits, and kerbside fallen
    leaves. Distant park/avenue trees share lean GPU-instanced prototypes for fast Metal tracing."""
    bark_dark = _bark_material("Illustrative tree bark", birch=False, ground=ground)
    bark_birch = _bark_material("Illustrative birch bark", birch=True, ground=ground)
    palettes = {
        "deciduous": [
            leaf_material(f"Tree leaf {i}", c, 0.34, 0.28, photoreal)
            for i, c in enumerate(
                [
                    (0.016, 0.048, 0.009),  # deep shaded interior forest emerald
                    (0.028, 0.076, 0.014),  # dark linden canopy green
                    (0.048, 0.112, 0.020),  # rich midsummer European linden green
                    (0.075, 0.148, 0.026),  # warm sunlit mid-crown green
                    (0.115, 0.188, 0.032),  # bright chartreuse crown tips
                    (0.128, 0.120, 0.024),  # occasional late-summer warm olive-gold leaf
                ]
            )
        ],
        "birch": [
            leaf_material(f"Birch leaf {i}", c, 0.32, 0.34, photoreal)
            for i, c in enumerate(
                [
                    (0.030, 0.078, 0.014),
                    (0.056, 0.128, 0.022),
                    (0.095, 0.182, 0.032),
                    (0.145, 0.228, 0.042),
                ]
            )
        ],
        "blossom": [
            leaf_material(f"Blossom petal {i}", c, 0.42, 0.34, photoreal)
            for i, c in enumerate(
                [
                    (0.84, 0.72, 0.74),
                    (0.88, 0.82, 0.80),
                    (0.74, 0.54, 0.58),
                    (0.052, 0.120, 0.020),
                    (0.095, 0.175, 0.032),
                ]
            )
        ],
    }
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

    def build_botanical_prototype(proto_name, species_key, h, cr, rng_t):
        """Construct a local-origin (0, 0, 0) 4-level branching botanical European tree mesh pair."""
        is_birch = species_key == "birch"
        is_blossom = species_key == "blossom"
        bark = bark_birch if is_birch else bark_dark
        leaf_mats = palettes["birch" if is_birch else ("blossom" if is_blossom else "deciduous")]
        r_base = max(0.10, min(0.32, h * (0.022 if is_birch else 0.032)))

        verts, faces = [], []
        lean_x, lean_y = rng_t.uniform(-0.22, 0.22), rng_t.uniform(-0.22, 0.22)
        crown_break = h * (0.42 if is_birch else 0.33)
        leader_top = h * 0.84
        # Smooth organic stem from flared root buttress through central crown leader.
        pts = []
        n_stem = 10
        for s in range(n_stem):
            frac = s / (n_stem - 1)
            sway = math.sin(frac * math.pi * 1.3) * 0.14
            px = lean_x * frac + sway * math.cos(rng_t.uniform(0, 0.4) + frac * 1.6)
            py = lean_y * frac + sway * math.sin(rng_t.uniform(0, 0.4) + frac * 1.6)
            pz = leader_top * frac
            flare = 1.52 if s == 0 else (1.16 if s == 1 else 1.0)
            taper = max(0.10, (1.0 - frac) ** 0.82)
            pts.append((Vector((px, py, pz)), r_base * flare * taper))
        for (p0, r0), (p1, r1) in zip(pts, pts[1:], strict=False):
            _append_tube(verts, faces, p0, p1, r0, r1, segs=10)
        # Subtle root buttress ribs at ground contact.
        for ri in range(5):
            ra = ri * (2 * math.pi / 5) + rng_t.uniform(-0.25, 0.25)
            p_root_top = Vector((math.cos(ra) * r_base * 0.55, math.sin(ra) * r_base * 0.55, 0.42))
            p_root_bot = Vector((math.cos(ra) * r_base * 1.85, math.sin(ra) * r_base * 1.85, -0.02))
            _append_tube(verts, faces, p_root_top, p_root_bot, r_base * 0.42, r_base * 0.22, segs=6)

        leaf_verts, leaf_faces, leaf_mids = [], [], []
        n_boughs = 8 if is_birch else 9
        base_az = rng_t.uniform(0, 2 * math.pi)
        leaf_scale = 0.66 if is_birch else (0.85 if is_blossom else 1.0)
        twig_sprays = []  # (tip_pos, twig_dir, cluster_radius, height_norm)

        for bi in range(n_boughs):
            t_b = bi / max(1, n_boughs - 1)
            z_start = crown_break + (leader_top * 0.95 - crown_break) * t_b
            # Interpolate exact stem point at z_start
            s_idx = min(n_stem - 2, max(1, int((z_start / leader_top) * (n_stem - 1))))
            start_pt, start_r = pts[s_idx]
            az = base_az + bi * 2.39996 + rng_t.uniform(-0.22, 0.22)
            # Rounded European linden oval silhouette: widest at lower-mid crown, tapering near apex.
            env = math.sin(0.28 + t_b * 2.35)
            reach = cr * max(0.38, env) * rng_t.uniform(0.84, 1.06)
            rise = h * rng_t.uniform(0.18, 0.34) * (1.0 - 0.35 * t_b)
            dir_xy = Vector((math.cos(az), math.sin(az), 0.0))
            p1 = start_pt + dir_xy * (reach * 0.36) + Vector((0, 0, rise * 0.48))
            p2 = start_pt + dir_xy * (reach * 0.72) + Vector((0, 0, rise * 0.85))
            p3 = start_pt + dir_xy * reach + Vector((0, 0, rise * (0.72 if is_birch else 1.0)))
            r_b = max(0.025, start_r * rng_t.uniform(0.50, 0.64))
            _append_tube(verts, faces, start_pt, p1, r_b, r_b * 0.72, segs=7)
            _append_tube(verts, faces, p1, p2, r_b * 0.72, r_b * 0.45, segs=6)
            _append_tube(verts, faces, p2, p3, r_b * 0.45, r_b * 0.18, segs=5)
            twig_sprays.append((p3, (p3 - p2).normalized(), cr * 0.28, p3.z / h))

            # Level 3: Secondary forked limbs + Level 4: Fine outer twigs.
            n_sec = 4 if env > 0.75 else 3
            for si in range(n_sec):
                side_sgn = -1 if si % 2 == 0 else 1
                s_az = az + side_sgn * rng_t.uniform(0.45, 0.92)
                s_frac = 0.25 + 0.65 * (si / max(1, n_sec - 1))
                s_orig = p1.lerp(p3, s_frac)
                s_reach = reach * rng_t.uniform(0.32, 0.52)
                s_rise = h * rng_t.uniform(0.06, 0.18) * (0.45 if is_birch else 1.0)
                s_mid = s_orig + Vector(
                    (math.cos(s_az) * s_reach * 0.55, math.sin(s_az) * s_reach * 0.55, s_rise * 0.7)
                )
                s_end = s_orig + Vector(
                    (
                        math.cos(s_az) * s_reach,
                        math.sin(s_az) * s_reach,
                        s_rise * (0.35 if is_birch else 1.0),
                    )
                )
                r_s = max(0.014, r_b * 0.42 * (1.0 - 0.35 * s_frac))
                _append_tube(verts, faces, s_orig, s_mid, r_s, r_s * 0.55, segs=5)
                _append_tube(verts, faces, s_mid, s_end, r_s * 0.55, r_s * 0.20, segs=4)
                twig_sprays.append((s_end, (s_end - s_mid).normalized(), cr * 0.24, s_end.z / h))

                # Level 4: Tertiary drooping/fanning fine twigs at outer shell!
                for ti in range(3):
                    t_az = s_az + (ti - 1) * rng_t.uniform(0.50, 0.85)
                    t_orig = s_mid.lerp(s_end, rng_t.uniform(0.35, 0.95))
                    t_len = cr * rng_t.uniform(0.16, 0.28)
                    t_dz = (
                        -t_len * rng_t.uniform(0.25, 0.55)
                        if is_birch
                        else t_len * rng_t.uniform(-0.08, 0.38)
                    )
                    t_end = t_orig + Vector((math.cos(t_az) * t_len, math.sin(t_az) * t_len, t_dz))
                    _append_tube(verts, faces, t_orig, t_end, r_s * 0.26, 0.006, segs=4)
                    twig_sprays.append(
                        (t_end, (t_end - t_orig).normalized(), cr * 0.20, t_end.z / h)
                    )

        # Crown apex branching tuft for natural dome top.
        apex_base = pts[-1][0]
        for ai in range(4):
            a_az = base_az + ai * 1.57 + rng_t.uniform(-0.3, 0.3)
            a_end = apex_base + Vector(
                (math.cos(a_az) * cr * 0.32, math.sin(a_az) * cr * 0.32, h - leader_top)
            )
            _append_tube(verts, faces, apex_base, a_end, pts[-1][1] * 0.65, 0.008, segs=5)
            twig_sprays.append((a_end, (a_end - apex_base).normalized(), cr * 0.28, 0.95))

        # Leaves at their real size (a linden's 6-12 cm, a birch's smaller) and in their real
        # number, tens of thousands, filling each spray's cloud out to the crown's shell, so a
        # crown reads as foliage, dark inside, rather than as tufts of oversized cards.
        import numpy

        shell = crown_shell(twig_sprays, 90 if is_birch else 140, rng_t.randrange(2**32))
        parts = [
            botanical_foliage(
                sprays,
                len(leaf_mats),
                leaf_scale,
                0.56 if is_birch else 0.68,
                is_birch,
                is_blossom,
                per,
                rng_t.randrange(2**32),
            )
            for sprays, per in (
                (twig_sprays, max(120, min(240, int(cr * (55 if is_birch else 48))))),
                (shell, 220),
            )
            if sprays
        ]
        offset = numpy.cumsum([0] + [len(v) for v, _, _ in parts[:-1]])
        leaf_verts = numpy.concatenate([v for v, _, _ in parts])
        leaf_faces = numpy.concatenate([t + o for (_, t, _), o in zip(parts, offset, strict=True)])
        leaf_mids = numpy.concatenate([m for _, _, m in parts])

        bark_mesh = bpy.data.meshes.new(f"{proto_name} trunk")
        bark_mesh.from_pydata(verts, [], faces)
        bark_mesh.update()
        bark_mesh.materials.append(bark)
        for poly in bark_mesh.polygons:
            poly.use_smooth = True

        fol_mesh = bpy.data.meshes.new(f"{proto_name} foliage")
        fol_mesh.from_pydata(leaf_verts.tolist(), [], leaf_faces.tolist())
        fol_mesh.update()
        for lm in leaf_mats:
            fol_mesh.materials.append(lm)
        fol_mesh.polygons.foreach_set("material_index", leaf_mids)
        fol_mesh.polygons.foreach_set("use_smooth", [True] * len(fol_mesh.polygons))
        return bark_mesh, fol_mesh, h, cr

    # Prototype cache: foreground/hero trees get unique meshes; distant park/avenue trees share
    # 5 distinct rich botanical variants per species with varied scale/rotation for lean Metal GPU!
    proto_cache = {}
    for idx, spec in enumerate(layout):
        rng = random.Random(seed * 131 + spec.get("seed", 0) * 17 + idx * 97 + 13)
        tx, ty = spec["position_m"]
        h = spec["height_m"]
        cr = spec["crown_radius_m"]
        species = spec.get("species", "deciduous")
        species_norm = "deciduous" if species in ("linden", "elm", "plane") else species
        r_base = max(0.09, min(0.28, h * (0.022 if species_norm == "birch" else 0.030)))
        add_tree_pit(idx, tx, ty, max(0.95, r_base * 5.2), rng)

        if idx < 8 or not photoreal:
            # Bespoke one-of-a-kind hero tree!
            bark_mesh, fol_mesh, bh, bcr = build_botanical_prototype(
                f"Illustrative tree {idx}", species_norm, h, cr, rng
            )
            sx, sz, rz = 1.0, 1.0, 0.0
        else:
            # Share 5 diverse rich botanical prototypes per species for distant park/avenue canopy.
            variant = idx % 5
            key = (species_norm, variant)
            if key not in proto_cache:
                # zlib.crc32, not hash(): str hashes change from run to run.
                species_seed = zlib.crc32(species_norm.encode()) % 997
                p_rng = random.Random(seed * 257 + variant * 1013 + species_seed)
                proto_cache[key] = build_botanical_prototype(
                    f"Illustrative tree proto {species_norm} {variant}",
                    species_norm,
                    12.0 if species_norm == "deciduous" else 8.5,
                    4.2 if species_norm == "deciduous" else 3.0,
                    p_rng,
                )
            bark_mesh, fol_mesh, bh, bcr = proto_cache[key]
            sz = h / bh
            sx = cr / bcr
            rz = rng.uniform(0, 2 * math.pi)

        for suffix, mesh_data in (("trunk", bark_mesh), ("foliage", fol_mesh)):
            obj = bpy.data.objects.new(f"Illustrative tree {suffix} {idx}", mesh_data)
            collection.objects.link(obj)
            obj.location = (tx, ty, ground)
            obj.rotation_euler = (0.0, 0.0, rz)
            obj.scale = (sx, sx, sz)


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


def scale_figure(rng, walking):
    """One passer-by in local metres, feet at the origin, facing +y: 1.56 to 1.92 m tall, in
    proportion (hips at 0.53 of the height, shoulders at 0.82), walking with legs and arms in
    stride or standing. Returns vertices, faces and each face's material slot."""
    k = rng.uniform(1.56, 1.92) / 1.75
    verts, faces, slots = [], [], []

    def part(slot, build, *args):
        before = len(faces)
        build((verts, faces), *args)
        slots.extend([slot] * (len(faces) - before))

    skin = SLOT_SKIN + rng.randrange(5)
    hair = SLOT_HAIR + rng.randrange(5)
    # Mostly black, charcoal, navy, denim and grey, as Copenhagen dresses; now and then a coat
    # in camel or olive, and rarely white, red or mustard.
    top = (
        SLOT_CLOTHES
        + rng.choices(range(len(CROWD_CLOTHES)), (16, 12, 10, 4, 5, 5, 3, 7, 9, 2, 2, 4))[0]
    )
    legs = SLOT_CLOTHES + rng.choices((0, 1, 2, 7, 8, 3, 5), (20, 10, 8, 16, 6, 2, 3))[0]
    build = rng.uniform(0.9, 1.15)  # slight to broad, across the shoulders and hips
    shoes = SLOT_SHOES + (1 if rng.random() < 0.15 else 0)
    stride = math.radians(rng.uniform(15, 24) if walking else rng.uniform(1, 4))
    lead = 1 if rng.random() < 0.5 else -1
    leg = 0.84 * k
    hip = 0.075 * k + leg * math.cos(stride)
    shoulder = hip + 0.53 * k
    for side, sign in ((-1, lead), (1, -lead)):
        a = Vector((side * 0.085 * k * build, 0, hip))
        ankle = a + leg * Vector((0, math.sin(sign * stride), -math.cos(sign * stride)))
        part(legs, _tube, a, ankle, 0.075 * k, 0.045 * k)
        part(
            shoes,
            _box,
            Vector((ankle.x, ankle.y + 0.05 * k, 0.04 * k)),
            0.045 * k,
            0.13 * k,
            0.04 * k,
        )
        hand_dir = Vector((side * 0.08, math.sin(-sign * stride * 0.9), -math.cos(sign * stride)))
        s = Vector((side * 0.215 * k * build, 0, shoulder - 0.04 * k))
        hand = s + hand_dir.normalized() * 0.6 * k
        part(top, _tube, s, hand, 0.045 * k, 0.033 * k)
        part(skin, _blob, hand, 0.035 * k, 0.03 * k, 0.045 * k, 6, 4)
    part(
        top,
        _tube,
        Vector((0, 0, hip - 0.02 * k)),
        Vector((0, 0, shoulder)),
        0.165 * k * build,
        0.2 * k * build,
        0.6,
    )
    part(top, _blob, Vector((0, 0, shoulder)), 0.2 * k * build, 0.12 * k, 0.05 * k)
    if rng.random() < 0.4:  # a coat to the knee
        part(
            top,
            _tube,
            Vector((0, 0, shoulder - 0.08 * k)),
            Vector((0, 0, 0.5 * k)),
            0.2 * k * build,
            0.215 * k * build,
            0.7,
        )
    head = Vector((0, 0.01 * k, shoulder + 0.18 * k))
    part(
        skin,
        _tube,
        Vector((0, 0, shoulder)),
        Vector((0, 0, shoulder + 0.09 * k)),
        0.05 * k,
        0.05 * k,
    )
    part(skin, _blob, head, 0.075 * k, 0.09 * k, 0.11 * k)
    part(hair, _blob, head + Vector((0, -0.022 * k, 0.025 * k)), 0.08 * k, 0.088 * k, 0.095 * k)
    if rng.random() < 0.3:  # long hair
        part(hair, _blob, head + Vector((0, -0.05 * k, -0.08 * k)), 0.08 * k, 0.05 * k, 0.12 * k)
    if rng.random() < 0.12:  # a backpack
        part(
            SLOT_CLOTHES + rng.choice([0, 1, 2, 5]),
            _box,
            Vector((0, -0.16 * k, hip + 0.3 * k)),
            0.14 * k,
            0.07 * k,
            0.19 * k,
        )
    return verts, faces, slots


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
    100 m2 of its polygon (at most 400), at least 0.8 m apart, each on open, level ground (see
    _open_floor), walking or standing, one mesh per crowd. `blockers` names the building's
    objects. None stands within 20 m of `camera` (x, y, z): nearer, a procedural figure fills
    enough of the frame to read as a dummy. Returns the number placed."""
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    scene = bpy.context.scene
    blockers = set(blockers)
    mats = _crowd_materials()
    taken, total = [], 0
    for index, crowd in enumerate(layout):
        rng = random.Random(seed * 97 + crowd.get("seed", 0) * 131 + index * 7 + 11)
        poly = crowd["points_m"]
        edges = list(zip(poly, poly[1:] + poly[:1], strict=True))
        area = abs(sum(ax * by - bx * ay for (ax, ay), (bx, by) in edges)) / 2
        want = min(400, round(area * crowd.get("per_100_m2", 1.0) / 100))
        xs, ys = [p[0] for p in poly], [p[1] for p in poly]
        spots, tries = [], 0

        def free(x, y, gap, edges=edges):
            inside = False
            for (ax, ay), (bx, by) in edges:
                if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
                    inside = not inside
            if not inside or any((x - a) ** 2 + (y - b) ** 2 < gap**2 for a, b in taken):
                return None
            if camera is not None and (x - camera[0]) ** 2 + (y - camera[1]) ** 2 < 20.0**2:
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
            spots.append((x, y, z, heading, walking))
            taken.append((x, y))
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
                    spots.append((x + ox, y + oy, cz, their, walking))
                    taken.append((x + ox, y + oy))
        if not spots:
            continue
        verts, faces, slots, figures = [], [], [], []
        for x, y, z, heading, walking in spots:
            turn = heading - math.pi / 2  # local +y onto the heading
            c, s = math.cos(turn), math.sin(turn)
            fv, ff, fs = scale_figure(rng, walking)
            start = len(verts)
            verts.extend((x + v.x * c - v.y * s, y + v.x * s + v.y * c, z + v.z) for v in fv)
            faces.extend(tuple(start + i for i in f) for f in ff)
            slots.extend(fs)
            figures += [x, y, z, max(v.z for v in fv)]
        obj = mesh_object(f"Illustrative passers-by {index + 1}", verts, faces, mats[0], collection)
        for mat in mats[1:]:
            obj.data.materials.append(mat)
        obj.data.polygons.foreach_set("material_index", slots)
        obj.data.polygons.foreach_set("use_smooth", [True] * len(faces))
        obj["TetragonPeople"] = len(spots)
        obj["TetragonFigures"] = figures  # x, y, z of the feet and the height, per figure
        total += len(spots)
    return total


def _crowd_materials():
    """The passers-by's materials in slot order: skin, hair, clothes, shoes (see SLOT_*)."""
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
    )


# Traffic: car paints (linear RGB) as Copenhagen's streets show them, and city-bike frames.
CAR_PAINTS = [
    (0.012, 0.012, 0.014),  # black
    (0.62, 0.62, 0.60),  # white
    (0.30, 0.31, 0.32),  # silver
    (0.10, 0.105, 0.11),  # graphite
    (0.02, 0.035, 0.08),  # dark blue
    (0.18, 0.02, 0.02),  # red
    (0.16, 0.15, 0.13),  # champagne grey
    (0.03, 0.06, 0.05),  # dark green
]
BIKE_FRAMES = [
    (0.022, 0.024, 0.026),
    (0.028, 0.082, 0.048),
    (0.025, 0.048, 0.095),
    (0.58, 0.54, 0.45),
]
# Slots after the crowd's 24: paints, glass, tyre, rim, head- and tail-lights, frames, saddle.
SLOT_PAINT = 24
SLOT_GLASS = SLOT_PAINT + len(CAR_PAINTS)
SLOT_TYRE, SLOT_RIM, SLOT_HEAD, SLOT_TAIL = (
    SLOT_GLASS + 1,
    SLOT_GLASS + 2,
    SLOT_GLASS + 3,
    SLOT_GLASS + 4,
)
SLOT_FRAME = SLOT_GLASS + 5
SLOT_SADDLE = SLOT_FRAME + len(BIKE_FRAMES)


def _traffic_materials(lights_on=0.0):
    """Cars' and bikes' materials in slot order after the crowd's. At dusk (lights_on > 0) the
    head-lights glow warm white and the tail-lights red."""
    mats = []
    for i, c in enumerate(CAR_PAINTS):
        paint = material(f"Illustrative car paint {i}", c, 0.22, 0.55)
        paint.node_tree.nodes.get("Principled BSDF").inputs["Coat Weight"].default_value = 1.0
        mats.append(paint)
    glass = material("Illustrative car glass", (0.01, 0.012, 0.014), 0.04)
    mats.append(glass)
    mats.append(material("Illustrative car tyre", (0.02, 0.02, 0.021), 0.8))
    mats.append(material("Illustrative car rim", (0.45, 0.46, 0.47), 0.3, 0.9))
    for name, color, glow in (
        ("head", (0.9, 0.88, 0.8), (1.0, 0.92, 0.78)),
        ("tail", (0.25, 0.01, 0.01), (1.0, 0.05, 0.02)),
    ):
        lamp = material(f"Illustrative car {name}-light", color, 0.15)
        if lights_on > 0:
            bsdf = lamp.node_tree.nodes.get("Principled BSDF")
            bsdf.inputs["Emission Color"].default_value = (*glow, 1)
            bsdf.inputs["Emission Strength"].default_value = 40.0 if name == "head" else 12.0
        mats.append(lamp)
    mats += [
        material(f"Illustrative bike frame {i}", c, 0.3, 0.35) for i, c in enumerate(BIKE_FRAMES)
    ]
    mats.append(material("Illustrative bike saddle", (0.03, 0.022, 0.018), 0.5))
    return mats


def _prism(part, profile, x0, x1):
    """A closed profile in (forward, up) extruded across x from x0 to x1 into `part`."""
    verts, faces = part
    n, start = len(profile), len(verts)
    for x in (x0, x1):
        verts.extend(Vector((x, f, z)) for f, z in profile)
    faces.append(tuple(start + i for i in reversed(range(n))))
    faces.append(tuple(start + n + i for i in range(n)))
    faces.extend(
        (start + i, start + (i + 1) % n, start + n + (i + 1) % n, start + n + i) for i in range(n)
    )


def _loft(part, profile, half):
    """A closed profile in (forward, up), extruded symmetrically across x to `half(up)` on each
    side: a car's body swelling at its waist, or its glasshouse leaning in to the roof."""
    verts, faces = part
    n, start = len(profile), len(verts)
    for sign in (-1, 1):
        verts.extend(Vector((sign * half(z), f, z)) for f, z in profile)
    faces.append(tuple(start + i for i in reversed(range(n))))
    faces.append(tuple(start + n + i for i in range(n)))
    faces.extend(
        (start + i, start + (i + 1) % n, start + n + (i + 1) % n, start + n + i) for i in range(n)
    )


def _skin(part, profile, half, depth=0.03, proud=0.006):
    """A strip `depth` thick on each side of a shell whose half-width at height z is half(z),
    standing `proud` of it: a car's pillars, following its glasshouse as it leans in."""
    verts, faces = part
    n = len(profile)
    for sign in (-1, 1):
        start = len(verts)
        for offset in (proud, proud - depth):
            verts.extend(Vector((sign * (half(z) + offset), f, z)) for f, z in profile)
        faces.append(tuple(start + i for i in range(n)))
        faces.append(tuple(start + n + i for i in reversed(range(n))))
        faces.extend(
            (start + i, start + n + i, start + n + (i + 1) % n, start + (i + 1) % n)
            for i in range(n)
        )


def _ring(part, c, r, t, seg=18, sides=5):
    """A torus in the plane across x (a wheel's tyre), centred on c."""
    verts, faces = part
    start = len(verts)
    for i in range(seg):
        u = 2 * math.pi * i / seg
        for j in range(sides):
            v = 2 * math.pi * j / sides
            rr = r + t * math.cos(v)
            verts.append(c + Vector((t * math.sin(v), rr * math.cos(u), rr * math.sin(u))))
    faces.extend(
        (
            start + i * sides + j,
            start + i * sides + (j + 1) % sides,
            start + ((i + 1) % seg) * sides + (j + 1) % sides,
            start + ((i + 1) % seg) * sides + j,
        )
        for i in range(seg)
        for j in range(sides)
    )


def car_body(rng):
    """One car in local metres, centred on the origin, wheels on the ground, facing +y: a
    hatchback, a saloon or an estate, 3.9 to 4.8 m long, in one of CAR_PAINTS, with tinted
    glass, tyres and rims, and head- and tail-lights. Returns vertices, faces, slots and its
    length."""
    verts, faces, slots = [], [], []

    def part(slot, build, *args):
        before = len(faces)
        build((verts, faces), *args)
        slots.extend([slot] * (len(faces) - before))

    kind = rng.choices(("hatch", "saloon", "estate"), (4, 3, 3))[0]
    length = {
        "hatch": rng.uniform(3.9, 4.3),
        "saloon": rng.uniform(4.5, 4.8),
        "estate": rng.uniform(4.4, 4.75),
    }[kind]
    width = rng.uniform(1.76, 1.86)
    belt = rng.uniform(0.92, 1.0) + (0.06 if kind == "estate" else 0.0)
    roof = belt + rng.uniform(0.44, 0.52)
    paint = SLOT_PAINT + rng.choices(range(len(CAR_PAINTS)), (14, 9, 10, 8, 6, 2, 3, 2))[0]
    half, lo = length / 2, 0.26
    body = [
        (-half, lo),
        (-half, belt - 0.12),
        (-half + 0.18, belt),
        (half - 1.0, belt - 0.02),
        (half - 0.18, belt - 0.2),
        (half, 0.62),
        (half, lo),
    ]
    waist = width / 2

    def swell(z):  # the body's side: 6 cm in at the sill, full width at the waist
        return waist - 0.06 + 0.06 * min(1.0, max(0.0, (z - lo) / 0.38))

    part(paint, _loft, body, swell)
    rear = {"hatch": -half + 0.12, "saloon": -half + 0.75, "estate": -half + 0.1}[kind]
    front = half - 1.25
    rise = roof - belt

    def tumble(z):  # the glasshouse leans in by 22 cm to the roof
        return waist - 0.09 - 0.22 * min(1.0, max(0.0, (z - belt) / rise))

    back = 0.12 if kind != "saloon" else 0.45
    cabin = [(rear, belt - 0.01), (rear + back, roof), (front - 0.55, roof), (front, belt - 0.01)]
    part(SLOT_GLASS, _loft, cabin, tumble)
    # Pillars in the body's colour, on the glass: the A along the windscreen, a B mid-way and
    # a C at the back, so the glasshouse reads as windows in a body, not one dark block.
    w_front, w_back = front, rear + back
    a_pillar = [
        (w_front - 0.02, belt),
        (w_front - 0.57, roof),
        (w_front - 0.67, roof),
        (w_front - 0.14, belt),
    ]
    mid = (w_back + w_front - 0.55) / 2
    b_pillar = [(mid - 0.06, belt), (mid - 0.06, roof), (mid + 0.06, roof), (mid + 0.06, belt)]
    c_pillar = [
        (rear + 0.02, belt),
        (w_back + 0.02, roof),
        (w_back + 0.16, roof),
        (rear + 0.18, belt),
    ]
    for pillar in (a_pillar, b_pillar, c_pillar):
        part(paint, _skin, pillar, tumble)
    for side in (-1, 1):  # door mirrors, in the body's colour
        part(
            paint,
            _box,
            Vector((side * (waist + 0.09), front - 0.08, belt + 0.06)),
            0.08,
            0.05,
            0.06,
        )
    part(SLOT_TYRE, _box, Vector((0, half - 0.01, belt - 0.33)), waist - 0.38, 0.02, 0.07)  # grille
    top = [
        (rear + back + 0.04, roof - 0.03),
        (rear + back + 0.06, roof + 0.012),
        (front - 0.6, roof + 0.012),
        (front - 0.58, roof - 0.03),
    ]
    part(paint, _loft, top, lambda z: waist - 0.29)
    for f in (-half + 0.78, half - 0.86):
        for side in (-1, 1):
            outer = side * (waist + 0.012)  # the tyre stands proud of the body
            inner = side * (waist - 0.22)
            arch = Vector((side * (waist + 0.002), f, 0.4))  # the arch's shade above the tyre
            part(SLOT_TYRE, _tube, arch, arch + Vector((side * 0.004, 0, 0)), 0.38, 0.38, 1.0, 16)
            hub_in, hub_out = Vector((inner, f, 0.32)), Vector((outer, f, 0.32))
            part(SLOT_TYRE, _tube, hub_in, hub_out, 0.32, 0.32, 1.0, 16)
            rim = hub_out + Vector((side * 0.006, 0, 0))
            part(SLOT_RIM, _tube, hub_out, rim, 0.21, 0.21, 1.0, 12)
    for side in (-1, 1):
        lamp = Vector((side * (waist - 0.3), half - 0.03, belt - 0.24))
        part(SLOT_HEAD, _box, lamp, 0.17, 0.04, 0.05)
        lamp = Vector((side * (waist - 0.22), -half + 0.02, belt - 0.14))
        part(SLOT_TAIL, _box, lamp, 0.2, 0.03, 0.05)
    return verts, faces, slots, length


def cyclist(rng):
    """A rider on an upright city bike in local metres, wheels on the ground, facing +y: the
    frame in one of BIKE_FRAMES, wheels 0.68 m across, the rider seated with the pedals and
    legs in step and the hands on the bar, leaning 10 to 20 degrees. Returns vertices, faces
    and slots."""
    verts, faces, slots = [], [], []

    def part(slot, build, *args):
        before = len(faces)
        build((verts, faces), *args)
        slots.extend([slot] * (len(faces) - before))

    frame = SLOT_FRAME + rng.choices(range(len(BIKE_FRAMES)), (6, 2, 2, 2))[0]
    rear, front = Vector((0, -0.55, 0.34)), Vector((0, 0.55, 0.34))
    crank, seat, head = Vector((0, -0.05, 0.3)), Vector((0, -0.24, 0.9)), Vector((0, 0.42, 0.86))
    for hub in (rear, front):
        part(SLOT_TYRE, _ring, hub, 0.32, 0.022)
        part(SLOT_RIM, _ring, hub, 0.29, 0.008, 14, 4)
    for a, b in ((crank, seat), (head, crank), (crank, rear), (seat, rear), (head, front)):
        part(frame, _tube, a, b, 0.017, 0.017, 1.0, 6)
    bar = Vector((0, 0.36, 1.06))
    part(frame, _tube, head, bar, 0.014, 0.014, 1.0, 6)
    part(
        frame,
        _tube,
        bar + Vector((-0.28, -0.06, 0)),
        bar + Vector((0.28, -0.06, 0)),
        0.012,
        0.012,
        1.0,
        6,
    )
    part(SLOT_SADDLE, _box, seat + Vector((0, 0.02, 0.03)), 0.08, 0.13, 0.03)
    # The rider.
    k = rng.uniform(0.94, 1.06)
    skin = SLOT_SKIN + rng.randrange(5)
    hair = SLOT_HAIR + rng.randrange(5)
    top = (
        SLOT_CLOTHES
        + rng.choices(range(len(CROWD_CLOTHES)), (16, 12, 10, 4, 5, 5, 3, 7, 9, 2, 2, 4))[0]
    )
    legs = SLOT_CLOTHES + rng.choices((0, 1, 2, 7, 8, 3, 5), (20, 10, 8, 16, 6, 2, 3))[0]
    shoes = SLOT_SHOES + (1 if rng.random() < 0.15 else 0)
    hip = seat + Vector((0, 0, 0.07))
    phase = rng.uniform(0, 2 * math.pi)
    for side, turn in ((-1, 0.0), (1, math.pi)):
        a = phase + turn
        pedal = crank + Vector((side * 0.11, 0.17 * math.cos(a), 0.17 * math.sin(a)))
        h = hip + Vector((side * 0.09 * k, 0, 0))
        reach = pedal - h
        d = min(reach.length, 0.88 * k)
        thigh = 0.45 * k
        lift = math.sqrt(max(0.0, thigh**2 - (d / 2) ** 2))
        forward = Vector((0, -reach.z, reach.y)).normalized()
        if forward.y < 0:
            forward = -forward
        knee = h + reach * 0.5 + forward * lift
        part(legs, _tube, h, knee, 0.07 * k, 0.055 * k)
        part(legs, _tube, knee, pedal, 0.055 * k, 0.042 * k)
        part(shoes, _box, pedal + Vector((0, 0.04, 0.03)), 0.045, 0.12, 0.04)
    lean = math.radians(rng.uniform(10, 20))
    shoulder = hip + 0.5 * k * Vector((0, math.sin(lean), math.cos(lean)))
    part(top, _tube, hip, shoulder, 0.17 * k, 0.2 * k, 0.6)
    part(top, _blob, shoulder, 0.2 * k, 0.12 * k, 0.05 * k)
    if rng.random() < 0.35:
        part(
            top,
            _tube,
            shoulder - Vector((0, 0, 0.06)),
            hip - Vector((0, 0.05, 0.25 * k)),
            0.2 * k,
            0.21 * k,
            0.75,
        )
    neck_top = shoulder + Vector((0, 0.03, 0.09 * k))
    part(skin, _tube, shoulder, neck_top, 0.05 * k, 0.05 * k)
    face = neck_top + Vector((0, 0.02, 0.1 * k))
    part(skin, _blob, face, 0.075 * k, 0.09 * k, 0.11 * k)
    part(hair, _blob, face + Vector((0, -0.022 * k, 0.025 * k)), 0.08 * k, 0.088 * k, 0.095 * k)
    for side in (-1, 1):
        s = shoulder + Vector((side * 0.2 * k, 0, -0.04 * k))
        hand = bar + Vector((side * 0.26, -0.06, 0.02))
        part(top, _tube, s, hand, 0.045 * k, 0.034 * k)
        part(skin, _blob, hand, 0.035, 0.04, 0.03, 6, 4)
    return verts, faces, slots


def build_traffic(layout, ground, collection, seed, lights_on=0.0, blockers=(), camera=None):
    """Illustrative traffic (rendering.TrafficLane): for each lane, cars or cyclists along its
    centre line, heading from its first point to its last, about per_100_m of them every 100 m
    (at most 200), a car at least 8 m from the next and a bike 3 m, each a little off the line
    and on open, level road (see _open_floor), none within 25 m of `camera` (x, y, z). One mesh
    per lane. Returns how many cars and bikes were placed."""
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    scene = bpy.context.scene
    blockers = set(blockers)
    mats = _crowd_materials() + _traffic_materials(lights_on)
    counts = {"car": 0, "bike": 0}
    for index, lane in enumerate(layout):
        rng = random.Random(seed * 89 + lane.get("seed", 0) * 151 + index * 13 + 3)
        points = [Vector((x, y, 0.0)) for x, y in lane["points_m"]]
        legs = [(a, b, (b - a).length) for a, b in zip(points, points[1:], strict=False)]
        total = sum(length for *_, length in legs)
        kind = lane["kind"]
        gap = 8.0 if kind == "car" else 3.0
        want = min(200, round(total * lane.get("per_100_m", 2.0) / 100))
        stations = []
        for _ in range(want * 30):
            if len(stations) >= want:
                break
            t = rng.uniform(0, total)
            if all(abs(t - u) >= gap for u in stations):
                stations.append(t)
        verts, faces, slots, placed, spots = [], [], [], 0, []
        for t in sorted(stations):
            leg = 0
            while leg < len(legs) - 1 and t > legs[leg][2]:
                t -= legs[leg][2]
                leg += 1
            a, b, _ = legs[leg]
            direction = (b - a).normalized()
            across = Vector((-direction.y, direction.x, 0))
            spot = a + direction * t + across * rng.uniform(-0.25, 0.25)
            if (
                camera is not None
                and (spot.x - camera[0]) ** 2 + (spot.y - camera[1]) ** 2 < 25.0**2
            ):
                continue
            z = _open_floor(scene, depsgraph, spot.x, spot.y, ground, blockers)
            if z is None:
                continue
            heading = math.atan2(direction.y, direction.x) + rng.uniform(-0.02, 0.02)
            turn = heading - math.pi / 2
            c, s = math.cos(turn), math.sin(turn)
            if kind == "car":
                fv, ff, fs, _length = car_body(rng)
            else:
                fv, ff, fs = cyclist(rng)
            start = len(verts)
            verts.extend(
                (spot.x + v.x * c - v.y * s, spot.y + v.x * s + v.y * c, z + v.z) for v in fv
            )
            faces.extend(tuple(start + i for i in f) for f in ff)
            slots.extend(fs)
            placed += 1
            spots += [spot.x, spot.y, z, heading]
        if not placed:
            continue
        name = "cars" if kind == "car" else "cyclists"
        obj = mesh_object(f"Illustrative {name} {index + 1}", verts, faces, mats[0], collection)
        for mat in mats[1:]:
            obj.data.materials.append(mat)
        obj.data.polygons.foreach_set("material_index", slots)
        # Bodies, glass and lamps keep their hard edges; tyres, frames and riders are round.
        flat = set(range(SLOT_PAINT, SLOT_GLASS + 1)) | {SLOT_HEAD, SLOT_TAIL, SLOT_SADDLE}
        obj.data.polygons.foreach_set("use_smooth", [slot not in flat for slot in slots])
        bevel = obj.modifiers.new("Rounded edges", "BEVEL")
        bevel.width, bevel.segments, bevel.limit_method = 0.025, 2, "ANGLE"
        bevel.harden_normals = False
        obj["TetragonVehicles"] = placed
        obj["TetragonVehicleSpots"] = spots  # x, y, z and heading (radians) of each
        counts[kind] += placed
    return counts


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
        rise = ((fz0 + fz1) / 2 - target.z) / (2 * (distance - depth / 2) * tan_x)
        return location, target, rise - lowered
    if converging:
        return location, Vector((target.x, target.y, (fz0 + fz1) / 2)), 0.0
    return location, target, ((fz0 + fz1) / 2 - target.z) / (2 * distance * tan_x)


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
    if options.get("metal_finish") == "galvanised":
        mats["metal"] = galvanised("Hot-dip galvanised steel - illustrative")
    if options.get("zinc_finish") == "patinated":
        # The carbonate patina is a matte film over the metal: mostly diffuse, a little sheen.
        mats["zinc"] = material("Patinated zinc", (0.38, 0.41, 0.43), 0.7, 0.2)
    for role, mat in mats.items():
        mat["TetragonRole"] = role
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
    if options.get("edge_bevel_mm"):
        radius = options["edge_bevel_mm"] / 1000
        for role, mat in mats.items():
            if role not in ("glass", "frosted"):
                # Bars, frames, sheet and handrails keep their section: at most 2 mm.
                thin = role in ("joinery", "metal", "zinc", "deck")
                round_edges(mat, min(radius, 0.002) if thin else radius, samples=bevel_samples)
    if photoreal:
        for role in ("joinery", "soffit", "stone", "concrete", "zinc"):
            if role in mats:
                enhance_photoreal_material(mats[role], role)
        if "metal" in mats:
            # Enhance base powder-coated metal; coloured gilded metals are enhanced per swatch below.
            enhance_photoreal_material(mats["metal"], "metal")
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
        mat = mats[entry["role"]]
        colour = entry.get("display_color")
        if colour:
            colour = options.get("display_color_map", {}).get(colour.lower(), colour)
            key = (entry["role"], colour)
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
                        if entry["role"] == "metal" and rgb[0] > rgb[2] * 1.8 and rgb[0] > 0.12:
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
    points = [Vector(v) for entry in data["meshes"] for v in entry["vertices"]]
    bounds = [min(p[i] for p in points) for i in range(3)] + [
        max(p[i] for p in points) for i in range(3)
    ]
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
        boxes = [element_bounds[t] for t in targets]
        target_bounds = [min(b[i] for b in boxes) for i in range(3)] + [
            max(b[i] for b in boxes) for i in range(3, 6)
        ]
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    span, height = max(x1 - x0, y1 - y0), z1 - z0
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
        box(
            "Studio ground",
            (cx, cy, z0 - 0.05),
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
        )
    massing = (
        context_massing(
            options["context_buildings"],
            ground,
            context,
            options.get("context_windows"),
            photoreal=photoreal,
            subject_bounds=bounds,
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
        )
    if options.get("tree_layout"):
        build_trees(
            options["tree_layout"],
            ground,
            context,
            options["seed"],
            photoreal=photoreal,
            lib=lib,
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
        else {"car": 0, "bike": 0}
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
    sun, lamp, sun_source = options.get("sun_position"), None, None
    world = bpy.data.worlds.new("Danish daylight - illustrative")
    world.use_nodes = True
    scene.world = world
    nodes, links = world.node_tree.nodes, world.node_tree.links
    # A sun below the horizon (dusk, blue hour) has no daylight HDRI to stand for its sky: the
    # physical sky is computed for it instead, its glow low where the sun has set.
    twilight = bool(sun) and sun["elevation_deg"] < 0
    if assets.get("environment") and not twilight:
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
            sun_lamp(scene.collection, target, lamp)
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
        links.new(sky.outputs["Color"], nodes.get("Background").inputs["Color"])
        nodes.get("Background").inputs["Strength"].default_value = 0.35 * (
            options.get("environment_strength", 1) if twilight else 1
        )
        if twilight:
            world["TetragonSky"] = "physical twilight"
    if options.get("street_reflections"):
        street_reflections(world, directory, assets, options)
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
            tan_x = camera_data.sensor_width / (2 * camera_data.lens)
            camera_data.shift_y = (target.z - camera.location.z) / (2 * reach * tan_x)
            target = Vector((target.x, target.y, camera.location.z))
    camera.rotation_euler = (target - Vector(camera.location)).to_track_quat("-Z", "Y").to_euler()
    if options.get("aperture_fstop") and camera_data.type == "PERSP":
        # Full-frame 36 mm architectural tilt-shift camera with physical aperture iris blades.
        camera_data.sensor_fit = "HORIZONTAL"
        camera_data.sensor_width = 36.0
        camera_data.dof.use_dof = True
        camera_data.dof.aperture_fstop = options["aperture_fstop"]
        blades = options.get("aperture_blades") or (9 if photoreal else 0)
        if blades:
            camera_data.dof.aperture_blades = blades
        camera_data.dof.focus_distance = (
            options.get("focus_distance_m") or (target - Vector(camera.location)).length
        )
    # The haze is daylight's pale horizon colour mixed in with depth: at twilight it would veil
    # the scene in grey fog, so the clear dusk air takes none.
    aerial_haze = 0 if twilight else options.get("aerial_haze", 0)
    if aerial_haze:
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
    scene.render.filepath = "//render.png" if supersample == 1 else "//render-full.png"
    lens = options.get("lens_distortion", 0), options.get("chromatic_aberration", 0)
    film_grain = options.get("film_grain", 0)
    if (
        options.get("vignette")
        or options.get("bloom")
        or options.get("saturation", 1) != 1
        or any(lens)
        or aerial_haze
        or film_grain
    ):
        photo_finish(
            scene,
            options.get("vignette", 0),
            options.get("bloom", 0),
            options.get("saturation", 1),
            *lens,
            aerial_haze=aerial_haze,
            film_grain=film_grain,
            photoreal=photoreal,
        )
    scene.view_settings.view_transform = (
        "Khronos PBR Neutral" if options.get("tone_mapping") == "neutral" else "AgX"
    )
    if options.get("agx_look"):
        scene.view_settings.look = "AgX - " + options["agx_look"].replace("_", " ").title()
    if options.get("white_balance_kelvin") is not None:
        scene.view_settings.use_white_balance = True
        scene.view_settings.white_balance_temperature = options["white_balance_kelvin"]
    exposure = options.get("exposure")
    scene.view_settings.exposure = (
        exposure if exposure is not None else (0 if assets.get("environment") else -2.3)
    )
    from bpy_extras.object_utils import world_to_camera_view

    # Camera matrices are only current after a depsgraph update.
    bpy.context.view_layer.update()
    groups = {"building": bounds}
    if target_bounds:
        groups["targets"] = target_bounds
    for balcony in data.get("balconies", []):
        if balcony["id"] in element_bounds:
            groups[balcony["id"]] = element_bounds[balcony["id"]]
    framing = framing_summary(
        groups, lambda p: tuple(world_to_camera_view(scene, camera, Vector(p)))
    )
    hidden, visibility = [], {}
    if massing:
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
        hidden, cut = cut_away(scene, camera, massing, samples)
        visibility = balcony_visibility(
            scene, camera, {k: v for k, v in samples.items() if k != "targets"}, cut
        )
    scene["TetragonProject"] = data["project_id"]
    scene["TetragonRevision"] = data["project_revision"]
    scene["ContextStatus"] = "ILLUSTRATIVE - not surveyed, no solar study claim"
    built = time.monotonic()
    bpy.ops.wm.save_as_mainfile(filepath=str(directory / "scene.blend"), compress=False)
    saved = time.monotonic()
    bpy.ops.render.render(write_still=True)
    if supersample > 1:
        downsample(directory / "render-full.png", directory / "render.png", supersample)
    # How long the worker took to build the scene, save it and render it, for the report.
    timings = {"scene_s": built - started, "save_s": saved - built,
               "render_s": time.monotonic() - saved}  # fmt: skip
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
                "timings_s": {k: round(v, 1) for k, v in timings.items()},
                "people": scene.get("TetragonPeople", 0),
                "traffic": {"cars": traffic["car"], "bikes": traffic["bike"]},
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
