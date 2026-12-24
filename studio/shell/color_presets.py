"""Built-in color presets from color schemes that may be used freely (all MIT), as the
Preferences > Colors list offers them after Light and Dark (shell/theme.py).

Each maps a scheme's own palette onto the app's roles: backgrounds, text and lines from its
UI or base colors, the status roles from its accent colors. Where a palette has no color
for a role, or one too faint to read on its background, two of its colors are blended
(the text kept at a contrast of 4.5:1 or more, notes and status colors 3:1 or more).
Sources, with their copyright notices in docs/THIRD_PARTY_NOTICES.md:

- Fluent Light / Dark: Microsoft Fluent UI, packages/tokens (web light / dark tokens)
- Nord, Nord Light: nordtheme/nord (Polar Night, Snow Storm, Frost, Aurora)
- Catppuccin Latte / Frappé / Macchiato / Mocha: catppuccin/palette (palette.json)
- One Dark Pro: Binaryify/OneDark-Pro (themes/OneDark-Pro.json)
- Everforest Dark / Light: sainnhe/everforest (medium contrast)
- Dracula: dracula/visual-studio-code (src/dracula.yml)
- Tokyo Night: tokyo-night/tokyo-night-vscode-theme
- Rosé Pine, Moon, Dawn: rose-pine/palette (palette.json)
- Solarized Light / Dark: altercation/solarized, laid out as VS Code's theme-solarized-*
  (a darker window, its own input, selection and hover colors)
- Gruvbox Dark / Light: gruvbox-community/gruvbox
- Kanagawa: rebelot/kanagawa.nvim (wave)
- Flexoki Light / Dark: kepano/flexoki
- Monokai: microsoft/vscode, extensions/theme-monokai
- Ayu Light / Mirage / Dark: ayu-theme/ayu-colors (themes/*.yaml; its see-through colors
  as they look over their background)
- Selenized Dark / Light: jan-warchol/selenized (the-values.md)
- Night Owl, Night Owl Light: sdras/night-owl-vscode-theme
- VS Code Dark Modern / Light Modern / 2026 Dark / 2026 Light / Dark+ / Light+ /
  High Contrast Dark / Light: microsoft/vscode (extensions/theme-defaults, and the default
  colors in src/vs/platform/theme/common/colors and src/vs/workbench/common/theme.ts)
- Abyss, Quiet Light, Red, Monokai Dimmed, Tomorrow Night Blue: microsoft/vscode
  (extensions/theme-*; VS Code copied them from Colorsublime-Themes, MIT, and wrote their
  workbench colors; Tomorrow is Chris Kempson's, MIT)

Not included: Monokai Pro (a paid product without a license to reuse it), Monokai
Free (GPL-3.0; Monokai here is VS Code's, MIT) and VS Code's Kimbie Dark (its author
publishes Kimbie under CC BY-SA 4.0).
"""

from __future__ import annotations

