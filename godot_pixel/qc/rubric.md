# Pixel Animation Auto-QC Rubric

Each sampled keyframe / contact sheet is scored on a **0–10** scale across 5 criteria (weighted average):

1. **Composition & Focus (25%)**: Clear focal subject, balanced foreground/midground/background framing, readable landscape (`320x180`) and portrait (`180x320`) crops, clean subtitle safe zone (`y < 0.72 * H`).
2. **Atmospheric Depth & Lighting (20%)**: Distinct foreground/midground/far-sky value separation, consistent primary light direction, atmospheric haze in distant layers.
3. **Color Harmony & Palette Discipline (20%)**: Strictly limited theme palette, zero off-palette or semi-transparent pixels.
4. **Pixel Cleanliness & Grid Unity (20%)**: Crisp integer-scaled pixels, unified pixel density, zero blurred edges or fractional artifacts, clean 1px character outlines.
5. **Action & Arcade Juice (15%)**: Readable silhouettes, snappy 12fps motion poses, clear hit-stop / muzzle-flash / explosion / speed-line punctuation.

**Pass Threshold**:
- Overall story video score **>= 7.5 / 10**
- Standalone scene still score **>= 8.0 / 10**
- Zero technical QC issues (`qc_pixels`, `decode_ok == true`, pacing rules satisfied).
