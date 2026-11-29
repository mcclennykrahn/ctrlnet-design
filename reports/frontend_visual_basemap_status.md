# Dashboard basemap status panel

The active DEM / coordinate-system message now uses a bordered cyan panel with 12px text, 1.6 line height and padding. Long coordinate identifiers wrap within the panel. The change is scoped to the existing live status element; status text and basemap behavior remain controlled by the existing JavaScript. The taller panel adds scrolling above the version list.

Chromium before/after evidence covers 1440, 820, 390 and 320px, including real loaded status and injected long identifier text. The long-text case verifies layout, not support for additional coordinate systems. Independent review, full pytest and dashboard/thesis regression results are recorded under `/workspace/ctrlnet-v08/cn_frontend_visual_basemap_status_1795915900712755209`.
