"""PDF of a picture: the 3D scene as an image, and over it the axes, text, grid and colorbar as
lines and text, so they are sharp at any size and can be edited.

The page draws the scene and writes the rest down as a list of operations (``web/figure.js``);
matplotlib puts them into a file. Fonts are embedded. One CSS pixel of the page is 0.75 pt.
"""

import io
import re

POINTS = 0.75  # per CSS pixel
# as the page measures the text (Arial), then fonts of the same widths, then ones with CJK characters
FONTS = ('Arial', 'Helvetica', 'Liberation Sans', 'Arimo', 'DejaVu Sans', 'Microsoft YaHei', 'SimHei', 'PingFang SC', 'Heiti SC',
         'Hiragino Sans GB', 'Arial Unicode MS', 'Noto Sans CJK SC', 'Noto Sans CJK JP', 'Source Han Sans SC', 'WenQuanYi Micro Hei', 'WenQuanYi Zen Hei')
SIDE = 20000  # largest side of a figure, in pixels of the picture


def _color(value):
    if not isinstance(value, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', value):
        raise ValueError(f'not a color: {value!r}')
    return value


def _fonts():
    from matplotlib import font_manager

    known = {font.name for font in font_manager.fontManager.ttflist}
    return [name for name in FONTS if name in known] or ['sans-serif']


def write_pdf(picture, figure, title=None):
    """The PDF (bytes). picture: a PNG with transparency, of the scene alone; figure:
    ``{width, height, scale, background, ops}`` from the page, in pixels of the picture."""
    import matplotlib
    import numpy as np
    from matplotlib.backends.backend_pdf import FigureCanvasPdf
    from matplotlib.figure import Figure
    from matplotlib.patches import PathPatch
    from matplotlib.path import Path
    from matplotlib.transforms import Affine2D
    from PIL import Image

    width, height, scale = (float(figure[k]) for k in ('width', 'height', 'scale'))
    if not (0 < width <= SIDE and 0 < height <= SIDE and scale > 0):
        raise ValueError('figure: width, height or scale out of range')
    pt = POINTS / scale  # points per pixel of the picture
    codes = {'M': [Path.MOVETO], 'L': [Path.LINETO], 'C': [Path.CURVE4] * 3}
    with matplotlib.rc_context({'pdf.fonttype': 42, 'pdf.compression': 6}):  # 42: text stays editable
        fig = Figure(figsize=(width * pt / 72, height * pt / 72), facecolor='none')
        FigureCanvasPdf(fig)
        if figure.get('background'):
            fig.set_facecolor(_color(figure['background']))
        flip = Affine2D().scale(pt / 72, -pt / 72).translate(0, height * pt / 72) + fig.dpi_scale_trans
        fonts = _fonts()

        def image(pixels, op, order):
            x, y, w, h = (float(op[k]) for k in ('x', 'y', 'width', 'height'))
            ax = fig.add_axes([x / width, 1 - (y + h) / height, w / width, h / height], zorder=order)
            ax.set_axis_off()
            ax.imshow(pixels, interpolation='none', aspect='auto')  # 'none': every pixel as it is

        for order, op in enumerate(figure['ops']):
            kind = op['kind']
            if kind == 'path':
                points, kinds = [], []
                for step, *values in op['d']:
                    if step == 'Z':
                        points.append(points[-1])
                        kinds.append(Path.CLOSEPOLY)
                    else:
                        points += [values[i:i + 2] for i in range(0, len(values), 2)]
                        kinds += codes[step]
                stroke = op.get('stroke')
                fig.add_artist(PathPatch(
                    Path(points, kinds), transform=flip, zorder=order, alpha=float(op.get('alpha', 1)), fill=stroke is None,
                    facecolor='none' if stroke else _color(op['fill']), edgecolor=_color(stroke) if stroke else 'none',
                    linewidth=float(op.get('width', 0)) * pt, joinstyle='miter', capstyle='butt'))
            elif kind == 'text':
                fig.text(op['x'] / width, 1 - op['y'] / height, str(op['text']), fontsize=float(op['size']) * pt,
                         fontfamily=fonts, fontweight='bold' if op['bold'] else 'normal', color=_color(op['color']),
                         ha={'left': 'left', 'center': 'center', 'right': 'right'}[op['align']], va='baseline',
                         rotation=-float(op['angle']), rotation_mode='anchor', parse_math=False, zorder=order)
            elif kind == 'ramp':
                image(np.array(op['colors'], 'u1').reshape(-1, 1, 4), op, order)
            elif kind == 'image':
                picture = Image.open(io.BytesIO(picture))
                if max(picture.size) > SIDE:
                    raise ValueError('picture too large')
                image(np.asarray(picture.convert('RGBA')), op, order)
            else:
                raise ValueError(f'unknown drawing operation {kind!r}')
        out = io.BytesIO()
        fig.savefig(out, format='pdf', metadata={'Creator': 'geovox', 'Title': title})
    return out.getvalue()
