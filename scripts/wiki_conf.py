"""Write the mkdocs.yml used to preview and check docs/wiki/.

    python3 scripts/wiki_conf.py docs/wiki <out>/mkdocs.yml

The GitHub wiki is what gets published. MkDocs only renders the same pages
locally and, in strict mode, finds broken links. The chapter order comes from
_Sidebar.md, so the preview's Previous/Next buttons match the published ones.
Every page must be listed there, or it would have no Previous/Next buttons.
"""
import json
import os
import re
import sys

wiki, out = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
nav, group = [{"Home": "Home.md"}], None
with open(os.path.join(wiki, "_Sidebar.md"), encoding="utf-8") as fh:
    for line in fh:
        line = line.strip()
        title = re.fullmatch(r"\*\*([^\[\]*]+)\*\*", line)
        if title:
            group = []
            nav.append({title.group(1): group})
            continue
        item = re.match(r"- \[(.+?)\]\((.+?)\)", line)
        if item and group is not None:
            group.append({item.group(1): item.group(2)})

listed = {page for entry in nav[1:] for items in entry.values() for item in items for page in item.values()}
listed.add("Home.md")
pages = {f for f in os.listdir(wiki) if f.endswith(".md") and not f.startswith("_")}
if pages != listed:
    sys.exit(f"_Sidebar.md and the pages differ. Not listed: {sorted(pages - listed)}. "
             f"Listed but missing: {sorted(listed - pages)}.")

conf = f"""site_name: HipHop Studio wiki (preview)
docs_dir: {json.dumps(wiki)}
site_dir: {json.dumps(os.path.join(os.path.dirname(out), "site"))}
exclude_docs: |
  _Sidebar.md
  _Footer.md
theme:
  name: material
  palette:
    scheme: slate
  features: [navigation.sections, navigation.footer]
markdown_extensions:
  - tables
  - attr_list
  - toc
  - github-callouts
  - pymdownx.superfences:
      custom_fences:
        - name: mermaid
          class: mermaid
          format: !!python/name:pymdownx.superfences.fence_code_format
validation:
  anchors: warn
  unrecognized_links: warn
nav: {json.dumps(nav)}
"""
with open(out, "w", encoding="utf-8") as fh:
    fh.write(conf)
