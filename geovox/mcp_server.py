"""Stdio MCP adapter for a running Viewer: the ``SceneClient`` methods as tools.

The instructions are GUIDE.md; the update_scene parameter description comes from
``geovox.core.fields``.
"""

import json
from pathlib import Path
from typing import Annotated, Any, Literal

import numpy as np

from .core import fields
from .core.optional import needs
from .client import SceneClient

with needs('The MCP tools', then='and start geovox-mcp again', error=SystemExit):
    from mcp.server.fastmcp import FastMCP
    from mcp.types import CallToolResult, ImageContent, TextContent
    from pydantic import Field


Axis = Literal[0, 1, 2, 'x', 'y', 'z']
Patch = Annotated[dict[str, Any] | None, Field(description=(
    'Only what changes; the same shape as get_state. Fields:\n' + fields.describe_patch()))]
Missing = Annotated[Literal['error', 'skip'], Field(description=(
    'skip: leave out layers, objects or slices the dataset does not have (listed in skipped)'))]

mcp = FastMCP('geovox', instructions=(Path(__file__).with_name('GUIDE.md').read_text(encoding='utf-8')))


@mcp.tool()
async def describe() -> dict[str, Any]:
    """What is served now: datasets (comparison panes) with shape, axes, layers (dtype, value
    range, clim), objects and open pages."""
    return await SceneClient().describe()


@mcp.tool()
async def capabilities(section: str | None = None) -> dict[str, Any]:
    """What this geovox version supports: update_scene fields (type, range, read-only),
    limits and colormaps. section: camera, interaction, axes, clip, volume, slices, layers, objects, colorbar."""
    return await SceneClient().capabilities(section)


@mcp.tool()
async def list_views() -> dict[str, Any]:
    """Open browser views: view_id, pane and dataset name."""
    return await SceneClient().list_views()


Point = tuple[float, float, float]


@mcp.tool()
async def sample(
    points: list[Point], pane: str | None = None, view_id: str | None = None,
    layers: list[str] | None = None, space: Literal['index', 'coordinate'] = 'index',
) -> dict[str, Any]:
    """The values in the source data of every layer at up to 4096 [x, y, z] points (rounded to samples).

    Name the dataset with pane or view_id when several are served. A picture that update_slice
    put on a slice does not count here; pick tells what a slice shows.
    """
    return await SceneClient().sample(points, pane=pane, view_id=view_id, layers=layers, space=space)


@mcp.tool()
async def stats(
    pane: str | None = None, view_id: str | None = None, layers: list[str] | None = None,
    axis: Axis | None = None, index: int | None = None,
    region: dict[str, tuple[int, int]] | None = None, exact: bool = False,
) -> dict[str, Any]:
    """Min/max/mean/std, percentiles, suggested_clim and label counts, for orientation. Numbers and
    statements you report are better computed in Python from the original data.

    axis + index: one slice. region {'x': [start, stop), ...}: a box. Neither: the whole volume.
    Check ``complete`` in each layer: false means a volume above 256 Mi samples was only sampled
    (label counts are then named sampled_labels),
    so a class or feature missing from the result may still exist. exact=true reads every sample
    whatever the size (slow for large volumes); needed before saying that something is absent.
    Also then labels lists only the 32 most frequent (label_count: of how many), and percentiles
    and suggested_clim of more than 64 Mi samples come from a part of them.
    """
    return await SceneClient().stats(pane=pane, view_id=view_id, layers=layers, axis=axis,
                                     index=index, region=region, exact=exact)


@mcp.tool()
async def get_state(view_id: str | None = None, pane: str | None = None) -> dict[str, Any]:
    """View state of one open page: camera, slices (with loaded quality), layers, objects,
    colorbar, interaction, axes, clip, volume and selection. Without view_id: the latest opened page (of pane)."""
    return await SceneClient().get_state(view_id, pane=pane)