PRESETS: dict[str, dict[str, str]] = {
    "Fluent Light": {
        "window": "#fafafa", "text": "#242424", "muted": "#616161", "base": "#ffffff",
        "alternate_base": "#f5f5f5", "button": "#ffffff", "button_text": "#242424",
        "border": "#d1d1d1", "icon": "#424242", "selection": "#0078d4",
        "selection_text": "#ffffff", "accent": "#0078d4", "hover": "#ebebeb", "link": "#106ebe",
        "info": "#0078d4", "success": "#0e700e", "warning": "#bc4b09", "error": "#b10e1c",
        "changed": "#de590b", "waiting": "#7a7574", "canceled": "#8e562e", "skipped": "#7160e8",
    },
    "Fluent Dark": {
        "window": "#1f1f1f", "text": "#ffffff", "muted": "#adadad", "base": "#292929",
        "alternate_base": "#2e2e2e", "button": "#292929", "button_text": "#ffffff",
        "border": "#525252", "icon": "#d6d6d6", "selection": "#106ebe",
        "selection_text": "#ffffff", "accent": "#2899f5", "hover": "#3d3d3d", "link": "#2899f5",
        "info": "#2899f5", "success": "#54b054", "warning": "#faa06b", "error": "#dc626d",
        "changed": "#e9835e", "waiting": "#999999", "canceled": "#bb8f6f", "skipped": "#a79cf1",
    },
    "Nord": {
        "window": "#2e3440", "text": "#d8dee9", "muted": "#99a1b0", "base": "#3b4252",
        "alternate_base": "#3f4758", "button": "#434c5e", "button_text": "#eceff4",
        "border": "#4c566a", "icon": "#d8dee9", "selection": "#88c0d0",
        "selection_text": "#2e3440", "accent": "#88c0d0", "hover": "#434c5e", "link": "#88c0d0",
        "info": "#81a1c1", "success": "#a3be8c", "warning": "#d08770", "error": "#ca848c",
        "changed": "#ebcb8b", "waiting": "#848c9d", "canceled": "#a2766e", "skipped": "#b48ead",
    },
    "Nord Light": {
        "window": "#e5e9f0", "text": "#2e3440", "muted": "#5b6577", "base": "#eceff4",
        "alternate_base": "#e8ecf2", "button": "#eceff4", "button_text": "#2e3440",
        "border": "#d8dee9", "icon": "#3b4252", "selection": "#506a8c",
        "selection_text": "#eceff4", "accent": "#5e81ac", "hover": "#d8dee9", "link": "#5e81ac",
        "info": "#5e81ac", "success": "#7a8e71", "warning": "#b07666", "error": "#bf616a",
        "changed": "#9f6e62", "waiting": "#747c8c", "canceled": "#95716d", "skipped": "#a0809d",
    },
    "Catppuccin Latte": {
        "window": "#e6e9ef", "text": "#4c4f69", "muted": "#6c6f85", "base": "#eff1f5",
        "alternate_base": "#eaecf1", "button": "#ccd0da", "button_text": "#4c4f69",
        "border": "#acb0be", "icon": "#5c5f77", "selection": "#ccd0da",
        "selection_text": "#4c4f69", "accent": "#8839ef", "hover": "#dce0e8", "link": "#1e66f5",
        "info": "#1e66f5", "success": "#429434", "warning": "#d25f22", "error": "#d20f39",
        "changed": "#c95e27", "waiting": "#8c8fa1", "canceled": "#dd7878", "skipped": "#7287fd",
    },
    "Catppuccin Frappé": {
        "window": "#303446", "text": "#c6d0f5", "muted": "#a5adce", "base": "#292c3c",
        "alternate_base": "#35384a", "button": "#414559", "button_text": "#c6d0f5",
        "border": "#51576d", "icon": "#b5bfe2", "selection": "#51576d",
        "selection_text": "#c6d0f5", "accent": "#ca9ee6", "hover": "#414559", "link": "#8caaee",
        "info": "#85c1dc", "success": "#a6d189", "warning": "#ef9f76", "error": "#e78284",
        "changed": "#e5c890", "waiting": "#838ba7", "canceled": "#eebebe", "skipped": "#babbf1",
    },
    "Catppuccin Macchiato": {
        "window": "#24273a", "text": "#cad3f5", "muted": "#a5adcb", "base": "#1e2030",
        "alternate_base": "#2a2d40", "button": "#363a4f", "button_text": "#cad3f5",
        "border": "#494d64", "icon": "#b8c0e0", "selection": "#494d64",
        "selection_text": "#cad3f5", "accent": "#c6a0f6", "hover": "#363a4f", "link": "#8aadf4",
        "info": "#7dc4e4", "success": "#a6da95", "warning": "#f5a97f", "error": "#ed8796",
        "changed": "#eed49f", "waiting": "#8087a2", "canceled": "#f0c6c6", "skipped": "#b7bdf8",
    },
    "Catppuccin Mocha": {
        "window": "#1e1e2e", "text": "#cdd6f4", "muted": "#a6adc8", "base": "#181825",
        "alternate_base": "#242534", "button": "#313244", "button_text": "#cdd6f4",
        "border": "#45475a", "icon": "#bac2de", "selection": "#45475a",
        "selection_text": "#cdd6f4", "accent": "#cba6f7", "hover": "#313244", "link": "#89b4fa",
        "info": "#74c7ec", "success": "#a6e3a1", "warning": "#fab387", "error": "#f38ba8",
        "changed": "#f9e2af", "waiting": "#7f849c", "canceled": "#f2cdcd", "skipped": "#b4befe",
    },
    "One Dark Pro": {
        "window": "#21252b", "text": "#abb2bf", "muted": "#7f848e", "base": "#282c34",
        "alternate_base": "#2c313a", "button": "#404754", "button_text": "#d7dae0",
        "border": "#3e4452", "icon": "#abb2bf", "selection": "#3e4452",
        "selection_text": "#d7dae0", "accent": "#61afef", "hover": "#323842", "link": "#61afef",
        "info": "#61afef", "success": "#98c379", "warning": "#d19a66", "error": "#e06c75",
        "changed": "#e5c07b", "waiting": "#5c6370", "canceled": "#be5046", "skipped": "#c678dd",
    },
    "Everforest Dark": {
        "window": "#2d353b", "text": "#d3c6aa", "muted": "#9da9a0", "base": "#232a2e",
        "alternate_base": "#343f44", "button": "#3d484d", "button_text": "#d3c6aa",
        "border": "#475258", "icon": "#d3c6aa", "selection": "#475258",
        "selection_text": "#d3c6aa", "accent": "#a7c080", "hover": "#3d484d", "link": "#7fbbb3",
        "info": "#7fbbb3", "success": "#a7c080", "warning": "#e69875", "error": "#e67e80",
        "changed": "#dbbc7f", "waiting": "#859289", "canceled": "#a67c69", "skipped": "#d699b6",
    },
    "Everforest Light": {
        "window": "#f4f0d9", "text": "#5c6a72", "muted": "#7a897e", "base": "#fdf6e3",
        "alternate_base": "#efebd4", "button": "#fdf6e3", "button_text": "#5c6a72",
        "border": "#bdc3af", "icon": "#5c6a72", "selection": "#d0d2bf",
        "selection_text": "#424d53", "accent": "#8da101", "hover": "#efebd4", "link": "#3a94c5",
        "info": "#3a94c5", "success": "#7e9023", "warning": "#c7773d", "error": "#f85552",
        "changed": "#9e8539", "waiting": "#a6b0a0", "canceled": "#b07448", "skipped": "#df69ba",
    },
    "Dracula": {
        "window": "#21222c", "text": "#f8f8f2", "muted": "#8894b8", "base": "#282a36",
        "alternate_base": "#2d2f3c", "button": "#343746", "button_text": "#f8f8f2",
        "border": "#44475a", "icon": "#f8f8f2", "selection": "#44475a",
        "selection_text": "#f8f8f2", "accent": "#bd93f9", "hover": "#343746", "link": "#8be9fd",
        "info": "#8be9fd", "success": "#50fa7b", "warning": "#ffb86c", "error": "#ff5555",
        "changed": "#f1fa8c", "waiting": "#6272a4", "canceled": "#ff79c6", "skipped": "#bd93f9",
    },
    "Tokyo Night": {
        "window": "#16161e", "text": "#a9b1d6", "muted": "#787c99", "base": "#1a1b26",
        "alternate_base": "#1e202c", "button": "#3b3e52", "button_text": "#c0caf5",
        "border": "#2e3245", "icon": "#787c99", "selection": "#283457",
        "selection_text": "#c0caf5", "accent": "#7aa2f7", "hover": "#202330", "link": "#7aa2f7",
        "info": "#7dcfff", "success": "#9ece6a", "warning": "#ff9e64", "error": "#f7768e",
        "changed": "#e0af68", "waiting": "#545c7e", "canceled": "#b28070", "skipped": "#bb9af7",
    },
    "Rosé Pine": {
        "window": "#191724", "text": "#e0def4", "muted": "#908caa", "base": "#1f1d2e",
        "alternate_base": "#272537", "button": "#26233a", "button_text": "#e0def4",
        "border": "#403d52", "icon": "#908caa", "selection": "#524f67",
        "selection_text": "#e0def4", "accent": "#c4a7e7", "hover": "#403d52", "link": "#9ccfd8",
        "info": "#9ccfd8", "success": "#66a2b4", "warning": "#f6c177", "error": "#eb6f92",
        "changed": "#ebbcba", "waiting": "#6e6a86", "canceled": "#b99ba5", "skipped": "#c4a7e7",
    },
    "Rosé Pine Moon": {
        "window": "#232136", "text": "#e0def4", "muted": "#908caa", "base": "#2a273f",
        "alternate_base": "#302e46", "button": "#393552", "button_text": "#e0def4",
        "border": "#44415a", "icon": "#908caa", "selection": "#56526e",
        "selection_text": "#e0def4", "accent": "#c4a7e7", "hover": "#44415a", "link": "#9ccfd8",
        "info": "#9ccfd8", "success": "#6dafc4", "warning": "#f6c177", "error": "#eb6f92",
        "changed": "#ea9a97", "waiting": "#6e6a86", "canceled": "#b88790", "skipped": "#c4a7e7",
    },
    "Rosé Pine Dawn": {
        "window": "#fffaf3", "text": "#464261", "muted": "#797593", "base": "#faf4ed",
        "alternate_base": "#f4ede8", "button": "#f2e9e1", "button_text": "#464261",
        "border": "#dfdad9", "icon": "#797593", "selection": "#cecacd",
        "selection_text": "#464261", "accent": "#286983", "hover": "#dfdad9", "link": "#286983",
        "info": "#56949f", "success": "#286983", "warning": "#b17d44", "error": "#b4637a",
        "changed": "#b37277", "waiting": "#9893a5", "canceled": "#be898e", "skipped": "#907aa9",
    },
    "Solarized Light": {
        "window": "#eee8d5", "text": "#073642", "muted": "#657b83", "base": "#fdf6e3",
        "alternate_base": "#f6efdc", "button": "#fdf6e3", "button_text": "#073642",
        "border": "#c7c6b7", "icon": "#586e75", "selection": "#dfca88",
        "selection_text": "#073642", "accent": "#8b8853", "hover": "#f5eacb", "link": "#268bd2",
        "info": "#268bd2", "success": "#788f07", "warning": "#cb4b16", "error": "#dc322f",
        "changed": "#92780d", "waiting": "#93a1a1", "canceled": "#d33682", "skipped": "#6c71c4",
    },
    "Solarized Dark": {
        "window": "#00212b", "text": "#a1aca9", "muted": "#839496", "base": "#002b36",
        "alternate_base": "#00303d", "button": "#003847", "button_text": "#93a1a1",
        "border": "#234e59", "icon": "#93a1a1", "selection": "#005a6f",
        "selection_text": "#ffffff", "accent": "#2aa198", "hover": "#003c4a", "link": "#268bd2",
        "info": "#268bd2", "success": "#859900", "warning": "#d06333", "error": "#df4d48",
        "changed": "#b58900", "waiting": "#586e75", "canceled": "#d33682", "skipped": "#6c71c4",
    },
    "Gruvbox Dark": {
        "window": "#282828", "text": "#ebdbb2", "muted": "#a89984", "base": "#1d2021",
        "alternate_base": "#2a2a29", "button": "#3c3836", "button_text": "#ebdbb2",
        "border": "#504945", "icon": "#d5c4a1", "selection": "#504945",
        "selection_text": "#fbf1c7", "accent": "#fabd2f", "hover": "#3c3836", "link": "#83a598",
        "info": "#83a598", "success": "#b8bb26", "warning": "#fe8019", "error": "#fb4934",
        "changed": "#fabd2f", "waiting": "#928374", "canceled": "#ba7034", "skipped": "#d3869b",
    },
    "Gruvbox Light": {
        "window": "#f2e5bc", "text": "#3c3836", "muted": "#7c6f64", "base": "#fbf1c7",
        "alternate_base": "#f6eac0", "button": "#f9f5d7", "button_text": "#3c3836",
        "border": "#bdae93", "icon": "#504945", "selection": "#d5c4a1",
        "selection_text": "#282828", "accent": "#b57614", "hover": "#ebdbb2", "link": "#076678",
        "info": "#076678", "success": "#79740e", "warning": "#af3a03", "error": "#9d0006",
        "changed": "#b57614", "waiting": "#928374", "canceled": "#ac653d", "skipped": "#8f3f71",
    },
    "Kanagawa": {
        "window": "#1f1f28", "text": "#dcd7ba", "muted": "#8c8a7d", "base": "#16161d",
        "alternate_base": "#1a1a22", "button": "#2a2a37", "button_text": "#dcd7ba",
        "border": "#363646", "icon": "#c8c093", "selection": "#2d4f67",
        "selection_text": "#dcd7ba", "accent": "#7e9cd8", "hover": "#2a2a37", "link": "#7fb4ca",
        "info": "#7fb4ca", "success": "#98bb6c", "warning": "#ffa066", "error": "#e46876",
        "changed": "#e6c384", "waiting": "#63626b", "canceled": "#b27e69", "skipped": "#957fb8",
    },
    "Flexoki Light": {
        "window": "#f2f0e5", "text": "#100f0f", "muted": "#6f6e69", "base": "#fffcf0",
        "alternate_base": "#f7f5e9", "button": "#fffcf0", "button_text": "#100f0f",
        "border": "#cecdc3", "icon": "#403e3c", "selection": "#205ea6",
        "selection_text": "#fffcf0", "accent": "#205ea6", "hover": "#e6e4d9", "link": "#205ea6",
        "info": "#205ea6", "success": "#66800b", "warning": "#bc5215", "error": "#af3029",
        "changed": "#ad8301", "waiting": "#9f9d96", "canceled": "#a02f6f", "skipped": "#5e409d",
    },
    "Flexoki Dark": {
        "window": "#100f0f", "text": "#cecdc3", "muted": "#878580", "base": "#1c1b1a",
        "alternate_base": "#222120", "button": "#282726", "button_text": "#cecdc3",
        "border": "#403e3c", "icon": "#b7b5ac", "selection": "#205ea6",
        "selection_text": "#fffcf0", "accent": "#4385be", "hover": "#282726", "link": "#4385be",
        "info": "#4385be", "success": "#879a39", "warning": "#da702c", "error": "#d14d41",
        "changed": "#d0a215", "waiting": "#6f6e6a", "canceled": "#ce5d97", "skipped": "#8b7ec8",
    },
    "Monokai": {
        "window": "#1e1f1c", "text": "#f8f8f2", "muted": "#90908a", "base": "#272822",
        "alternate_base": "#2e2e28", "button": "#414339", "button_text": "#f8f8f2",
        "border": "#414339", "icon": "#ccccc7", "selection": "#75715e",
        "selection_text": "#f8f8f2", "accent": "#a6e22e", "hover": "#3e3d32", "link": "#66d9ef",
        "info": "#66d9ef", "success": "#a6e22e", "warning": "#fd971f", "error": "#f92672",
        "changed": "#e6db74", "waiting": "#75715e", "canceled": "#c0863b", "skipped": "#ae81ff",
    },
    "Ayu Light": {
        "window": "#f8f9fa", "text": "#5c6166", "muted": "#828e9f", "base": "#fcfcfc",
        "alternate_base": "#f6f7f8", "button": "#ffffff", "button_text": "#5d6267",
        "border": "#d5dadf", "icon": "#647388", "selection": "#d7e4f6",
        "selection_text": "#343a41", "accent": "#d48c28", "hover": "#ebeef0", "link": "#3390c0",
        "info": "#3390c0", "success": "#779624", "warning": "#c37844", "error": "#e65050",
        "changed": "#ab862e", "waiting": "#adaeb1", "canceled": "#ae847e", "skipped": "#a37acc",
    },
    "Ayu Mirage": {
        "window": "#1f2430", "text": "#cccac2", "muted": "#707a8c", "base": "#242936",
        "alternate_base": "#262c39", "button": "#282e3b", "button_text": "#cdcbc3",
        "border": "#313844", "icon": "#8b97aa", "selection": "#2b4668",
        "selection_text": "#fefaec", "accent": "#ffcc66", "hover": "#2d3445", "link": "#73d0ff",
        "info": "#73d0ff", "success": "#87d96c", "warning": "#ffa659", "error": "#ff6666",
        "changed": "#ffcd66", "waiting": "#6e7c8f", "canceled": "#f29e74", "skipped": "#dfbfff",
    },
    "Ayu Dark": {
        "window": "#0d1017", "text": "#bfbdb6", "muted": "#5a6378", "base": "#10141c",
        "alternate_base": "#131720", "button": "#141821", "button_text": "#c0beb7",
        "border": "#2e343f", "icon": "#7b87a2", "selection": "#193155",
        "selection_text": "#fcf8ec", "accent": "#e6b450", "hover": "#1e242e", "link": "#59c2ff",
        "info": "#59c2ff", "success": "#70bf56", "warning": "#ff8f40", "error": "#d95757",
        "changed": "#ffb454", "waiting": "#5a6673", "canceled": "#f29668", "skipped": "#d2a6ff",
    },
    "Selenized Dark": {
        "window": "#103c48", "text": "#adbcbc", "muted": "#84989c", "base": "#184956",
        "alternate_base": "#1d4e5b", "button": "#184956", "button_text": "#cad8d9",
        "border": "#2d5b69", "icon": "#adbcbc", "selection": "#2d5b69",
        "selection_text": "#cad8d9", "accent": "#4695f7", "hover": "#1e4e5c", "link": "#4695f7",
        "info": "#4695f7", "success": "#75b938", "warning": "#ed8649", "error": "#fa5750",
        "changed": "#dbb32d", "waiting": "#72898f", "canceled": "#f275be", "skipped": "#af88eb",
    },
    "Selenized Light": {
        "window": "#ece3cc", "text": "#53676d", "muted": "#728081", "base": "#fbf3db",
        "alternate_base": "#f5edd5", "button": "#fbf3db", "button_text": "#3a4d53",
        "border": "#d5cdb6", "icon": "#53676d", "selection": "#d5cdb6",
        "selection_text": "#3a4d53", "accent": "#0072d4", "hover": "#ece3cc", "link": "#0072d4",
        "info": "#0072d4", "success": "#489100", "warning": "#c25d1e", "error": "#d2212d",
        "changed": "#967d11", "waiting": "#909995", "canceled": "#ca4898", "skipped": "#8762c6",
    },
    "Night Owl": {
        "window": "#011627", "text": "#d6deeb", "muted": "#5f7e97", "base": "#0b253a",
        "alternate_base": "#0d273d", "button": "#0e293f", "button_text": "#ffffff",
        "border": "#122d42", "icon": "#d6deeb", "selection": "#234d70",
        "selection_text": "#ffffff", "accent": "#7e57c2", "hover": "#122d42", "link": "#82aaff",
        "info": "#82aaff", "success": "#22da6e", "warning": "#f78c6c", "error": "#ef5350",
        "changed": "#ecc48d", "waiting": "#5f7e97", "canceled": "#f78c6c", "skipped": "#c792ea",
    },
    "Night Owl Light": {
        "window": "#f0f0f0", "text": "#403f53", "muted": "#687382", "base": "#fbfbfb",
        "alternate_base": "#f6f6f6", "button": "#fbfbfb", "button_text": "#403f53",
        "border": "#d9d9d9", "icon": "#403f53", "selection": "#d3e8f8",
        "selection_text": "#403f53", "accent": "#2aa298", "hover": "#e0e7ea", "link": "#4876d6",
        "info": "#4876d6", "success": "#08916a", "warning": "#c96765", "error": "#e64d49",
        "changed": "#957a26", "waiting": "#90a7b2", "canceled": "#aa0982", "skipped": "#994cc3",
    },
    "VS Code Dark Modern": {
        "window": "#181818", "text": "#cccccc", "muted": "#9d9d9d", "base": "#1f1f1f",
        "alternate_base": "#232525", "button": "#313131", "button_text": "#cccccc",
        "border": "#3c3c3c", "icon": "#cccccc", "selection": "#04395e",
        "selection_text": "#ffffff", "accent": "#0078d4", "hover": "#2a2d2e", "link": "#4daafc",
        "info": "#59a4f9", "success": "#89d185", "warning": "#d18616", "error": "#f85149",
        "changed": "#cca700", "waiting": "#6e6e6e", "canceled": "#a47b3e", "skipped": "#b180d7",
    },
    "VS Code Light Modern": {
        "window": "#f8f8f8", "text": "#3b3b3b", "muted": "#717171", "base": "#ffffff",
        "alternate_base": "#f8f8f8", "button": "#ffffff", "button_text": "#3b3b3b",
        "border": "#cecece", "icon": "#3b3b3b", "selection": "#e8e8e8",
        "selection_text": "#000000", "accent": "#005fb8", "hover": "#f2f2f2", "link": "#005fb8",
        "info": "#0063d3", "success": "#388a34", "warning": "#bf8803", "error": "#f85149",
        "changed": "#bb8009", "waiting": "#a0a0a0", "canceled": "#bd904d", "skipped": "#652d90",
    },
    "VS Code 2026 Dark": {
        "window": "#191a1b", "text": "#bfbfbf", "muted": "#8c8c8c", "base": "#121314",
        "alternate_base": "#161718", "button": "#242526", "button_text": "#bfbfbf",
        "border": "#333536", "icon": "#8c8c8c", "selection": "#323233",
        "selection_text": "#ededed", "accent": "#3994bc", "hover": "#252626", "link": "#48a0c7",
        "info": "#57a3f8", "success": "#73c991", "warning": "#cd861a", "error": "#f48771",
        "changed": "#e5ba7d", "waiting": "#555555", "canceled": "#977035", "skipped": "#ad80d7",
    },
    "VS Code 2026 Light": {
        "window": "#fafafd", "text": "#202020", "muted": "#606060", "base": "#ffffff",
        "alternate_base": "#fcfcfe", "button": "#ffffff", "button_text": "#202020",
        "border": "#d8d8d8", "icon": "#606060", "selection": "#dadada",
        "selection_text": "#202020", "accent": "#0069cc", "hover": "#ebebeb", "link": "#0069cc",
        "info": "#1a5cff", "success": "#388a34", "warning": "#bf7c17", "error": "#ad0707",
        "changed": "#667309", "waiting": "#bbbbbb", "canceled": "#c89b58", "skipped": "#652d90",
    },
    "VS Code Dark+": {
        "window": "#252526", "text": "#cccccc", "muted": "#9a9a9a", "base": "#1e1e1e",
        "alternate_base": "#222222", "button": "#3c3c3c", "button_text": "#cccccc",
        "border": "#454546", "icon": "#c5c5c5", "selection": "#04395e",
        "selection_text": "#ffffff", "accent": "#007acc", "hover": "#2a2d2e", "link": "#3794ff",
        "info": "#59a4f9", "success": "#89d185", "warning": "#d18616", "error": "#f48771",
        "changed": "#cca700", "waiting": "#646464", "canceled": "#a47b3e", "skipped": "#b180d7",
    },
    "VS Code Light+": {
        "window": "#f3f3f3", "text": "#616161", "muted": "#717171", "base": "#ffffff",
        "alternate_base": "#f9f9f9", "button": "#ffffff", "button_text": "#333333",
        "border": "#cbcbcb", "icon": "#424242", "selection": "#0060c0",
        "selection_text": "#ffffff", "accent": "#007acc", "hover": "#e8e8e8", "link": "#006ab1",
        "info": "#0063d3", "success": "#388a34", "warning": "#c17e19", "error": "#a1260d",
        "changed": "#b18008", "waiting": "#a0a0a0", "canceled": "#bd904d", "skipped": "#652d90",
    },
    "VS Code High Contrast Dark": {
        "window": "#000000", "text": "#ffffff", "muted": "#b2b2b2", "base": "#000000",
        "alternate_base": "#0c141f", "button": "#000000", "button_text": "#ffffff",
        "border": "#6fc3df", "icon": "#ffffff", "selection": "#f38518",
        "selection_text": "#000000", "accent": "#f38518", "hover": "#1a1a1a", "link": "#21a6ff",
        "info": "#59a4f9", "success": "#89d185", "warning": "#ab5a00", "error": "#f48771",
        "changed": "#ffd370", "waiting": "#808080", "canceled": "#9a6933", "skipped": "#b180d7",
    },
    "VS Code High Contrast Light": {
        "window": "#ffffff", "text": "#292929", "muted": "#696969", "base": "#ffffff",
        "alternate_base": "#f5f8fa", "button": "#ffffff", "button_text": "#292929",
        "border": "#0f4a85", "icon": "#292929", "selection": "#0f4a85",
        "selection_text": "#ffffff", "accent": "#006bbd", "hover": "#e7edf3", "link": "#0f4a85",
        "info": "#0063d3", "success": "#374e06", "warning": "#895503", "error": "#b5200d",
        "changed": "#006bbd", "waiting": "#8a8a8a", "canceled": "#896a39", "skipped": "#652d90",
    },
    "Abyss": {
        "window": "#060621", "text": "#cccccc", "muted": "#6688cc", "base": "#000c18",
        "alternate_base": "#0a1424", "button": "#181f2f", "button_text": "#ffffff",
        "border": "#2b2b4a", "icon": "#c5c5c5", "selection": "#08286b",
        "selection_text": "#ffffff", "accent": "#0063a5", "hover": "#061940", "link": "#80baff",
        "info": "#bbdaff", "success": "#22aa44", "warning": "#ddbb88", "error": "#ff7882",
        "changed": "#ffeebb", "waiting": "#406385", "canceled": "#969387", "skipped": "#9966b8",
    },
    "Quiet Light": {
        "window": "#f2f2f2", "text": "#333333", "muted": "#6d705b", "base": "#f5f5f5",
        "alternate_base": "#efefef", "button": "#f5f5f5", "button_text": "#333333",
        "border": "#c4b7d7", "icon": "#54494b", "selection": "#c4d9b1",
        "selection_text": "#333333", "accent": "#705697", "hover": "#e0e0e0", "link": "#4b69c6",
        "info": "#4b69c6", "success": "#448c27", "warning": "#9c5d27", "error": "#aa3731",
        "changed": "#c73d20", "waiting": "#aaaaaa", "canceled": "#a27c5b", "skipped": "#7a3e9d",
    },
    "Red": {
        "window": "#330000", "text": "#f8f8f8", "muted": "#cd8d8d", "base": "#390000",
        "alternate_base": "#410000", "button": "#580000", "button_text": "#f8f8f8",
        "border": "#700000", "icon": "#e7c0c0", "selection": "#880000",
        "selection_text": "#ffffff", "accent": "#cc3333", "hover": "#580000", "link": "#ffe862",
        "info": "#ec9799", "success": "#9df39f", "warning": "#fb9a4b", "error": "#ff6262",
        "changed": "#fec758", "waiting": "#994646", "canceled": "#cf7449", "skipped": "#eb939a",
    },
    "Monokai Dimmed": {
        "window": "#272727", "text": "#c5c8c6", "muted": "#9a9b99", "base": "#1e1e1e",
        "alternate_base": "#252525", "button": "#404040", "button_text": "#c5c8c6",
        "border": "#4e4e4e", "icon": "#c5c8c6", "selection": "#707070",
        "selection_text": "#ffffff", "accent": "#e58520", "hover": "#444444", "link": "#6089b4",
        "info": "#6089b4", "success": "#9aa83a", "warning": "#d08442", "error": "#c7444a",
        "changed": "#d0b344", "waiting": "#676867", "canceled": "#a17753", "skipped": "#9872a2",
    },
    "Tomorrow Night Blue": {
        "window": "#001c40", "text": "#ffffff", "muted": "#7285b7", "base": "#002451",
        "alternate_base": "#002a5d", "button": "#001733", "button_text": "#ffffff",
        "border": "#003f8e", "icon": "#bbdaff", "selection": "#003f8e",
        "selection_text": "#ffffff", "accent": "#bbdaff", "hover": "#304d72", "link": "#bbdaff",
        "info": "#99ffff", "success": "#d1f1a9", "warning": "#ffc58f", "error": "#ff9da4",
        "changed": "#ffeead", "waiting": "#7285b7", "canceled": "#c0a8a1", "skipped": "#ebbbff",
    },
}
