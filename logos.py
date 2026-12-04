"""The app's logo, and one logo per action

The app's logo is an agent logo blok (``<Blok kind="agent" context="logo">``) in colours of
its own. Each action's logo is an action logo blok painted only with the viewer's palette
(``ink``, ``muted``, ``brand``, ``brand-strong``, ``brand-soft``, ``surface``). Drawn on a
24 x 24 grid to read at 16 px. Blok names carry the app's name.
"""

from arkitekt import App

APP = "obf_converter"

APP_LOGO = f"{APP}_logo"

# Three single-dye stacks, one per channel, merging into a stack of pyramid levels:
# one acquisition in, one multi-channel dataset out.
APP_LOGO_SOURCE = """
<Blok kind="agent" context="logo">
<Logo viewBox="0 0 64 64" title="obf-converter">
  <Rect x="0" y="0" width="64" height="64" rx="14" fill="ink" />
  <Rect x="6" y="8" width="13" height="13" rx="2.5" fill="spectrum-blue" />
  <Rect x="13" y="12" width="13" height="13" rx="2.5" fill="spectrum-green" />
  <Rect x="20" y="16" width="13" height="13" rx="2.5" fill="spectrum-red" />
  <Path d="M40 20h6a4 4 0 0 1 4 4v3" fill="none" stroke="muted" strokeWidth="2.4" strokeLinecap="round" />
  <Path d="M46.5 24 50 27.5 53.5 24" fill="none" stroke="muted" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
  <G stroke="ink" strokeWidth="1.6" strokeLinejoin="round">
    <Polygon points="36,42 54,49 36,56 18,49" fill="spectrum-blue" />
    <Polygon points="36,36 50,41.5 36,47 22,41.5" fill="spectrum-green" />
    <Polygon points="36,31 46,35 36,39 26,35" fill="spectrum-red" />
  </G>
  <Rect x="0.5" y="0.5" width="63" height="63" rx="13.5" fill="none" stroke="muted" strokeOpacity="0.3" strokeWidth="1" />
</Logo>
</Blok>
"""

ACTION_LOGOS: dict[str, str] = {
    # Single-dye stacks, and the levels of their merged dataset lifting out of them.
    "convert_obf_file_to_datasets": """
<Blok kind="action" context="logo">
<Logo viewBox="0 0 24 24" title="Convert OBF file to Datasets">
  <Rect x="2" y="2" width="6" height="6" rx="1" fill="brand-soft" stroke="ink" strokeWidth="1.4" />
  <Rect x="4.5" y="3.75" width="6" height="6" rx="1" fill="brand" stroke="ink" strokeWidth="1.4" />
  <Rect x="7" y="5.5" width="6" height="6" rx="1" fill="brand-strong" stroke="ink" strokeWidth="1.4" />
  <Path d="M15.5 6h1.5a2 2 0 0 1 2 2v1.5" fill="none" stroke="brand-strong" strokeWidth="1.6" strokeLinecap="round" animate="draw" />
  <Path d="M17.25 8 19 9.75 20.75 8" fill="none" stroke="brand-strong" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
  <G stroke="ink" strokeWidth="1.4" strokeLinejoin="round">
    <Polygon points="13,15.5 21.5,18.75 13,22 4.5,18.75" fill="brand-soft" animate="float" animateDelay="0.3" />
    <Polygon points="13,13 19,15.5 13,18 7,15.5" fill="brand" animate="float" animateDelay="0.15" />
    <Polygon points="13,10.75 16.5,12.25 13,13.75 9.5,12.25" fill="brand-strong" animate="float" />
  </G>
</Logo>
</Blok>
""",
}


def logo_of(action: str) -> str:
    """The name of the action logo blok that draws ``action`` (its function's name)."""
    if action not in ACTION_LOGOS:
        raise KeyError(f"No logo is drawn for the action {action!r}")
    return f"{APP}_{action}"


def declare_logos(app: App) -> None:
    """Declares the app's logo, as its default, and every action logo."""
    app.blok(
        APP_LOGO,
        APP_LOGO_SOURCE,
        description="Single-dye stacks merging into a stack of pyramid levels.",
        default=True,
    )
    for action, source in ACTION_LOGOS.items():
        app.blok(logo_of(action), source)