@mcp.tool()
async def update_scene(patch: Patch = None, pane: str | None = None, missing: Missing = 'error') -> dict[str, Any]:
    """Change the display of a dataset on every open page, and on pages opened later.

    The server checks and commits it (an invalid patch changes nothing and returns an
    error); each page keeps its own adjustments of what is not given. pane: the dataset
    ("all" = every dataset of a comparison page). Returns {revision, skipped, views} once
    committed; wait_ready / capture wait until a page shows it.
    """
    return await SceneClient().update_scene(patch, pane=pane, missing=missing)


@mcp.tool()
async def update_page(patch: Patch = None, view_id: str | None = None, missing: Missing = 'error') -> dict[str, Any]:
    """Change one open page's view only (like its user would); not kept by the server.
    Returns {revision, skipped} once the page applied it."""
    return await SceneClient().update_page(patch, view_id=view_id, missing=missing)


@mcp.tool()
async def wait_ready(view_id: str | None = None,
                     timeout: Annotated[float, Field(gt=0, le=600)] = 30) -> dict[str, Any]:
    """Wait until a page shows every change committed so far, as finely as its view needs (instead of sleeping)."""
    return await SceneClient().wait_ready(view_id, timeout=timeout)


Space = Literal['index', 'coordinate', 'world']


@mcp.tool()
async def convert_coordinates(
    position: tuple[float, float, float], source: Space = 'index',
    target: Space = 'coordinate', view_id: str | None = None,
) -> dict[str, Any]:
    """Convert among fractional sample indices, data coordinates and rendered world coordinates."""
    point = await SceneClient().convert_coordinates(position, source, target, view_id=view_id)
    return {'space': target, 'position': point}


@mcp.tool()
async def pick(
    x: Annotated[float, Field(ge=0, le=1)],
    y: Annotated[float, Field(ge=0, le=1)],
    view_id: str | None = None,
) -> dict[str, Any]:
    """Pick the nearest visible object at normalized viewport coordinates, origin top left.

    A slice hit has the exact values the slice shows there (of the source, or of the picture that
    update_slice put on it); an object hit its own value and attributes.
    """
    return {'selection': await SceneClient().pick(x, y, view_id=view_id)}


@mcp.tool()
async def capture(
    view_id: str | None = None, wait_for_detail: bool = True,
    max_size: Annotated[int, Field(ge=64, le=2048)] = 1024,
    format: Literal['jpeg', 'png'] = 'jpeg',
    transparent: bool = False,
    trim: bool = False,
    padding: Annotated[int, Field(ge=0, le=256)] = 12,
    colorbars: list[str] | None = None,
    colorbar_position: Literal['right', 'bottom'] = 'right',
) -> Annotated[CallToolResult, dict[str, Any]]:
    """Capture one page as JPEG or PNG (after it shows every committed change), with optional
    content cropping.

    colorbars: layer names or value-colored object ids; a matplotlib colorbar
    for each (current colormap and clim) is joined right of the image."""
    result = await SceneClient().capture(view_id, wait_for_detail=wait_for_detail, max_size=max_size,
                                         format=format, transparent=transparent, trim=trim, padding=padding,
                                         colorbars=colorbars, colorbar_position=colorbar_position)
    image = image_content(result)
    return CallToolResult(
        content=[image, TextContent(type='text', text=json.dumps(result, ensure_ascii=False))],
        structuredContent=result,
    )


def image_content(result):
    header, data = result.pop('image').split(',', 1)
    return ImageContent(type='image', data=data, mimeType=header[5:].split(';', 1)[0])


