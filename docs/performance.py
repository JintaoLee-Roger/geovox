"""How long geovox, cigvis (VisPy), PyVista and VTK take for the same picture. See performance.md.

    python performance.py geovox      # needs Chrome or Edge
    python performance.py cigvis      # needs cigvis with a Qt backend
    python performance.py vtk         # needs pyvista
    python performance.py pyvista

Every time is from the change to the finished picture (the graphics card has finished as well), at 1280 x 720
pixels, without waiting for the monitor. Data are in memory. Prints medians in milliseconds, and writes the pictures
that were timed, so that one can see that they show the same.
"""
import asyncio
import base64
import json
import subprocess
import sys
import tempfile
import time
import urllib.request

import numpy as np

SIZE = 1280, 720
VOLUMES = (600, 950, 360), (1000, 1500, 1200)      # 0.8 GB and 7.2 GB
MESHES = 100_000, 1_000_000, 5_000_000             # triangles
REPEAT = 40
CLIM = -2, 2


def volume(shape):
    """Folded layers, float32"""
    x, y, z = (np.arange(n, dtype=np.float32) for n in shape)
    fold = 25 * np.sin(x / 90)[:, None] * np.cos(y / 130) + 12 * np.sin(x / 31 + 1)[:, None] * np.sin(y / 47)
    out = np.empty(shape, np.float32)
    for i in range(shape[0]):
        d = z + fold[i][:, None]
        out[i] = np.sin(d / 3.1) * (1 + np.sin(d / 37))
    return out


def places(n):
    """Where the slice goes: all over the volume, no place twice"""
    return [int(p) for p in np.linspace(n * .1, n * .9, REPEAT + 5)]


def surface(triangles, phase=0.0):
    """A wavy surface: vertices, faces, a value per vertex"""
    n = round((triangles / 2) ** .5) + 1
    x, y = np.meshgrid(np.linspace(0, 1000, n, dtype=np.float32), np.linspace(0, 1000, n, dtype=np.float32), indexing='ij')
    z = 100 + 60 * np.sin(x / 80 + phase) * np.cos(y / 110) + 20 * np.sin(x / 23) * np.sin(y / 31 + phase)
    i = np.arange((n - 1) * n).reshape(n - 1, n)[:, :-1].ravel()
    faces = np.stack([i, i + n, i + n + 1, i, i + n + 1, i + 1], 1).reshape(-1, 3).astype(np.uint32)
    return np.stack([x, y, z], -1).reshape(-1, 3), faces, z.ravel()


def timed(steps, draw):
    """The median in ms, and the 95th percentile, of draw(step); the first five are not counted"""
    out = []
    for step in steps:
        start = time.perf_counter()
        draw(step)
        out.append((time.perf_counter() - start) * 1000)
    return summary(out)


def summary(ms):
    return [round(float(v), 2) for v in np.percentile(ms[5:], (50, 95))]


def report(tool, task, result):
    print(json.dumps(dict(tool=tool, task=task, median=result[0], p95=result[1])), flush=True)


# ------------------------------------------------------------------------------------------ geovox
PAGE = '''
window.V = window.geovoxviewer;
V._neededFactor = () => 1;   // every sample, also where the screen has fewer pixels
window.gl = V.renderer.getContext(); window.px = new Uint8Array(4);
window.draw = () => { V.render(); gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px); };
window.soon = () => new Promise((r) => { const c = new MessageChannel(); c.port1.onmessage = r; c.port2.postMessage(0); });
window.turn = (angles) => angles.map((a) => { const t = performance.now(); V.setCameraState({ azimuth: a }, false, false); draw(); return performance.now() - t; });
// the slice as it follows the mouse: from the preview that the page holds
window.drag = (slot, at) => at.map((i) => { const t = performance.now(); V._movePlane(slot, i, false); draw(); return performance.now() - t; });
// all samples of the slice: from the change to the picture with them
window.slices = async (slot, at) => { const out = []; for (const i of at) {
  const t = performance.now(); V.setPos(slot, i, 0, false); await soon();
  while (V.sliceLoading(slot)) await soon();
  draw(); out.push(performance.now() - t); await new Promise((r) => setTimeout(r, 30)); } return out; };
// the vertices have come once this one has another height: draw them, and say when that was done
window.height = null;
window.drawn = async (vertex) => { let mesh; V.scene.traverse((o) => { if (o.userData.geometryId === 'surface') mesh = o; });
  const now = () => mesh.geometry.attributes.position.array[3 * vertex + 2];
  while (now() === height) await soon();
  height = now(); draw(); return performance.timeOrigin + performance.now(); };
0'''


