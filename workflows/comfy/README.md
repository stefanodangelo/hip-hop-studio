# ComfyUI templates

Templates are ComfyUI **API-format** graphs with `{{placeholders}}`. The engine fills them from the
job (see `ComfyEngine.params_for`), uploads `source_audio` first, runs the graph and downloads the
audio from any Save Audio node.

Placeholders available: `checkpoint tags lyrics seed duration bpm keyscale timesignature language
source_audio start_s end_s track tracks strength filename_prefix`. A value that is exactly
`"{{seed}}"` keeps its type (number stays number); inside longer text it is substituted as text.

## Shipped

- `generate.json`: text to music, from the official ACE-Step 1.5 template. **Input names are
  inferred from its widget order and have not run against a real ComfyUI yet.** Run
  `hhs comfy lint`: it names every wrong or missing input.

- `repaint.json`: regenerates a time region, used by the Studio's edits. Needs the
  [ComfyUI_RyanOnTheInside](https://github.com/ryanontheinside/ComfyUI_RyanOnTheInside) node pack,
  which downloads ACE-Step's silence latent the first time it runs. Its guider writes the mask into
  the loaded model, which ComfyUI caches, so this template uses `shift` 3.001 to get a copy of its
  own. With `shift` 3, the next `generate` job inherits the mask and fails or comes out silent.

## Missing on purpose: cover, lego, extract, complete, separate

ComfyUI's own docs say native ACE-Step 1.5 supports text-to-music only, and custom-node packs name
their inputs differently. Inventing them would give templates that look right and fail. To add one:

1. Run `hhs comfy inspect` and keep `data/comfy_nodes.json` (node classes and their inputs).
2. In ComfyUI build the job (load audio, guider or edit node, sampler, save audio), then
   **Workflow > Export (API)**.
3. Save it here as `<jobtype>.json` (`lego.json`, `separate.json`, ...) and replace
   the values with placeholders: the loaded file becomes `{{source_audio}}`, the region
   `{{start_s}}` / `{{end_s}}`, and so on.
4. `hhs comfy lint` to check it, then `hhs spike run --backend comfy --only <jobtype>`.

Or paste `data/comfy_nodes.json` into the chat and the templates get written for you.