@mcp.tool()
async def render_scene(
    datasets: list[str] | None = None,
    scene: Patch = None,
    width: Annotated[int, Field(ge=64, le=4096)] = 1280,
    height: Annotated[int, Field(ge=64, le=4096)] = 900,
    max_size: Annotated[int, Field(ge=64, le=4096)] = 1024,
    wait_for_detail: bool = True,
    format: Literal['jpeg', 'png'] = 'jpeg',
    transparent: bool = False,
    trim: bool = False,
    padding: Annotated[int, Field(ge=0, le=256)] = 12,
    colorbars: list[str] | None = None,
    colorbar_position: Literal['right', 'bottom'] = 'right',
) -> Annotated[CallToolResult, dict[str, Any]]:
    """Render one or more datasets without a user-opened browser.

    Use comparison pane IDs, exact dataset names, or main. The same scene patch
    is applied to each dataset. For a figure, use PNG with transparent=True
    and trim=True. The output includes the actual slice factors and crop. The user's
    pages are not changed.
    """
    captured = await SceneClient().render_scene(
        datasets, scene=scene or None, width=width, height=height,
        max_size=max_size, wait_for_detail=wait_for_detail, format=format,
        transparent=transparent, trim=trim, padding=padding, colorbars=colorbars,
        colorbar_position=colorbar_position,
    )
    contents, renders = [], []
    for result in captured:
        image = image_content(result)
        renders.append(result)
        contents.extend([
            TextContent(type='text', text=json.dumps(result, ensure_ascii=False)),
            image,
        ])
    return CallToolResult(content=contents, structuredContent={'renders': renders})


@mcp.tool()
async def export_html(
    path: str,
    slices: Annotated[dict[Literal['x', 'y', 'z'], list[int]] | None, Field(description=(
        'Sample indices the slices of each axis can be moved to, e.g. {"x": [100, 200]}; '
        'the current positions are always included'))] = None,
    scene: Patch = None,
    pane: str | None = None,
    bits: Literal[8, 16] = 8,
    compact: bool = True,
    data: Annotated[str | None, Field(description=(
        'Folder for the slices, meshes and page code instead of the file itself. Pages exported to '
        'the same folder share equal data; they need a web server'))] = None,
) -> dict[str, Any]:
    """Write a dataset's scene as one HTML file on this machine, to send to people: it opens with
    a double click, without Python or a server. They can turn it, change colors, clip, and move the
    slices among the exported positions.

    Slices take about one byte per sample and layer, so choose a few positions and tell the user
    the size (the result lists it by part). bits=16: finer values, about twice the size.
    compact=False: exact mesh coordinates and values, larger. The file contains the data shown.
    data: only for scenes put on a website, several of the same data."""
    return await SceneClient().export_html(path, slices, scene=scene or None, pane=pane, bits=bits, compact=compact,
                                           data=data)


@mcp.tool()
async def save_scene(path: str, view_id: str | None = None, pane: str | None = None) -> dict[str, Any]:
    """Save what a page shows (camera, slices, colors, clipping, points and lines) as a small JSON
    file on this machine, to continue later or hand over. Volumes and meshes are not in it
    (left_out). Without view_id: the latest opened page, else the shared display."""
    return await SceneClient().save_scene(path, view_id, pane=pane)


@mcp.tool()
async def load_scene(path: str, pane: str | None = None) -> dict[str, Any]:
    """Show a scene saved with save_scene on every page of a dataset of the same shape. Points and
    lines that are missing are added. skipped: what the file names but the dataset does not have."""
    return await SceneClient().load_scene(path, pane=pane)


WRITE_SCOPE = ('Kept with the dataset (pane, or "all" for every dataset of a comparison page) and '
               'shown by all its open pages at once, and by pages opened later; no browser needed.')


@mcp.tool(description='Add or replace a point set (markers, picks, interpretations). Calling again with '
          'the same object_id replaces it. values + cmap color points by value; otherwise color is a '
          'name or #rrggbb. ' + WRITE_SCOPE)
