"""Figures: matplotlib colorbars added to a captured image.

The page shows at most one colorbar. For a figure with several, or with its own layout,
capture the scene (``capture`` / ``render_scene`` / the page's Save PNG) and add them:

    figure = with_colorbars(image_png, [(lut, (-2, 1.5), 'Amplitude')])

Layout: ``position='right'`` (default) puts vertical bars right of the image, about
60% of its height; ``'bottom'`` puts thin horizontal bars centered under it, title
above each bar, several bars in one row.

``SceneClient.capture(..., colorbars=['F3', 'unc'])`` and ``render_scene`` do this
with the colormap and clim the view is showing.
"""

import io

import numpy as np

from .. import colormaps

INK = '#2b2f33'
LIGHT_INK = '#e6e9ef'  # on a dark background, as the page's own colorbar


def _font_px(width, height):
    """Text size for a figure of this size: ~2% of its smaller side, at least 12 px."""
    return max(12.0, 0.02 * min(height, width * 0.75))


def colorbar_png(cmap, clim, *, label=None, orientation='horizontal', length=600, font_px=16,
                 color=INK, dpi=100, classes=None, norm='linear'):
    """One colorbar as a transparent PNG (bytes), drawn by matplotlib.

    cmap: a (256, 4) uint8 LUT or anything ``geovox.colormaps.lut`` accepts.
    length: bar length in pixels; thickness ~1.1 x the font size.
    horizontal: title centered above, ticks below. vertical: ticks and title right.
    classes: [[value, name], ...]: one box per class with its name instead of a number scale
    (a shorter bar when there are few).
    norm: 'log' for colors by log(value); a clim from 0 or below starts at 1/1000 of its top.
    """
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.cm import ScalarMappable
    from matplotlib.colors import BoundaryNorm, ListedColormap, LogNorm, Normalize
    from matplotlib.figure import Figure
    from matplotlib.ticker import LogLocator, MaxNLocator, ScalarFormatter

    table = cmap if isinstance(cmap, np.ndarray) and cmap.shape == (256, 4) else colormaps.lut(cmap)
    lo, hi = map(float, clim)
    log = norm == 'log' and not classes and hi > 0
    if log and lo <= 0:
        lo = hi * 1e-3  # as in the page (colorAt in shaders.js)
    if not hi > lo:
        log = False
        hi = lo + 1.0
    table = table.astype(np.float64) / 255
    norm = LogNorm(lo, hi) if log else Normalize(lo, hi)
    if classes:
        at = [min(max((v - lo) / (hi - lo), 0), 1) for v, _ in classes]
        table = table[np.round(np.array(at) * 255).astype(int)]
        norm = BoundaryNorm(np.arange(len(classes) + 1), len(classes))
        longest = max(len(name) for _, name in classes)
        length = min(length, len(classes) * font_px * (2 if orientation == 'vertical' else max(2, 0.7 * longest)))
    pt = font_px * 72 / dpi
    long_in, thick_in = length / dpi, font_px * 1.1 / dpi
    horizontal = orientation == 'horizontal'
    fig = Figure(figsize=(long_in, thick_in) if horizontal else (thick_in, long_in), dpi=dpi)
    FigureCanvasAgg(fig)
    cax = fig.add_axes([0, 0, 1, 1])
    bar = fig.colorbar(ScalarMappable(norm, ListedColormap(table)),
                       cax=cax, orientation=orientation, drawedges=bool(classes))
    line = max(0.6, pt / 16)
    if classes:
        every = 1 if horizontal else int(np.ceil(1.2 * font_px * len(classes) / length))
        bar.set_ticks(np.arange(len(classes))[::every] + 0.5, labels=[name for _, name in classes][::every])
        bar.ax.minorticks_off()
        bar.dividers.set_color(color)
        bar.dividers.set_linewidth(line)
    else:
        count = max(3, min(6, int(length / (font_px * 5))))
        few = log and np.log10(hi / lo) < 2  # powers of ten alone would be too few
        values = [v for v in LogLocator(subs=(1, 2, 5) if few else (1,), numticks=count + 1).tick_values(lo, hi)
                  if lo * (1 - 1e-9) <= v <= hi * (1 + 1e-9)] if log else []
        if len(values) >= 2:
            bar.set_ticks(values, labels=[f'{v:g}'.replace('e+0', 'e').replace('e-0', 'e-').replace('-', '\u2212') for v in values])
        else:
            bar.locator = MaxNLocator(nbins=count)
            bar.formatter = ScalarFormatter(useMathText=True, useOffset=False)
            bar.formatter.set_powerlimits((-4, 5))  # beyond: 1.5 and a common x10^k, as in the page
            bar.update_ticks()
            axis = cax.xaxis if horizontal else cax.yaxis
            axis.get_offset_text().set(fontsize=pt, color=color)
        bar.ax.minorticks_off()
    bar.outline.set_edgecolor(color)
    bar.outline.set_linewidth(line)
    cax.tick_params(labelsize=pt, colors=color, width=line, length=0 if classes else pt * 0.3,
                    pad=pt * 0.25)
    if classes and horizontal and 0.7 * longest * font_px * len(classes) > 1.05 * length:  # names too long side by side
        for text in cax.get_xticklabels():
            text.set(rotation=45, ha='right', rotation_mode='anchor')
    if label:
        if horizontal:
            cax.set_title(label, fontsize=pt, color=color, pad=pt * 0.45)
        else:
            bar.set_label(label, fontsize=pt, color=color, labelpad=pt * 0.5)
    out = io.BytesIO()
    fig.savefig(out, format='png', transparent=True, bbox_inches='tight', pad_inches=pt / 72 * 0.3)
    return out.getvalue()


