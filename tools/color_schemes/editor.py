"""Make the AviSynth editor's schemes (studio/tasks/avisynth/gui/editor_schemes.py), one per
built-in color preset, from each scheme's own editor theme (its syntax colors).

Usage: python tools/color_schemes/editor.py <sources> [--table] [--write]
  (with PyYAML for Dracula's dracula.yml:
   uv run --no-project --with pyyaml python tools/color_schemes/editor.py <sources>)
  <sources>: the folder fetch.py filled. Prints what was moved for readability; --table the
  colors; --write puts the schemes into editor_schemes.py (its SCHEMES dict; the docstring
  above it is kept). Uses presets.py for the app presets (the same <sources>).

A scheme with a VS Code theme: its file in SOURCES (the TextMate rules resolved for the
scopes in TARGETS); the others are written below from their own sources.
"""
import json
import re
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import presets as gp  # noqa: E402
from presets import contrast, emit, mix, write_dict  # noqa: E402

HERE = gp.SRC
# Dracula's dracula.yml: "!alpha [#rrggbb, aa]" is the color with that alpha appended
yaml.SafeLoader.add_constructor(
    "!alpha", lambda loader, node: "".join(str(v) for v in loader.construct_sequence(node)))
ROLES = ["background", "text", "line_numbers_bg", "line_numbers", "current_line_number",
         "current_line", "selection", "bracket_match", "bracket_bad", "comment", "directive",
         "string", "number", "keyword", "function", "argument", "variable", "operator"]
TOKENS = ["comment", "directive", "string", "number", "keyword", "function", "argument",
          "variable", "operator"]


# -- reading VS Code themes -----------------------------------------------------------------
def jsonc(text: str):
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            j = i + 1
            while text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + 1])
            i = j + 1
        elif text.startswith("//", i):
            i = text.find("\n", i)
            i = n if i < 0 else i
        elif text.startswith("/*", i):
            i = text.index("*/", i) + 2
        else:
            out.append(c)
            i += 1
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", "".join(out)))


def load_theme(path: Path) -> tuple[dict, list]:
    """(colors, tokenColors) with VS Code's "include" chain merged."""
    if path.suffix in (".yml", ".yaml"):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    else:
        data = jsonc(path.read_text(encoding="utf-8"))
    colors, tokens = {}, []
    if "include" in data:
        colors, tokens = load_theme(path.parent / Path(data["include"]).name)
    colors = {**colors, **(data.get("colors") or {})}
    tokens = tokens + list(data.get("tokenColors") or [])
    return colors, tokens


def flatten(color: str | None, background: str) -> str | None:
    """#rgb / #rrggbbaa as it looks over the background."""
    if not color or not isinstance(color, str) or not color.startswith("#"):
        return None
    c = color[1:]
    if len(c) in (3, 4):
        c = "".join(ch * 2 for ch in c)
    if len(c) == 8:
        return mix(background, "#" + c[:6], int(c[6:], 16) / 255)
    return "#" + c[:6].lower()


def scope_color(tokens: list, target: str) -> tuple[str | None, int]:
    """The foreground TextMate gives the scope ``target`` (the most specific selector,
    the later rule on a tie); score 0: no rule matches."""
    best, score = None, 0
    for rule in tokens:
        fg = (rule.get("settings") or {}).get("foreground")
        scopes = rule.get("scope")
        if not fg or not scopes:
            continue
        if isinstance(scopes, str):
            scopes = [s for s in scopes.split(",")]
        for selector in scopes:
            selector = selector.strip()
            if not selector or " " in selector or selector.startswith("-"):
                continue
            if target == selector or target.startswith(selector + "."):
                s = selector.count(".") + 1
                if s >= score:
                    best, score = fg, s
    return best, score


def global_foreground(tokens: list) -> str | None:
    for rule in tokens:
        if not rule.get("scope") and (rule.get("settings") or {}).get("foreground"):
            return rule["settings"]["foreground"]
    return None


