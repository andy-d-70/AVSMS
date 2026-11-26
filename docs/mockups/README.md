# UI mockups

Static design mockups with generated sample data (no real switches, documentation
IP ranges only). They define the target of the web UI and are rendered to
`../screenshots/` with headless Chromium:

```bash
for p in login sites switch; do
  chromium --headless --hide-scrollbars --window-size=1920,1080 --virtual-time-budget=2000 \
    --screenshot=docs/screenshots/$p.png "file://$PWD/docs/mockups/$p.html"
done
```