class Page:
    """A page of an installed Chrome, driven through its debugging port"""

    def __init__(self, url, chrome='C:/Program Files/Google/Chrome/Application/chrome.exe'):
        from websockets.sync.client import connect
        self.folder = tempfile.mkdtemp()
        self.chrome = subprocess.Popen([chrome, '--headless=new', '--remote-debugging-port=0', f'--user-data-dir={self.folder}',
                                        '--no-first-run', '--ignore-gpu-blocklist', '--use-angle=default', 'about:blank'],
                                       stderr=subprocess.PIPE, text=True)
        port = next(line for line in self.chrome.stderr if 'DevTools listening' in line).split(':')[2].split('/')[0]
        new = urllib.request.Request(f'http://127.0.0.1:{port}/json/new?about:blank', method='PUT')
        self.socket, self.n = connect(json.load(urllib.request.urlopen(new))['webSocketDebuggerUrl'], max_size=2 ** 29), 0
        self.do('Emulation.setDeviceMetricsOverride', width=SIZE[0], height=SIZE[1], deviceScaleFactor=1, mobile=False)
        self.do('Page.navigate', url=url)

    def do(self, method, **params):
        self.n += 1
        self.socket.send(json.dumps(dict(id=self.n, method=method, params=params)))
        while (answer := json.loads(self.socket.recv(timeout=100))).get('id') != self.n:
            pass
        return answer['result']

    def js(self, code):
        got = self.do('Runtime.evaluate', expression=code, awaitPromise=True, returnByValue=True)
        if 'exceptionDetails' in got:
            raise RuntimeError(json.dumps(got['exceptionDetails'])[:600])
        return got['result'].get('value')

    def until(self, code):
        while True:
            try:
                if self.js(code):
                    return
            except RuntimeError:
                pass
            time.sleep(.1)

    def picture(self, path):
        with open(path, 'wb') as f:
            f.write(base64.b64decode(self.do('Page.captureScreenshot', format='png')['data']))

    def close(self):
        self.socket.close()
        self.chrome.terminate()


def geovox(volumes, meshes):
    from geovox import Viewer

    def opened(v, ready):
        v.show(block=False)
        page = Page(f'http://127.0.0.1:{v.port}/')
        page.until(f'!!window.geovoxviewer && {ready}')
        time.sleep(1)
        page.js(PAGE)
        return page

    for shape in volumes:
        v = Viewer(port=0, antialias=False)
        v.add_volume(volume(shape), name='amplitude', cmap='gray', clim=CLIM, interp='nearest')
        page = opened(v, 'geovoxviewer.slices.every((_, i) => !geovoxviewer.sliceLoading(i))')
        name = ' x '.join(map(str, shape))
        report('geovox', f'turn {name}', summary(page.js(f'turn({list(range(REPEAT + 5))})')))
        for axis, kind in enumerate(('inline', 'crossline', 'time')):
            at = places(shape[axis])
            report('geovox (preview)', f'{kind} {name}', summary(page.js(f'drag({axis}, {at})')))
            time.sleep(1)
            report('geovox', f'{kind} {name}', summary(page.js(f'slices({axis}, {[i + 1 for i in at]})')))
        page.picture(f'geovox-{shape[0]}.png')
        page.close()
        v.stop()
    for count, flat in ((count, flat) for count in meshes for flat in (False, True)):
        vertices, faces, values = surface(count)
        tool = 'geovox (flat)' if flat else 'geovox'
        v = Viewer(port=0, antialias=False)
        v.add_mesh('surface', vertices, faces, values=values, cmap='viridis', clim=(20, 180), flat_shading=flat)
        page = opened(v, 'geovoxviewer.scene.children.length')
        time.sleep(2)
        report(tool, f'turn {count} triangles', summary(page.js(f'turn({list(range(REPEAT + 5))})')))
        # new places and values for all vertices: from the call in Python to the picture
        new = [surface(count, step / 5) for step in range(3)]
        page.js(f'drawn({count // 4 + 7})')      # as it is now
        took = []
        for step in range(25):
            vertices, _, values = new[(step + 1) % 3]
            start = time.time()
            asyncio.run(v.dataset().update_arrays('surface', positions=vertices, values=values))
            took.append(page.js(f'drawn({count // 4 + 7})') - start * 1000)
        report(tool, f'update {count} triangles', summary(took))
        page.picture(f'geovox-{"flat" if flat else "mesh"}-{count}.png')
        page.close()
        v.stop()


