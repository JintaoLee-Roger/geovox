# Is geovox for you?

If one of these situations sounds like yours, probably yes.

- [My data and models are on a server](#my-data-and-models-are-on-a-server)
- [I want an AI agent to explore my data](#i-want-an-ai-agent-to-explore-my-data)
- [My file is far larger than my memory](#my-file-is-far-larger-than-my-memory)
- [I have to see what changed between two results](#i-have-to-see-what-changed-between-two-results)
- [I need a figure that stays sharp](#i-need-a-figure-that-stays-sharp)
- [I want reviewers and colleagues to turn the figure themselves](#i-want-reviewers-and-colleagues-to-turn-the-figure-themselves)
- [I want to click into the data and see what my model says](#i-want-to-click-into-the-data-and-see-what-my-model-says)
- [My simulation or training is running, and I want to watch](#my-simulation-or-training-is-running-and-i-want-to-watch)
- [My results are not only volumes](#my-results-are-not-only-volumes)
- [When it is not](#when-it-is-not)

## My data and models are on a server

You train on a machine with a good GPU, and it has no screen. After every run you want to know what the prediction looks
like. So you save some 2D sections as images and hope that you picked the right ones, or you download the volume, wait, open
it, and find that you need the one from the epoch before. After a few rounds you look at the loss curve only.

With geovox you add two lines to the script on the server and forward one port with `ssh`. The page opens in the browser of
your own computer, and you go through the whole volume: any slice, the prediction over the seismic, last week's result beside
it. Nothing is downloaded first, only what you look at travels, and your own graphics card draws it. So turning and zooming
stay smooth on a slow connection, too. In [this video](gallery/ssh.md), a volume of 4.9 GB is opened over a connection of
2 MB/s. Copying it would have taken 40 minutes; the first picture was there after half a second.

[How to set it up](open-files.md#on-a-server)

## I want an AI agent to explore my data

You ask an agent to look through a volume. It writes a script, draws a section, saves an image, opens it, sees that the
section is in the wrong place, and starts again from the beginning: load, draw, save, look. Windows open and close on your
screen. Every look costs a run, so it looks at few places. And at the end you have a folder of images, but no way to stand
where the agent stood and ask "what about the one next to it?".

In geovox the scene stays open, and the agent has a page of its own in it. It moves a slice, looks, moves on, zooms in, and
reads the exact values behind the picture, all without starting anything again. What it finds, it puts into the scene as
markers, lines or a mask, and that appears on your page while you go on working. Your camera does not move. When you disagree,
you turn to the place and say so. It works with the agent you already use, on your computer or on the server next to the data.

[A video of it](gallery/agent.md) · [How an agent works in a scene](control.md#an-agent-on-its-own)

## My file is far larger than my memory

Your laptop has 16 GB, and the survey is a SEG-Y file of 200 GB on an external hard disk. Some programs try to load it and
fail. Some want to convert it first, which takes hours and as much space again. Others open it, but every new slice freezes the
window, and a time slice, which needs a sample of every trace, takes minutes in which you can do nothing.

geovox opens the file where it is and reads only what you look at. It cannot make the disk faster, but it does not let you wait
for it: a slice is at its new place at once, coarse at first, and gets sharp part by part. Meanwhile you can turn, zoom, move
another slice, or change your mind about this one. [This video](gallery/large-data.md) shows it with a SEG-Y file of 259 GB on
a USB hard disk. If the file has coarser copies inside, as many Zarr stores do, even the first picture is
[clear](gallery/levels.md).

[Large volumes on slow storage](how-it-works.md#large-volumes-on-slow-storage)

## I have to see what changed between two results

Did the denoising take away signal? Is the thin bed still there, or a little thinner? Do two networks put the fault in the same
place? You have saved both as images and switch between them in the image viewer. That works, for this one section, from this
one direction, if both were saved with the same colors and the same size. For the next section you start again.

In geovox you switch in the scene itself. Three ways, for different questions:

- **[Blink comparison](gallery/blink-comparison.md)**: press a key, and the other result is in the same place. What is equal
  stands still, and what differs jumps. This is how you notice that a thin bed has moved by a sample.
- **[Swipe](gallery/swipe.md)**: a divider that you drag across the section, one result on each side. Good for following an event
  across it, and for noise.
- **[Side by side](gallery/side-by-side.md)**: up to four at a time, with one camera and the same slices. Good for an overview of several
  methods.

In all of them you can turn the scene, move the slices and zoom in, and the others follow. So you check a hundred sections in
the time it took to prepare one pair of images.

## I need a figure that stays sharp

The screenshot looks fine on your screen and poor in the paper: the numbers of the axes are blurred, the lines are thick and grey, and
it has as many pixels as your window had, no more. With a small laptop screen there is little you can do about it.

geovox saves a **PDF** in which the axes, the numbers, the names and the colorbar are real lines and real text. They stay sharp
at any size, and you can edit them in Illustrator or Inkscape. The 3D scene inside it is drawn again for the figure, with
as many pixels as you ask for, up to 8000 on the longer side, however small your window is. As with `dpi` in matplotlib, you
choose the resolution when you save: 2560 pixels at a width of 18 cm are 360 dpi. PNG with a transparent background works the same way.

[A figure from geovox](gallery/paper-figure.md) · [Options](share.md#figures)

## I want reviewers and colleagues to turn the figure themselves

A 3D result on paper is one view of it, and a reviewer asks what it looks like from behind. You cannot ask them to install
Python, and you may not want to run a server for them.

`export_html` writes the scene into **one HTML file**. It opens with a double click in any modern browser: no Python, no
installation, no network. The reader turns it, zooms in, moves the slices through the positions you chose, and changes the colors and
the clipping. Attach it to the submission as supplementary material, send it by mail, or put it on the page of your
project. The file holds only the slices you chose, not the whole volume. The values of these slices can be read from it, so treat it like the
data themselves.

[How to write one](share.md#one-html-file) · [Many scenes on a website](share.md#many-scenes-on-a-website)

## I want to click into the data and see what my model says

Your model takes a point, a box or a slice as a prompt. To try it, you look up the coordinates in one program, type them into a
script, run it, and open the result in another. After three points you have forgotten the first.

A click in a geovox scene can call your Python function. It gets the sample that was clicked, runs whatever you want, and puts the result into
the open scene, without reloading. A few lines make a small labeling or prompting tool, for you or for your group, and it runs on the
server where the GPU is.

[Callbacks, with an example](live.md) · [A page of your own around it](web.md)

## My simulation or training is running, and I want to watch

Usually you wait until the end, load the output and find that it went wrong at step 50. A running script can send every new
state into the open page instead: a volume, a surface with another number of triangles each time, a cloud of points. You turn
the scene while it changes, and stop the run when you have seen enough.

[A simulation, live](gallery/live-mesh.md) · [Live updates](live.md)

## My results are not only volumes

A reservoir grid with a value in every cell, an ore body, a stress tensor at every point, flow lines, earthquakes, wells, a
surface from your own mesh library. geovox shows triangles, lines and points at any position, alone or together with a
volume, and in the same page, with the same comparison, figures and HTML files. It leaves the computing to the libraries that are made for it, and shows their
result as it is.

[Meshes and grids](gallery/meshes-and-grids.md) · [Results of other libraries](scenes.md#results-of-other-libraries)

## When it is not

- You need a finished work environment for interpretation, with projects, well ties and velocity models. geovox is a viewer, and a part to build such things
  with.
- You draw 1D curves and 2D sections. matplotlib is made for that.
- You want the shortest possible time per frame on your own computer. Desktop programs are a little ahead there; whether you would notice is shown in
  [How fast is it?](performance.md)
- You need volume rendering of data that do not fit on the graphics card, or on a cluster.
