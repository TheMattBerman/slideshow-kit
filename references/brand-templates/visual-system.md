---
brand: <slug>
palette:
  background: "#FFFFFF"
  primary_accent: "#000000"
  text: "#111111"
typography:
  heading_family: "Inter"
  heading_weight: "Bold"
  heading_size_pt: 64
  body_family: "Inter"
  body_weight: "Regular"
  body_size_pt: 24
layout:
  grid_cols: 12
  hero_position: "center"
  density: "medium"
image_treatment: "none"
ui_chrome:
  pill_tags: false
---

# Palette

- Background: `#______`
- Primary accent: `#______`
- Secondary accent: `#______` (for outcomes/highlights)
- Neutral: `#______`

# Typography

- Headline weight: <bold|extra-bold|black>
- Headline case: <UPPERCASE|Sentence case|Title Case>
- Body weight: <regular|medium>
- Body case: <Sentence case|lowercase>
- Pull-quote treatment: <italic|highlighted|bordered>

# Layout

- Slide arc: HOOK → REVEAL → SETUP → EXAMPLES → OUTCOME → CTA
- Negative space: <minimal|generous|maximal>
- Icon style: <line|glow|flat|none>

# Vibe Rules

- Tone: <minimal|maximal|editorial|candid>
- Avoid: <list of visual anti-patterns specific to this brand>

# Output sizes

- LinkedIn / Instagram carousel (default): 4:5, delivered 1080x1350
- Square feed: 1:1, delivered 1080x1080
- Stories/Reels/TikTok: 9:16, delivered 1080x1920

(Drop sizes the brand doesn't publish to. The renderer picks the size from `--sizes`, then the style's `output_size` or `aspect_ratio`, then 4:5. See references/image-model-prompting.md for native render sizes.)