# ------------------------------------------------------------------------------------------ cigvis
def cigvis(volumes, meshes):
    import cigvis as cv
    from cigvis.vispynodes import VisCanvas
    from vispy import gloo
    from vispy.io import write_png

    class Canvas:
        def __init__(self, nodes):
            self.canvas = VisCanvas(size=SIZE, visual_nodes=nodes, bgcolor='white')
            self.camera = self.canvas.view[0].camera
            w, h = map(int, self.canvas.physical_size)
            assert (w, h) == SIZE, (w, h)
            self.canvas.set_current()
            self.fbo = gloo.FrameBuffer(color=gloo.RenderBuffer((h, w)), depth=gloo.RenderBuffer((h, w)))

        def draw(self):
            c = self.canvas
            c.set_current()
            c.push_fbo(self.fbo, (0, 0), SIZE)
            try:
                c._draw_scene()
                c.context.finish()
            finally:
                c.pop_fbo()

        def turn(self, angle):
            self.camera.azimuth = angle
            self.draw()

    for shape in volumes:
        nodes = cv.create_slices(volume(shape), cmap='gray', clim=list(CLIM), interpolation='nearest')
        canvas, name = Canvas(nodes), ' x '.join(map(str, shape))
        report('cigvis', f'turn {name}', timed(range(REPEAT + 5), canvas.turn))
        for axis, kind in zip('xyz', ('inline', 'crossline', 'time')):
            node = next(n for n in nodes if getattr(n, 'axis', None) == axis and hasattr(n, 'set_data') and hasattr(n, 'image_funcs'))

            def move(at):
                node._update_location(at)
                canvas.draw()
            report('cigvis', f'{kind} {name}', timed(places(shape['xyz'.index(axis)]), move))
        write_png(f'cigvis-{shape[0]}.png', canvas.canvas.render())
        canvas.canvas.close()
    for count in meshes:
        vertices, faces, values = surface(count)
        n = round(len(values) ** .5)
        # cigvis draws surfaces of a grid: the same vertices and triangles, at whole coordinates
        nodes = cv.create_surfaces([values.reshape(n, n)], value_type='depth', cmap='viridis', clim=[20, 180])
        canvas = Canvas(nodes)
        report('cigvis', f'turn {count} triangles', timed(range(REPEAT + 5), canvas.turn))
        write_png(f'cigvis-mesh-{count}.png', canvas.canvas.render())
        canvas.canvas.close()


