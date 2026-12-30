"""Lay out the boot screen using the bundled presentation art at build time."""
import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf

art = "/opt/teleos/resources/presentation/Resources/"
canvas = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 1280, 720)
canvas.fill(0x060A25FF)
sky = GdkPixbuf.Pixbuf.new_from_file_at_scale(art + "Twilight.png", 1280, 720, False)
sky.composite(canvas, 0, 0, 1280, 720, 0, 0, 1, 1, GdkPixbuf.InterpType.BILINEAR, 110)
mark = GdkPixbuf.Pixbuf.new_from_file_at_scale(art + "Mark.png", 232, 232, True)
x, y = (1280 - mark.get_width()) // 2, (720 - mark.get_height()) // 2
mark.composite(canvas, x, y, mark.get_width(), mark.get_height(), x, y, 1, 1,
               GdkPixbuf.InterpType.BILINEAR, 255)
canvas.savev("/tmp/boot.png", "png", ["compression"], ["2"])