TARGETS = {   # tried in order; the first a rule colors wins
    "comment": ["comment.line.number-sign", "comment"],
    "string": ["string.quoted.double", "string"],
    "number": ["constant.numeric"],
    "keyword": ["keyword.control", "keyword", "storage.type"],
    "function": ["entity.name.function", "support.function"],
    "argument": ["variable.parameter", "entity.other.attribute-name"],
    "variable": ["variable.language", "support.variable", "variable.other.constant",
                 "constant.language"],
    "directive": ["meta.preprocessor", "keyword.control.directive", "entity.name.tag",
                  "storage.type.annotation"],
    "operator": ["keyword.operator"],
}
STAND_OUT = {"argument", "variable", "directive"}   # skip a match that is just the text color

DEFAULTS = {   # VS Code's own when a theme leaves them out (editorColorRegistry.ts)
    "dark": {"editor.background": "#1e1e1e", "editor.foreground": "#bbbbbb",
             "editorLineNumber.foreground": "#858585", "editorLineNumber.activeForeground": "#c6c6c6",
             "editor.selectionBackground": "#264f78", "editor.lineHighlightBorder": "#282828",
             "editorError.foreground": "#f14c4c"},
    "light": {"editor.background": "#ffffff", "editor.foreground": "#333333",
              "editorLineNumber.foreground": "#237893", "editorLineNumber.activeForeground": "#0b216f",
              "editor.selectionBackground": "#add6ff", "editor.lineHighlightBorder": "#eeeeee",
              "editorError.foreground": "#e51400"},
    "hcDark": {"editor.background": "#000000", "editor.foreground": "#ffffff",
               "editorLineNumber.foreground": "#ffffff", "editorLineNumber.activeForeground": "#f38518",
               "editor.selectionBackground": "#f3f518", "editor.lineHighlightBorder": "#f38518",
               "editorError.foreground": "#f48771"},
    "hcLight": {"editor.background": "#ffffff", "editor.foreground": "#292929",
                "editorLineNumber.foreground": "#292929", "editorLineNumber.activeForeground": "#006bbd",
                "editor.selectionBackground": "#0f4a85", "editor.lineHighlightBorder": "#0f4a85",
                "editorError.foreground": "#b5200d"},
}


def from_vscode(path: Path, kind: str) -> dict:
    colors, tokens = load_theme(path)
    d = DEFAULTS[kind]
    get = lambda key: colors.get(key) or d.get(key)   # noqa: E731
    bg = flatten(get("editor.background"), "#000000" if kind in ("dark", "hcDark") else "#ffffff")
    text = flatten(colors.get("editor.foreground") or global_foreground(tokens)
                   or d["editor.foreground"], bg)
    out = {"background": bg, "text": text}
    out["line_numbers_bg"] = flatten(colors.get("editorGutter.background"), bg) or bg
    out["line_numbers"] = flatten(get("editorLineNumber.foreground"), bg)
    out["current_line_number"] = flatten(get("editorLineNumber.activeForeground"), bg) or text
    line = flatten(colors.get("editor.lineHighlightBackground"), bg)
    if not line or line == bg:
        line = flatten(get("editor.lineHighlightBorder"), bg)
    out["current_line"] = line
    out["selection"] = flatten(get("editor.selectionBackground"), bg)
    for role in TOKENS:
        found = None
        for target in TARGETS[role]:
            color, score = scope_color(tokens, target)
            color = flatten(color, bg) if color else None
            if score and color and not (role in STAND_OUT and color == text):
                found = color
                break
        out[role] = found
    error = flatten(colors.get("editorError.foreground") or d["editorError.foreground"], bg)
    match = flatten(colors.get("editorBracketMatch.background"), bg)
    out["bracket_match"] = match
    out["_error"] = error
    return out