# ------------------------------------------------------------------------------------------ VTK
def vtk(volumes, meshes):
    import pyvista as pv
    import vtk as lib

    def plotter():
        p = pv.Plotter(off_screen=True, window_size=SIZE)
        p.disable_anti_aliasing()
        p.set_background('white')
        return p

    def ready(p):
        p.show(auto_close=False)

        def draw():
            p.render_window.Render()
            p.render_window.WaitForCompletion()

        def turn(angle):
            p.camera.azimuth = angle
            draw()
        return draw, turn

    for shape in volumes:
        data, name = volume(shape), ' x '.join(map(str, shape))
        window = lib.vtkImageProperty()
        window.SetColorWindow(CLIM[1] - CLIM[0])
        window.SetColorLevel(sum(CLIM) / 2)
        window.SetInterpolationTypeToNearest()
        image = lib.vtkImageData()     # the axes swapped: the same memory, not a copy
        image.SetDimensions(*shape[::-1])
        flat = pv.convert_array(data.ravel())
        image.GetPointData().SetScalars(flat)
        # 1. VTK's own class for slices of an image
        p, mappers = plotter(), []
        for axis in range(3):
            mapper = lib.vtkImageSliceMapper()
            mapper.SetInputData(image)
            mapper.SetOrientation(2 - axis)
            mapper.SetSliceNumber(shape[axis] // 2)
            actor = lib.vtkImageSlice()
            actor.SetMapper(mapper)
            actor.SetProperty(window)
            p.renderer.AddViewProp(actor)
            mappers.append(mapper)
        p.view_isometric()
        draw, turn = ready(p)
        report('vtk', f'turn {name}', timed(range(REPEAT + 5), turn))
        for axis, kind in enumerate(('inline', 'crossline', 'time')):
            def move(at):
                mappers[axis].SetSliceNumber(at)
                draw()
            report('vtk', f'{kind} {name}', timed(places(shape[axis]), move))
        p.screenshot(f'vtk-{shape[0]}.png')
        p.close()
        # 2. a rectangle for each slice, and its samples as the texture
        p, textures, planes = plotter(), [], []

        def grey(axis, at):
            plane = np.moveaxis(data, axis, 0)[at]
            return np.clip((plane - CLIM[0]) * (255 / (CLIM[1] - CLIM[0])), 0, 255).astype(np.uint8)
        for axis in range(3):
            a, b = (n for i, n in enumerate(shape) if i != axis)
            picture = lib.vtkImageData()
            picture.SetDimensions(b, a, 1)
            picture.GetPointData().SetScalars(pv.convert_array(grey(axis, shape[axis] // 2).ravel()))
            texture = lib.vtkTexture()
            texture.SetInputData(picture)
            texture.SetColorModeToDirectScalars()
            texture.InterpolateOff()
            corner = np.zeros((3, 3))
            u, w = (i for i in range(3) if i != axis)
            corner[1][w], corner[2][u] = b - 1, a - 1
            corner[:, axis] = shape[axis] // 2
            plane = lib.vtkPlaneSource()
            plane.SetOrigin(corner[0]), plane.SetPoint1(corner[1]), plane.SetPoint2(corner[2])
            mapper = lib.vtkPolyDataMapper()
            mapper.SetInputConnection(plane.GetOutputPort())
            actor = lib.vtkActor()
            actor.SetMapper(mapper), actor.SetTexture(texture), actor.GetProperty().LightingOff()
            p.renderer.AddActor(actor)
            textures.append(picture), planes.append((actor, shape[axis] // 2))
        p.view_isometric()
        draw, turn = ready(p)
        for axis, kind in enumerate(('inline', 'crossline', 'time')):
            def move(at):
                textures[axis].GetPointData().SetScalars(pv.convert_array(grey(axis, at).ravel()))
                textures[axis].Modified()
                place = [0, 0, 0]
                place[axis] = at - planes[axis][1]
                planes[axis][0].SetPosition(place)
                draw()
            report('vtk (textures)', f'{kind} {name}', timed(places(shape[axis]), move))
        p.screenshot(f'vtk-textures-{shape[0]}.png')
        p.close()
    for count in meshes:
        vertices, faces, values = surface(count)
        mesh = pv.PolyData.from_regular_faces(vertices, faces.astype(np.int64))
        mesh['z'] = values
        new = [surface(count, step / 5) for step in range(3)]
        normals = lib.vtkPolyDataNormals()       # smooth shading, as in geovox
        normals.SetInputData(mesh)
        normals.SplittingOff(), normals.ConsistencyOff()
        for tool in 'vtk', 'vtk (smooth)':
            p = plotter()
            actor = p.add_mesh(mesh, scalars='z', cmap='viridis', clim=(20, 180), show_scalar_bar=False)
            if tool != 'vtk':
                actor.mapper.SetInputConnection(normals.GetOutputPort())
                actor.prop.interpolation = 'gouraud'
            draw, turn = ready(p)
            report(tool, f'turn {count} triangles', timed(range(REPEAT + 5), turn))

            def change(step):
                mesh.points[:], _, mesh['z'][:] = new[step % 3]
                mesh.GetPoints().Modified(), mesh.GetPointData().GetScalars().Modified(), mesh.Modified()
                draw()
            report(tool, f'update {count} triangles', timed(range(25), change))
            p.screenshot(f'{"vtk" if tool == "vtk" else "vtk-smooth"}-mesh-{count}.png')
            p.close()


# -------------------------------------------------------------------------------------- PyVista
def pyvista(volumes, meshes):
    import pyvista as pv

    for shape in volumes:
        grid, name = pv.ImageData(dimensions=shape[::-1]), ' x '.join(map(str, shape))   # the axes swapped: no copy
        grid['amplitude'] = volume(shape).ravel()
        look = dict(cmap='gray', clim=CLIM, lighting=False, show_scalar_bar=False)

        def plotter():
            p = pv.Plotter(off_screen=True, window_size=SIZE)
            p.disable_anti_aliasing()
            p.set_background('white')
            return p

        def measure(tool, p, moves, few=1):
            def draw():
                p.render_window.Render()
                p.render_window.WaitForCompletion()

            def turn(angle):
                p.camera.azimuth = angle
                draw()
            p.show(auto_close=False)
            report(tool, f'turn {name}', timed(range(REPEAT + 5), turn))
            for axis, kind in enumerate(('inline', 'crossline', 'time')):
                def move(at):
                    moves(axis, at)
                    draw()
                report(tool, f'{kind} {name}', timed(places(shape[axis])[::few], move))
            p.screenshot(f'{tool.replace(" ", "-").replace("(", "").replace(")", "")}-{shape[0]}.png')
            p.close()

        def origin(axis, at):
            return [at if i == 2 - axis else (n - 1) / 2 for i, n in enumerate(shape[::-1])]

        # 1. its slice widgets, with generate_triangles=True: for them that is much faster than without
        p = plotter()
        for axis in range(3):
            p.add_mesh_slice(grid, normal='zyx'[axis], origin=origin(axis, shape[axis] // 2), generate_triangles=True,
                             interaction_event='always', normal_rotation=False, **look)

        def widget(axis, at):
            p.widgets.plane_widgets[axis].SetOrigin(origin(axis, at))
            p.widgets.plane_widgets[axis].InvokeEvent('InteractionEvent')
        measure('pyvista (widget)', p, widget, few=3)

        # 2. grid.slice: for regular grids it is fastest without generate_triangles
        def cut(axis, at):
            return grid.slice(normal='zyx'[axis], origin=origin(axis, at))

        # 3. grid.slice_index: quicker to take out, slower until the picture is finished
        def pick(axis, at):
            return grid.slice_index(**{'kji'[axis]: at})
        for tool, take in (('pyvista', cut), ('pyvista (slice_index)', pick)):
            p = plotter()
            actors = [p.add_mesh(take(axis, shape[axis] // 2), **look) for axis in range(3)]

            def replace(axis, at):
                actors[axis].mapper.dataset = take(axis, at)
            measure(tool, p, replace)
            for axis, kind in enumerate(('inline', 'crossline', 'time')):
                report(f'{tool}, without drawing', f'{kind} {name}', timed(places(shape[axis]), lambda at: take(axis, at)))


if __name__ == '__main__':
    small, only = 'quick' in sys.argv, 'meshes' in sys.argv
    {'geovox': geovox, 'cigvis': cigvis, 'vtk': vtk, 'pyvista': pyvista}[sys.argv[1]](() if only else VOLUMES[:1] if small else VOLUMES, MESHES[:1] if small else MESHES)
