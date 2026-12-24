"""Make the built-in color presets (studio/shell/color_presets.py) from the schemes' palettes.

Usage: python tools/color_schemes/presets.py <sources> [--write]
  <sources>: the folder fetch.py filled. Prints the colors below the contrast wanted
  (CHECKS); --write puts the presets into studio/shell/color_presets.py (its PRESETS dict;
  the docstring above it is kept: add a new scheme's source there and in
  docs/THIRD_PARTY_NOTICES.md by hand).

Only colors from each scheme's own palette are used; ``mix(a, b, t)`` (a blend of two
palette colors) makes the few in-between greys a palette lacks, and ``_fix`` moves the few
colors too faint on their background toward the text (or background) color. Most values are
written here from the schemes' palette files (named at each); Catppuccin and Rosé Pine are
read from their palette.json. A scheme is added by a ``P[name] = dict(...)`` with every
role, and its name in ORDER.
"""
import json
import sys
from pathlib import Path

SRC = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
ROOT = Path(__file__).resolve().parents[2]


def hx(c):
    return c.lower()


def rgb(c):
    c = c.lstrip("#")
    return [int(c[i:i + 2], 16) for i in (0, 2, 4)]


def mix(a, b, t):
    """a blended toward b by t (0 = a)."""
    x, y = rgb(a), rgb(b)
    return "#" + "".join(f"{round(p + (q - p) * t):02x}" for p, q in zip(x, y))


