# PolloSmart AI — Dashboard visual system

This system adopts the brief's palette. Streamlit-native controls are the default so keyboard behavior and accessible names remain platform-managed.

## Color

| Token | Value | Use | Source |
|---|---|---|---|
| `--brand` | `#C2410C` | Primary actions, accent and focus | Project brief / `.streamlit/config.toml` |
| `--brand-soft` | `#FFF0E5` | Selected or callout background with primary text | Project brief |
| `--ink` | `#182230` | Headings, long-form text and values | Project brief / `.streamlit/config.toml` |
| `--canvas` | `#F6F7F9` | Page background | Project brief / `.streamlit/config.toml` |
| `--surface` | `#FFFFFF` | Cards and controls | Project brief / `.streamlit/config.toml` |
| `--muted` | `#667085` | Secondary text on white or the neutral canvas only | Project brief |

The muted color reaches 4.97:1 on white and 4.64:1 on the canvas, but 4.46:1 on the soft orange; use `--ink` over that tint. White on the main orange is 5.18:1.

## Components

- Use the built-in sans serif stack; no external font request. Keep headings, short section descriptions and action text distinct.
- Use Streamlit's native spacing, soft borders and columns; avoid custom shadows and animation.
- Give each screen one primary job. Use visible text for states and actions, not color alone, and reveal details only when requested.
- Keep keyboard focus visible and let operation cards stack on narrow screens. Report empty data, errors and saved changes next to the relevant controls.