# -- the schemes -------------------------------------------------------------------------------
VS = HERE / "vscode"
ED = HERE / "ed"
SOURCES = {
    "One Dark Pro": (HERE / "onedark.json", "dark"),
    "Everforest Dark": (ED / "everforest-dark.json", "dark"),
    "Everforest Light": (ED / "everforest-light.json", "light"),
    "Dracula": (HERE / "dracula.yml", "dark"),
    "Tokyo Night": (HERE / "tokyonight.json", "dark"),
    "Rosé Pine": (ED / "rose-pine.json", "dark"),
    "Rosé Pine Moon": (ED / "rose-pine-moon.json", "dark"),
    "Rosé Pine Dawn": (ED / "rose-pine-dawn.json", "light"),
    "Solarized Light": (VS / "solarized-light-color-theme.json", "light"),
    "Solarized Dark": (VS / "solarized-dark-color-theme.json", "dark"),
    "Flexoki Light": (ED / "flexoki-light.json", "light"),
    "Flexoki Dark": (ED / "flexoki-dark.json", "dark"),
    "Monokai": (VS / "monokai-color-theme.json", "dark"),
    "Ayu Light": (ED / "ayu-light.json", "light"),
    "Ayu Mirage": (ED / "ayu-mirage.json", "dark"),
    "Ayu Dark": (ED / "ayu-dark.json", "dark"),
    "Selenized Dark": (ED / "selenized-dark.json", "dark"),
    "Selenized Light": (ED / "selenized-light.json", "light"),
    "Night Owl": (HERE / "nightowl.json", "dark"),
    "Night Owl Light": (HERE / "nightowl_light.json", "light"),
    "Nord": (ED / "nord.json", "dark"),
    "VS Code Dark Modern": (VS / "dark_modern.json", "dark"),
    "VS Code Light Modern": (VS / "light_modern.json", "light"),
    "VS Code 2026 Dark": (VS / "2026-dark.json", "dark"),
    "VS Code 2026 Light": (VS / "2026-light.json", "light"),
    "VS Code Dark+": (VS / "dark_plus.json", "dark"),
    "VS Code Light+": (VS / "light_plus.json", "light"),
    "VS Code High Contrast Dark": (VS / "hc_black.json", "hcDark"),
    "VS Code High Contrast Light": (VS / "hc_light.json", "hcLight"),
    "Abyss": (VS / "abyss-color-theme.json", "dark"),
    "Quiet Light": (VS / "quietlight-color-theme.json", "light"),
    "Red": (VS / "Red-color-theme.json", "dark"),
    "Monokai Dimmed": (VS / "dimmed-monokai-color-theme.json", "dark"),
    "Tomorrow Night Blue": (VS / "tomorrow-night-blue-color-theme.json", "dark"),
}

E = {name: from_vscode(path, kind) for name, (path, kind) in SOURCES.items()}


def editor(bg, text, line_numbers, active, current_line, selection, tokens, error, match=None):
    return {"background": bg, "text": text, "line_numbers_bg": bg, "line_numbers": line_numbers,
            "current_line_number": active, "current_line": current_line, "selection": selection,
            "bracket_match": match, "_error": error, **tokens}


# Catppuccin: the style guide's "Code Editors" table (catppuccin/catppuccin docs/style-guide.md)
for flavor, title in (("latte", "Catppuccin Latte"), ("frappe", "Catppuccin Frappé"),
                      ("macchiato", "Catppuccin Macchiato"), ("mocha", "Catppuccin Mocha")):
    c = {k: v["hex"] for k, v in gp.cat[flavor]["colors"].items()}
    E[title] = editor(c["base"], c["text"], c["overlay1"], c["lavender"],
                      mix(c["base"], c["text"], 0.10), mix(c["base"], c["overlay2"], 0.25),
                      dict(comment=c["overlay2"], directive=c["rosewater"], string=c["green"],
                           number=c["peach"], keyword=c["mauve"], function=c["blue"],
                           argument=c["maroon"], variable=c["red"], operator=c["sky"]), c["red"])

# Gruvbox (colors/gruvbox.vim: Comment gray, Keyword red, Function green, String green,
# Number purple, Operator orange, PreProc aqua, Type yellow, Identifier blue (legacy groups))
for title, bg, fg, gray, cur, sel, r, g, y, b, p, a, o in (
        ("Gruvbox Dark", "#282828", "#ebdbb2", "#928374", "#3c3836", "#504945",
         "#fb4934", "#b8bb26", "#fabd2f", "#83a598", "#d3869b", "#8ec07c", "#fe8019"),
        ("Gruvbox Light", "#fbf1c7", "#3c3836", "#928374", "#ebdbb2", "#d5c4a1",
         "#9d0006", "#79740e", "#b57614", "#076678", "#8f3f71", "#427b58", "#af3a03")):
    E[title] = editor(bg, fg, "#7c6f64" if "Dark" in title else "#a89984", y, cur, sel,
                      dict(comment=gray, directive=a, string=g, number=p, keyword=r, function=g,
                           argument=y, variable=b, operator=o), r)