def with_colorbars(image, bars, *, position='right', background=None, format='png', color=INK):
    """Add colorbars to an image (PNG/JPEG bytes); returns bytes in ``format``.

    bars: [(cmap_or_lut, clim, label), ...], a fourth item gives the classes and a fifth the norm of
    ``colorbar_png``. Sizes follow the image: font ~2% of its smaller side; bottom bars ~40% of the width each (less when several share the
    row); right bars ~60% of the height. background: None keeps a transparent image
    transparent and fills an opaque one with its corner color. color: of text and lines.
    """
    from PIL import Image

    base = Image.open(io.BytesIO(image)).convert('RGBA')
    font = _font_px(base.width, base.height)
    gap = round(font * 1.6)
    n = len(bars)
    if position == 'bottom':
        length = min(0.4 * base.width, (0.85 * base.width - (n - 1) * 2 * gap) / n)
        orientation = 'horizontal'
    elif position == 'right':
        length = 0.6 * base.height
        orientation = 'vertical'
    else:
        raise ValueError("position must be 'bottom' or 'right'")
    images = [Image.open(io.BytesIO(colorbar_png(cmap, clim, label=label, orientation=orientation,
                                                 length=round(length), font_px=font, color=color,
                                                 **dict(zip(('classes', 'norm'), more))))).convert('RGBA')
              for cmap, clim, label, *more in bars]
    if background is None:
        corner = base.getpixel((0, 0))
        background = corner if corner[3] == 255 else (0, 0, 0, 0)
    if position == 'bottom':
        row_w = sum(b.width for b in images) + 2 * gap * (n - 1)
        row_h = max(b.height for b in images)
        width, height = max(base.width, row_w), base.height + gap + row_h
        canvas = Image.new('RGBA', (width, height), background)
        canvas.alpha_composite(base, ((width - base.width) // 2, 0))
        x = (width - row_w) // 2
        for b in images:
            canvas.alpha_composite(b, (x, base.height + gap + (row_h - b.height) // 2))
            x += b.width + 2 * gap
    else:
        width = base.width + sum(gap + b.width for b in images)
        height = max([base.height] + [b.height for b in images])
        canvas = Image.new('RGBA', (width, height), background)
        canvas.alpha_composite(base, (0, (height - base.height) // 2))
        x = base.width
        for b in images:
            x += gap
            canvas.alpha_composite(b, (x, (height - b.height) // 2))
            x += b.width
    out = io.BytesIO()
    if format == 'jpeg':
        flat = Image.new('RGB', canvas.size, background[:3] if background[3] else (255, 255, 255))
        flat.paste(canvas, mask=canvas.getchannel('A'))
        flat.save(out, format='JPEG', quality=90)
    else:
        canvas.save(out, format='PNG')
    return out.getvalue()
