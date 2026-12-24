# Color schemes

Makes the built-in color presets after Light and Dark
(`studio/shell/color_presets.py`) and the AviSynth editor's schemes of the same
names (`studio/tasks/avisynth/gui/editor_schemes.py`) from the schemes' own files.
Run from the repository folder; `<sources>` is any folder outside it (the
downloaded files are not kept in the repository).

```
python tools/color_schemes/fetch.py <sources>
python tools/color_schemes/presets.py <sources> --write
uv run --no-project --with pyyaml python tools/color_schemes/editor.py <sources> --write
python tools/check_colors.py <scratch>
```

Without `--write` they only print the report: colors below the contrast wanted
(presets) and the colors moved for readability (editor). Check `git diff` after
writing: the sources are fetched from their branches, so a scheme's later
changes show up there.

Adding a scheme:

- Only schemes whose license lets Migaki use them (MIT so far). Not used:
  Monokai Pro (paid, no license to reuse), Monokai Free (GPL-3.0), VS Code's
  Kimbie Dark (its author's Kimbie is CC BY-SA 4.0).
- `presets.py`: a `P[name] = dict(...)` with every role, from the scheme's
  palette (blends of two of its colors only where a role has none), and the
  name in `ORDER`. Readability fixes go in `_fix`.
- `editor.py`: its VS Code theme in `SOURCES` (and the file in `fetch.py`), or
  its syntax colors written out like Catppuccin / Gruvbox / Kanagawa.
- The source in the docstrings of `color_presets.py` / `editor_schemes.py`, and
  its copyright notice in `docs/THIRD_PARTY_NOTICES.md`.
