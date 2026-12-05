# dmgbuild 配置：SonicPeel 1.0 安装镜像
import os
appname = 'SonicPeel'
volume_name = 'SonicPeel 1.0'
format = 'UDZO'
size = '3600m'
compression_level = 9

files = [
    '/tmp/dmgstage/SonicPeel.app',
    '/tmp/dmgstage/用户说明.txt',
    '/tmp/dmgstage/首次打开修复.command',
]
symlinks = {'应用程序': '/Applications'}

background = '/tmp/dmg_bg.png'
window_rect = ((240, 180), (640, 420))
icon_size = 104
text_size = 13
default_view = 'icon-view'
show_icon_preview = False
include_icon_view_settings = True

icon_locations = {
    'SonicPeel.app': (160, 200),
    '应用程序': (480, 200),
    '用户说明.txt': (170, 336),
    '首次打开修复.command': (470, 336),
}