async def upsert_points(
    object_id: str, points: list[Point], pane: str | None = None, name: str | None = None,
    color: str | None = None, size: float | None = None, opacity: float | None = None,
    values: list[float] | None = None, cmap: str | None = None, clim: tuple[float, float] | None = None,
    attributes: dict[str, list[float]] | None = None, color_by: str | None = None,
    units: Literal['pixels', 'samples'] | None = None,
    labels: list[str] | None = None, show_labels: bool | None = None,
) -> dict[str, Any]:
    style = {k: v for k, v in dict(name=name, color=color, size=size, opacity=opacity, attributes=attributes,
                                   color_by=color_by, values=values, cmap=cmap, clim=clim, units=units, labels=labels,
                                   show_labels=show_labels).items() if v is not None}
    return await SceneClient().upsert_points(object_id, points, pane=pane, **style)


@mcp.tool(description='Add or replace lines (well paths, rays, fibers): one polyline of [x, y, z] '
          'vertices or a list of polylines. values (one per vertex, in order) + cmap color them by '
          'value, segment_values (one per segment, constant along it) do too; otherwise color is a name or #rrggbb; width in pixels, or in samples with '
          'units="samples" (grows when zooming in). labels: one text per line (e.g. well names), '
          'shown at its first vertex with show_labels=true. For grid edges give segments, pairs of '
          'vertex indices, with lines as one list of vertices. ' + WRITE_SCOPE)
async def upsert_lines(
    object_id: str, lines: list[Point] | list[list[Point]], pane: str | None = None,
    name: str | None = None, color: str | None = None, width: float | None = None,
    opacity: float | None = None, values: list[float] | None = None, segment_values: list[float] | None = None,
    cmap: str | None = None, clim: tuple[float, float] | None = None,
    attributes: dict[str, list[float]] | None = None, color_by: str | None = None,
    units: Literal['pixels', 'samples'] | None = None,
    labels: list[str] | None = None, show_labels: bool | None = None,
    segments: list[tuple[int, int]] | None = None,
) -> dict[str, Any]:
    style = {k: v for k, v in dict(name=name, color=color, width=width, opacity=opacity, segments=segments,
                                   values=values, segment_values=segment_values, attributes=attributes,
                                   color_by=color_by, cmap=cmap, clim=clim, units=units, labels=labels,
                                   show_labels=show_labels).items() if v is not None}
    return await SceneClient().upsert_lines(object_id, lines, pane=pane, **style)


@mcp.tool(description='Replace arrays of a points, lines or mesh object in place, without '
          'rebuilding it: positions (one [x, y, z] per vertex), values, colors ([r, g, b(, a)] in '
          '[0, 1]) or some of its attributes. The style stays. A mesh colored per triangle takes '
          'face_values / face_colors. With faces a mesh gets new triangles; if the number of vertices or '
          'triangles changes, give everything that goes with it. ' + WRITE_SCOPE)
async def update_arrays(
    object_id: str, pane: str | None = None, positions: list[Point] | None = None,
    values: list[float] | None = None, colors: list[list[float]] | None = None,
    attributes: dict[str, list[float]] | None = None, faces: list[tuple[int, int, int]] | None = None,
    face_values: list[float] | None = None, face_colors: list[list[float]] | None = None,
    segment_values: list[float] | None = None, segment_colors: list[list[float]] | None = None,
) -> dict[str, Any]:
    return await SceneClient().update_arrays(object_id, positions=positions, values=values, colors=colors,
                                             attributes=attributes, faces=faces, face_values=face_values,
                                             face_colors=face_colors, segment_values=segment_values,
                                             segment_colors=segment_colors, pane=pane)


@mcp.tool(description='Add or replace a triangle mesh (vertices in sample indices, faces as vertex '
          'triples), in one color, or colored with cmap and clim by values (one per vertex) or face_values '
          '(one per triangle, constant over it). ' + WRITE_SCOPE)
async def upsert_mesh(
    object_id: str, vertices: list[Point], faces: list[tuple[int, int, int]], pane: str | None = None,
    name: str | None = None, color: str | None = None,
    opacity: float | None = None, lighting: bool | None = None,
    values: list[float] | None = None, face_values: list[float] | None = None,
    cmap: str | None = None, clim: tuple[float, float] | None = None,
) -> dict[str, Any]:
    style = {k: v for k, v in dict(name=name, color=color, opacity=opacity, lighting=lighting, values=values,
                                   face_values=face_values, cmap=cmap, clim=clim).items() if v is not None}
    return await SceneClient().upsert_mesh(object_id, vertices, faces, pane=pane, **style)


