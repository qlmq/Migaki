"""Download the color schemes' files presets.py and editor.py read.

Usage: python tools/color_schemes/fetch.py <sources>
  <sources>: a folder for them (made if missing; files there are replaced). The files are
  read as data only. Branches, not commits: a scheme's later changes come with them (check
  the presets' contrast report and the changes before --write).
"""

from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

RAW = "https://raw.githubusercontent.com/"
VSCODE = "microsoft/vscode/main/extensions/"
FILES = {   # the name under <sources>: its URL after RAW
    # app presets (presets.py) and the editor's Catppuccin
    "catppuccin.json": "catppuccin/palette/main/palette.json",
    "rosepine.json": "rose-pine/palette/main/palette.json",
    # editor themes (editor.py)
    "onedark.json": "Binaryify/OneDark-Pro/master/themes/OneDark-Pro.json",
    "tokyonight.json": "tokyo-night/tokyo-night-vscode-theme/master/themes/tokyo-night-color-theme.json",
    "nightowl.json": "sdras/night-owl-vscode-theme/main/themes/Night%20Owl-color-theme.json",
    "nightowl_light.json": "sdras/night-owl-vscode-theme/main/themes/Night%20Owl-Light-color-theme.json",
    "dracula.yml": "dracula/visual-studio-code/main/src/dracula.yml",
    "ed/nord.json": "nordtheme/visual-studio-code/develop/themes/nord-color-theme.json",
    "ed/everforest-dark.json": "sainnhe/everforest-vscode/master/themes/everforest-dark.json",
    "ed/everforest-light.json": "sainnhe/everforest-vscode/master/themes/everforest-light.json",
    "ed/rose-pine.json": "rose-pine/vscode/main/themes/rose-pine-color-theme.json",
    "ed/rose-pine-moon.json": "rose-pine/vscode/main/themes/rose-pine-moon-color-theme.json",
    "ed/rose-pine-dawn.json": "rose-pine/vscode/main/themes/rose-pine-dawn-color-theme.json",
    "ed/flexoki-dark.json": "kepano/flexoki/main/vscode/Flexoki-Dark-color-theme.json",
    "ed/flexoki-light.json": "kepano/flexoki/main/vscode/Flexoki-Light-color-theme.json",
    "ed/selenized-dark.json": "jan-warchol/selenized/master/editors/visual-studio-code/themes/selenized-dark.json",
    "ed/selenized-light.json": "jan-warchol/selenized/master/editors/visual-studio-code/themes/selenized-light.json",
    "ed/ayu-dark.json": "ayu-theme/vscode-ayu/master/ayu-dark.json",
    "ed/ayu-light.json": "ayu-theme/vscode-ayu/master/ayu-light.json",
    "ed/ayu-mirage.json": "ayu-theme/vscode-ayu/master/ayu-mirage.json",
    # VS Code's own themes (dark_modern.json includes dark_plus.json, which includes dark_vs.json)
    **{f"vscode/{name}": f"{VSCODE}theme-defaults/themes/{name}" for name in (
        "2026-dark.json", "2026-light.json", "dark_modern.json", "light_modern.json",
        "dark_plus.json", "light_plus.json", "dark_vs.json", "light_vs.json", "hc_black.json",
        "hc_light.json")},
    "vscode/monokai-color-theme.json": VSCODE + "theme-monokai/themes/monokai-color-theme.json",
    "vscode/solarized-dark-color-theme.json":
        VSCODE + "theme-solarized-dark/themes/solarized-dark-color-theme.json",
    "vscode/solarized-light-color-theme.json":
        VSCODE + "theme-solarized-light/themes/solarized-light-color-theme.json",
    "vscode/abyss-color-theme.json": VSCODE + "theme-abyss/themes/abyss-color-theme.json",
    "vscode/quietlight-color-theme.json": VSCODE + "theme-quietlight/themes/quietlight-color-theme.json",
    "vscode/Red-color-theme.json": VSCODE + "theme-red/themes/Red-color-theme.json",
    "vscode/dimmed-monokai-color-theme.json":
        VSCODE + "theme-monokai-dimmed/themes/dimmed-monokai-color-theme.json",
    "vscode/tomorrow-night-blue-color-theme.json":
        VSCODE + "theme-tomorrow-night-blue/themes/tomorrow-night-blue-color-theme.json",
}


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    folder = Path(sys.argv[1])
    for name, url in FILES.items():
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(RAW + url, timeout=60) as response:
            target.write_bytes(response.read())
        print(f"{target.stat().st_size:8d}  {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
