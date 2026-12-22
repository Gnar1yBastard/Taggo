# dmgbuild settings for Taggo. Used by tools/build-app.sh:
#   venv/bin/dmgbuild -s tools/dmg/dmg-settings.py -D app=<path to Taggo.app> "Taggo" <out.dmg>
import os.path

HERE = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else "tools/dmg"
application = defines.get("app", "dist-app/Taggo.app")  # noqa: F821 (dmgbuild provides `defines`)
appname = os.path.basename(application)

format = "UDZO"
filesystem = "HFS+"
files = [application]
symlinks = {"Applications": "/Applications"}
icon_locations = {appname: (180, 178), "Applications": (480, 178)}  # same centers as make_background.py
background = os.path.join(HERE, "background.png")  # dmgbuild adds background@2x.png for Retina
window_rect = ((200, 140), (660, 452))  # 420 of background under the title bar
default_view = "icon-view"
show_status_bar = False
show_tab_view = False
show_toolbar = False
show_pathbar = False
show_sidebar = False
icon_size = 112
text_size = 13
arrange_by = None
hide_extension = [appname]