@mcp.tool(description='Color a mesh (e.g. a horizon) by more per-vertex values from a .npy array read '
          'by this MCP process, one value per vertex, drawn over the mesh colors: e.g. a channel '
          'mask over amplitude. Style not given keeps the replaced layer style; change it later with '
          'update_scene objects[].layers. ' + WRITE_SCOPE)
async def upsert_mesh_layer(object_id: str, name: str, npy_path: str, pane: str | None = None,
                            cmap: str | None = None, clim: tuple[float, float] | None = None,
                            alpha: float | None = None, visible: bool | None = None,
                            norm: Literal['linear', 'log'] | None = None) -> dict[str, Any]:
    style = {k: v for k, v in dict(cmap=cmap, clim=clim, alpha=alpha, visible=visible, norm=norm).items()
             if v is not None}
    values = np.load(npy_path, allow_pickle=False)
    return await SceneClient().upsert_mesh_layer(object_id, name, values, pane=pane, **style)


@mcp.tool(description='Remove a layer from a mesh. ' + WRITE_SCOPE)
async def remove_mesh_layer(object_id: str, name: str, pane: str | None = None) -> dict[str, Any]:
    return await SceneClient().remove_mesh_layer(object_id, name, pane=pane)


CustomData = Annotated[dict[str, Any] | None, Field(description='plain values: numbers, text, lists; the script gets them as they are')]
CustomFiles = Annotated[dict[str, str] | None, Field(description=(
    'name: path of a file that this MCP process reads. A .npy becomes a typed array with a shape (float32, not float64, to '
    'be drawn), any other file, e.g. a .glb model, an ArrayBuffer'))]


def _custom_data(data, files):
    return {**(data or {}), **{k: np.load(p, allow_pickle=False) if p.endswith('.npy') else Path(p).read_bytes()
                               for k, p in (files or {}).items()}}


@mcp.tool(description='Add or replace an object that your own script draws with three.js: what geovox has no tool for. '
          'script: JavaScript source, or the path of a .js file of this machine, with '
          '"export default function ({ THREE, group, data, redraw, animate }) { group.add(...); }"; positions are sample '
          'indices. The guide has the details. Then call wait_ready, which raises the error of the script if it has one, and '
          'capture. Only for viewers started with allow_scripts. ' + WRITE_SCOPE)
async def upsert_custom(object_id: str, script: str, data: CustomData = None, files: CustomFiles = None, pane: str | None = None,
                        name: str | None = None, visible: bool | None = None, clip: bool | None = None) -> dict[str, Any]:
    options = {k: v for k, v in dict(name=name, visible=visible, clip=clip).items() if v is not None}
    return await SceneClient().upsert_custom(object_id, script, _custom_data(data, files), pane=pane, **options)


@mcp.tool(description='Change some of the data of a custom object, or its script; the rest stays and is not sent again. ' + WRITE_SCOPE)
async def update_custom(object_id: str, data: CustomData = None, files: CustomFiles = None, script: str | None = None,
                        pane: str | None = None) -> dict[str, Any]:
    return await SceneClient().update_custom(object_id, _custom_data(data, files), script=script, pane=pane)


@mcp.tool(description='Remove a points, lines, mesh or custom object. ' + WRITE_SCOPE)
async def remove_object(object_id: str, pane: str | None = None) -> dict[str, Any]:
    return await SceneClient().remove_object(object_id, pane=pane)


@mcp.tool(description='Add another slice plane; returns its slice_id for update_scene. ' + WRITE_SCOPE)
async def add_slice(axis: Axis, index: int, pane: str | None = None,
                    slice_id: str | None = None) -> dict[str, Any]:
    return await SceneClient().add_slice(axis, index, pane=pane, slice_id=slice_id)