# Kanagawa (lua/kanagawa/themes.lua, wave: syn.* and ui.*)
E["Kanagawa"] = editor("#1f1f28", "#dcd7ba", "#54546d", "#ffa066", "#2a2a37", "#223249",
                       dict(comment="#727169", directive="#e46876", string="#98bb6c",
                            number="#d27e99", keyword="#957fb8", function="#7e9cd8",
                            argument="#b8b4d0", variable="#e6c384", operator="#c0a36e"),
                       "#e82424", match="#2d4f67")

# Nord Light: Nord's own syntax colors (the VS Code theme's) on the Snow Storm background
n = gp.n
nord = E["Nord"]
E["Nord Light"] = editor(n[6], n[0], n[3], n[10], n[5], mix(n[6], n[4], 0.9),
                         {k: nord[k] for k in TOKENS}, n[11])

# Fluent has no syntax colors: VS Code's (Microsoft's) Light Modern / Dark Modern ones on the
# Fluent backgrounds
for title, source in (("Fluent Light", "VS Code Light Modern"), ("Fluent Dark", "VS Code Dark Modern")):
    app = gp.P[title]
    src = E[source]
    E[title] = editor(app["base"], app["text"], app["muted"], app["text"],
                      app["hover"], mix(app["base"], app["selection"], 0.35),
                      {k: src[k] for k in TOKENS}, app["error"])


# -- filling in and readability ---------------------------------------------------------------
def finish(name: str, e: dict) -> tuple[dict, list[str]]:
    notes = []
    bg, text = e["background"], e["text"]
    for role in TOKENS:
        if not e.get(role):
            e[role] = {"argument": e.get("variable"), "variable": e.get("keyword"),
                       "directive": e.get("keyword"), "operator": text}.get(role) or text
            notes.append(f"{role}: no rule")
    if not e.get("line_numbers"):
        e["line_numbers"] = mix(bg, text, 0.45)
    if not e.get("current_line") or e["current_line"] == bg:
        e["current_line"] = mix(bg, text, 0.05)
    match = e.get("bracket_match")
    if not match or contrast(match, bg) < 1.2:
        e["bracket_match"] = mix(bg, e["string"], 0.3)
    e["bracket_bad"] = mix(bg, e.pop("_error") or "#e05050", 0.35)

    def fix(role, against, minimum, toward):
        step = 0
        while contrast(e[role], against) < minimum and step < 20:
            step += 1
            e[role] = mix(e[role], toward, 0.05 * step if step < 3 else 0.1)
        if step:
            notes.append(f"{role} adjusted")

    fix("text", bg, 4.5, "#000000" if contrast("#000000", bg) > contrast("#ffffff", bg) else "#ffffff")
    for role in TOKENS:
        fix(role, bg, 2.6 if role == "comment" else 3.0, e["text"])
    fix("line_numbers", e["line_numbers_bg"], 2.2, e["text"])
    fix("current_line_number", e["line_numbers_bg"], 3.0, e["text"])
    if contrast(e["selection"], bg) < 1.15:
        e["selection"] = mix(e["selection"], e["text"], 0.15)
        notes.append("selection adjusted")
    # selected text is drawn in the text color (code_editor.py: HighlightedText)
    step = 0
    while contrast(e["text"], e["selection"]) < 4.0 and step < 20:
        step += 1
        e["selection"] = mix(e["selection"], bg, 0.1)
    if step:
        notes.append("selection toward the background")
    return {k: e[k] for k in ROLES}, notes


ORDER = gp.ORDER
OUT = {}
for name in ORDER:
    OUT[name], notes = finish(name, dict(E[name]))
    if notes:
        print(f"{name:28s} " + "; ".join(notes))

if __name__ == "__main__":
    print(len(OUT), "schemes")
    if "--table" in sys.argv:
        for name in ORDER:
            e = OUT[name]
            print(f"{name:28s} bg {e['background']} tx {e['text']} " +
                  " ".join(f"{k[:3]}{e[k]}" for k in TOKENS))
    if "--write" in sys.argv:
        write_dict(gp.ROOT / "studio/tasks/avisynth/gui/editor_schemes.py",
                   "SCHEMES: dict[str, dict[str, str]] = {\n", emit(OUT, ROLES, ORDER))
        print("wrote studio/tasks/avisynth/gui/editor_schemes.py")