def lum(c):
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(v) for v in rgb(c))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = sorted((lum(a), lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


P = {}

# -- Fluent 2 (Microsoft Fluent UI web tokens, packages/tokens) -----------------------------
P["Fluent Light"] = dict(
    window="#fafafa", text="#242424", muted="#616161", base="#ffffff", alternate_base="#f5f5f5",
    button="#ffffff", button_text="#242424", border="#d1d1d1", icon="#424242",
    selection="#0078d4", selection_text="#ffffff", accent="#0078d4", hover="#ebebeb", link="#106ebe",
    info="#0078d4", success="#0e700e", warning="#bc4b09", error="#b10e1c", changed="#de590b",
    waiting="#7a7574", canceled="#8e562e", skipped="#7160e8")
P["Fluent Dark"] = dict(
    window="#1f1f1f", text="#ffffff", muted="#adadad", base="#292929", alternate_base="#2e2e2e",
    button="#292929", button_text="#ffffff", border="#525252", icon="#d6d6d6",
    selection="#106ebe", selection_text="#ffffff", accent="#2899f5", hover="#3d3d3d", link="#2899f5",
    info="#2899f5", success="#54b054", warning="#faa06b", error="#dc626d", changed="#e9835e",
    waiting="#999999", canceled="#bb8f6f", skipped="#a79cf1")

# -- Nord ------------------------------------------------------------------------------------
n = ["#2e3440", "#3b4252", "#434c5e", "#4c566a", "#d8dee9", "#e5e9f0", "#eceff4", "#8fbcbb",
     "#88c0d0", "#81a1c1", "#5e81ac", "#bf616a", "#d08770", "#ebcb8b", "#a3be8c", "#b48ead"]
P["Nord"] = dict(
    window=n[0], text=n[4], muted=mix(n[4], n[3], 0.45), base=n[1], alternate_base=mix(n[1], n[2], 0.5),
    button=n[2], button_text=n[6], border=n[3], icon=n[4],
    selection=n[10], selection_text=n[6], accent=n[8], hover=n[2], link=n[8],
    info=n[9], success=n[14], warning=n[12], error=n[11], changed=n[13],
    waiting=mix(n[4], n[3], 0.6), canceled=mix(n[12], n[3], 0.35), skipped=n[15])
P["Nord Light"] = dict(
    window=n[5], text=n[0], muted=mix(n[3], n[5], 0.1), base=n[6], alternate_base=mix(n[6], n[5], 0.5),
    button=n[6], button_text=n[0], border=n[4], icon=n[1],
    selection=n[10], selection_text=n[6], accent=n[10], hover=n[4], link=n[10],
    info=n[10], success=mix(n[14], n[0], 0.35), warning=mix(n[12], n[0], 0.2), error=n[11],
    changed=n[12], waiting=mix(n[3], n[6], 0.25), canceled=mix(n[12], n[3], 0.45), skipped=n[15])

# -- Catppuccin (palette.json) ----------------------------------------------------------------
cat = json.load(open(SRC / "catppuccin.json", encoding="utf-8"))
for flavor, title in (("latte", "Catppuccin Latte"), ("frappe", "Catppuccin Frappé"),
                      ("macchiato", "Catppuccin Macchiato"), ("mocha", "Catppuccin Mocha")):
    c = {k: v["hex"] for k, v in cat[flavor]["colors"].items()}
    dark = flavor != "latte"
    P[title] = dict(
        window=c["base"] if dark else c["mantle"], text=c["text"], muted=c["subtext0"],
        base=c["mantle"] if dark else c["base"], alternate_base=c["surface0"] if not dark else mix(c["mantle"], c["surface0"], 0.5),
        button=c["surface0"], button_text=c["text"], border=c["surface1"] if dark else c["surface2"],
        icon=c["subtext1"],
        selection=c["surface1"] if dark else c["surface1"], selection_text=c["text"],
        accent=c["mauve"], hover=c["surface0"] if dark else c["crust"], link=c["blue"],
        info=c["sapphire"], success=c["green"], warning=c["peach"], error=c["red"],
        changed=c["yellow"] if dark else c["peach"], waiting=c["overlay1"], canceled=c["flamingo"],
        skipped=c["lavender"])
    if not dark:
        P[title]["alternate_base"] = mix(c["base"], c["mantle"], 0.6)
        P[title]["hover"] = c["surface0"]
        P[title]["selection"] = c["surface1"]

# -- One Dark Pro (themes/OneDark-Pro.json) ----------------------------------------------------
P["One Dark Pro"] = dict(
    window="#21252b", text="#abb2bf", muted="#7f848e", base="#282c34", alternate_base="#2c313a",
    button="#404754", button_text="#d7dae0", border="#3e4452", icon="#abb2bf",
    selection="#3e4452", selection_text="#d7dae0", accent="#61afef", hover="#2c313a", link="#61afef",
    info="#61afef", success="#98c379", warning="#d19a66", error="#e06c75", changed="#e5c07b",
    waiting="#5c6370", canceled="#be5046", skipped="#c678dd")

# -- Everforest (autoload/everforest.vim, medium contrast) -------------------------------------
P["Everforest Dark"] = dict(
    window="#2d353b", text="#d3c6aa", muted="#9da9a0", base="#232a2e", alternate_base="#343f44",
    button="#3d484d", button_text="#d3c6aa", border="#475258", icon="#d3c6aa",
    selection="#475258", selection_text="#d3c6aa", accent="#a7c080", hover="#3d484d", link="#7fbbb3",
    info="#7fbbb3", success="#a7c080", warning="#e69875", error="#e67e80", changed="#dbbc7f",
    waiting="#859289", canceled="#e69875", skipped="#d699b6")
P["Everforest Dark"]["canceled"] = mix("#e69875", "#475258", 0.4)
P["Everforest Light"] = dict(
    window="#f4f0d9", text="#5c6a72", muted="#829181", base="#fdf6e3", alternate_base="#efebd4",
    button="#fdf6e3", button_text="#5c6a72", border="#bdc3af", icon="#5c6a72",
    selection="#e6e2cc", selection_text="#5c6a72", accent="#8da101", hover="#efebd4", link="#3a94c5",
    info="#3a94c5", success="#8da101", warning="#f57d26", error="#f85552", changed="#dfa000",
    waiting="#a6b0a0", canceled=mix("#f57d26", "#bdc3af", 0.4), skipped="#df69ba")

# -- Dracula (dracula.yml) ---------------------------------------------------------------------
P["Dracula"] = dict(
    window="#21222c", text="#f8f8f2", muted="#6272a4", base="#282a36", alternate_base="#2d2f3c",
    button="#343746", button_text="#f8f8f2", border="#44475a", icon="#f8f8f2",
    selection="#44475a", selection_text="#f8f8f2", accent="#bd93f9", hover="#343746", link="#8be9fd",
    info="#8be9fd", success="#50fa7b", warning="#ffb86c", error="#ff5555", changed="#f1fa8c",
    waiting="#6272a4", canceled="#ff79c6", skipped="#bd93f9")
P["Dracula"]["alternate_base"] = mix("#282a36", "#343746", 0.4)
P["Dracula"]["muted"] = mix("#6272a4", "#f8f8f2", 0.25)

# -- Tokyo Night (tokyo-night-color-theme.json) ------------------------------------------------
P["Tokyo Night"] = dict(
    window="#16161e", text="#a9b1d6", muted="#787c99", base="#1a1b26", alternate_base="#1e202e",
    button="#3b3e52", button_text="#c0caf5", border="#292e42", icon="#787c99",
    selection="#283457", selection_text="#c0caf5", accent="#7aa2f7", hover="#202330", link="#7aa2f7",
    info="#7dcfff", success="#9ece6a", warning="#ff9e64", error="#f7768e", changed="#e0af68",
    waiting="#545c7e", canceled=mix("#ff9e64", "#545c7e", 0.45), skipped="#bb9af7")
P["Tokyo Night"]["alternate_base"] = mix("#1a1b26", "#202330", 0.6)
P["Tokyo Night"]["border"] = mix("#1a1b26", "#545c7e", 0.35)

# -- Rosé Pine (palette.json) ------------------------------------------------------------------
rp = json.load(open(SRC / "rosepine.json", encoding="utf-8"))
for variant, title in (("main", "Rosé Pine"), ("moon", "Rosé Pine Moon"), ("dawn", "Rosé Pine Dawn")):
    r = {x["role"]: "#" + x["hex"] for x in rp[variant]}
    dark = variant != "dawn"
    hl = {"main": ("#21202e", "#403d52", "#524f67"), "moon": ("#2a283e", "#44415a", "#56526e"),
          "dawn": ("#f4ede8", "#dfdad9", "#cecacd")}[variant]   # highlight low / med / high
    P[title] = dict(
        window=r["base"] if dark else r["surface"], text=r["text"], muted=r["subtle"],
        base=r["surface"] if dark else r["base"], alternate_base=hl[0] if dark else r["overlay"],
        button=r["overlay"], button_text=r["text"], border=hl[1], icon=r["subtle"],
        selection=hl[2] if dark else hl[1], selection_text=r["text"], accent=r["iris"] if dark else r["pine"],
        hover=hl[1] if dark else r["overlay"], link=r["foam"] if dark else r["pine"],
        info=r["foam"], success=r["pine"] if not dark else r["foam"], warning=r["gold"], error=r["love"],
        changed=r["rose"], waiting=r["muted"], canceled=mix(r["rose"], r["muted"], 0.4), skipped=r["iris"])
    if dark:
        P[title]["success"] = mix(r["pine"], r["foam"], 0.5)
        P[title]["hover"] = hl[0] if variant == "main" else hl[0]
        P[title]["alternate_base"] = mix(r["surface"], hl[1], 0.25)
    else:
        P[title]["hover"] = hl[0]
        P[title]["alternate_base"] = hl[0]

# -- Solarized (README) ------------------------------------------------------------------------
s = dict(base03="#002b36", base02="#073642", base01="#586e75", base00="#657b83", base0="#839496",
         base1="#93a1a1", base2="#eee8d5", base3="#fdf6e3", yellow="#b58900", orange="#cb4b16",
         red="#dc322f", magenta="#d33682", violet="#6c71c4", blue="#268bd2", cyan="#2aa198", green="#859900")
P["Solarized Light"] = dict(
    window=s["base2"], text=s["base01"], muted=s["base00"], base=s["base3"], alternate_base=mix(s["base3"], s["base2"], 0.5),
    button=s["base3"], button_text=s["base01"], border=s["base1"], icon=s["base01"],
    selection=s["blue"], selection_text=s["base3"], accent=s["blue"], hover=s["base2"], link=s["blue"],
    info=s["blue"], success=s["green"], warning=s["orange"], error=s["red"], changed=s["yellow"],
    waiting=s["base1"], canceled=s["magenta"], skipped=s["violet"])
P["Solarized Dark"] = dict(
    window=s["base03"], text=s["base1"], muted=s["base0"], base=s["base02"], alternate_base=mix(s["base02"], s["base03"], 0.5),
    button=s["base02"], button_text=s["base1"], border=s["base01"], icon=s["base1"],
    selection=s["blue"], selection_text=s["base3"], accent=s["blue"], hover=mix(s["base02"], s["base01"], 0.35), link=s["blue"],
    info=s["blue"], success=s["green"], warning=s["orange"], error=s["red"], changed=s["yellow"],
    waiting=s["base01"], canceled=s["magenta"], skipped=s["violet"])
P["Solarized Light"]["selection"] = mix(s["blue"], s["base02"], 0.25)
P["Solarized Dark"]["selection"] = mix(s["blue"], s["base02"], 0.25)

# -- Gruvbox (colors/gruvbox.vim) --------------------------------------------------------------
P["Gruvbox Dark"] = dict(
    window="#282828", text="#ebdbb2", muted="#a89984", base="#1d2021", alternate_base="#32302f",
    button="#3c3836", button_text="#ebdbb2", border="#504945", icon="#d5c4a1",
    selection="#504945", selection_text="#fbf1c7", accent="#fabd2f", hover="#3c3836", link="#83a598",
    info="#83a598", success="#b8bb26", warning="#fe8019", error="#fb4934", changed="#fabd2f",
    waiting="#928374", canceled="#d3869b", skipped="#d3869b")
P["Gruvbox Dark"]["canceled"] = mix("#fe8019", "#665c54", 0.45)
P["Gruvbox Dark"]["alternate_base"] = mix("#1d2021", "#32302f", 0.6)
P["Gruvbox Light"] = dict(
    window="#ebdbb2", text="#3c3836", muted="#7c6f64", base="#fbf1c7", alternate_base="#f2e5bc",
    button="#f9f5d7", button_text="#3c3836", border="#bdae93", icon="#504945",
    selection="#d5c4a1", selection_text="#282828", accent="#b57614", hover="#ebdbb2", link="#076678",
    info="#076678", success="#79740e", warning="#af3a03", error="#9d0006", changed="#b57614",
    waiting="#928374", canceled=mix("#af3a03", "#a89984", 0.45), skipped="#8f3f71")
P["Gruvbox Light"]["window"] = "#f2e5bc"
P["Gruvbox Light"]["alternate_base"] = mix("#fbf1c7", "#f2e5bc", 0.6)

# -- Kanagawa (lua/kanagawa/colors.lua, wave) --------------------------------------------------
P["Kanagawa"] = dict(
    window="#1f1f28", text="#dcd7ba", muted="#727169", base="#16161d", alternate_base="#1a1a22",
    button="#2a2a37", button_text="#dcd7ba", border="#363646", icon="#c8c093",
    selection="#2d4f67", selection_text="#dcd7ba", accent="#7e9cd8", hover="#2a2a37", link="#7fb4ca",
    info="#7fb4ca", success="#98bb6c", warning="#ffa066", error="#e46876", changed="#e6c384",
    waiting="#54546d", canceled="#d27e99", skipped="#957fb8")
P["Kanagawa"]["muted"] = mix("#727169", "#dcd7ba", 0.25)
P["Kanagawa"]["waiting"] = mix("#54546d", "#727169", 0.5)
P["Kanagawa"]["canceled"] = mix("#ffa066", "#54546d", 0.45)

# -- Flexoki (README) --------------------------------------------------------------------------
P["Flexoki Light"] = dict(
    window="#f2f0e5", text="#100f0f", muted="#6f6e69", base="#fffcf0", alternate_base="#f7f5ea",
    button="#fffcf0", button_text="#100f0f", border="#cecdc3", icon="#403e3c",
    selection="#205ea6", selection_text="#fffcf0", accent="#205ea6", hover="#e6e4d9", link="#205ea6",
    info="#205ea6", success="#66800b", warning="#bc5215", error="#af3029", changed="#ad8301",
    waiting="#9f9d96", canceled="#a02f6f", skipped="#5e409d")
P["Flexoki Light"]["alternate_base"] = mix("#fffcf0", "#f2f0e5", 0.6)
P["Flexoki Dark"] = dict(
    window="#100f0f", text="#cecdc3", muted="#878580", base="#1c1b1a", alternate_base="#232221",
    button="#282726", button_text="#cecdc3", border="#403e3c", icon="#b7b5ac",
    selection="#4385be", selection_text="#100f0f", accent="#4385be", hover="#282726", link="#4385be",
    info="#4385be", success="#879a39", warning="#da702c", error="#d14d41", changed="#d0a215",
    waiting="#575653", canceled="#ce5d97", skipped="#8b7ec8")
P["Flexoki Dark"]["alternate_base"] = mix("#1c1b1a", "#282726", 0.5)
P["Flexoki Dark"]["selection"] = "#205ea6"
P["Flexoki Dark"]["selection_text"] = "#fffcf0"
P["Flexoki Dark"]["waiting"] = mix("#575653", "#878580", 0.5)

# -- Monokai (microsoft/vscode extensions/theme-monokai, MIT) --------------------------------
P["Monokai"] = dict(
    window="#1e1f1c", text="#f8f8f2", muted="#90908a", base="#272822", alternate_base="#2c2d27",
    button="#414339", button_text="#f8f8f2", border="#414339", icon="#ccccc7",
    selection="#75715e", selection_text="#f8f8f2", accent="#a6e22e", hover="#3e3d32", link="#66d9ef",
    info="#66d9ef", success="#a6e22e", warning="#fd971f", error="#f92672", changed="#e6db74",
    waiting="#75715e", canceled=mix("#fd971f", "#75715e", 0.45), skipped="#ae81ff")
P["Monokai"]["alternate_base"] = mix("#272822", "#34352f", 0.5)

# -- Ayu (ayu-theme/ayu-colors, themes/*.yaml; "X A0.n" = X at that opacity over its background) --
def over(color, alpha, background):
    return mix(background, color, alpha)


P["Ayu Light"] = dict(
    window="#f8f9fa", text=over("#020a12", 0.64, "#fcfcfc"), muted=over("#021a3c", 0.48, "#f8f9fa"),
    base="#fcfcfc", alternate_base=mix("#fcfcfc", "#ebeef0", 0.35), button="#ffffff",
    button_text=over("#020a12", 0.64, "#ffffff"), border=over("#6b7d8f", 0.25, "#f8f9fa"),
    icon=over("#021a3c", 0.6, "#f8f9fa"),
    selection=over("#035bd6", 0.15, "#fcfcfc"), selection_text=over("#020a12", 0.8, "#fcfcfc"),
    accent="#f29718", hover="#ebeef0", link="#22a4e6",
    info="#22a4e6", success="#86b300", warning="#fa8532", error="#e65050", changed="#eba400",
    waiting="#adaeb1", canceled="#f2a191", skipped="#a37acc")
P["Ayu Mirage"] = dict(
    window="#1f2430", text=over("#fefaec", 0.77, "#242936"), muted=over("#d3e3fc", 0.45, "#1f2430"),
    base="#242936", alternate_base=mix("#242936", "#282e3b", 0.6), button="#282e3b",
    button_text=over("#fefaec", 0.77, "#282e3b"), border=mix("#171b24", "#6e7c8f", 0.3),
    icon=over("#d3e3fc", 0.6, "#1f2430"),
    selection=over("#409fff", 0.25, "#242936"), selection_text="#fefaec",
    accent="#ffcc66", hover=over("#637599", 0.15, "#242936"), link="#73d0ff",
    info="#73d0ff", success="#87d96c", warning="#ffa659", error="#ff6666", changed="#ffcd66",
    waiting="#6e7c8f", canceled="#f29e74", skipped="#dfbfff")
P["Ayu Dark"] = dict(
    window="#0d1017", text=over("#fcf8ec", 0.74, "#10141c"), muted=over("#c4d6fe", 0.42, "#0d1017"),
    base="#10141c", alternate_base=mix("#10141c", "#141821", 0.7), button="#141821",
    button_text=over("#fcf8ec", 0.74, "#141821"), border=mix("#1b1f29", "#5a6673", 0.3),
    icon=over("#c4d6fe", 0.6, "#0d1017"),
    selection=over("#3388ff", 0.25, "#10141c"), selection_text="#fcf8ec",
    accent="#e6b450", hover=over("#475266", 0.25, "#10141c"), link="#59c2ff",
    info="#59c2ff", success="#70bf56", warning="#ff8f40", error="#d95757", changed="#ffb454",
    waiting="#5a6673", canceled="#f29668", skipped="#d2a6ff")

# -- Selenized (jan-warchol/selenized, the-values.md; sRGB column) -----------------------------
P["Selenized Dark"] = dict(
    window="#103c48", text="#adbcbc", muted="#72898f", base="#184956", alternate_base=mix("#184956", "#2d5b69", 0.25),
    button="#184956", button_text="#cad8d9", border="#2d5b69", icon="#adbcbc",
    selection="#2d5b69", selection_text="#cad8d9", accent="#4695f7", hover=mix("#184956", "#2d5b69", 0.5),
    link="#4695f7", info="#4695f7", success="#75b938", warning="#ed8649", error="#fa5750",
    changed="#dbb32d", waiting="#72898f", canceled="#f275be", skipped="#af88eb")
P["Selenized Light"] = dict(
    window="#ece3cc", text="#53676d", muted="#909995", base="#fbf3db", alternate_base=mix("#fbf3db", "#ece3cc", 0.4),
    button="#fbf3db", button_text="#3a4d53", border="#d5cdb6", icon="#53676d",
    selection="#d5cdb6", selection_text="#3a4d53", accent="#0072d4", hover="#ece3cc",
    link="#0072d4", info="#0072d4", success="#489100", warning="#c25d1e", error="#d2212d",
    changed="#ad8900", waiting="#909995", canceled="#ca4898", skipped="#8762c6")

# -- Night Owl (sdras/night-owl-vscode-theme, themes/) -----------------------------------------
P["Night Owl"] = dict(
    window="#011627", text="#d6deeb", muted="#5f7e97", base="#0b253a", alternate_base=mix("#0b253a", "#0e293f", 0.6),
    button="#0e293f", button_text="#ffffff", border="#122d42", icon="#d6deeb",
    selection="#234d70", selection_text="#ffffff", accent="#7e57c2", hover="#0e293f", link="#82aaff",
    info="#82aaff", success="#22da6e", warning="#f78c6c", error="#ef5350", changed="#ecc48d",
    waiting="#5f7e97", canceled="#f78c6c", skipped="#c792ea")
P["Night Owl Light"] = dict(
    window="#f0f0f0", text="#403f53", muted=mix("#403f53", "#90a7b2", 0.5), base="#fbfbfb",
    alternate_base=mix("#fbfbfb", "#f0f0f0", 0.5), button="#fbfbfb", button_text="#403f53",
    border="#d9d9d9", icon="#403f53",
    selection="#d3e8f8", selection_text="#403f53", accent="#2aa298", hover="#e0e7ea", link="#4876d6",
    info="#4876d6", success="#08916a", warning="#c96765", error="#e64d49", changed="#daaa01",
    waiting="#90a7b2", canceled="#aa0982", skipped="#994cc3")


# -- readability fixes: a palette color moved toward the text (or background) color -------------
def _fix():
    q = P
    q["Nord"].update(selection=n[8], selection_text=n[0], error=mix(n[11], n[6], 0.25))
    q["Nord Light"].update(selection=mix(n[10], n[0], 0.3), changed=mix(n[12], n[0], 0.3),
                           skipped=mix(n[15], n[0], 0.15))
    c = {k: v["hex"] for k, v in cat["latte"]["colors"].items()}
    q["Catppuccin Latte"].update(selection=c["surface0"], info=c["blue"], success=mix(c["green"], c["text"], 0.15),
                                 warning=mix(c["peach"], c["text"], 0.25), changed=mix(c["peach"], c["text"], 0.3),
                                 hover=c["crust"])
    q["One Dark Pro"].update(hover="#323842")
    e = q["Everforest Light"]
    e.update(selection=mix("#bdc3af", "#fdf6e3", 0.3), selection_text=mix("#5c6a72", "#232a2e", 0.45), muted=mix("#829181", "#5c6a72", 0.2),
             success=mix("#8da101", "#5c6a72", 0.3), warning=mix("#f57d26", "#5c6a72", 0.3),
             changed=mix("#dfa000", "#5c6a72", 0.5), canceled=mix("#f57d26", "#5c6a72", 0.45))
    for title, variant in (("Rosé Pine", "main"), ("Rosé Pine Moon", "moon")):
        hl = {"main": ("#21202e", "#403d52", "#524f67"), "moon": ("#2a283e", "#44415a", "#56526e")}[variant]
        q[title].update(hover=hl[1], selection=hl[2])
    d = q["Rosé Pine Dawn"]
    d.update(hover="#dfdad9", selection="#cecacd", warning=mix("#ea9d34", "#464261", 0.35),
             changed=mix("#d7827e", "#464261", 0.25))

    t = P["Ayu Light"]["text"]
    P["Ayu Light"].update(link=mix("#22a4e6", t, 0.3), info=mix("#22a4e6", t, 0.3),
                          success=mix("#86b300", t, 0.35), warning=mix("#fa8532", t, 0.35),
                          changed=mix("#eba400", t, 0.45), accent=mix("#f29718", t, 0.2),
                          canceled=mix("#f2a191", t, 0.45))
    P["Selenized Dark"].update(hover=mix("#184956", "#2d5b69", 0.3), muted=mix("#72898f", "#adbcbc", 0.3))
    P["Selenized Light"].update(muted=mix("#909995", "#53676d", 0.5), changed=mix("#ad8900", "#3a4d53", 0.2))
    P["Night Owl"].update(hover="#122d42")
    P["Night Owl Light"].update(changed=mix("#daaa01", "#403f53", 0.45))


# -- VS Code (microsoft/vscode: extensions/theme-*, and the built-in defaults in
#    src/vs/platform/theme/common/colors/*.ts and src/vs/workbench/common/theme.ts) -----------
P["VS Code Dark Modern"] = dict(
    window="#181818", text="#cccccc", muted="#9d9d9d", base="#1f1f1f", alternate_base=mix("#1f1f1f", "#2a2d2e", 0.4),
    button="#313131", button_text="#cccccc", border="#3c3c3c", icon="#cccccc",
    selection="#04395e", selection_text="#ffffff", accent="#0078d4", hover="#2a2d2e", link="#4daafc",
    info="#59a4f9", success="#89d185", warning="#d18616", error="#f85149", changed="#cca700",
    waiting="#6e6e6e", canceled=mix("#d18616", "#6e6e6e", 0.45), skipped="#b180d7")
P["VS Code Light Modern"] = dict(
    window="#f8f8f8", text="#3b3b3b", muted="#717171", base="#ffffff", alternate_base=mix("#ffffff", "#f2f2f2", 0.5),
    button="#ffffff", button_text="#3b3b3b", border="#cecece", icon="#3b3b3b",
    selection="#e8e8e8", selection_text="#000000", accent="#005fb8", hover="#f2f2f2", link="#005fb8",
    info="#0063d3", success="#388a34", warning="#bf8803", error="#f85149", changed="#bb8009",
    waiting="#a0a0a0", canceled=mix("#d18616", "#a0a0a0", 0.4), skipped="#652d90")
P["VS Code 2026 Dark"] = dict(
    window="#191a1b", text="#bfbfbf", muted="#8c8c8c", base="#121314", alternate_base=mix("#121314", "#191a1b", 0.6),
    button="#242526", button_text="#bfbfbf", border="#333536", icon="#8c8c8c",
    selection=over("#ffffff", 0x22 / 255, "#121314"), selection_text="#ededed", accent="#3994bc",
    hover=over("#ffffff", 0x14 / 255, "#121314"), link="#48a0c7",
    info="#57a3f8", success="#73c991", warning="#cd861a", error="#f48771", changed="#e5ba7d",
    waiting="#555555", canceled=mix("#cd861a", "#555555", 0.45), skipped="#ad80d7")
P["VS Code 2026 Light"] = dict(
    window="#fafafd", text="#202020", muted="#606060", base="#ffffff", alternate_base=mix("#ffffff", "#fafafd", 0.7),
    button="#ffffff", button_text="#202020", border="#d8d8d8", icon="#606060",
    selection=over("#000000", 0x25 / 255, "#ffffff"), selection_text="#202020", accent="#0069cc",
    hover=over("#000000", 0x14 / 255, "#ffffff"), link="#0069cc",
    info="#1a5cff", success="#388a34", warning="#d18616", error="#ad0707", changed="#667309",
    waiting="#bbbbbb", canceled=mix("#d18616", "#bbbbbb", 0.4), skipped="#652d90")
P["VS Code Dark+"] = dict(
    window="#252526", text="#cccccc", muted=over("#cccccc", 0.7, "#252526"), base="#1e1e1e",
    alternate_base=mix("#1e1e1e", "#252526", 0.5), button="#3c3c3c", button_text="#cccccc",
    border=over("#808080", 0.35, "#252526"), icon="#c5c5c5",
    selection="#04395e", selection_text="#ffffff", accent="#007acc", hover="#2a2d2e", link="#3794ff",
    info="#59a4f9", success="#89d185", warning="#d18616", error="#f48771", changed="#cca700",
    waiting=over("#cccccc", 0.4, "#1e1e1e"), canceled=mix("#d18616", "#6e6e6e", 0.45), skipped="#b180d7")
P["VS Code Light+"] = dict(
    window="#f3f3f3", text="#616161", muted="#717171", base="#ffffff", alternate_base=mix("#ffffff", "#f3f3f3", 0.5),
    button="#ffffff", button_text="#333333", border=over("#808080", 0.35, "#f3f3f3"), icon="#424242",
    selection="#0060c0", selection_text="#ffffff", accent="#007acc", hover="#e8e8e8", link="#006ab1",
    info="#0063d3", success="#388a34", warning="#d18616", error="#a1260d", changed="#bf8803",
    waiting="#a0a0a0", canceled=mix("#d18616", "#a0a0a0", 0.4), skipped="#652d90")
P["VS Code High Contrast Dark"] = dict(
    window="#000000", text="#ffffff", muted=over("#ffffff", 0.7, "#000000"), base="#000000", alternate_base="#0c141f",
    button="#000000", button_text="#ffffff", border="#6fc3df", icon="#ffffff",
    selection="#f38518", selection_text="#000000", accent="#f38518", hover=over("#ffffff", 0.1, "#000000"),
    link="#21a6ff", info="#59a4f9", success="#89d185", warning="#ab5a00", error="#f48771", changed="#ffd370",
    waiting="#808080", canceled=mix("#ab5a00", "#808080", 0.4), skipped="#b180d7")
P["VS Code High Contrast Light"] = dict(
    window="#ffffff", text="#292929", muted=over("#292929", 0.7, "#ffffff"), base="#ffffff",
    alternate_base=over("#0f4a85", 0.04, "#ffffff"), button="#ffffff", button_text="#292929", border="#0f4a85",
    icon="#292929", selection="#0f4a85", selection_text="#ffffff", accent="#006bbd",
    hover=over("#0f4a85", 0.1, "#ffffff"), link="#0f4a85",
    info="#0063d3", success="#374e06", warning="#895503", error="#b5200d", changed="#006bbd",
    waiting="#8a8a8a", canceled=mix("#895503", "#8a8a8a", 0.4), skipped="#652d90")
# VS Code's copies of Colorsublime themes (the workbench colors are VS Code's own)
P["Abyss"] = dict(
    window="#060621", text="#cccccc", muted="#6688cc", base="#000c18", alternate_base=mix("#000c18", "#10192c", 0.6),
    button="#181f2f", button_text="#ffffff", border="#2b2b4a", icon="#c5c5c5",
    selection="#08286b", selection_text="#ffffff", accent="#0063a5", hover="#061940", link="#80baff",
    info="#bbdaff", success="#22aa44", warning="#ddbb88", error="#ff7882", changed="#ffeebb",
    waiting="#406385", canceled=mix("#ddbb88", "#406385", 0.45), skipped="#9966b8")
P["Quiet Light"] = dict(
    window="#f2f2f2", text="#333333", muted="#6d705b", base="#f5f5f5", alternate_base=mix("#f5f5f5", "#e0e0e0", 0.3),
    button="#f5f5f5", button_text="#333333", border="#c4b7d7", icon="#54494b",
    selection="#c4d9b1", selection_text="#333333", accent="#705697", hover="#e0e0e0", link="#4b69c6",
    info="#4b69c6", success="#448c27", warning="#9c5d27", error="#aa3731", changed="#c73d20",
    waiting="#aaaaaa", canceled=mix("#9c5d27", "#aaaaaa", 0.4), skipped="#7a3e9d")
P["Red"] = dict(
    window="#330000", text="#f8f8f8", muted="#cd8d8d", base="#390000", alternate_base=mix("#390000", "#490000", 0.5),
    button="#580000", button_text="#f8f8f8", border="#700000", icon="#e7c0c0",
    selection="#880000", selection_text="#ffffff", accent="#cc3333", hover="#580000", link="#ffe862",
    info="#ec9799", success="#9df39f", warning="#fb9a4b", error="#ff6262", changed="#fec758",
    waiting="#994646", canceled=mix("#fb9a4b", "#994646", 0.45), skipped="#eb939a")
P["Monokai Dimmed"] = dict(
    window="#272727", text="#c5c8c6", muted="#9a9b99", base="#1e1e1e", alternate_base=mix("#1e1e1e", "#303030", 0.4),
    button="#404040", button_text="#c5c8c6", border="#4e4e4e", icon="#c5c8c6",
    selection="#707070", selection_text="#ffffff", accent="#e58520", hover="#444444", link="#6089b4",
    info="#6089b4", success="#9aa83a", warning="#d08442", error="#c7444a", changed="#d0b344",
    waiting="#676867", canceled=mix("#d08442", "#676867", 0.45), skipped="#9872a2")
P["Tomorrow Night Blue"] = dict(
    window="#001c40", text="#ffffff", muted="#7285b7", base="#002451", alternate_base=mix("#002451", "#00346e", 0.4),
    button="#001733", button_text="#ffffff", border="#003f8e", icon="#bbdaff",
    selection="#003f8e", selection_text="#ffffff", accent="#bbdaff", hover=over("#ffffff", 0x30 / 255, "#002451"),
    link="#bbdaff", info="#99ffff", success="#d1f1a9", warning="#ffc58f", error="#ff9da4", changed="#ffeead",
    waiting="#7285b7", canceled=mix("#ffc58f", "#7285b7", 0.45), skipped="#ebbbff")

# Solarized, rebuilt on VS Code's theme-solarized-dark / -light workbench colors
P["Solarized Dark"] = dict(
    window="#00212b", text=mix(s["base1"], s["base2"], 0.15), muted=s["base0"], base=s["base03"],
    alternate_base=mix(s["base03"], "#003847", 0.4), button="#003847", button_text=s["base1"],
    border=mix("#003847", s["base01"], 0.4), icon=s["base1"],
    selection="#005a6f", selection_text="#ffffff", accent=s["cyan"], hover=over("#004454", 0xaa / 255, s["base03"]),
    link=s["blue"], info=s["blue"], success=s["green"], warning=mix(s["orange"], s["base2"], 0.15),
    error=mix(s["red"], s["base2"], 0.15), changed=s["yellow"], waiting=s["base01"], canceled=s["magenta"],
    skipped=s["violet"])
P["Solarized Light"] = dict(
    window=s["base2"], text=s["base02"], muted=s["base00"], base=s["base3"], alternate_base=mix(s["base3"], s["base2"], 0.5),
    button=s["base3"], button_text=s["base02"], border=mix("#ddd6c1", s["base1"], 0.3), icon=s["base01"],
    selection="#dfca88", selection_text=s["base02"], accent="#ac9d57", hover=over("#dfca88", 0x44 / 255, s["base3"]),
    link=s["blue"], info=s["blue"], success=mix(s["green"], s["base02"], 0.1), warning=s["orange"], error=s["red"],
    changed=mix(s["yellow"], s["base02"], 0.2), waiting=s["base1"], canceled=s["magenta"], skipped=s["violet"])

P["Solarized Light"].update(accent=mix("#ac9d57", s["base02"], 0.2))
P["VS Code 2026 Light"].update(warning=mix("#d18616", "#202020", 0.1))
P["VS Code Light+"].update(warning=mix("#d18616", "#333333", 0.1), changed=mix("#bf8803", "#333333", 0.1))


_fix()

ORDER = ["Fluent Light", "Fluent Dark", "Nord", "Nord Light", "Catppuccin Latte", "Catppuccin Frappé",
         "Catppuccin Macchiato", "Catppuccin Mocha", "One Dark Pro", "Everforest Dark",
         "Everforest Light", "Dracula", "Tokyo Night", "Rosé Pine", "Rosé Pine Moon",
         "Rosé Pine Dawn", "Solarized Light", "Solarized Dark", "Gruvbox Dark", "Gruvbox Light",
         "Kanagawa", "Flexoki Light", "Flexoki Dark", "Monokai", "Ayu Light", "Ayu Mirage",
         "Ayu Dark", "Selenized Dark", "Selenized Light", "Night Owl", "Night Owl Light",
         "VS Code Dark Modern", "VS Code Light Modern", "VS Code 2026 Dark", "VS Code 2026 Light",
         "VS Code Dark+", "VS Code Light+", "VS Code High Contrast Dark", "VS Code High Contrast Light",
         "Abyss", "Quiet Light", "Red", "Monokai Dimmed", "Tomorrow Night Blue"]
ROLES = ["window", "text", "muted", "base", "alternate_base", "button", "button_text", "border", "icon",
         "selection", "selection_text", "accent", "hover", "link", "info", "success", "warning", "error",
         "changed", "waiting", "canceled", "skipped"]

CHECKS = [  # (foreground, background, minimum)
    ("text", "window", 4.5), ("text", "base", 4.5), ("text", "alternate_base", 4.5),
    ("button_text", "button", 4.5), ("selection_text", "selection", 4.5), ("text", "hover", 4.5),
    ("muted", "window", 3.0), ("muted", "base", 3.0), ("link", "base", 3.0), ("icon", "window", 3.0),
    ("info", "base", 3.0), ("success", "base", 3.0), ("warning", "base", 3.0), ("error", "base", 3.0),
    ("changed", "window", 3.0), ("accent", "window", 2.5), ("waiting", "base", 1.8),
    ("canceled", "base", 2.5), ("skipped", "base", 2.5), ("selection", "alternate_base", 1.15),
    ("hover", "base", 1.08),
]



def emit(dicts: dict, roles: list, order: list) -> str:
    """The dict entries as color_presets.py / editor_schemes.py write them."""
    out = []
    for name in order:
        items = [f'"{k}": "{dicts[name][k].lower()}"' for k in roles]
        lines, line = [], "        "
        for item in items:
            if len(line) + len(item) + 2 > 98:
                lines.append(line.rstrip())
                line = "        "
            line += item + ", "
        lines.append(line.rstrip())
        out.append(f'    "{name}": {{\n' + "\n".join(lines) + "\n    },")
    return "\n".join(out) + "\n"


def write_dict(path: Path, marker: str, body: str) -> None:
    """Replace the dict after ``marker`` (the module's last statement) with ``body``."""
    text = path.read_text(encoding="utf-8")
    head = text[:text.index(marker) + len(marker)]
    path.write_text(head + body + "}\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    bad = 0
    for name in ORDER:
        colors = {k: hx(v) for k, v in P[name].items()}
        assert set(colors) == set(ROLES), (name, set(ROLES) ^ set(colors))
        for fg, bg, minimum in CHECKS:
            value = contrast(colors[fg], colors[bg])
            if value < minimum:
                bad += 1
                print(f"LOW {name:22s} {fg:14s} on {bg:14s} {value:.2f} < {minimum}")
    print(bad, "low")
    if "--write" in sys.argv:
        write_dict(ROOT / "studio/shell/color_presets.py", "PRESETS: dict[str, dict[str, str]] = {\n",
                   emit(P, ROLES, ORDER))
        print("wrote studio/shell/color_presets.py")