@mcp.tool(description='Remove a slice added with add_slice (the first slice of an axis can only be '
          'hidden with update_scene). ' + WRITE_SCOPE)
async def remove_slice(slice_id: str, pane: str | None = None) -> dict[str, Any]:
    return await SceneClient().remove_slice(slice_id, pane=pane)


@mcp.tool(description="Show a 2D .npy array read by this MCP process instead of one layer's plane "
          '(e.g. a 2D model prediction); the shape must be the slice shape. Omit npy_path to restore '
          'the source data. layer: a name, omitted = the base volume. Kept until refresh_layer '
          'refreshes that place. The source data is not modified. ' + WRITE_SCOPE)
async def update_slice(axis: Axis, index: int, npy_path: str | None = None, layer: str | None = None,
                       pane: str | None = None) -> dict[str, Any]:
    data = None if npy_path is None else np.load(npy_path, allow_pickle=False)
    return await SceneClient().update_slice(axis, index, data, layer=layer, pane=pane)


@mcp.tool(description='Add a 3D volume layer from a .npy file or .zarr array that the viewer server '
          'reads (same shape as the base volume), e.g. a model prediction. kind "mask" draws it over '
          'the volume (cmap jet, alpha 0.5, values <= clim min transparent); "volume" draws it opaque '
          '(cmap gray). value_range fixes the values the layer will hold if it is replaced later. '
          'At most 5 volume layers. Data of a part of the volume or a coarser spacing: origin (position of '
          'its first sample in the volume) and step (volume samples between its samples), whole numbers; '
          'nodata: the value that means no value; classes {"1": "channel", ...} names class values on the '
          'colorbar. ' + WRITE_SCOPE)
async def add_layer(path: str, name: str | None = None, kind: Literal['mask', 'volume'] = 'mask',
                    pane: str | None = None, cmap: str | None = None,
                    clim: tuple[float, float] | None = None, alpha: float | None = None,
                    value_range: tuple[float, float] | None = None,
                    visible: bool | None = None, origin: tuple[int, int, int] | None = None,
                    step: tuple[int, int, int] | None = None, nodata: float | None = None,
                    classes: dict[str, str] | None = None) -> dict[str, Any]:
    style = {k: v for k, v in dict(cmap=cmap, clim=clim, alpha=alpha, value_range=value_range,
                                   visible=visible, origin=origin, step=step, nodata=nodata,
                                   classes=classes).items() if v is not None}
    return await SceneClient().add_layer(path, name, kind=kind, pane=pane, **style)


@mcp.tool(description='Remove a volume layer (by name; not the base volume). ' + WRITE_SCOPE)
async def remove_layer(layer: str, pane: str | None = None) -> dict[str, Any]:
    return await SceneClient().remove_layer(layer, pane=pane)


@mcp.tool(description="A volume layer's data changed: pages update the content, their view stays. "
          'Call it after every write to a file that is shown: it is not watched, pages would go on showing old values. '
          'path replaces the layer with a .npy file or .zarr array read by the viewer server (a new '
          'prediction, same shape). Without path, region {"x": [start, stop], ...} (or none for all) '
          'says where a file the server reads was changed in place. layer: a name, omitted = the base '
          'volume. Value range and clim stay unless path comes with value_range [lo, hi] and/or clim '
          '(the layer is scaled again; pages drop their clim). Slices written by update_slice there are dropped. '
          + WRITE_SCOPE)
async def refresh_layer(layer: str | None = None, path: str | None = None,
                        region: dict[str, tuple[int, int]] | None = None,
                        value_range: tuple[float, float] | None = None,
                        clim: tuple[float, float] | None = None,
                        pane: str | None = None) -> dict[str, Any]:
    return await SceneClient().refresh_layer(layer, region=region, path=path, value_range=value_range,
                                             clim=clim, pane=pane)


def main():
    mcp.run(transport='stdio')


if __name__ == '__main__':
    main()
